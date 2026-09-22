"""Bindings de pytest-bdd para la unidad P2 ("la truncación va en la fila"):
`concesion.retraso_publicacion` es una columna generada que nadie puede
escribir, `v_retraso_publicacion` sirve cada mes con el horizonte de la
ventana PEOR recogida y la marca `p90_censurado` en la fila, y el comando
`retrasos` imprime ese horizonte en la misma línea que el cuantil.

## La regla que ordena todos los pasos de este fichero

Cada `Then` lanza su propio `SELECT` contra `concesion` o contra
`v_retraso_publicacion`. La excepción declarada es el escenario 3: su
objeto *es* el informe impreso por `retrasos._informar`, así que ese `Then`
lee la salida de `capsys`; las filas que se le pasan salen de un `SELECT`
propio de este fichero, no de `_main`.

## Por qué este módulo reimplementa su propio andamiaje

Mismo motivo que `tests/bdd/test_tipo_entidad.py`: es un fichero de test,
no una librería compartida. La siembra es `INSERT` directo sobre
`concesion` y `l0_paginas`, con la forma de `tests/comandos/test_retrasos.py`
reescrita aquí.

Los números del escenario 2 se eligen para que cada mutación muerda: marzo
tiene dos ventanas, la del día 1 recogida a los 60 días y la del 31 a los
20; con retrasos `{5, 30}` el p90 (30) alcanza el horizonte menor (20)
pero no el mayor (60), así que un `max` sobre ventanas cambia el horizonte
y apaga la marca. Febrero tiene una sola ventana recogida casi un año
después: su p90 (10) queda muy por debajo y la marca es `false`, no `NULL`.
"""

from datetime import date, timedelta
from decimal import Decimal

import psycopg
import pytest
from pytest_bdd import given, scenarios, then, when

from boe_agent.comandos import retrasos
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.fuentes.bdns import ENDPOINT_CONCESIONES

scenarios("features/unidades/unidad-p2-la-truncacion-va-en-la-fila.feature")

SOURCE_URL = "https://fixture/bdd-unidad-p2"
PARSER_VERSION = "test-bdd-unidad-p2"

MES_CENSURADO = "2025-03"
HORIZONTE_MENOR = 20
HORIZONTE_MAYOR = 60
MES_LIBRE = "2025-02"

_INSERT_CONCESION = (
    "INSERT INTO concesion (id, cod_concesion, fecha_concesion,"
    " fecha_alta, nif_beneficiario, beneficiario_raw, id_persona,"
    " importe, ayuda_equivalente, ayuda_supera_importe, instrumento,"
    " instrumento_raw, id_convocatoria, numero_convocatoria,"
    " convocatoria, nivel1, nivel2, nivel3, tiene_proyecto,"
    " content_hash, fila_hash, source_url, parser_version{extra}) VALUES"
    " (%s, %s, %s, %s, 'Q2866001G', 'ENTIDAD BENEFICIARIA', 5543201,"
    " %s, %s, false, 1, 'SUBVENCION', 1, 'NC1', 'CONVOCATORIA',"
    " 'ESTADO', 'MINISTERIO DE X', 'DIRECCION GENERAL DE Y', false,"
    " %s, %s, %s, %s{marcador_extra})"
)


def _parametros(clave: int, concedida: date, retraso: int) -> tuple:
    return (
        clave,
        f"P2-{clave}",
        concedida,
        concedida + timedelta(days=retraso),
        Decimal("100.00"),
        Decimal("100.00"),
        f"{clave:064x}",
        f"{clave:064x}",
        SOURCE_URL,
        PARSER_VERSION,
    )


def _sembrar_concesiones(conn, dia: str, retrasos_en_dias: list[int]) -> None:
    """Una concesión vigente por retraso, concedida `dia` y dada de alta
    `retraso` días después."""
    concedida = date.fromisoformat(dia)
    sql = _INSERT_CONCESION.format(extra="", marcador_extra="")
    with conn.cursor() as cur:
        for indice, retraso in enumerate(retrasos_en_dias):
            clave = 930_000 + concedida.toordinal() % 1_000 * 100 + indice
            cur.execute(sql, _parametros(clave, concedida, retraso))


def _sembrar_ventana_barrida(conn, ventana: str, recogida: str) -> None:
    """Una página de L0 de BDNS de `ventana`, recogida a mediodía UTC de
    `recogida`."""
    conn.execute(
        "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size,"
        " total_elements, pagina, fetched_at, contenido, content_hash, registros,"
        " registros_descartados, source_url, parser_version) VALUES"
        " ('bdns', %s, %s, 100, 1, 0, %s, '{}', %s, 1, 0, %s, %s)",
        (ENDPOINT_CONCESIONES, ventana, f"{recogida}T12:00:00Z",
         f"{abs(hash((ventana, recogida))):064x}", SOURCE_URL, PARSER_VERSION),
    )


def _fila_del_mes(conn, mes: str) -> dict:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM v_retraso_publicacion WHERE mes = %s", (mes,))
        fila = cur.fetchone()
        assert fila is not None, mes
        return dict(zip([d.name for d in cur.description], fila))


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


