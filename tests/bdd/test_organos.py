"""Bindings de pytest-bdd para las puertas de aceptación de la unidad S7
("la dimensión de órganos de BOE"): la cobertura sale con sus dos
denominadores, la clave es el NIF publicado y nunca el nombre, y el
departamento sin fila en el CSV mapea a un `dominio_politica` explícito y
contado.

Mismo criterio que `tests/bdd/test_convocantes.py`: cada `Then` recuenta
contra la tabla, nunca contra el `ResultadoOrganos` de la propia proyección
salvo cuando lo que se afirma es la forma de la cuota publicada -- y este
módulo no comparte andamiaje con `tests/db/test_organos.py`.

Los `.feature` viven en `tests/bdd/features/unidades/`. Registro fijo:
palabras clave en inglés, sustantivos del dominio en español y literales;
comentarios y docstrings en español.
"""

from decimal import Decimal

import pytest
from pytest_bdd import given, scenarios, then, when

from boe_agent.db import organos
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

scenarios("features/unidades/unidad-s7-todo-contrato-dice-quien-paga.feature")
scenarios("features/unidades/unidad-s7-un-nif-es-un-organo-con-sus-grafias.feature")
scenarios("features/unidades/unidad-s7-el-dominio-desconocido-se-cuenta.feature")


SOURCE_URL = "https://fixture/bdd-unidad-s7"
PARSER_VERSION = "test-bdd-organos"

#: El departamento que `datos/dominio_politica.csv` sí mapea (Sanidad -> 9).
DEPARTAMENTO_MAPEADO = "4335"
#: El código que el CSV publicado deja sin fila a propósito (`5140`, Hacienda)
#: -- el "no mapeado" del escenario C6. Era `9586` hasta que el CSV mapeó
#: Transportes a 16; `tests/dominio/test_dominio_politica.py` fija que `5140`
#: siga fuera.
DEPARTAMENTO_SIN_MAPEAR = "5140"


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones ya aplicadas (0001..0013)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _sembrar_contratos(conn, compradores: list[tuple], veces: int = 1) -> None:
    """Escribe `veces` filas vigentes de `contrato` por cada comprador.

    Cada comprador es `(nif, nombre, nuts, departamento_codigo,
    departamento_raw)`, o todo `None` para un contrato sin comprador. Sólo
    se rellenan las columnas que la proyección mira o que las CHECK de
    `0010` exigen; el resto lleva el mínimo que las satisface."""
    filas = []
    for orden, comprador in enumerate(compradores):
        nif, nombre, nuts, dep_codigo, dep_raw = comprador
        for repeticion in range(veces):
            identificador = orden * 1000 + repeticion + 1
            filas.append(
                {
                    "documento_id": f"BOE-B-2025-{identificador}",
                    "lote": None,
                    "adjudicatario_raw": "EMPRESA ADJUDICATARIA SL",
                    "nif_adjudicatario": "B12345678",
                    "importe_adjudicacion": Decimal("100.00"),
                    "nif_organo": nif,
                    "organo_raw": nombre,
                    "nuts_organo": nuts,
                    "departamento_codigo": dep_codigo,
                    "departamento_raw": dep_raw,
                    "fila_hash": f"{identificador:064x}",
                    "source_url": SOURCE_URL,
                    "parser_version": PARSER_VERSION,
                }
            )
    columnas = list(filas[0].keys())
    marcadores = ", ".join(f"%({c})s" for c in columnas)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO contrato ({', '.join(columnas)}) VALUES ({marcadores})",
            filas,
        )


