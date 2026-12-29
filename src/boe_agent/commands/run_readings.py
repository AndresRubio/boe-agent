"""Reads shared by the pipeline run and its projection: each one rolls back its transaction, so
nothing stays open while the run is on the network.

Not an entry point.
"""

from collections.abc import Callable
from datetime import datetime

import psycopg

from boe_agent.commands import queue
from boe_agent.commands.run_sources_state import RunSourcePhase
from boe_agent.db import runs


def read[T](conn: psycopg.Connection, reading: Callable[[], T]) -> T:
    """Runs `reading` and rolls back its transaction.

    The readers in `db/` leave the transaction to the caller, and one left open while the run is
    on the network would pin `xmin` for hours."""
    try:
        return reading()
    finally:
        conn.rollback()


def database_clock(conn: psycopg.Connection) -> datetime:
    """The database's `now()`, in a transaction of its own that is rolled back."""
    row = read(conn, lambda: conn.execute("SELECT now()").fetchone())
    assert row is not None  # a SELECT with no FROM always returns a row
    return row[0]


def reason(exc: Exception) -> str:
    """Why a day or a run did not end well, without the message: psycopg's can quote a row. A
    `psycopg.Error` goes as its class and SQLSTATE, any other exception as its class."""
    if isinstance(exc, psycopg.Error):
        return queue.failure_text(exc)
    return type(exc).__name__


def previously_unprojected(conn: psycopg.Connection, name: str) -> tuple[str, ...]:
    """The days the previous row of `name` left unprojected."""
    return read(conn, lambda: runs.unprojected(conn, source=name))


def touched(conn: psycopg.Connection, source: RunSourcePhase, since: datetime) -> list[str]:
    """The L0 windows of `source` with something stored since `since`."""
    return read(conn, lambda: source.touched_windows(conn, since))
