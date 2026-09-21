"""Bindings de pytest-bdd para las puertas de aceptación de la unidad S5
("la dimensión de convocantes"): todo triple crudo queda cubierto, la clave
funde la grafía y no el organismo, y la dimensión no borra nunca.

Mismo criterio que `tests/bdd/test_entidades.py`: cada `Then` recuenta
contra la tabla, nunca contra el `ResultadoConvocantes` de la propia
proyección, y este módulo no comparte andamiaje con `tests/db/test_convocantes.py`.

Los `.feature` viven en `tests/bdd/features/unidades/`. Registro fijo:
palabras clave en inglés, sustantivos del dominio en español y literales;
comentarios y docstrings en español.
"""

from decimal import Decimal

import pytest
from pytest_bdd import given, scenarios, then, when

from boe_agent.db import convocantes
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

scenarios("features/unidades/unidad-s5-un-triple-crudo-siempre-tiene-convocante.feature")
scenarios("features/unidades/unidad-s5-la-clave-funde-la-grafia-y-no-el-organismo.feature")
scenarios("features/unidades/unidad-s5-la-dimension-nunca-borra.feature")


SOURCE_URL = "https://fixture/bdd-unidad-s5"
PARSER_VERSION = "test-bdd-convocantes"


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones ya aplicadas (0001..0012)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _sembrar(
    conn, triples: list[tuple[str, str | None, str | None]], veces: int = 1
) -> None:
    """Escribe `veces` filas vigentes de `concesion` por cada triple crudo
    `(nivel1, nivel2, nivel3)`. Sólo se rellenan las columnas que la
    proyección de convocantes mira o que las CHECK de `0007` exigen; el
    resto lleva el mínimo que las satisface."""
    filas = []
    for orden, (nivel1, nivel2, nivel3) in enumerate(triples):
        for repeticion in range(veces):
            identificador = orden * 1000 + repeticion + 1
            filas.append(
                {
                    "id": identificador,
                    "cod_concesion": f"C{identificador}",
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
                    "nivel1": nivel1,
                    "nivel2": nivel2,
                    "nivel3": nivel3,
                    "codigo_invente": None,
                    "url_br": None,
                    "tiene_proyecto": False,
                    "content_hash": f"{identificador:064x}",
                    "fila_hash": f"{identificador:064x}",
                    "source_url": SOURCE_URL,
                    "parser_version": PARSER_VERSION,
                }
            )
    columnas = list(filas[0].keys())
    marcadores = ", ".join(f"%({c})s" for c in columnas)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(columnas)}) VALUES ({marcadores})",
            filas,
        )


def _enterrar(conn, condicion: str, parametros=()) -> int:
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE concesion SET valid_to = now() "
            f"WHERE valid_to IS NULL AND {condicion}",
            parametros,
        )
        return cur.rowcount


