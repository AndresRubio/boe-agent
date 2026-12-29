"""Fixtures compartidas para los tests que ejercitan una Postgres real.

Los tests que las usan llevan la marca `db`; a uno que se la deje se la pone la
recogida, para que la capa sin Docker no lo corra. Si Docker no está disponible
en esta máquina, las fixtures hacen pytest.skip en vez de fallar toda la tanda.

Dos bases por test, según lo que pida su cierre de fixtures:
- `conexion_bd` sola: una base nueva y **vacía**, para lo que prueba las
  migraciones mismas (aplicar parte, aplicar sobre datos, el orden).
- `conexion_migrada` (en cualquier punto del cierre): una copia de una plantilla
  con `migraciones/` entero aplicado una vez por sesión. `conexion_bd` es
  entonces esa misma copia, así que un test que pide las dos ve una sola base,
  como cuando la fixture migraba `conexion_bd` a mano.

Por qué: migrar una base desde cero cuesta ~380 ms y copiar la plantilla ~65 ms
(mediana de 15, medido el 2026-10-16), y unos 1.700 tests lo hacían.

Aparte, los dos ganchos que parten la suite en trozos para el CI (`tests/apoyo/trozos.py`).
"""

import os
import uuid
import warnings
from collections.abc import Iterator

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
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.apoyo.conexiones import dsn_de_la_base
from tests.apoyo.trozos import VARIABLE, leer_trozo, pertenece

# La imagen oficial de Postgres, en su variante alpine: es la más ligera de las
# que sirven Postgres de verdad (411 MB frente a los 640 MB de pgvector/pgvector,
# que es lo que este valor apuntaba mientras un corte temporal de acceso al
# registro impedía descargar nada). BOE_AGENT_TEST_IMAGE permite apuntar a otra
# imagen sin tocar código: útil en una máquina sin acceso al registro pero con
# alguna Postgres ya cacheada.
IMAGEN_POSTGRES = os.environ.get("BOE_AGENT_TEST_IMAGE", "postgres:16-alpine")

#: El arranque del contenedor de los tests: sin esperar al disco. Sus bases se
#: tiran al acabar cada test y el contenedor al acabar la sesión, así que la
#: durabilidad no protege nada aquí. Nunca se aplica a 5433 ni a 5434.
ARRANQUE_SIN_DISCO = (
    "postgres -c fsync=off -c synchronous_commit=off -c full_page_writes=off"
)


