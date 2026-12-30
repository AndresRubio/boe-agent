"""The `--february` mode of the sampler, without a database.

A fake connection records the query parameters. Nothing here classifies the February titles: they are
not scored until their labels are committed.
"""

from __future__ import annotations

import json

import pytest

from boe_agent.domain.award_route import load_labels, load_test_set
from tests.fixtures import sample_award_route as m


class _Cursor:
    def __init__(self, conn):
        self._conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params):
        self._conn.calls.append((sql, params))

    def fetchall(self):
        return []


class _Connection:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.closed = False

    def cursor(self):
        return _Cursor(self)

    def rollback(self):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def connection(monkeypatch):
    conn = _Connection()
    monkeypatch.setattr("boe_agent.db.connection.connect_db", lambda: conn)
    return conn


class TestConstants:
    def test_the_february_values(self):
        assert m.FEBRUARY_SEED == "p5c-febrero-2026-09-28"
        assert m.FEBRUARY_QUOTAS == {"ESTADO": 60, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 17}
        assert m.FEBRUARY_WINDOW == ("2025-02-01", "2025-02-28")
        assert m.FEBRUARY_PATH.name == "award_route_test_february.csv"
        assert m.FEBRUARY_PATH.parent == m.TEST_SET_PATH.parent


class TestSampleWindow:
    """The window `main` passes is checked in `TestMainFebruary`. The default `None` is checked by
    `tests/db/test_sample_award_route.py`."""

    def test_the_query_filters_by_grant_date(self):
        conn = _Connection()
        m.sample(conn, seed="s", shares={"ESTADO": 1}, day_window=m.FEBRUARY_WINDOW)
        (sql, _), = conn.calls
        assert "%(since)s::date IS NULL" in sql
        assert "grant_date BETWEEN %(since)s::date AND %(until)s::date" in sql


class TestMainFebruary:
    def test_passes_seed_quotas_window_and_both_exclusions(self, connection, tmp_path):
        route = tmp_path / "february.csv"
        assert m.main(["x", "--february", str(route)]) == 0
        (_, params), = connection.calls
        development = {e.call_id for e in load_labels()}
        january = {e.call_id for e in load_test_set()}
        assert set(params["exclude"]) == development | january
        assert len(params["exclude"]) == 374
        assert params["seed"] == m.FEBRUARY_SEED
        # The other two seeds are not pinned by value, so only this sees one made equal to it.
        assert params["seed"] not in {m.SEED, m.TEST_SET_SEED}
        assert json.loads(params["quotas"]) == m.FEBRUARY_QUOTAS
        assert params["since"] == "2025-02-01"
        assert params["until"] == "2025-02-28"
        assert route.exists()
        assert connection.closed

    def test_january_test_set_has_no_window_and_excludes_only_dev(self, connection, tmp_path):
        assert m.main(["x", "--test-set", str(tmp_path / "p.csv")]) == 0
        (_, params), = connection.calls
        assert params["since"] is None and params["until"] is None
        assert set(params["exclude"]) == {e.call_id for e in load_labels()}
        assert params["seed"] == m.TEST_SET_SEED

    def test_p4_without_a_mode_has_no_window_or_exclusions(self, connection, tmp_path):
        assert m.main(["x", str(tmp_path / "d.csv")]) == 0
        (_, params), = connection.calls
        assert params["since"] is None and params["until"] is None
        assert params["exclude"] == []
        assert params["seed"] == m.SEED

    def test_february_and_test_set_are_exclusive(self, connection, tmp_path, capsys):
        route = tmp_path / "x.csv"
        assert m.main(["x", "--february", "--test-set", str(route)]) != 0
        err = capsys.readouterr().err
        assert "--february" in err and "--test-set" in err
        assert connection.calls == []
        assert not route.exists()

    def test_does_not_overwrite_an_already_labelled_february(self, connection, tmp_path, capsys):
        route = tmp_path / "f.csv"
        route.write_text(
            ",".join(m.HEADER) + "\n1,ESTADO,A,convenio,x,2026-09-28,R1 · high · m\n",
            encoding="utf-8",
        )
        assert m.main(["x", "--february", str(route)]) == 1
        assert connection.calls == []
