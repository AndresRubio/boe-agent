"""The coverage figures the prompt names are those of `v_coverage`, so a migration that adds
one fails here until the prompt names it."""

import pytest

from boe_agent.db.dossier import PERIOD_FIGURES
from boe_agent.chat.instructions import COVERAGE_FIGURES
from tests.db import test_coverage_period

pytestmark = pytest.mark.db

#: The seeded database of the coverage period tests: both ledgers, L0, the queue and BOE, so the
#: figures that only come per window appear too.
seeded = test_coverage_period.seeded


def _by_ledger(rows) -> dict[str, set[str]]:
    output: dict[str, set[str]] = {}
    for ledger, figure in rows:
        output.setdefault(ledger, set()).add(figure)
    return output


def test_the_view_figures_are_those_of_the_prompt(seeded):
    rows = seeded.execute("SELECT DISTINCT ledger, figure FROM v_coverage").fetchall()
    seeded.rollback()
    assert _by_ledger(rows) == {ledger: set(f) for ledger, f in COVERAGE_FIGURES.items()}


def test_without_data_each_figure_has_a_total_except_per_window(migrated_connection):
    # The migrated template, empty: each figure has its row without a window, except the two of
    # PERIOD_FIGURES, which only come per window.
    rows = migrated_connection.execute(
        "SELECT DISTINCT ledger, figure FROM v_coverage WHERE day_window IS NULL").fetchall()
    migrated_connection.rollback()
    expected = {ledger: set(f) - set(PERIOD_FIGURES)
                for ledger, f in COVERAGE_FIGURES.items()}
    assert _by_ledger(rows) == expected
