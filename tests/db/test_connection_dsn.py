"""`db.connection` without an address raises `MissingDsn` before opening anything.

Apart from `test_connection.py` so that the smoke layer, which has no Docker, runs these.
"""

from __future__ import annotations

import pytest

from boe_agent.db.connection import MissingDsn, connect_db, dsn


@pytest.mark.parametrize("value", [None, "", "   "], ids=["unset", "empty", "blank"])
def test_without_a_dsn_it_raises_naming_the_variable_and_port(monkeypatch, value):
    """The error names the development port, since there is no default."""
    if value is None:
        monkeypatch.delenv("BOE_AGENT_DSN", raising=False)
    else:
        monkeypatch.setenv("BOE_AGENT_DSN", value)

    with pytest.raises(MissingDsn, match="BOE_AGENT_DSN") as excinfo:
        dsn()
    assert "5433" in str(excinfo.value)


def test_connecting_without_string_or_variable_opens_nothing(monkeypatch):
    monkeypatch.delenv("BOE_AGENT_DSN", raising=False)
    with pytest.raises(MissingDsn):
        connect_db()


def test_with_the_dsn_variable_it_returns_it(monkeypatch):
    monkeypatch.setenv("BOE_AGENT_DSN", "postgresql://someone@somewhere:1/base")
    assert dsn() == "postgresql://someone@somewhere:1/base"
