"""Las bases que `tests/conftest.py` da a cada test: vacía si sólo se pide
`conexion_bd`, copia de la plantilla migrada si el cierre pide `conexion_migrada`,
y una sola base cuando se piden las dos."""

import pytest

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.apoyo.conexiones import dsn_de_la_base

pytestmark = pytest.mark.db


def _existe(conn, relacion: str) -> bool:
    return conn.execute("SELECT to_regclass(%s) IS NOT NULL", (relacion,)).fetchone()[0]


def test_conexion_bd_sola_es_una_base_vacia(conexion_bd):
    """Lo que prueba las migraciones mismas necesita una base sin ninguna."""
    assert not _existe(conexion_bd, "migracion")


def test_conexion_migrada_trae_todas_las_migraciones_del_disco(conexion_migrada):
    versiones = [
        v for (v,) in conexion_migrada.execute("SELECT version FROM migracion ORDER BY version")
    ]
    assert versiones == sorted(f.stem for f in DIRECTORIO_POR_DEFECTO.glob("*.sql"))
    assert aplicar(conexion_migrada, DIRECTORIO_POR_DEFECTO) == []


def test_pedir_las_dos_da_una_sola_base(conexion_bd, conexion_migrada):
    """Como cuando la fixture migraba `conexion_bd` a mano: lo sembrado por una
    se lee por la otra."""
    assert conexion_bd is conexion_migrada
    assert _existe(conexion_bd, "migracion")


def test_lo_que_escribe_un_test_no_llega_a_la_plantilla(
    conexion_migrada, dsn_contenedor, plantilla_migrada
):
    assert conexion_migrada.info.dbname != plantilla_migrada
    conexion_migrada.execute("CREATE TABLE marca_de_este_test (x int)")
    conexion_migrada.commit()

    # Se cierra antes de acabar: con una sesión abierta en la plantilla, el
    # `CREATE DATABASE ... TEMPLATE` del test siguiente se negaría.
    plantilla = conectar(dsn_de_la_base(dsn_contenedor, plantilla_migrada))
    try:
        assert not _existe(plantilla, "marca_de_este_test")
        assert _existe(plantilla, "migracion")
    finally:
        plantilla.close()


def test_el_contenedor_de_los_tests_no_espera_al_disco(conexion_bd):
    """`ARRANQUE_SIN_DISCO` llega a Postgres: sin él, la tanda vuelve a pagar
    cada `fsync` de unas bases que se tiran al acabar."""
    ajustes = dict(
        conexion_bd.execute(
            "SELECT name, setting FROM pg_settings"
            " WHERE name IN ('fsync', 'synchronous_commit', 'full_page_writes')"
        ).fetchall()
    )
    assert ajustes == {"fsync": "off", "synchronous_commit": "off", "full_page_writes": "off"}
