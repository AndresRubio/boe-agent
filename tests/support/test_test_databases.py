"""The databases `tests/conftest.py` gives each test."""

import pytest

from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import DEFAULT_DIRECTORY, apply
from tests.support.connections import database_dsn

pytestmark = pytest.mark.db


def _exists(conn, relation: str) -> bool:
    return conn.execute("SELECT to_regclass(%s) IS NOT NULL", (relation,)).fetchone()[0]


def test_a_plain_connection_is_an_empty_database(db_connection):
    """A test of the migrations themselves needs a database without any."""
    assert not _exists(db_connection, "migrations")


def test_a_migrated_connection_has_every_migration_on_disk(migrated_connection):
    versions = [
        v for (v,) in migrated_connection.execute("SELECT version FROM migrations ORDER BY version")
    ]
    assert versions == sorted(f.stem for f in DEFAULT_DIRECTORY.glob("*.sql"))
    assert apply(migrated_connection, DEFAULT_DIRECTORY) == []


def test_asking_for_both_gives_one_database(db_connection, migrated_connection):
    """What one of the two seeds is read through the other."""
    assert db_connection is migrated_connection
    assert _exists(db_connection, "migrations")


def test_what_a_test_writes_does_not_reach_the_template(
    migrated_connection, container_dsn, migrated_template
):
    assert migrated_connection.info.dbname != migrated_template
    migrated_connection.execute("CREATE TABLE marker_of_this_test (x int)")
    migrated_connection.commit()

    # Closed before the end: an open session on the template would make the next test's
    # `CREATE DATABASE ... TEMPLATE` refuse.
    template = connect_db(database_dsn(container_dsn, migrated_template))
    try:
        assert not _exists(template, "marker_of_this_test")
        assert _exists(template, "migrations")
    finally:
        template.close()


def test_the_test_container_does_not_wait_for_the_disk(db_connection):
    """`DISKLESS_STARTUP` reaches Postgres. Without it every `fsync` of a thrown away database
    is paid again."""
    settings = dict(
        db_connection.execute(
            "SELECT name, setting FROM pg_settings"
            " WHERE name IN ('fsync', 'synchronous_commit', 'full_page_writes')"
        ).fetchall()
    )
    assert settings == {"fsync": "off", "synchronous_commit": "off", "full_page_writes": "off"}