def _uno(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchone()[0]


def _todo(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchall()


def _huerfanas(conn) -> int:
    """Los contratos vigentes con comprador que no tienen fila en `organo`
    para su `nif_organo`."""
    return _uno(
        conn,
        """
        SELECT count(*) FROM contrato c
        WHERE c.valid_to IS NULL AND c.nif_organo IS NOT NULL
          AND NOT EXISTS (
            SELECT 1 FROM organo o WHERE o.nif_organo = c.nif_organo)
        """,
    )


def _proyectar(contexto) -> None:
    contexto["resultado"] = organos.proyectar_organos(contexto["conn"])


# ---------------------------------------------------------------------------
# Given
# ---------------------------------------------------------------------------


@given(
    "the current contrato rows carry 3 distinct nif_organo and one row with none",
    target_fixture="contexto",
)
def _dado_tres_nif_y_uno_sin_comprador(conn):
    compradores = [
        ("Q2801660H", "ADIF - Presidencia", "ES300", DEPARTAMENTO_MAPEADO, "Adif"),
        (
            "S2817015G",
            "Dirección General de Salud Pública",
            "ES300",
            DEPARTAMENTO_MAPEADO,
            "Ministerio de Sanidad",
        ),
        (
            "Q2820002J",
            "Dirección General del CIEMAT",
            "ES300",
            DEPARTAMENTO_SIN_MAPEAR,
            "CIEMAT",
        ),
        (None, None, None, None, None),
    ]
    _sembrar_contratos(conn, compradores)
    return {"conn": conn, "compradores": compradores}


@given(
    "the current contrato rows carry one nif_organo published under two names",
    target_fixture="contexto",
)
def _dado_un_nif_con_dos_nombres(conn):
    # Q2826000H, medido en el corpus real bajo dos nombres Y dos NUTS
    # (diseño §1.3).
    compradores = [
        (
            "Q2826000H",
            "Dirección del Servicio de Gestión Económica de la AEAT",
            "ES300",
            DEPARTAMENTO_SIN_MAPEAR,
            "Hacienda",
        ),
        (
            "Q2826000H",
            "Delegación Especial de la AEAT en Cataluña",
            "ES511",
            DEPARTAMENTO_SIN_MAPEAR,
            "Hacienda",
        ),
    ]
    _sembrar_contratos(conn, compradores)
    return {"conn": conn, "compradores": compradores}


@given(
    "the current contrato rows carry one organo whose departamento has no row in the CSV",
    target_fixture="contexto",
)
def _dado_un_organo_sin_mapear(conn):
    compradores = [
        (
            "Q2820002J",
            "Dirección General del CIEMAT",
            "ES300",
            DEPARTAMENTO_SIN_MAPEAR,
            "CIEMAT",
        ),
    ]
    _sembrar_contratos(conn, compradores)
    return {"conn": conn, "compradores": compradores, "nif": "Q2820002J"}


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


@when("the organo dimension is recomputed")
def _cuando_se_recomputa(contexto):
    _proyectar(contexto)


# ---------------------------------------------------------------------------
# Then: todo contrato dice quién paga
# ---------------------------------------------------------------------------


@then("every current contrato row with a nif_organo has a row in organo")
def _toda_fila_con_comprador_tiene_organo(contexto):
    assert _huerfanas(contexto["conn"]) == 0


@then("the command reports buyer coverage and rows-with-a-buyer as two separate quotas")
def _cobertura_en_dos_cuotas(contexto):
    resultado = contexto["resultado"]
    con_comprador = sum(1 for c in contexto["compradores"] if c[0] is not None)
    total = len(contexto["compradores"])

    cobertura = resultado.cuota_cobertura
    assert (cobertura.numerador, cobertura.denominador) == (
        con_comprador,
        con_comprador,
    )
    assert "con órgano" in cobertura.poblacion

    con_organo = resultado.cuota_contratos_con_organo
    assert (con_organo.numerador, con_organo.denominador) == (con_comprador, total)

    # No basta con que las dos cuotas existan: tienen que ser distintas, o
    # la fila sin comprador de la fixtura no estaría ejercitando nada.
    assert cobertura.denominador != con_organo.denominador
    assert cobertura.poblacion != con_organo.poblacion
    assert "con órgano" not in con_organo.poblacion


# ---------------------------------------------------------------------------
# Then: un NIF es un órgano con sus grafías
# ---------------------------------------------------------------------------


@then("organo holds exactly one row for that nif_organo")
def _un_solo_organo(contexto):
    conn = contexto["conn"]
    assert _uno(conn, "SELECT count(*) FROM organo") == 1
    assert _uno(conn, "SELECT nif_organo FROM organo") == "Q2826000H"


@then("it carries both names as grafías in organo_grafia")
def _lleva_las_dos_grafias(contexto):
    conn = contexto["conn"]
    assert _uno(conn, "SELECT count(*) FROM organo_grafia") == 2
    assert _uno(conn, "SELECT grafias FROM organo") == 2
    nombres = sorted(
        n for (n,) in _todo(conn, "SELECT organo_raw FROM organo_grafia")
    )
    assert nombres == [
        "Delegación Especial de la AEAT en Cataluña",
        "Dirección del Servicio de Gestión Económica de la AEAT",
    ]


@then("neither name is a column on the organo row")
def _ningun_nombre_en_organo(contexto):
    conn = contexto["conn"]
    columnas = {
        c
        for (c,) in _todo(
            conn,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'organo'",
        )
    }
    assert "organo_raw" not in columnas
    assert "nombre" not in columnas
    assert "nuts_organo" not in columnas
    assert "nuts" not in columnas


# ---------------------------------------------------------------------------
# Then: el dominio desconocido se cuenta
# ---------------------------------------------------------------------------


@then("that organo row has dominio_politica equal to zero")
def _dominio_a_cero(contexto):
    conn = contexto["conn"]
    fila = _uno(
        conn,
        "SELECT dominio_politica FROM organo WHERE nif_organo = %s",
        (contexto["nif"],),
    )
    assert fila == 0
    assert fila is not None


@then("the command reports the mapped share over organos vigentes")
def _cuota_mapeada_sobre_organos_vigentes(contexto):
    cuota = contexto["resultado"].cuota_con_dominio
    assert (cuota.numerador, cuota.denominador) == (0, 1)
    assert "órganos vigentes" in cuota.poblacion
    assert "contratos vigentes" not in cuota.poblacion