# ---------------------------------------------------------------------------
# Given
# ---------------------------------------------------------------------------


@given(
    "current concesiones with known award and registration dates",
    target_fixture="contexto",
)
def _dado_concesiones(conn):
    # Retrasos distintos de cero: un signo invertido no puede coincidir.
    _sembrar_concesiones(conn, "2025-01-10", [3, 17, 40])
    _sembrar_concesiones(conn, "2025-02-05", [1, 250])
    return {"conn": conn}


@given(
    "a month with two BDNS windows fetched on different dates and a p90 that"
    " reaches the smaller horizon",
    target_fixture="contexto",
)
def _dado_mes_censurado(conn):
    _sembrar_ventana_barrida(conn, "2025-03-01", "2025-04-30")  # 60 días
    _sembrar_ventana_barrida(conn, "2025-03-31", "2025-04-20")  # 20 días
    _sembrar_concesiones(conn, "2025-03-10", [5, 30])
    return {"conn": conn}


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


@when("the base is asked")
def _cuando_se_pregunta(contexto):
    # Nada que proyectar: la columna la calcula la base al insertar.
    pass


@when("the retrasos report is printed")
def _cuando_se_imprime(contexto, capsys):
    conn = contexto["conn"]
    _sembrar_ventana_barrida(conn, "2025-02-28", "2026-01-01")
    _sembrar_concesiones(conn, "2025-02-10", [1, 10])
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM v_retraso_publicacion ORDER BY mes")
        filas = cur.fetchall()
    capsys.readouterr()
    retrasos._informar(filas)
    contexto["lineas"] = [l for l in capsys.readouterr().out.splitlines() if l.strip()]


# ---------------------------------------------------------------------------
# Then
# ---------------------------------------------------------------------------


@then(
    "every current row has retraso_publicacion equal to fecha_alta minus fecha_concesion"
)
def _entonces_generada(contexto):
    with contexto["conn"].cursor() as cur:
        cur.execute(
            "SELECT count(*),"
            " count(*) FILTER (WHERE retraso_publicacion IS DISTINCT FROM"
            "                  fecha_alta - fecha_concesion)"
            " FROM concesion WHERE valid_to IS NULL"
        )
        comprobadas, distintas = cur.fetchone()
    assert comprobadas > 1
    assert distintas == 0


@then("an INSERT naming retraso_publicacion is refused")
def _entonces_no_se_escribe(contexto):
    conn = contexto["conn"]
    sql = _INSERT_CONCESION.format(
        extra=", retraso_publicacion", marcador_extra=", %s"
    )
    with pytest.raises(psycopg.errors.GeneratedAlways):
        with conn.transaction():  # savepoint: el fallo se deshace aquí
            conn.execute(sql, _parametros(939_999, date(2025, 1, 10), 5) + (999,))
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM concesion WHERE id = 939999")
        assert cur.fetchone()[0] == 0


@then("v_retraso_publicacion serves the smaller horizon for that month")
def _entonces_horizonte_menor(contexto):
    fila = _fila_del_mes(contexto["conn"], MES_CENSURADO)
    assert fila["horizonte_dias"] != HORIZONTE_MAYOR
    assert fila["horizonte_dias"] == HORIZONTE_MENOR
    assert (fila["ventanas_barridas"], fila["dias_del_mes"]) == (2, 31)


@then("that month has p90_censurado true")
def _entonces_censurado(contexto):
    fila = _fila_del_mes(contexto["conn"], MES_CENSURADO)
    assert fila["retraso_p90"] == 30
    assert fila["p90_censurado"] is True


@then(
    "a second month whose horizon is far above its p90 has p90_censurado false"
    " and not NULL"
)
def _entonces_segundo_mes(contexto):
    conn = contexto["conn"]
    _sembrar_ventana_barrida(conn, "2025-02-28", "2026-01-01")
    _sembrar_concesiones(conn, "2025-02-10", [1, 10])
    fila = _fila_del_mes(conn, MES_LIBRE)
    assert fila["horizonte_dias"] > fila["retraso_p90"]
    assert fila["p90_censurado"] is not None
    assert fila["p90_censurado"] is False


@then(
    "the censored month line carries its horizon, its swept windows and p90 CENSURADO"
)
def _entonces_linea_censurada(contexto):
    lineas = [l for l in contexto["lineas"] if l.startswith(f"{MES_CENSURADO}:")]
    assert len(lineas) == 1, contexto["lineas"]
    linea = lineas[0]
    assert f"horizonte {HORIZONTE_MENOR} días" in linea
    assert "[2/31 ventanas barridas]" in linea
    assert "p90 CENSURADO" in linea


@then("the other month line has no CENSURADO")
def _entonces_linea_libre(contexto):
    lineas = [l for l in contexto["lineas"] if l.startswith(f"{MES_LIBRE}:")]
    assert len(lineas) == 1, contexto["lineas"]
    assert "CENSURADO" not in lineas[0]


@then("no printed line contains a percent sign")
def _entonces_sin_porcentaje(contexto):
    assert contexto["lineas"]
    assert all("%" not in l for l in contexto["lineas"])