def _uno(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchone()[0]


def _todo(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchall()


def _huerfanas(conn) -> int:
    """Las filas vigentes de `concesion` sin fila en `convocante_grafia` para
    su triple CRUDO. `IS NOT DISTINCT FROM`, no `=`: con `=` esta consulta
    pasa en vacío justo sobre las filas con `nivel3` NULL."""
    return _uno(
        conn,
        """
        SELECT count(*) FROM concesion c
        WHERE c.valid_to IS NULL AND NOT EXISTS (
          SELECT 1 FROM convocante_grafia g
          WHERE g.nivel1_raw = c.nivel1
            AND g.nivel2_raw IS NOT DISTINCT FROM c.nivel2
            AND g.nivel3_raw IS NOT DISTINCT FROM c.nivel3)
        """,
    )


def _proyectar(contexto) -> None:
    contexto["resultado"] = convocantes.proyectar_convocantes(contexto["conn"])


# ---------------------------------------------------------------------------
# Given
# ---------------------------------------------------------------------------


@given(
    "the current concesion rows carry 3 distinct raw payer triples",
    target_fixture="contexto",
)
def _dado_tres_triples(conn):
    triples = [
        ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Y"),
        ("AUTONOMICA", "CONSEJERIA DE Z", "SERVICIO W"),
        ("LOCAL", "AYUNTAMIENTO DE MACASTRE", None),
    ]
    _sembrar(conn, triples)
    return {"conn": conn, "triples": triples}


@given("one of them has a null nivel3")
def _dado_uno_con_nivel3_nulo(contexto):
    """Control positivo: si ningún triple sembrado llevara `nivel3` NULL, la
    comparación con `=` en vez de `IS NOT DISTINCT FROM` pasaría igual y el
    escenario no ejercitaría lo que existe para vigilar."""
    assert any(t[2] is None for t in contexto["triples"])


@given(
    "the current concesion rows carry two raw triples of the same payer that "
    "differ only by spacing and case",
    target_fixture="contexto",
)
def _dado_dos_grafias_de_lo_mismo(conn):
    triples = [
        ("ESTADO", "MINISTERIO DE X", "DIRECCION  GENERAL"),
        ("estado", "ministerio de x", " direccion general "),
    ]
    _sembrar(conn, triples)
    return {"conn": conn, "triples": triples}


@given(
    "the current concesion rows carry two raw triples that differ by more "
    "than spacing and case",
    target_fixture="contexto",
)
def _dado_dos_organismos_distintos(conn):
    # Ni acentos ni orden de palabras: `ALAMO, EL` y `EL ALAMO` son dos
    # topónimos reales y se quedan en dos convocantes.
    triples = [
        ("LOCAL", "AYUNTAMIENTOS", "ÁLAMO, EL"),
        ("LOCAL", "AYUNTAMIENTOS", "EL ALAMO"),
    ]
    _sembrar(conn, triples)
    return {"conn": conn, "triples": triples}


@given(
    "a projected convocante dimension, and then every concesion of one of "
    "its convocantes buried in L1",
    target_fixture="contexto",
)
def _dado_un_convocante_enterrado(conn):
    # Seis convocantes, diez filas cada uno: enterrar uno entero conserva el
    # 83,3 % de los recuentos, por encima de UMBRAL_MERMA_CONVOCANTES (80 %),
    # así que la guarda de merma no interfiere con lo que este escenario
    # afirma.
    triples = [
        ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Y"),
        ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Z"),
        ("AUTONOMICA", "CONSEJERIA DE A", "SERVICIO B"),
        ("AUTONOMICA", "CONSEJERIA DE C", "SERVICIO D"),
        ("OTROS", "FUNDACION E", "AREA F"),
        ("LOCAL", "AYUNTAMIENTO DE MACASTRE", "INTERVENCION"),
    ]
    _sembrar(conn, triples, veces=10)
    convocantes.proyectar_convocantes(conn)
    conn.commit()
    enterradas = _enterrar(conn, "nivel1 = %s", ("LOCAL",))
    assert enterradas == 10
    return {"conn": conn, "triples": triples, "clave_enterrada": ("LOCAL", "AYUNTAMIENTO DE MACASTRE", "INTERVENCION")}


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


@when("the convocante dimension is recomputed")
def _cuando_se_recomputa(contexto):
    _proyectar(contexto)


# ---------------------------------------------------------------------------
# Then: un triple crudo siempre tiene convocante
# ---------------------------------------------------------------------------


@then("every current concesion row has a row in convocante_grafia")
def _toda_fila_tiene_convocante(contexto):
    assert _huerfanas(contexto["conn"]) == 0


@then("the command reports coverage with its denominator")
def _informa_cobertura_con_denominador(contexto):
    cuota = contexto["resultado"].cuota_cobertura
    assert (cuota.numerador, cuota.denominador) == (
        len(contexto["triples"]),
        len(contexto["triples"]),
    )
    assert cuota.denominador > 0
    assert cuota.poblacion


# ---------------------------------------------------------------------------
# Then: la clave funde la grafía y no el organismo
# ---------------------------------------------------------------------------


@then("convocante holds exactly one row for them")
def _un_solo_convocante(contexto):
    conn = contexto["conn"]
    assert _uno(conn, "SELECT count(*) FROM convocante") == 1


@then("it carries both raw triples as grafías")
def _lleva_las_dos_grafias(contexto):
    conn = contexto["conn"]
    assert _uno(conn, "SELECT count(*) FROM convocante_grafia") == 2
    assert _uno(conn, "SELECT grafias FROM convocante") == 2


@then("convocante holds two separate rows for them")
def _dos_convocantes(contexto):
    conn = contexto["conn"]
    assert _uno(conn, "SELECT count(*) FROM convocante") == 2


# ---------------------------------------------------------------------------
# Then: la dimensión nunca borra
# ---------------------------------------------------------------------------


@then("the row for that convocante is still there, with concesiones_vigentes at zero")
def _fila_retenida_a_cero(contexto):
    conn = contexto["conn"]
    nivel1, nivel2, nivel3 = contexto["clave_enterrada"]
    fila = _todo(
        conn,
        "SELECT concesiones_vigentes FROM convocante "
        "WHERE nivel1 = %s AND nivel2 = %s AND nivel3 = %s",
        (nivel1.casefold(), nivel2.casefold(), nivel3.casefold()),
    )
    assert fila == [(0,)], fila
    assert _uno(conn, "SELECT count(*) FROM convocante") == len(contexto["triples"])


@then("its grafías are still there too")
def _grafias_retenidas(contexto):
    conn = contexto["conn"]
    nivel1, nivel2, nivel3 = contexto["clave_enterrada"]
    fila = _todo(
        conn,
        "SELECT veces FROM convocante_grafia "
        "WHERE nivel1_raw = %s AND nivel2_raw = %s AND nivel3_raw = %s",
        (nivel1, nivel2, nivel3),
    )
    assert fila == [(0,)], fila
