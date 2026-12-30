"""Shared fixtures for the tests that use a real PostgreSQL (docs/testing.md#database-tests).

`db_connection` alone is a new, empty database. With `migrated_connection` anywhere in the
test's fixtures it is a copy of a template migrated once per session, and both give the same
connection: migrating takes about 380 ms and copying 65 ms (median of 15, 2026-10-16).
Without Docker these tests skip. The two collection hooks also split the suite into shards.
"""

import os
import uuid
import warnings
from collections.abc import Iterator

import docker.errors
import pytest
from psycopg import sql

with warnings.catch_warnings():
    # `testcontainers.postgres` is an alias that only warns about its deprecation on import.
    warnings.simplefilter("ignore", DeprecationWarning)
    from testcontainers.postgres import PostgresContainer

from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import DEFAULT_DIRECTORY, apply
from tests.support.connections import database_dsn
from tests.support.chunks import SHARD_VARIABLE, read_shard, belongs

# The alpine variant is the lightest image that serves a real Postgres. The variable points at
# another, for a machine that cannot reach the registry but has one cached.
POSTGRES_IMAGE = os.environ.get("BOE_AGENT_TEST_IMAGE", "postgres:16-alpine")

#: No waiting for the disk: these databases are thrown away, so durability protects nothing.
#: Never applied to 5433 or 5434.
DISKLESS_STARTUP = (
    "postgres -c fsync=off -c synchronous_commit=off -c full_page_writes=off"
)


def pytest_configure() -> None:
    """A malformed `BOE_AGENT_TEST_SHARD` stops the run here: at collection every xdist worker
    would crash into an `INTERNALERROR`."""
    try:
        read_shard(os.environ.get(SHARD_VARIABLE))
    except ValueError as exc:
        raise pytest.UsageError(str(exc)) from exc


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Marks `db` whatever reaches the container through its fixtures, before `-m` applies,
    then keeps only the shard asked for."""
    for item in items:
        if "postgres_container" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.db)
    chunk = read_shard(os.environ.get(SHARD_VARIABLE))
    if chunk is None:
        return
    config.hook.pytest_deselected(items=[item for item in items if not belongs(item.nodeid, *chunk)])
    items[:] = [item for item in items if belongs(item.nodeid, *chunk)]


def _administer(container_dsn: str, statement: sql.Composed) -> None:
    """Runs a CREATE or DROP DATABASE outside any transaction."""
    admin = connect_db(container_dsn)
    admin.autocommit = True
    try:
        admin.execute(statement)
    finally:
        admin.close()


@pytest.fixture(scope="session")
def postgres_container() -> Iterator[PostgresContainer]:
    """The session's Postgres container, started, and stopped at the end."""
    container: PostgresContainer | None = None
    # One try/finally covers start(): one that fails halfway, say on the wait strategy,
    # must not leak the container.
    try:
        try:
            # Without Docker the constructor already raises, since it opens the client.
            container = PostgresContainer(POSTGRES_IMAGE, driver=None).with_command(
                DISKLESS_STARTUP
            )
            container.start()
        except docker.errors.APIError:
            # Docker answered, so the fault is ours. APIError subclasses DockerException,
            # so it must be caught first.
            raise
        except docker.errors.DockerException as exc:
            # The daemon could not be reached. Any other failure stays a visible error.
            pytest.skip(f"Docker is not available to start Postgres: {exc}")
        yield container
    finally:
        if container is not None:
            container.stop()


@pytest.fixture(scope="session")
def container_dsn(postgres_container: PostgresContainer) -> str:
    """The DSN of the session's container."""
    return postgres_container.get_connection_url()


@pytest.fixture(scope="session")
def container_id(postgres_container: PostgresContainer) -> str:
    """The id of the session's container, for `docker exec`."""
    return str(postgres_container.get_wrapped_container().id)


@pytest.fixture(scope="session")
def migrated_template(container_dsn) -> Iterator[str]:
    """The name of a database with every migration applied. Nobody stays connected to it,
    because `CREATE DATABASE ... TEMPLATE` refuses a database with open sessions."""
    name = f"template_{uuid.uuid4().hex}"
    _administer(container_dsn, sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        conn = connect_db(database_dsn(container_dsn, name))
        try:
            apply(conn, DEFAULT_DIRECTORY)
        finally:
            conn.close()
        yield name
    finally:
        _administer(container_dsn, sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture
def db_connection(request, container_dsn):
    """A connection to a database of this test's own, dropped at the end: empty, or a copy of
    the template when the test's fixtures include `migrated_connection`."""
    db_name = f"test_{uuid.uuid4().hex}"
    create = sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name))
    if "migrated_connection" in request.fixturenames:
        template = request.getfixturevalue("migrated_template")
        create = sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
            sql.Identifier(db_name), sql.Identifier(template)
        )
    _administer(container_dsn, create)

    conn = connect_db(database_dsn(container_dsn, db_name))
    try:
        yield conn
    finally:
        conn.close()
        _administer(container_dsn, sql.SQL("DROP DATABASE {}").format(sql.Identifier(db_name)))


@pytest.fixture
def migrated_connection(db_connection):
    """A connection to a fully migrated database, the copy `db_connection` made.

    Fails instead of migrating when it got an empty one, which happens through
    `request.getfixturevalue`, as in a pytest-bdd step. `apply` on an up to date database
    only compares checksums and writes nothing.
    """
    pending = apply(db_connection, DEFAULT_DIRECTORY)
    if pending:
        pytest.fail(
            f"migrated_connection got a database missing {len(pending)} migrations "
            f"({pending[0]}...): ask for it as a parameter of the fixture or the test, "
            f"not with request.getfixturevalue (nor from a pytest-bdd step)"
        )
    return db_connection
