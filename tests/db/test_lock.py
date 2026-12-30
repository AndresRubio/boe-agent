"""`db/lock.py`: one writing session per database.

The lock is a session lock: it survives a rollback and is released when the connection closes.
"""

import psycopg
import pytest

from boe_agent.db import lock
from boe_agent.db.lock import RunInProgress
from boe_agent.db.connection import connect_db
from tests.support.connections import database_dsn

pytestmark = pytest.mark.db

IDLE = psycopg.pq.TransactionStatus.IDLE


@pytest.fixture
def another(db_connection, container_dsn):
    """A second session on the database of `db_connection`, closed before it so it can be dropped."""
    conn = connect_db(database_dsn(container_dsn, db_connection.info.dbname))
    yield conn
    conn.close()


def test_a_second_session_cannot_take_it_even_after_a_rollback(db_connection, another):
    lock.take(db_connection)
    assert db_connection.info.transaction_status == IDLE

    with pytest.raises(RunInProgress):
        lock.take(another)

    # Neither a rollback nor a commit of the first one releases it.
    db_connection.execute("SELECT 1")
    db_connection.rollback()
    db_connection.execute("SELECT 1")
    db_connection.commit()
    with pytest.raises(RunInProgress):
        lock.take(another)


def test_it_is_released_on_closing_the_connection_holding_it(db_connection, another, container_dsn):
    first = connect_db(database_dsn(container_dsn, db_connection.info.dbname))
    lock.take(first)
    first.close()

    lock.take(another)  # does not raise


def test_it_belongs_to_each_database(db_connection, container_dsn):
    """A clone on the same server does not compete with its source: the key includes the database."""
    lock.take(db_connection)
    in_another_db = connect_db(container_dsn)
    try:
        lock.take(in_another_db)  # does not raise
    finally:
        in_another_db.close()


def test_with_an_open_transaction_it_refuses_and_does_not_undo_it(db_connection):
    db_connection.execute("CREATE TEMP TABLE kept (x integer)")

    with pytest.raises(ValueError, match="open transaction"):
        lock.take(db_connection)

    db_connection.execute("SELECT 1 FROM kept")  # still there
