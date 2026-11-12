"""`db/escritura.py`: la conexión de un comando que escribe (diseño T1 §2.8)."""

import psycopg
import pytest

from boe_agent.db import cerrojo, escritura
from boe_agent.db.cerrojo import CorridaEnCurso
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, EstadoDelEsquema, estado
from tests.apoyo.conexiones import dsn_de_la_base

pytestmark = pytest.mark.db

IDLE = psycopg.pq.TransactionStatus.IDLE


def _apuntar_lo_que_abre(monkeypatch) -> list[psycopg.Connection]:
    """Sustituye el `conectar` de `escritura` por uno que guarda cada conexión
    que abre, para comprobar después que quedó cerrada."""
    abiertas: list[psycopg.Connection] = []

    def conectar_y_apuntar(cadena=None):
        conn = conectar(cadena)
        abiertas.append(conn)
        return conn

    monkeypatch.setattr(escritura, "conectar", conectar_y_apuntar)
    return abiertas


def test_abre_ociosa_con_el_cerrojo_y_el_esquema_al_dia(conexion_bd, dsn_contenedor):
    conn = escritura.abrir(dsn_de_la_base(dsn_contenedor, conexion_bd.info.dbname))
    try:
        assert conn.info.transaction_status == IDLE
        assert estado(conn, DIRECTORIO_POR_DEFECTO) == EstadoDelEsquema((), (), ())
        with pytest.raises(CorridaEnCurso):
            cerrojo.tomar(conexion_bd)
    finally:
        conn.close()


def test_con_el_cerrojo_tomado_no_aplica_nada_y_cierra_lo_que_abrio(
    conexion_bd, dsn_contenedor, monkeypatch
):
    cerrojo.tomar(conexion_bd)
    abiertas = _apuntar_lo_que_abre(monkeypatch)

    with pytest.raises(CorridaEnCurso):
        escritura.abrir(dsn_de_la_base(dsn_contenedor, conexion_bd.info.dbname))

    assert [conn.closed for conn in abiertas] == [True]
    (existe,) = conexion_bd.execute("SELECT to_regclass('migracion') IS NOT NULL").fetchone()
    assert existe is False


def test_si_aplicar_falla_cierra_la_conexion(conexion_bd, dsn_contenedor, monkeypatch):
    abiertas = _apuntar_lo_que_abre(monkeypatch)

    def rota(conn, directorio):
        raise RuntimeError("una migración que falla")

    monkeypatch.setattr(escritura, "aplicar", rota)
    with pytest.raises(RuntimeError, match="una migración que falla"):
        escritura.abrir(dsn_de_la_base(dsn_contenedor, conexion_bd.info.dbname))

    assert [conn.closed for conn in abiertas] == [True]
