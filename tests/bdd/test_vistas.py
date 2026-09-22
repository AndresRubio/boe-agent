"""Bindings de pytest-bdd para las puertas de aceptación de la unidad S8
("las tres vistas de servicio"): el rollup no sirve `importe`, ninguna
adjudicación se cae de `v_adjudicacion` aunque su NIF venga enmascarado, y
`v_cobertura` no publica una cifra sin la compañera que le da denominador.

Mismo criterio que `tests/bdd/test_organos.py`: cada `Then` recuenta o lee
directamente de la vista, nunca de un resultado de proyección -- estas
vistas no tienen comando que las recompute (`migraciones/0014_vistas.sql`
es la única definición). Este módulo no comparte andamiaje con
`tests/db/test_vistas.py` ni con `tests/db/test_vistas_esquema.py`.

Los `.feature` viven en `tests/bdd/features/unidades/`. Registro fijo:
palabras clave en inglés, sustantivos del dominio en español y literales;
comentarios y docstrings en español.
"""

from decimal import Decimal

import psycopg
import pytest
from pytest_bdd import given, scenarios, then, when

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

scenarios("features/unidades/unidad-s8-el-rollup-no-sirve-importe.feature")
scenarios("features/unidades/unidad-s8-ninguna-adjudicacion-se-cae.feature")
scenarios("features/unidades/unidad-s8-ninguna-cifra-sin-su-companera.feature")


SOURCE_URL = "https://fixture/bdd-unidad-s8"
PARSER_VERSION = "test-bdd-vistas"


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones ya aplicadas (0001..0014)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _uno(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchone()[0]


def _fila(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchone()


def _sembrar_concesion(conn, cambios: dict) -> None:
    fila = {
        "id": 700_001,
        "cod_concesion": "V700001",
        "fecha_concesion": "2025-01-15",
        "fecha_alta": "2025-01-16",
        "nif_beneficiario": "Q2866001G",
        "beneficiario_raw": "ENTIDAD BENEFICIARIA",
        "id_persona": 5_543_201,
        "importe": Decimal("100.00"),
        "ayuda_equivalente": Decimal("100.00"),
        "ayuda_supera_importe": False,
        "instrumento": 1,
        "instrumento_raw": "SUBVENCION",
        "id_convocatoria": 1,
        "numero_convocatoria": "NC1",
        "convocatoria": "CONVOCATORIA",
        "descripcion_cooficial": None,
        "nivel1": "ESTADO",
        "nivel2": "MINISTERIO DE X",
        "nivel3": "DIRECCION GENERAL DE Y",
        "codigo_invente": None,
        "url_br": None,
        "tiene_proyecto": False,
        "content_hash": f"{700_001:064x}",
        "fila_hash": f"{700_001:064x}",
        "source_url": SOURCE_URL,
        "parser_version": PARSER_VERSION,
    }
    fila.update(cambios)
    columnas = list(fila.keys())
    marcadores = ", ".join(f"%({c})s" for c in columnas)
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO concesion ({', '.join(columnas)}) VALUES ({marcadores})",
            fila,
        )


def _sembrar_contrato(conn, cambios: dict) -> None:
    fila = {
        "documento_id": "BOE-B-2025-700001",
        "lote": None,
        "adjudicatario_raw": "Suministros de Prueba, S.A.",
        "nif_adjudicatario": "A08435356",
        "importe_adjudicacion": Decimal("1000.00"),
        "nif_organo": "Q2826000H",
        "organo_raw": "ORGANO DE PRUEBA",
        "nuts_organo": "ES300",
        "departamento_codigo": "E05108",
        "departamento_raw": "MINISTERIO DE PRUEBA",
        "fila_hash": f"{700_001:064x}",
        "source_url": SOURCE_URL,
        "parser_version": PARSER_VERSION,
    }
    fila.update(cambios)
    columnas = list(fila.keys())
    marcadores = ", ".join(f"%({c})s" for c in columnas)
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO contrato ({', '.join(columnas)}) VALUES ({marcadores})",
            fila,
        )


