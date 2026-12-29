"""`web.app.read_loaded`, the sequence that reads what a reload replaces, without a database."""

from datetime import UTC, datetime

from boe_agent.db import runs
from boe_agent.chat import schema
from boe_agent.web import app as web_app
from tests.support.clock import Clock

STAMP = runs.Stamp(startup=datetime(2026, 11, 14, 8, 0, tzinfo=UTC), base=16384, run=3)
LISTS = {"level1": {"grants": frozenset({"ESTADO"})}}


class _Connection:
    def __init__(self, name, steps):
        self.name, self.steps = name, steps

    def rollback(self):
        self.steps.append(("rollback", self.name))


def _prepare(monkeypatch, steps, clock=None):
    def stamp(conn):
        steps.append(("stamp", conn.name))
        if clock is not None:
            clock.t += 1.0      # not counted: it comes before the lists
        return STAMP

    def period(conn):
        steps.append(("period", conn.name))
        if clock is not None:
            clock.t += 4.0      # not counted
        return ("## period: x",)

    def lists(conn):
        steps.append(("lists", conn.name))
        if clock is not None:
            clock.t += 2.5
        return LISTS

    monkeypatch.setattr(runs, "stamp", stamp)
    monkeypatch.setattr(web_app, "read_loaded_period", period)
    monkeypatch.setattr(schema, "closed_lists", lists)


def test_reads_stamp_first_and_rolls_back_before_period_and_lists(monkeypatch):
    # The stamp first, so the rest can only be newer and the next reload sees the difference.
    steps: list = []
    _prepare(monkeypatch, steps)
    loaded, _ = web_app.read_loaded(_Connection("pages", steps), _Connection("chat", steps))
    assert steps == [("stamp", "pages"), ("rollback", "pages"), ("period", "pages"),
                     ("lists", "chat")]
    assert (loaded.stamp, loaded.period, loaded.closed_lists) == (
        STAMP, ("## period: x",), LISTS)


def test_times_only_the_lists(monkeypatch):
    clock = Clock()
    _prepare(monkeypatch, [], clock)
    _, lists_s = web_app.read_loaded(_Connection("p", []), _Connection("c", []), clock=clock)
    assert lists_s == 2.5
