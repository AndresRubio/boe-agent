"""Fixtures compartidas para los tests que ejercitan una Postgres real.

Los tests que las usan llevan @pytest.mark.db. Si Docker no está disponible en
esta máquina, las fixtures hacen pytest.skip en vez de fallar toda la tanda.
"""

import os
import uuid
import warnings
from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit

import docker.errors
import pytest
from psycopg import sql

with warnings.catch_warnings():
    # El paquete real vive en testcontainers.community.postgres; el módulo
    # testcontainers.postgres es un alias que solo emite un aviso de
    # deprecación al importarse, sin cambio de comportamiento.
    warnings.simplefilter("ignore", DeprecationWarning)
    from testcontainers.postgres import PostgresContainer

from boe_agent.db.conexion import conectar

# La imagen oficial de Postgres, en su variante alpine: es la más ligera de las
# que sirven Postgres de verdad (411 MB frente a los 640 MB de pgvector/pgvector,
# que es lo que este valor apuntaba mientras un corte temporal de acceso al
# registro impedía descargar nada). BOE_AGENT_TEST_IMAGE permite apuntar a otra
# imagen sin tocar código: útil en una máquina sin acceso al registro pero con
# alguna Postgres ya cacheada.
IMAGEN_POSTGRES = os.environ.get("BOE_AGENT_TEST_IMAGE", "postgres:16-alpine")


def _con_base_de_datos(dsn: str, nombre_bd: str) -> str:
    """Devuelve `dsn` apuntando a `nombre_bd` en vez de a su base original."""
    partes = urlsplit(dsn)
    return urlunsplit(partes._replace(path=f"/{nombre_bd}"))


@pytest.fixture(scope="session")
def dsn_contenedor() -> Iterator[str]:
    """DSN de un contenedor Postgres real, vivo durante toda la sesión de tests."""
    contenedor = PostgresContainer(IMAGEN_POSTGRES, driver=None)
    # start() y el resto comparten un único try/finally: si start() falla a
    # medias (p. ej. llegó a crear el contenedor pero el wait-strategy da
    # timeout), stop() se llama igualmente y no se fuga un contenedor huérfano.
    try:
        try:
            contenedor.start()
        except docker.errors.APIError:
            # Docker SÍ respondió (imagen mal escrita, fallo de la API...):
            # el problema es nuestro, no que falte Docker en esta máquina.
            # APIError es una subclase de DockerException, así que tiene que
            # comprobarse primero: si no, el except de abajo se la come.
            raise
        except docker.errors.DockerException as exc:
            # Esto sí significa "Docker no está disponible": ni siquiera se
            # pudo hablar con el daemon. Cualquier otro fallo (OOM, un bug de
            # la fixture) debe seguir siendo un error visible, no desaparecer
            # de la tanda como si faltara Docker.
            pytest.skip(f"Docker no disponible para levantar Postgres: {exc}")
        yield contenedor.get_connection_url()
    finally:
        contenedor.stop()


@pytest.fixture
def conexion_bd(dsn_contenedor):
    """Conexión a una base de datos nueva y vacía, exclusiva de este test.

    Se crea una base con nombre único por test para que ningún test vea el
    esquema dejado por otro, y se borra al terminar.
    """
    nombre_bd = f"test_{uuid.uuid4().hex}"

    admin = conectar(dsn_contenedor)
    admin.autocommit = True
    try:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nombre_bd)))
    finally:
        admin.close()

    conn = conectar(_con_base_de_datos(dsn_contenedor, nombre_bd))
    try:
        yield conn
    finally:
        conn.close()
        admin = conectar(dsn_contenedor)
        admin.autocommit = True
        try:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(nombre_bd)))
        finally:
            admin.close()