def pytest_configure() -> None:
    """Un `BOE_AGENT_TEST_TROZO` mal escrito para la corrida aquí, antes de lanzar los workers:
    si fallara al recoger, cada worker se caería y xdist acabaría en un `INTERNALERROR`."""
    try:
        leer_trozo(os.environ.get(VARIABLE))
    except ValueError as exc:
        raise pytest.UsageError(str(exc)) from exc


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Marca `db` lo que llega al contenedor por sus fixtures, antes de que pytest
    aplique `-m`. Con `BOE_AGENT_TEST_TROZO=N/M`, deja sólo el trozo N de M
    (`tests/apoyo/trozos.py`)."""
    for item in items:
        if "contenedor_postgres" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.db)
    trozo = leer_trozo(os.environ.get(VARIABLE))
    if trozo is None:
        return
    config.hook.pytest_deselected(items=[item for item in items if not pertenece(item.nodeid, *trozo)])
    items[:] = [item for item in items if pertenece(item.nodeid, *trozo)]


def _administrar(dsn_contenedor: str, orden: sql.Composed) -> None:
    """Corre `orden` (CREATE/DROP DATABASE) fuera de toda transacción."""
    admin = conectar(dsn_contenedor)
    admin.autocommit = True
    try:
        admin.execute(orden)
    finally:
        admin.close()


@pytest.fixture(scope="session")
def contenedor_postgres() -> Iterator[PostgresContainer]:
    """El contenedor Postgres real de la sesión, ya arrancado, y se para al acabar.

    Lo piden `dsn_contenedor` (su DSN) e `id_contenedor` (su id, para las pruebas
    que corren las herramientas de Postgres dentro de él con `docker exec`).
    """
    contenedor: PostgresContainer | None = None
    # start() y el resto comparten un único try/finally: si start() falla a
    # medias (p. ej. llegó a crear el contenedor pero el wait-strategy da
    # timeout), stop() se llama igualmente y no se fuga un contenedor huérfano.
    try:
        try:
            # Sin Docker, ya lanza al construirse: abre el cliente ahí.
            contenedor = PostgresContainer(IMAGEN_POSTGRES, driver=None).with_command(
                ARRANQUE_SIN_DISCO
            )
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
        yield contenedor
    finally:
        if contenedor is not None:
            contenedor.stop()


@pytest.fixture(scope="session")
def dsn_contenedor(contenedor_postgres: PostgresContainer) -> str:
    """DSN de un contenedor Postgres real, vivo durante toda la sesión de tests."""
    return contenedor_postgres.get_connection_url()


@pytest.fixture(scope="session")
def id_contenedor(contenedor_postgres: PostgresContainer) -> str:
    """El id del contenedor de la sesión, el que `docker exec` recibe."""
    return str(contenedor_postgres.get_wrapped_container().id)


@pytest.fixture(scope="session")
def plantilla_migrada(dsn_contenedor) -> Iterator[str]:
    """El nombre de una base con `migraciones/` entero aplicado, una vez por
    sesión, de la que `conexion_bd` copia cuando el test pide `conexion_migrada`.

    Nadie queda conectado a ella: `CREATE DATABASE ... TEMPLATE` se niega a
    copiar una base con sesiones abiertas.
    """
    nombre = f"plantilla_{uuid.uuid4().hex}"
    _administrar(dsn_contenedor, sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nombre)))
    try:
        conn = conectar(dsn_de_la_base(dsn_contenedor, nombre))
        try:
            aplicar(conn, DIRECTORIO_POR_DEFECTO)
        finally:
            conn.close()
        yield nombre
    finally:
        _administrar(dsn_contenedor, sql.SQL("DROP DATABASE {}").format(sql.Identifier(nombre)))


@pytest.fixture
def conexion_bd(request, dsn_contenedor):
    """Conexión a una base de datos nueva, exclusiva de este test.

    Vacía, salvo que el cierre de fixtures del test incluya `conexion_migrada`:
    entonces es una copia de `plantilla_migrada`, y las dos fixtures dan la misma
    conexión. Se crea con nombre único para que ningún test vea el esquema dejado
    por otro, y se borra al terminar.
    """
    nombre_bd = f"test_{uuid.uuid4().hex}"
    crear = sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nombre_bd))
    if "conexion_migrada" in request.fixturenames:
        plantilla = request.getfixturevalue("plantilla_migrada")
        crear = sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
            sql.Identifier(nombre_bd), sql.Identifier(plantilla)
        )
    _administrar(dsn_contenedor, crear)

    conn = conectar(dsn_de_la_base(dsn_contenedor, nombre_bd))
    try:
        yield conn
    finally:
        conn.close()
        _administrar(dsn_contenedor, sql.SQL("DROP DATABASE {}").format(sql.Identifier(nombre_bd)))


@pytest.fixture
def conexion_migrada(conexion_bd):
    """Conexión a una base con `migraciones/` entero aplicado: la copia de la
    plantilla que `conexion_bd` hizo al ver este nombre en el cierre del test.

    Falla, en vez de migrar en silencio, si la copia no está al día: una
    `conexion_migrada` pedida con `request.getfixturevalue` no está en el cierre,
    `conexion_bd` ya es entonces una base vacía, y migrarla aquí escondería el
    coste que esta fixture existe para quitar. Es el caso de los pasos de
    pytest-bdd, que piden sus fixtures así: por eso `tests/bdd/` sigue migrando
    `conexion_bd` en su propia fixture `conn`. `aplicar` sobre una base al día
    sólo compara sumas de comprobación y no escribe nada.
    """
    pendientes = aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    if pendientes:
        pytest.fail(
            f"conexion_migrada recibió una base sin {len(pendientes)} migraciones "
            f"({pendientes[0]}...): pídela como parámetro de la fixture o del test, "
            f"no con request.getfixturevalue (ni desde un paso de pytest-bdd)"
        )
    return conexion_bd
