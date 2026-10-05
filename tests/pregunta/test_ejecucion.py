"""Ejecutar lo que escribió el modelo como el rol del chat (diseño §5.1, 5 y 7)."""

import pytest
from psycopg.pq import TransactionStatus

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.pregunta import ejecucion, esquema
from boe_agent.pregunta.ejecucion import ErrorDeConsulta
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol

pytestmark = pytest.mark.db


@pytest.fixture
def chat(conexion_bd, dsn_contenedor):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    aplicar_roles(conexion_bd)
    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
    yield conn
    conn.close()


def _libre(conn):
    return conn.info.transaction_status == TransactionStatus.IDLE


def test_filas_y_columnas(chat):
    r = ejecucion.ejecutar(chat, "SELECT 1 AS uno, 'a' AS letra")
    assert r == ejecucion.Resultado(("uno", "letra"), ((1, "a"),), False)
    assert _libre(chat)


@pytest.mark.parametrize("n, mostradas, hay_mas", ((200, 200, False), (201, 200, True),
                                                   (100_000, 200, True)))
def test_como_mucho_doscientas(chat, n, mostradas, hay_mas):
    r = ejecucion.ejecutar(chat, f"SELECT g FROM generate_series(1, {n}) AS g")
    assert (len(r.filas), r.hay_mas) == (mostradas, hay_mas)


def test_el_tope_lo_pone_el_servidor(chat):
    """Un cursor con nombre trae sólo lo que se le pide; uno sin nombre traería
    todo antes de que `fetchmany` cortara (medido: 300.000 filas)."""
    llamadas = []
    original = chat.cursor

    def espia(*args, **kwargs):
        llamadas.append(kwargs)
        return original(*args, **kwargs)

    chat.cursor = espia
    try:
        ejecucion.ejecutar(chat, "SELECT 1")
    finally:
        chat.cursor = original
    assert any(k.get("name") for k in llamadas)


def test_dos_sentencias_no_corren_aunque_se_salten_la_guarda(chat):
    with pytest.raises(ErrorDeConsulta) as exc:
        ejecucion.ejecutar(chat, "SELECT 1; SELECT 2")
    assert exc.value.tipo == "postgres"
    assert _libre(chat)


def test_un_error_de_postgres_trae_su_mensaje(chat):
    with pytest.raises(ErrorDeConsulta) as exc:
        ejecucion.ejecutar(chat, "SELECT columna_que_no_existe FROM concesion")
    assert exc.value.tipo == "postgres"
    assert "columna_que_no_existe" in exc.value.mensaje
    assert _libre(chat)


def test_un_permiso_negado_es_un_error_de_postgres(chat):
    with pytest.raises(ErrorDeConsulta) as exc:
        ejecucion.ejecutar(chat, "SELECT * FROM l0_paginas")
    assert exc.value.tipo == "postgres"


def test_el_tiempo(chat):
    with pytest.raises(ErrorDeConsulta) as exc:
        ejecucion.ejecutar(chat, "SELECT pg_sleep(11)")
    assert (exc.value.tipo, exc.value.mensaje) == ("tiempo", ejecucion.MENSAJE_TIEMPO)
    assert _libre(chat)


def test_un_lote_que_pasa_del_disco_es_un_error_de_postgres(chat):
    # El FETCH pasa del temp_file_limit (256 MB) y Postgres repite el error en el
    # primer ROLLBACK: `ejecutar` tiene que seguir lanzando ErrorDeConsulta y dejar libre.
    with pytest.raises(ErrorDeConsulta) as exc:
        ejecucion.ejecutar(chat, "SELECT repeat('x', 300000000)")
    assert exc.value.tipo == "postgres"
    assert _libre(chat)


def test_el_plan(chat):
    from boe_agent.pregunta.libros import por_plan

    assert por_plan(ejecucion.plan(chat, "SELECT count(*) FROM concesion")) == {"concesiones"}
    assert _libre(chat)


def test_el_plan_tampoco_corre_dos_sentencias(chat):
    with pytest.raises(ErrorDeConsulta):
        ejecucion.plan(chat, "SELECT 1; SELECT 2")


def test_la_cobertura_de_un_libro(chat):
    filas = ejecucion.cobertura_de(chat, {"contratos"})
    assert filas and {f[0] for f in filas} == {"contratos"}
    assert _libre(chat)