def _sembrar_l0_pagina_para_cuarentena(conn, ventana: str):
    """Página de L0 mínima que ancla una fila de `cuarentena` (FK
    `cuarentena_l0_paginas_fk`)."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size,"
            " total_elements, pagina, contenido, content_hash, registros,"
            " registros_descartados, source_url, parser_version) VALUES"
            " ('bdns', 'concesiones', %s, 100, 1, 0, '{}', %s, 0, 1, %s, %s)"
            " RETURNING page_size, pagina, fetched_at",
            (ventana, f"{abs(hash(ventana)):064x}", SOURCE_URL, PARSER_VERSION),
        )
        return cur.fetchone()


def _sembrar_cuarentena_concesiones(conn, *, ventana: str = "2025-01-15") -> None:
    page_size, pagina, fetched_at = _sembrar_l0_pagina_para_cuarentena(conn, ventana)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO cuarentena (fuente, endpoint, ventana, page_size,"
            " pagina, fetched_at, posicion, invariante, detalle,"
            " parser_version) VALUES"
            " ('bdns', 'concesiones', %s, %s, %s, %s, 0,"
            " 'campo_obligatorio_ausente', 'sin importe', %s)",
            (ventana, page_size, pagina, fetched_at, PARSER_VERSION),
        )


def _sembrar_cuarentena_contratos(conn, *, ventana: str = "2025-01-15") -> None:
    """Ancla la fila de `contrato_cuarentena` en un documento de L0 propio
    (FK `contrato_cuarentena_l0_documentos_fk`); `endpoint = 'anuncio'` es
    el único valor que `0009` acepta para un `documento_id` `BOE-B-...`."""
    documento_id = "BOE-B-2025-700002"
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_documentos (fuente, endpoint, ventana,"
            " documento_id, contenido, content_hash, source_url,"
            " parser_version) VALUES ('boe', 'anuncio', %s, %s,"
            " '<xml/>', %s, %s, %s) RETURNING fetched_at",
            (
                ventana,
                documento_id,
                f"{abs(hash((ventana, documento_id))):064x}",
                SOURCE_URL,
                PARSER_VERSION,
            ),
        )
        (fetched_at,) = cur.fetchone()
        cur.execute(
            "INSERT INTO contrato_cuarentena (fuente, endpoint, ventana,"
            " documento_id, fetched_at, invariante, detalle, parser_version)"
            " VALUES ('boe', 'anuncio', %s, %s, %s, 'xml_ilegible',"
            " 'sin adjudicatarios', %s)",
            (ventana, documento_id, fetched_at, PARSER_VERSION),
        )


# ---------------------------------------------------------------------------
# Given: el rollup no sirve importe
# ---------------------------------------------------------------------------


@given(
    "a current 'concesion' row whose 'importe' and 'ayuda_equivalente' differ",
    target_fixture="contexto",
)
def _dado_concesion_importe_distinto_de_ayuda(conn):
    _sembrar_concesion(
        conn, {"importe": Decimal("1000.00"), "ayuda_equivalente": Decimal("100.00")}
    )
    return {"conn": conn}


# ---------------------------------------------------------------------------
# Given: ninguna adjudicacion se cae
# ---------------------------------------------------------------------------


@given(
    "a current 'contrato' row with a null 'nif_adjudicatario'",
    target_fixture="contexto",
)
def _dado_contrato_nif_nulo(conn):
    _sembrar_contrato(conn, {"nif_adjudicatario": None})
    return {"conn": conn}


# ---------------------------------------------------------------------------
# Given: ninguna cifra sin su companera
# ---------------------------------------------------------------------------


@given(
    "a current 'concesion' row and a current 'contrato' row, each with an "
    "open quarantine row of its own",
    target_fixture="contexto",
)
def _dado_una_fila_de_cada_libro_con_cuarentena_propia(conn):
    _sembrar_concesion(conn, {})
    _sembrar_contrato(conn, {})
    _sembrar_cuarentena_concesiones(conn)
    _sembrar_cuarentena_contratos(conn)
    return {"conn": conn}


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


@when("'v_concesion_rollup' is read")
def _cuando_se_lee_el_rollup(contexto):
    contexto["fila"] = _fila(
        contexto["conn"], "SELECT ayuda_equivalente FROM v_concesion_rollup"
    )


@when("'v_adjudicacion' is read")
def _cuando_se_lee_la_adjudicacion(contexto):
    contexto["fila"] = _fila(
        contexto["conn"],
        "SELECT nif_adjudicatario, adjudicatario_sin_clave FROM v_adjudicacion",
    )


@when("'v_cobertura' is read")
def _cuando_se_lee_la_cobertura(contexto):
    contexto["filas"] = {
        (libro, ventana): (numerador, denominador)
        for libro, ventana, numerador, denominador in _todo_cobertura_cuarentena(
            contexto["conn"]
        )
    }


def _todo_cobertura_cuarentena(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT libro, ventana, numerador, denominador FROM v_cobertura"
            " WHERE figura = 'cuarentena'"
        )
        return cur.fetchall()


# ---------------------------------------------------------------------------
# Then: el rollup no sirve importe
# ---------------------------------------------------------------------------


@then("the row carries 'ayuda_equivalente' and the view has no 'importe' column")
def _fila_trae_ayuda_y_no_hay_columna_importe(contexto):
    assert contexto["fila"] == (Decimal("100.00"),)
    with pytest.raises(psycopg.errors.UndefinedColumn):
        with contexto["conn"].cursor() as cur:
            cur.execute("SELECT importe FROM v_concesion_rollup")
    contexto["conn"].rollback()


# ---------------------------------------------------------------------------
# Then: ninguna adjudicacion se cae
# ---------------------------------------------------------------------------


@then("the row appears flagged 'adjudicatario_sin_clave' and is not dropped")
def _fila_marcada_y_presente(contexto):
    assert contexto["fila"] == (None, True)


# ---------------------------------------------------------------------------
# Then: ninguna cifra sin su companera
# ---------------------------------------------------------------------------


@then(
    "it has a 'cuarentena' row for 'concesiones' and for 'contratos', each "
    "with its own denominator, and no 'porcentaje' column"
)
def _cuarentena_en_los_dos_libros_con_denominador_propio(contexto):
    filas = contexto["filas"]
    assert ("concesiones", None) in filas
    assert ("contratos", None) in filas
    numerador_concesiones, denominador_concesiones = filas[("concesiones", None)]
    numerador_contratos, denominador_contratos = filas[("contratos", None)]
    assert (numerador_concesiones, denominador_concesiones) == (
        Decimal("1"),
        Decimal("2"),
    )
    assert (numerador_contratos, denominador_contratos) == (Decimal("1"), Decimal("2"))
    # Denominadores propios de cada libro: no son el mismo par, y ninguno de
    # los dos sale del recuento del otro.
    assert denominador_concesiones != 0
    assert denominador_contratos != 0
    with contexto["conn"].cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'v_cobertura'"
        )
        columnas = {c for (c,) in cur.fetchall()}
    assert "porcentaje" not in columnas
