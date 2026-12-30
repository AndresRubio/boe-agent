"""A mistyped argument stops a command before it opens the database, because a writing command
applies the pending migrations on connecting and that cannot be undone."""

import importlib
import sys
from datetime import date

import pytest

from boe_agent.commands import arguments

USAGE = "usage: a command YYYY-MM-DD YYYY-MM-DD"


class TestRead:
    def test_one_day_and_one_range(self):
        assert arguments.read_day("2025-01-31", USAGE) == date(2025, 1, 31)
        assert arguments.read_range("2025-01-01", "2025-01-31", USAGE) == (
            date(2025, 1, 1), date(2025, 1, 31))

    def test_a_single_day_range_is_valid(self):
        assert arguments.read_range("2025-01-01", "2025-01-01", USAGE) == (
            date(2025, 1, 1), date(2025, 1, 1))

    @pytest.mark.parametrize("text", ["2025-13-45", "32/13/2025", "--re-observ", ""])
    def test_an_impossible_day_shows_the_usage(self, text):
        with pytest.raises(SystemExit) as output:
            arguments.read_day(text, USAGE)
        assert USAGE in str(output.value.code)

    def test_a_reversed_range_says_why_and_shows_the_usage(self):
        with pytest.raises(SystemExit) as output:
            arguments.read_range("2025-01-31", "2025-01-01", USAGE)
        assert "the range is reversed" in str(output.value.code)
        assert USAGE in str(output.value.code)


REVERSED = ["2025-01-31", "2025-01-01"]
IMPOSSIBLE = ["2025-01-01", "2025-13-45"]


@pytest.mark.parametrize("command, argv", [
    *((command, date_range) for command in ("sweep", "sweep_boe", "project", "project_boe")
      for date_range in (REVERSED, IMPOSSIBLE)),
    ("sweep", ["--completeness", *REVERSED]),
    ("sweep_boe", ["--completeness", *REVERSED]),
    ("sweep_boe", ["--re-observe", *REVERSED]),
    *(("queue", [subcommand, "bdns", *REVERSED])
      for subcommand in ("enqueue", "state", "reopen", "resweep")),
    ("project_boe", ["2025-13-45"]),
    ("fetch_boe", ["2025-13-45"]),
    ("fetch_boe", ["--re-observe", "2025-13-45"]),
    ("ingest_day", ["32/13/2025"]),
    ("reconcile", ["two thousand"]),
    ("reconcile", ["-2025"]),
])
def test_a_malformed_argument_does_not_open_the_database(monkeypatch, command, argv):
    def does_not_open(*_args, **_kwargs):
        raise AssertionError("opened the database with a mistyped argument")

    module = importlib.import_module(f"boe_agent.commands.{command}")
    monkeypatch.setattr(module, "open_for_writing", does_not_open, raising=False)
    monkeypatch.setattr(module, "connect_db", does_not_open, raising=False)
    # `reconcile` imports `connect_db` inside its `_main`.
    monkeypatch.setattr("boe_agent.db.connection.connect_db", does_not_open)
    monkeypatch.setattr(sys, "argv", [command, *argv])

    with pytest.raises(SystemExit) as output:
        module._main()

    assert f"usage: python -m boe_agent.commands.{command}" in str(output.value.code)
