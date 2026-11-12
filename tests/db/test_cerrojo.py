"""`db/cerrojo.py`: una sola sesión que escribe por base (diseño T1 §2.8).

El cerrojo es de sesión: sobrevive al rollback y se suelta al cerrar la
conexión (manual de PostgreSQL, *Advisory Locks*). Cada mitad tiene su prueba.
"""

import psycopg
import pytest

from boe_agent.db import cerrojo
from boe_agent.db.cerrojo import CorridaEnCurso
from boe_agent.db.conexion import conectar
from tests.apoyo.conexiones import dsn_de_la_base

pytestmark = pytest.mark.db

IDLE = psycopg.pq.TransactionStatus.IDLE


@pytest.fixture
def otra(conexion_bd, dsn_contenedor):
    """Una segunda sesión sobre la base de `conexion_bd`. Se cierra antes que
    `conexion_bd`, que depende de ella, así que la base se puede borrar."""
    conn = conectar(dsn_de_la_base(dsn_contenedor, conexion_bd.info.dbname))
    yield conn
    conn.close()


def test_una_segunda_sesion_no_lo_toma_ni_despues_de_un_rollback(conexion_bd, otra):
    cerrojo.tomar(conexion_bd)
    assert conexion_bd.info.transaction_status == IDLE

    with pytest.raises(CorridaEnCurso):
        cerrojo.tomar(otra)

    # Ni un rollback ni un commit de la primera lo sueltan.
    conexion_bd.execute("SELECT 1")
    conexion_bd.rollback()
    conexion_bd.execute("SELECT 1")
    conexion_bd.commit()
    with pytest.raises(CorridaEnCurso):
        cerrojo.tomar(otra)


def test_se_suelta_al_cerrar_la_conexion_que_lo_tiene(conexion_bd, otra, dsn_contenedor):
    primera = conectar(dsn_de_la_base(dsn_contenedor, conexion_bd.info.dbname))
    cerrojo.tomar(primera)
    primera.close()

    cerrojo.tomar(otra)  # no lanza


def test_es_de_cada_base(conexion_bd, dsn_contenedor):
    """Un clon en el mismo servidor (el de la skill `verify`) no compite con la
    base de la que sale: la clave del cerrojo incluye la base."""
    cerrojo.tomar(conexion_bd)
    en_otra_base = conectar(dsn_contenedor)
    try:
        cerrojo.tomar(en_otra_base)  # no lanza
    finally:
        en_otra_base.close()


def test_con_una_transaccion_abierta_se_niega_y_no_la_deshace(conexion_bd):
    conexion_bd.execute("CREATE TEMP TABLE marca (x integer)")

    with pytest.raises(ValueError, match="transacción abierta"):
        cerrojo.tomar(conexion_bd)

    conexion_bd.execute("SELECT 1 FROM marca")  # sigue ahí
