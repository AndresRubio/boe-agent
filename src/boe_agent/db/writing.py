"""The connection of a command that writes: open, holding the run lock and with
the schema up to date.

Read-only modes use `connection.connect_db()` and take no lock. `open_for_writing` is the
only call to `migrations.apply` in `src/` (`tests/guards/test_layers.py`).
"""

import psycopg

from boe_agent.db import lock
from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import DEFAULT_DIRECTORY, apply


def open_for_writing(dsn: str | None = None) -> psycopg.Connection:
    """Connect to `dsn` (or `BOE_AGENT_DSN`), take the run lock and apply pending
    migrations. Closing the connection releases the lock; if the lock or the
    migrations raise, it is closed and the error re-raised.

    The lock goes first: a command that finds the database busy must not change
    it."""
    conn = connect_db(dsn)
    try:
        lock.take(conn)
        apply(conn, DEFAULT_DIRECTORY)
    except BaseException:
        conn.close()
        raise
    return conn
