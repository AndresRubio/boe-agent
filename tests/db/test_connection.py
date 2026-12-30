"""`connect_db` starts every connection with JIT off (`SESSION_OPTIONS`) and keeps the DSN's
`options` or, if it has none, those of `PGOPTIONS`."""

from __future__ import annotations

from urllib.parse import quote

import pytest

from boe_agent.db.connection import connect_db

pytestmark = pytest.mark.db


def _setting(conn, name: str) -> str:
    (value,) = conn.execute(f"SHOW {name}").fetchone()
    return value


def test_it_starts_with_jit_off(container_dsn):
    conn = connect_db(container_dsn)
    try:
        assert _setting(conn, "jit") == "off"
        # Set at start-up and not with a `SET`, so a `ROLLBACK` does not undo it.
        conn.rollback()
        assert _setting(conn, "jit") == "off"
    finally:
        conn.close()


def test_it_keeps_pgoptions_if_the_dsn_has_no_options(container_dsn, monkeypatch):
    monkeypatch.setenv("PGOPTIONS", "-c statement_timeout=1234")
    conn = connect_db(container_dsn)
    try:
        assert _setting(conn, "statement_timeout") == "1234ms"
        assert _setting(conn, "jit") == "off"
    finally:
        conn.close()


def test_it_keeps_the_dsn_options(container_dsn):
    separator = "&" if "?" in container_dsn else "?"
    dsn = f"{container_dsn}{separator}options={quote('-c statement_timeout=4321')}"
    conn = connect_db(dsn)
    try:
        assert _setting(conn, "statement_timeout") == "4321ms"
        assert _setting(conn, "jit") == "off"
    finally:
        conn.close()
