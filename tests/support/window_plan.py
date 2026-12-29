"""`project_range` over a range of windows without Postgres, to test how it accumulates,
when it stops and what it says it did."""

import ast
from datetime import date

import pytest

from boe_agent.commands import project
from boe_agent.commands.project import WindowResult


@pytest.fixture
def conn(migrated_connection):
    """A migrated connection."""
    return migrated_connection


def window_plan(monkeypatch, plan):
    """Replaces `project_window` with a plan `window -> (read, quarantined)`, or an exception to
    raise, and returns the list of windows attempted. It gives `project_range` hundreds of
    windows with measured sizes without asking Postgres for them.
    """
    attempted: list[str] = []

    def fake_project_window(conn, *, day_window):
        attempted.append(day_window)
        effect = plan(day_window)
        if isinstance(effect, Exception):
            raise effect
        read, quarantined = effect
        return WindowResult(
            day_window=day_window,
            records_read=read,
            new=read - quarantined,
            unchanged=0,
            corrected=0,
            reparsed=0,
            displaced=0,
            tombstones=0,
            quarantined=quarantined,
            reopened=0,
            replaced=0,
        )

    monkeypatch.setattr(project, "project_window", fake_project_window)
    return attempted


def printed_report(output: str, caption: str) -> dict:
    """The report `_main` prints on the line starting with `caption`, read as a dict. A
    `None` printed in its place cannot be read."""
    lines = [line for line in output.splitlines() if line.startswith(caption)]
    assert len(lines) == 1, f"expected one line starting with {caption!r}: {output!r}"
    return ast.literal_eval(lines[0][lines[0].index("{") :])


#: A whole year, the scale a backfill runs at.
JANUARY = date(2025, 1, 1)
NEW_YEARS_EVE = date(2025, 12, 31)
