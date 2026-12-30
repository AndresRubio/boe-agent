"""`v_swept_windows` counts a day only if its L0 snapshot adds up.

`save_page` commits each page on its own, so a walk cut halfway leaves the first pages in L0. A
day `redacted_pages.coverage` refuses must not count as swept.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from boe_agent.db import redacted_pages
from boe_agent.db.redacted_pages import (
    IrreconcilableCoverage,
    coverage,
    save_page,
    read_window,
)
from boe_agent.sources import bdns
from tests.db.test_coverage_snapshot import WAYS_OF_NOT_MATCHING, _fetch

pytestmark = pytest.mark.db

SOURCE_URL = "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
CUT_SHORT = "2025-02-14"


def _save(conn, day_window: str, page: int, total: int) -> None:
    """A page of two organisations at `page_size=2`, with ids of its own."""
    base = int(day_window.replace("-", "")) * 10 + page * 2
    save_page(
        conn,
        source=redacted_pages.SOURCE_BDNS,
        endpoint=bdns.GRANTS_ENDPOINT,
        day_window=day_window,
        page_size=2,
        page=page,
        total_elements=total,
        records=[
            {"id": base, "beneficiario": "A28000000 ORG UNO", "importe": 10.5},
            {"id": base + 1, "beneficiario": "B28000001 ORG DOS", "importe": 20.0},
        ],
        discarded=0,
        source_url=SOURCE_URL,
    )


def _swept(conn, month: str) -> tuple:
    """`(numerator, denominator)` of `windows of the month swept` for `month`, which must match
    `v_swept_windows`."""
    (row,) = conn.execute(
        "SELECT numerator, denominator FROM v_coverage"
        " WHERE ledger = 'grants' AND figure = 'windows of the month swept'"
        "   AND day_window = %s",
        (month,),
    ).fetchall()
    direct = conn.execute(
        "SELECT swept_windows, days_in_month FROM v_swept_windows WHERE month = %s",
        (month,),
    ).fetchall()
    assert direct == [tuple(int(figure_value) for figure_value in row)]
    return row


@pytest.fixture
def february_with_a_cut_day(migrated_connection):
    """February 2025: 27 days of one page, and the 14th, declaring 4, with page 0 only."""
    conn = migrated_connection
    day = date(2025, 2, 1)
    while day.month == 2:
        if day.isoformat() == CUT_SHORT:
            _save(conn, CUT_SHORT, 0, total=4)
        else:
            _save(conn, day.isoformat(), 0, total=2)
        day += timedelta(days=1)
    return conn


class TestACutDay:
    def test_the_code_read_refuses(self, february_with_a_cut_day):
        """The premise: the projection refuses the cut day."""
        with pytest.raises(IrreconcilableCoverage):
            read_window(february_with_a_cut_day, day_window=CUT_SHORT)

    def test_it_does_not_count_as_a_sweep(self, february_with_a_cut_day):
        assert _swept(february_with_a_cut_day, "2025-02") == (Decimal(27), Decimal(28))

    def test_it_counts_as_soon_as_it_is_completed(self, february_with_a_cut_day):
        _save(february_with_a_cut_day, CUT_SHORT, 1, total=4)
        assert _swept(february_with_a_cut_day, "2025-02") == (Decimal(28), Decimal(28))


class TestEveryWayOfNotAddingUp:
    """The view and `redacted_pages.coverage` on the same windows: the one the code refuses does not
    count, and the control one does."""

    @pytest.fixture(params=WAYS_OF_NOT_MATCHING, ids=str)
    def with_one_not_matching(self, request, migrated_connection):
        conn = migrated_connection
        observations, _added_up = WAYS_OF_NOT_MATCHING[request.param]
        for page, records, total, instant in observations:
            _fetch(conn, "2025-03-01", instant, records=records, total=total,
                   page=page)
        _fetch(conn, "2025-03-02", "2026-09-14 10:00+00", records=2, total=2)
        return conn

    def test_only_the_control_one_counts(self, with_one_not_matching):
        with pytest.raises(IrreconcilableCoverage):
            coverage(with_one_not_matching, day_window="2025-03-01")
        assert coverage(with_one_not_matching, day_window="2025-03-02")["records"] == 2
        assert _swept(with_one_not_matching, "2025-03") == (Decimal(1), Decimal(31))
