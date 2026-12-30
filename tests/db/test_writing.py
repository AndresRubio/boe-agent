"""`db/writing.py`: the connection of a command that writes."""

import psycopg
import pytest

from boe_agent.db import lock, writing
from boe_agent.db.lock import RunInProgress
from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import DEFAULT_DIRECTORY, SchemaState, state
from tests.support.connections import database_dsn

pytestmark = pytest.mark.db

IDLE = psycopg.pq.TransactionStatus.IDLE


def _note_what_it_opens(monkeypatch) -> list[psycopg.Connection]:
    """Wrap `writing`'s `connect_db` to keep every connection it opens, to check later that it was closed."""
    opened: list[psycopg.Connection] = []

    def connect_and_note(dsn=None):
        conn = connect_db(dsn)
        opened.append(conn)
        return conn

    monkeypatch.setattr(writing, "connect_db", connect_and_note)
    return opened


def test_it_opens_idle_with_the_lock_and_the_schema_up_to_date(db_connection, container_dsn):
    conn = writing.open_for_writing(database_dsn(container_dsn, db_connection.info.dbname))
    try:
        assert conn.info.transaction_status == IDLE
        assert state(conn, DEFAULT_DIRECTORY) == SchemaState((), (), ())
        with pytest.raises(RunInProgress):
            lock.take(db_connection)
    finally:
        conn.close()


def test_with_the_lock_taken_it_applies_nothing_and_closes_what_it_opened(
    db_connection, container_dsn, monkeypatch
):
    lock.take(db_connection)
    opened = _note_what_it_opens(monkeypatch)

    with pytest.raises(RunInProgress):
        writing.open_for_writing(database_dsn(container_dsn, db_connection.info.dbname))

    assert [conn.closed for conn in opened] == [True]
    (exists,) = db_connection.execute("SELECT to_regclass('migrations') IS NOT NULL").fetchone()
    assert exists is False


def test_if_applying_fails_it_closes_the_connection(db_connection, container_dsn, monkeypatch):
    opened = _note_what_it_opens(monkeypatch)

    def broken(conn, directory):
        raise RuntimeError("a migration that fails")

    monkeypatch.setattr(writing, "apply", broken)
    with pytest.raises(RuntimeError, match="a migration that fails"):
        writing.open_for_writing(database_dsn(container_dsn, db_connection.info.dbname))

    assert [conn.closed for conn in opened] == [True]
