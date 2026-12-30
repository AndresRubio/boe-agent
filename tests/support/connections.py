"""Connections shared by the tests that open more than one or drive a command's `_main`."""

from collections.abc import Callable
from typing import NoReturn
from urllib.parse import urlsplit, urlunsplit

from boe_agent.db.migrations import DEFAULT_DIRECTORY, apply


def database_dsn(container_dsn: str, db_name: str) -> str:
    """`container_dsn` pointing at the database `db_name`."""
    parts = urlsplit(container_dsn)
    return urlunsplit(parts._replace(path=f"/{db_name}"))


class UnclosableConnection:
    """The test's connection as a command's `_main` sees it: `close()` and leaving a `with`
    do nothing, so the test can still read afterwards."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def close(self) -> None:
        pass


class FakeConnection:
    """A stand-in for a `_main` whose test runs no SQL."""

    def close(self) -> None:
        pass


def database_instant(conn):
    """The database's clock, in a transaction closed at once, so that a later write's `now()`
    is after it."""
    (now,) = conn.execute("SELECT clock_timestamp()").fetchone()
    conn.rollback()
    return now


def open_without_lock(conn) -> Callable[..., UnclosableConnection]:
    """A double of `writing.open_for_writing`: applies migrations and returns `conn`, unclosable.

    It takes no run lock. The lock belongs to the session, which the fixture closes and not
    `_main`, so it would shut every other session out for the rest of the test.
    """

    def open_for_writing(string: str | None = None) -> UnclosableConnection:
        apply(conn, DEFAULT_DIRECTORY)
        return UnclosableConnection(conn)

    return open_for_writing


def does_not_open(reason: str) -> Callable[..., NoReturn]:
    """An `open_for_writing` or `connect_db` that raises `AssertionError(reason)`, for the way of
    opening that a two mode command must not use. With both patched to one connection,
    the wrong one would pass."""

    def _opens(*args, **kwargs) -> NoReturn:
        raise AssertionError(reason)

    return _opens
