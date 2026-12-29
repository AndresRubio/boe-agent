"""`v_coverage` reads the same L0 snapshot as `redacted_pages`.

The snapshot (`v_l0_snapshot`) cuts where the day ends and requires its pages to declare one total
and add up to it. A day that lost a page reads as reflected. A window whose snapshot does not add
up counts in `L0 windows not reflected in L1` even if L1 has as many records, and
`redacted_pages.coverage` refuses it.
"""

from __future__ import annotations

import pytest

from boe_agent.db import redacted_pages
from boe_agent.db.redacted_pages import IrreconcilableCoverage, coverage
from boe_agent.commands.ingest_day import ingest_day
from boe_agent.commands.project import project_window
from tests.support import grants_server
from tests.db.test_coverage_period import REFLECTION_FIGURE
from tests.db.test_views import _seed_grants, _seed_fetch
from tests.sources.test_bdns import client_with
from tests.support.day_in_l0 import load_instrument_taxonomy

pytestmark = pytest.mark.db

DAY_WINDOW = grants_server.DAY.isoformat()


def _row(conn, figure: str, day_window: str | None) -> tuple | None:
    """`(numerator, denominator)` of the grants row of `figure`, or `None` if it has none."""
    rows = conn.execute(
        "SELECT numerator, denominator FROM v_coverage"
        " WHERE ledger = 'grants' AND figure = %s AND day_window IS NOT DISTINCT FROM %s",
        (figure, day_window),
    ).fetchall()
    assert len(rows) <= 1, rows
    return rows[0] if rows else None


class TestDayThatLostAPage:
    """600 records at `page_size=200` (three pages) shrink to 380 (two). The old page 2 stays in L0
    declaring 600 and the code no longer reads it. L1 is projected once, after the shrinkage, so no
    tombstone guard takes part."""

    @pytest.fixture
    def shrunk(self, migrated_connection):
        conn = migrated_connection
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)
        with client_with(grants_server.server(
                grants_server.day_records()[:380])) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=DAY_WINDOW)
        return conn

    def test_the_old_page_stays_in_l0_and_the_code_does_not_read_it(self, shrunk):
        """The premise: without page 2 the tests below prove nothing."""
        old = shrunk.execute(
            "SELECT total_elements FROM l0_pages WHERE day_window = %s AND page = 2",
            (DAY_WINDOW,)).fetchall()
        assert old == [(grants_server.TOTAL,)]
        assert coverage(shrunk, day_window=DAY_WINDOW)["pages"] == 2

    def test_it_counts_as_reflected(self, shrunk):
        assert _row(shrunk, REFLECTION_FIGURE, None) == (0, 1)

    def test_its_discards_are_those_of_the_code_coverage(self, shrunk):
        expected = coverage(shrunk, day_window=DAY_WINDOW)
        assert expected["received"] == 380
        assert _row(shrunk, "L0 discards", DAY_WINDOW) == (
            expected["discarded"], expected["received"])
        # The global row is that of this one window.
        assert _row(shrunk, "L0 discards", None) == (
            expected["discarded"], expected["received"])


def _fetch(conn, day_window: str, fetched_at: str, *, records: int, total: int,
           page: int = 0, page_size: int = 2) -> None:
    _seed_fetch(conn, day_window, fetched_at=fetched_at, records=records,
                discarded=0, total_elements=total, page=page,
                page_size=page_size)


def _in_l1(conn, day_window: str, count: int, *, first_id: int) -> None:
    """`count` current grants in `day_window`, ids from `first_id`: comparing counts only, the
    window looks reflected."""
    _seed_grants(conn, [
        {"id": first_id + i, "grant_code": f"R{first_id + i}", "grant_date": day_window}
        for i in range(count)])


#: Each way of not adding up, at `page_size=2`: its observations `(page, records, total declared,
#: instant)` and what the snapshot adds up to. L1 gets that many grants, so without checking the
#: snapshot the window would look reflected.
WAYS_OF_NOT_MATCHING = {
    # Two totals in the snapshot, with the sum right: old page 1 declares 5, new page 0 declares 4.
    "two totals": ([(1, 2, 5, "2026-09-14 10:00+00"), (0, 2, 4, "2026-09-14 11:00+00")], 4),
    # An interrupted walk: one total, a short sum.
    "short sum": ([(0, 2, 4, "2026-09-14 10:00+00")], 2),
    # The newest observation, page 1, starts at record 2 of a day declaring 2.
    "page past its end": (
        [(0, 2, 2, "2026-09-14 10:00+00"), (1, 1, 2, "2026-09-14 11:00+00")], 2),
    # A day of 4 shrinks to 2 and grows back to 4 with a walk cut after page 0: page 1 predates
    # the shrinkage, so without looking at the last change of total it would add up.
    "page older than the last change of total": (
        [(0, 2, 4, "2026-09-14 10:00+00"), (1, 2, 4, "2026-09-14 10:00+00"),
         (0, 2, 2, "2026-09-14 11:00+00"), (0, 2, 4, "2026-09-14 12:00+00")], 4),
}


