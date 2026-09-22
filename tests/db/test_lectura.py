"""`db.lectura.leer`: el conductor de sólo lectura que comparten
`comandos/cobertura.py`, `comandos/retrasos.py` (revisión de P2) y
`comandos/buscar.py` (P3), que es quien le pasa parámetros.

Lo que se fija es lo que los tres `_main` necesitan de él y no pueden ver
desde fuera: que comprueba el esquema ANTES de consultar, que no deja la
transacción abierta, y que no cierra la conexión -- cerrarla es del
llamante, que la abrió.
"""

import psycopg
import pytest

from boe_agent.db.lectura import leer
from boe_agent.db.migraciones import EsquemaIncompleto

pytestmark = pytest.mark.db


def test_devuelve_las_filas_y_deja_la_conexion_abierta_y_sin_transaccion(conexion_bd):
    filas = leer(
        conexion_bd,
        tablas=("pg_class",),
        consulta="SELECT n FROM generate_series(1, 3) AS n ORDER BY n",
    )
    assert filas == [(1,), (2,), (3,)]
    assert not conexion_bd.closed
    assert conexion_bd.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_pasa_los_parametros_a_la_consulta_sin_interpolarlos(conexion_bd):
    # `comandos/buscar.py` (P3) le pasa el texto del usuario: tiene que ir
    # como parámetro de `execute`, nunca pegado en el SQL. Una comilla
    # simple en el valor rompería una consulta interpolada.
    filas = leer(
        conexion_bd,
        tablas=("pg_class",),
        consulta="SELECT %s::text, %s::int + 1",
        parametros=("D'ONOFRIO", 41),
    )
    assert filas == [("D'ONOFRIO", 42)]
    assert conexion_bd.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_un_esquema_a_medias_lanza_antes_de_consultar(conexion_bd):
    with pytest.raises(EsquemaIncompleto, match="v_que_no_existe"):
        leer(
            conexion_bd,
            tablas=("v_que_no_existe",),
            # Si se consultara, esto lanzaría `UndefinedTable` y no
            # `EsquemaIncompleto`: el orden es lo que se prueba.
            consulta="SELECT * FROM v_que_no_existe",
        )
    assert not conexion_bd.closed


def test_no_importa_comandos():
    from pathlib import Path

    import boe_agent.db.lectura as lectura

    codigo = Path(lectura.__file__).read_text(encoding="utf-8")
    assert "comandos" not in "".join(
        linea for linea in codigo.splitlines() if linea.startswith(("import", "from"))
    )
