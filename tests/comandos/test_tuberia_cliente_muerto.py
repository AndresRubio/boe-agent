"""Un cliente de la corrida que muere en mitad de una sentencia no deja el cerrojo de corrida
(`comandos/tuberia.INTERVALO_DE_COMPROBACION`, diseño T2 §13.3 DT2d-9).

Matar al cliente no para a su proceso del servidor: éste sigue ejecutando la sentencia, y su
sesión guarda el cerrojo de `db/cerrojo.py` hasta que acabe. Con `client_connection_check_interval`
el servidor ve que el cliente se fue, cancela la sentencia y lo suelta. La prueba lanza un
cliente de verdad, con el DSN que sale de `tuberia._con_plazos_de_sesion`, y lo mata con SIGKILL.
"""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from boe_agent.comandos import tuberia
from boe_agent.db import cerrojo
from boe_agent.db.conexion import conectar
from boe_agent.dominio.errores import CorridaEnCurso
from tests.apoyo.conexiones import dsn_de_la_base

pytestmark = pytest.mark.db

#: Lo que corre el cliente: toma el cerrojo con la función del proyecto, avisa y se queda
#: dentro de una sentencia larga (más que la espera de la prueba, para que acabarla no cuente).
CLIENTE = """
import sys
from boe_agent.db import cerrojo
from boe_agent.db.conexion import conectar

conn = conectar(sys.argv[1])
cerrojo.tomar(conn)
print("listo", flush=True)
conn.execute("SELECT pg_sleep(120)")
"""

ESPERA_MAXIMA = 30.0


def _esperar(condicion, maximo: float) -> bool:
    limite = time.monotonic() + maximo
    while time.monotonic() < limite:
        if condicion():
            return True
        time.sleep(0.2)
    return False


def _se_puede_tomar(dsn: str) -> bool:
    """Si otra sesión toma el cerrojo ahora; la sesión se cierra y lo suelta."""
    conn = conectar(dsn)
    try:
        cerrojo.tomar(conn)
    except CorridaEnCurso:
        return False
    finally:
        conn.close()
    return True


def _matar_un_cliente_dentro_de_una_sentencia(dsn_cliente: str, dsn_de_prueba: str) -> None:
    """Lanza un cliente con `dsn_cliente`, espera a que esté dentro de `pg_sleep` con el cerrojo
    y lo mata con SIGKILL."""
    cliente = subprocess.Popen(
        [sys.executable, "-I", "-c", CLIENTE, dsn_cliente],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert cliente.stdout is not None and cliente.stderr is not None
        assert cliente.stdout.readline().strip() == "listo", cliente.stderr.read()
        # `listo` sale antes de la sentencia: esperar a verla activa, o la prueba mataría un
        # cliente que aún no empezó a dormir.
        vigilante = conectar(dsn_de_prueba)
        try:
            assert _esperar(
                lambda: vigilante.execute(
                    "SELECT 1 FROM pg_stat_activity WHERE query LIKE 'SELECT pg_sleep(120)%' "
                    "AND state = 'active'"
                ).fetchone()
                is not None,
                10.0,
            )
        finally:
            vigilante.close()
        assert not _se_puede_tomar(dsn_de_prueba)
        cliente.kill()
    finally:
        cliente.kill()
        cliente.communicate()


@pytest.fixture
def dsn_de_una_base_limpia(conexion_bd, dsn_contenedor):
    """El DSN de la base de `conexion_bd`; al final el servidor acaba con lo que quedó dormido,
    porque `conexion_bd` borra la base y `DROP DATABASE` no entra con sesiones abiertas."""
    nombre = conexion_bd.info.dbname
    yield dsn_de_la_base(dsn_contenedor, nombre)
    conexion_bd.execute(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE datname = %s AND pid <> pg_backend_pid()",
        (nombre,),
    )
    conexion_bd.commit()
    _esperar(
        lambda: conexion_bd.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
            (nombre,),
        ).fetchone()
        == (0,),
        10.0,
    )


def test_sin_el_intervalo_el_servidor_sigue_con_la_sentencia_y_guarda_el_cerrojo(
    dsn_de_una_base_limpia,
):
    """El control: es la premisa de la prueba de abajo.

    Por qué 15 s: con el intervalo de la corrida el cerrojo queda libre a los 10 s más o menos,
    así que mirar antes no distinguiría los dos casos. El `pg_sleep(120)` sigue a los 15 s."""
    _matar_un_cliente_dentro_de_una_sentencia(dsn_de_una_base_limpia, dsn_de_una_base_limpia)

    time.sleep(15.0)
    assert not _se_puede_tomar(dsn_de_una_base_limpia)


def test_con_el_dsn_de_la_corrida_el_cerrojo_queda_libre_al_morir_el_cliente(
    dsn_de_una_base_limpia,
):
    dsn_corrida = tuberia._con_plazos_de_sesion("BOE_AGENT_DSN", dsn_de_una_base_limpia, {})

    _matar_un_cliente_dentro_de_una_sentencia(dsn_corrida, dsn_de_una_base_limpia)

    assert _esperar(lambda: _se_puede_tomar(dsn_de_una_base_limpia), ESPERA_MAXIMA)