class TestAWindowThatDoesNotMatch:
    """L0 cannot say how many records the window has, so it counts as unreflected even if L1 holds as
    many as its snapshot adds up to. The code's `coverage` refuses in the same cases."""

    @pytest.fixture(params=WAYS_OF_NOT_MATCHING, ids=str)
    def with_one_not_matching(self, request, migrated_connection):
        """The window that does not add up and a control one that does, both mirrored in L1."""
        conn = migrated_connection
        observations, added_up = WAYS_OF_NOT_MATCHING[request.param]
        for page, records, total, instant in observations:
            _fetch(conn, "2025-03-01", instant, records=records, total=total,
                   page=page)
        _in_l1(conn, "2025-03-01", added_up, first_id=910_000)
        # The control: one page, 2 of 2.
        _fetch(conn, "2025-03-02", "2026-09-14 10:00+00", records=2, total=2)
        _in_l1(conn, "2025-03-02", 2, first_id=920_000)
        return conn

    def test_it_counts_in_the_numerator(self, with_one_not_matching):
        assert _row(with_one_not_matching, REFLECTION_FIGURE, None) == (1, 2)

    def test_the_code_coverage_refuses(self, with_one_not_matching):
        with pytest.raises(IrreconcilableCoverage):
            coverage(with_one_not_matching, day_window="2025-03-01")
        assert coverage(with_one_not_matching, day_window="2025-03-02")["records"] == 2

    def test_the_control_one_gives_the_same_discards_as_the_code(self, with_one_not_matching):
        expected = coverage(with_one_not_matching, day_window="2025-03-02")
        assert _row(with_one_not_matching, "L0 discards", "2025-03-02") == (
            expected["discarded"], expected["received"])


class TestDayReturningToTheOldTotal:
    """The control of "page older than the last change of total": page 1 is observed again after the
    shrinkage, so the day adds up and the rule must not deny it."""

    @pytest.fixture
    def full_walk(self, migrated_connection):
        conn = migrated_connection
        for page, records, total, instant in (
            (0, 2, 4, "2026-09-14 10:00+00"), (1, 2, 4, "2026-09-14 10:00+00"),
            (0, 2, 2, "2026-09-14 11:00+00"), (0, 2, 4, "2026-09-14 12:00+00"),
            (1, 2, 4, "2026-09-14 12:30+00"),
        ):
            _fetch(conn, "2025-03-01", instant, records=records, total=total,
                   page=page)
        _in_l1(conn, "2025-03-01", 4, first_id=910_000)
        return conn

    def test_it_matches_and_does_not_count_in_the_numerator(self, full_walk):
        assert coverage(full_walk, day_window="2025-03-01")["received"] == 4
        assert _row(full_walk, REFLECTION_FIGURE, None) == (0, 1)


class TestAnEmptySnapshot:
    """The only observation is page 1 of a day declaring 2 at `page_size=2`: past its end, so the
    snapshot has no pages. The window counts and gets no discards row of its own."""

    @pytest.fixture
    def is_empty(self, migrated_connection):
        conn = migrated_connection
        _fetch(conn, "2025-03-01", "2026-09-14 10:00+00", records=1, total=2, page=1)
        return conn

    def test_it_counts_in_numerator_and_denominator(self, is_empty):
        assert _row(is_empty, REFLECTION_FIGURE, None) == (1, 1)

    def test_it_has_no_discards_row_of_its_own(self, is_empty):
        with_window = is_empty.execute(
            "SELECT day_window, numerator FROM v_coverage"
            " WHERE figure = 'L0 discards' AND day_window IS NOT NULL").fetchall()
        assert with_window == []

    def test_it_adds_nothing_to_the_global_discards(self, is_empty):
        assert _row(is_empty, "L0 discards", None) == (0, 0)

    def test_the_code_coverage_refuses(self, is_empty):
        with pytest.raises(IrreconcilableCoverage, match="past its own end"):
            redacted_pages.coverage(is_empty, day_window="2025-03-01")
