"""The daily count ledger (`daily_counts`): the constraints behind its invariants and the module around them.

Where the claim is "a guard exists", the test shows the guard refusing."""

import re
from datetime import datetime, timezone

import psycopg
import pytest

from boe_agent.db import counts
from boe_agent.db.counts import (
    ACTION_FAILED,
    ACTION_INGESTED,
    ACTION_REPAGINATED,
    ACTION_UNCHANGED,
    ACTION_EMPTY,
    InconsistentObservation,
    record_observation,
    ObservedTotal,
    totals_since,
    last_observation,
    range_breakdown,
    windows_unverified_since,
)
from boe_agent.db.redacted_pages import SOURCE_BDNS
from boe_agent.domain.errors import IngestError
from boe_agent.sources import bdns
from tests.support.catalog import not_null_columns_of, constraints_and_indexes_of

ENDPOINT = bdns.GRANTS_ENDPOINT


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _rows(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT source, endpoint, day_window, observed_at, total_elements, "
            "error, error_action, action FROM daily_counts "
            "ORDER BY day_window, observed_at, id"
        )
        columns = [d.name for d in cur.description]
        return [dict(zip(columns, row, strict=True)) for row in cur.fetchall()]


@pytest.mark.db
class TestRecordObservation:
    def test_it_records_a_count_with_its_action(self, conn):
        record_observation(
            conn, day_window="2026-09-03", action=ACTION_INGESTED, total_elements=291
        )
        conn.commit()

        (row,) = _rows(conn)
        assert row["source"] == SOURCE_BDNS
        assert row["endpoint"] == ENDPOINT
        assert row["day_window"] == "2026-09-03"
        assert row["total_elements"] == 291
        assert row["error"] is None
        assert row["error_action"] is None
        assert row["action"] == ACTION_INGESTED
        assert row["observed_at"] is not None

    def test_it_records_a_probe_failure_without_count(self, conn):
        """A failed probe leaves a trace and never becomes a count."""
        record_observation(
            conn, day_window="2026-09-03", action=ACTION_FAILED, error="timeout"
        )
        conn.commit()

        (row,) = _rows(conn)
        assert row["total_elements"] is None
        assert row["error"] == "timeout"
        assert row["error_action"] is None
        assert row["action"] == ACTION_FAILED

    def test_it_records_a_repagination_failure_keeping_the_probe_count(
        self, conn
    ):
        """`error_action` is a column apart so that the count the probe got is not lost."""
        record_observation(
            conn,
            day_window="2026-09-03",
            action=ACTION_FAILED,
            total_elements=600,
            error_action="IrreconcilableCoverage after a repagination",
        )
        conn.commit()

        (row,) = _rows(conn)
        assert row["total_elements"] == 600
        assert row["error"] is None
        assert row["error_action"] == "IrreconcilableCoverage after a repagination"
        assert row["action"] == ACTION_FAILED

    def test_it_records_a_day_confirmed_empty(self, conn):
        """The only place where a day the source declares empty is recorded."""
        record_observation(
            conn,
            day_window="2026-09-03",
            action=ACTION_EMPTY,
            error="bdns.EmptyWindow: totalElements=0",
        )
        conn.commit()

        (row,) = _rows(conn)
        assert row["total_elements"] is None
        assert row["error"] == "bdns.EmptyWindow: totalElements=0"
        assert row["action"] == ACTION_EMPTY

    def test_it_accepts_explicit_source_and_endpoint(self, conn):
        record_observation(
            conn,
            day_window="2026-09-03",
            action=ACTION_INGESTED,
            total_elements=1,
            source="other_source",
            endpoint="other/endpoint",
        )
        conn.commit()

        (row,) = _rows(conn)
        assert row["source"] == "other_source"
        assert row["endpoint"] == "other/endpoint"

    def test_count_and_error_at_once_is_refused(self, conn):
        """The caller decides whether the probe failed, so the violation stays raw."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            record_observation(
                conn,
                day_window="2026-09-03",
                action=ACTION_FAILED,
                total_elements=5,
                error="something",
            )
        assert not isinstance(excinfo.value, IngestError)
        conn.rollback()
        assert _rows(conn) == []

    def test_neither_count_nor_error_is_refused(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            record_observation(conn, day_window="2026-09-03", action=ACTION_UNCHANGED)
        assert not isinstance(excinfo.value, IngestError)
        conn.rollback()
        assert _rows(conn) == []

    @pytest.mark.parametrize("total_elements", [0, -1])
    def test_a_total_elements_below_one_is_refused(self, conn, total_elements):
        with pytest.raises(InconsistentObservation):
            record_observation(
                conn, day_window="2026-09-03", action=ACTION_INGESTED, total_elements=total_elements
            )
        conn.rollback()
        assert _rows(conn) == []

    def test_the_database_rejects_a_zero_without_the_module(self, conn):
        """A direct INSERT, so that an `if` in Python cannot stand in for the CHECK."""
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO daily_counts "
                "(source, endpoint, day_window, total_elements, action) "
                "VALUES ('bdns', 'x', '2026-09-03', 0, 'ingested')"
            )
        conn.rollback()
        assert _rows(conn) == []

    def test_an_action_outside_the_closed_set_is_refused(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            record_observation(
                conn, day_window="2026-09-03", action="bogus", total_elements=5
            )
        assert not isinstance(excinfo.value, IngestError)
        conn.rollback()
        assert _rows(conn) == []

    def test_the_valid_action_check_accepts_exactly_ACTIONS(self, conn):
        """`ACTIONS` and the SQL CHECK are two lists of one closed set."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'daily_counts_action_valid'"
            )
            (definition,) = cur.fetchone()
        assert set(re.findall(r"'([^']+)'", definition)) == set(counts.ACTIONS)

    def test_two_observations_at_the_same_instant_violate_the_grain(self, conn):
        instant = datetime(2026, 9, 3, 12, 0, 0, tzinfo=timezone.utc)
        record_observation(
            conn,
            day_window="2026-09-03",
            action=ACTION_INGESTED,
            total_elements=1,
            observed_at=instant,
        )
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            record_observation(
                conn,
                day_window="2026-09-03",
                action=ACTION_REPAGINATED,
                total_elements=2,
                observed_at=instant,
            )
        assert not isinstance(excinfo.value, IngestError)
        conn.rollback()
        (row,) = _rows(conn)
        assert row["total_elements"] == 1

    def test_autocommit_true_is_refused(self, conn):
        conn.rollback()
        conn.autocommit = True
        try:
            with pytest.raises(ValueError):
                record_observation(
                    conn,
                    day_window="2026-09-03",
                    action=ACTION_INGESTED,
                    total_elements=1,
                )
        finally:
            conn.autocommit = False

    def test_after_a_rejection_a_rollback_is_needed_before_writing_on(
        self, conn
    ):
        """The module does no `rollback()`: that is the caller's."""
        with pytest.raises(InconsistentObservation):
            record_observation(
                conn, day_window="2026-09-03", action=ACTION_INGESTED, total_elements=0
            )

        with pytest.raises(psycopg.errors.InFailedSqlTransaction):
            record_observation(
                conn, day_window="2026-09-03", action=ACTION_FAILED, error="invalid count"
            )
        conn.rollback()

        record_observation(
            conn, day_window="2026-09-03", action=ACTION_FAILED, error="invalid count"
        )
        conn.commit()

        (row,) = _rows(conn)
        assert row["action"] == ACTION_FAILED
        assert row["error"] == "invalid count"

    def test_every_check_constraint_of_the_table_is_classified(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = to_regclass('daily_counts') AND contype = 'c'"
            )
            in_the_table = {row[0] for row in cur.fetchall()}

        classified = counts._SOURCE_CHECKS | counts._CHECKS_OF_THIS_CODE

        assert in_the_table, "the table should have CHECK constraints"
        assert in_the_table == classified, (
            "CHECK constraints unclassified (or classified and gone): "
            f"{in_the_table ^ classified}"
        )
        assert not (counts._SOURCE_CHECKS & counts._CHECKS_OF_THIS_CODE)


@pytest.mark.db
class TestCoherentAction:
    """`daily_counts_action_coherent`: each of the five actions, refused where it must not go in.

    The CHECK has three arms and the `ELSE` covers the three success actions, so a sixth action would
    pass as a success. The migration is frozen: whoever adds one adds its arm in a new migration."""

    def _constraint_of(self, excinfo) -> str:
        return excinfo.value.diag.constraint_name

    @pytest.mark.parametrize(
        "action, values",
        [
            pytest.param(ACTION_INGESTED, {"error": "should not be here"}, id="ingested with error"),
            pytest.param(ACTION_UNCHANGED, {"error": "something"}, id="unchanged with error"),
            pytest.param(
                ACTION_REPAGINATED,
                {"total_elements": 10, "error_action": "should not be here"},
                id="repaginated with action error",
            ),
            # By the count xor error CHECK it cannot carry a count either, so the row says nothing.
            pytest.param(ACTION_EMPTY, {}, id="empty without error"),
            pytest.param(
                ACTION_EMPTY,
                {"error": "confirmed empty", "error_action": "should not be here"},
                id="empty with action error",
            ),
            pytest.param(ACTION_FAILED, {"total_elements": 99}, id="failure without diagnosis"),
        ],
    )
    def test_an_incoherent_action_is_refused(self, conn, action, values):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            record_observation(conn, day_window="2026-09-03", action=action, **values)
        assert excinfo.value.diag.constraint_name == "daily_counts_action_coherent"
        conn.rollback()


@pytest.mark.db
class TestWindowIsIso:
    @pytest.mark.parametrize("day_window", ["not a date", "01/02/2026", "", "2026-9-3"])
    def test_a_malformed_window_is_refused(self, conn, day_window):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            record_observation(
                conn, day_window=day_window, action=ACTION_INGESTED, total_elements=1
            )
        assert excinfo.value.diag.constraint_name == "daily_counts_window_is_iso"
        assert not isinstance(excinfo.value, IngestError)
        conn.rollback()


@pytest.mark.db
class TestNonEmptyErrors:
    @pytest.mark.parametrize(
        "values, constraint",
        [
            ({"error": ""}, "daily_counts_error_not_empty"),
            ({"total_elements": 10, "error_action": ""}, "daily_counts_error_action_not_empty"),
        ],
    )
    def test_an_empty_error_is_refused(self, conn, values, constraint):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            record_observation(conn, day_window="2026-09-03", action=ACTION_FAILED, **values)
        assert excinfo.value.diag.constraint_name == constraint
        conn.rollback()


@pytest.mark.db
class TestLastObservation:
    def test_no_observation_returns_none(self, conn):
        """A window never seen has to differ from one seen and unchanged."""
        assert last_observation(conn, day_window="2026-09-03") is None

    def test_it_returns_the_most_recent(self, conn):
        record_observation(
            conn,
            day_window="2026-09-03",
            action=ACTION_INGESTED,
            total_elements=291,
            observed_at=datetime(2026, 9, 3, 8, 0, tzinfo=timezone.utc),
        )
        conn.commit()
        record_observation(
            conn,
            day_window="2026-09-03",
            action=ACTION_REPAGINATED,
            total_elements=300,
            observed_at=datetime(2026, 9, 3, 20, 0, tzinfo=timezone.utc),
        )
        conn.commit()

        last = last_observation(conn, day_window="2026-09-03")
        assert last["action"] == ACTION_REPAGINATED
        assert last["total_elements"] == 300

    def test_it_tells_ingested_from_unchanged(self, conn):
        record_observation(
            conn, day_window="2026-09-03", action=ACTION_INGESTED, total_elements=291
        )
        conn.commit()
        assert last_observation(conn, day_window="2026-09-03")["action"] == ACTION_INGESTED

        # No explicit `observed_at`: after the commit, `now()` is later than the first one.
        record_observation(
            conn, day_window="2026-09-03", action=ACTION_UNCHANGED, total_elements=291
        )
        conn.commit()
        assert (
            last_observation(conn, day_window="2026-09-03")["action"] == ACTION_UNCHANGED
        )

    def test_it_does_not_mix_windows_endpoints_or_sources(self, conn):
        record_observation(
            conn, day_window="2026-09-03", action=ACTION_INGESTED, total_elements=1
        )
        conn.commit()

        assert last_observation(conn, day_window="2026-09-04") is None
        assert (
            last_observation(conn, day_window="2026-09-03", endpoint="other/endpoint")
            is None
        )
        assert (
            last_observation(conn, day_window="2026-09-03", source="other_source") is None
        )

    def test_the_observation_is_dated_at_the_instant_it_is_made(self, conn):
        """Bounded by the database's clock: the column is NOT NULL, so "not None" would prove nothing."""
        (before,) = conn.execute("SELECT now()").fetchone()
        record_observation(
            conn, day_window="2026-09-03", action=ACTION_INGESTED, total_elements=291
        )
        conn.commit()

        row = last_observation(conn, day_window="2026-09-03")
        # Both statements run in one transaction, so `now()` is the same.
        assert row["observed_at"] == before


@pytest.mark.db
class TestTotalsSince:
    """What the ledger saw of a window after an instant, raw."""

    DAY_WINDOW = "2026-09-03"

    def _t(self, hour: int) -> datetime:
        return datetime(2026, 9, 4, hour, 0, tzinfo=timezone.utc)

    def test_it_returns_later_ones_in_order_with_a_failure_as_none(
        self, conn
    ):
        record_observation(
            conn, day_window=self.DAY_WINDOW, action=ACTION_INGESTED,
            total_elements=10, observed_at=self._t(1),
        )
        # Written out of order: the order is that of `observed_at`.
        record_observation(
            conn, day_window=self.DAY_WINDOW, action=ACTION_UNCHANGED,
            total_elements=1, observed_at=self._t(9),
        )
        record_observation(
            conn, day_window=self.DAY_WINDOW, action=ACTION_FAILED,
            error="WAF", observed_at=self._t(5),
        )
        conn.commit()

        assert totals_since(conn, day_window=self.DAY_WINDOW, since=self._t(1)) == [
            ObservedTotal(self._t(5), None, ACTION_FAILED),
            ObservedTotal(self._t(9), 1, ACTION_UNCHANGED),
        ]

    def test_a_row_exactly_at_since_is_not_included(self, conn):
        record_observation(
            conn, day_window=self.DAY_WINDOW, action=ACTION_INGESTED,
            total_elements=10, observed_at=self._t(1),
        )
        conn.commit()

        assert totals_since(conn, day_window=self.DAY_WINDOW, since=self._t(1)) == []

    def test_it_does_not_return_those_of_another_window(self, conn):
        record_observation(
            conn, day_window="2026-09-04", action=ACTION_UNCHANGED,
            total_elements=7, observed_at=self._t(9),
        )
        conn.commit()

        assert totals_since(conn, day_window=self.DAY_WINDOW, since=self._t(1)) == []


@pytest.mark.db
class TestWindowsUnverifiedSince:
    def test_a_never_seen_window_does_not_appear(self, conn):
        """The function only knows what is in the ledger."""
        assert (
            windows_unverified_since(conn, before_of=datetime.now(timezone.utc))
            == []
        )

    def test_a_window_checked_long_ago_appears(self, conn):
        record_observation(
            conn,
            day_window="2026-01-01",
            action=ACTION_UNCHANGED,
            total_elements=10,
            observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        conn.commit()

        cutoff = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert windows_unverified_since(conn, before_of=cutoff) == ["2026-01-01"]

    def test_a_window_checked_after_the_cutoff_does_not_appear(self, conn):
        record_observation(
            conn,
            day_window="2026-06-15",
            action=ACTION_UNCHANGED,
            total_elements=10,
            observed_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
        )
        conn.commit()

        cutoff = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert windows_unverified_since(conn, before_of=cutoff) == []

    def test_it_uses_the_most_recent_observation_of_each_window(self, conn):
        record_observation(
            conn,
            day_window="2026-01-01",
            action=ACTION_INGESTED,
            total_elements=5,
            observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        conn.commit()
        record_observation(
            conn,
            day_window="2026-01-01",
            action=ACTION_UNCHANGED,
            total_elements=5,
            observed_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
        )
        conn.commit()

        cutoff = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert windows_unverified_since(conn, before_of=cutoff) == []

    def test_it_does_not_mix_sources_or_endpoints(self, conn):
        record_observation(
            conn,
            day_window="2026-01-01",
            action=ACTION_UNCHANGED,
            total_elements=5,
            observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            source="other_source",
        )
        conn.commit()

        cutoff = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert windows_unverified_since(conn, before_of=cutoff) == []
        assert windows_unverified_since(
            conn, before_of=cutoff, source="other_source"
        ) == ["2026-01-01"]

        # Same window and source, another endpoint.
        assert windows_unverified_since(
            conn, before_of=cutoff, source="other_source", endpoint="other/endpoint"
        ) == []

    def test_a_recent_failure_does_not_count_as_verification(self, conn):
        """Or the day that most needs another look would stop being swept."""
        record_observation(
            conn,
            day_window="2026-01-01",
            action=ACTION_UNCHANGED,
            total_elements=500,
            observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        conn.commit()
        record_observation(
            conn,
            day_window="2026-01-01",
            action=ACTION_FAILED,
            error="timeout",
            observed_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
        )
        conn.commit()

        cutoff = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert windows_unverified_since(conn, before_of=cutoff) == ["2026-01-01"]

    def test_a_window_only_seen_with_failures_always_appears(self, conn):
        """`max(...) FILTER (...)` over no verifying row is NULL, which a plain comparison would drop."""
        record_observation(
            conn,
            day_window="2026-05-05",
            action=ACTION_FAILED,
            error="timeout",
            observed_at=datetime(2026, 6, 20, tzinfo=timezone.utc),
        )
        conn.commit()

        cutoff = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert windows_unverified_since(conn, before_of=cutoff) == ["2026-05-05"]

    def test_a_confirmed_empty_day_counts_as_verification(self, conn):
        """Otherwise it would be probed again for ever."""
        record_observation(
            conn,
            day_window="2026-01-01",
            action=ACTION_EMPTY,
            error="confirmed empty",
            observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        conn.commit()

        cutoff = datetime(2025, 1, 1, tzinfo=timezone.utc)
        assert windows_unverified_since(conn, before_of=cutoff) == []


@pytest.mark.db
class TestConstraintCompleteness:
    """Constraints of every kind and unique indexes, since the CHECK list above sees only CHECKs."""

    def test_daily_counts_has_exactly_the_expected_constraints_indexes(
        self, conn
    ):
        assert constraints_and_indexes_of(conn, "daily_counts") == {
            "daily_counts_pkey",
            "daily_counts_grain",
            "daily_counts_window_is_iso",
            "daily_counts_count_xor_error",
            "daily_counts_total_elements_positive",
            "daily_counts_action_valid",
            "daily_counts_action_coherent",
            "daily_counts_error_not_empty",
            "daily_counts_error_action_not_empty",
        }


@pytest.mark.db
class TestNotNullColumns:
    """`total_elements`, `error` and `error_action` are nullable on purpose."""

    def test_daily_counts_has_exactly_the_expected_not_null_columns(self, conn):
        assert not_null_columns_of(conn, "daily_counts") == {
            "id",
            "source",
            "endpoint",
            "day_window",
            "observed_at",
            "action",
        }


@pytest.mark.db
class TestRangeBreakdown:
    """The result is anchored on the calendar passed in, not on the rows found: a day without a row has to
    appear, with `None`."""

    def test_a_window_without_any_row_gives_none(self, conn):
        record_observation(
            conn, day_window="2025-03-02", action=ACTION_INGESTED, total_elements=7
        )
        conn.commit()

        breakdown = range_breakdown(
            conn, day_windows=["2025-03-01", "2025-03-02", "2025-03-03"]
        )

        assert breakdown == {
            "2025-03-01": None,
            "2025-03-02": ACTION_INGESTED,
            "2025-03-03": None,
        }

    def test_a_calendar_without_rows_gives_none_for_every_day(self, conn):
        """Ten days never tried, not an empty breakdown."""
        day_windows = [f"2025-05-{day:02d}" for day in range(1, 11)]

        breakdown = range_breakdown(conn, day_windows=day_windows)

        assert list(breakdown) == day_windows
        assert set(breakdown.values()) == {None}

    def test_each_of_the_five_actions_reaches_the_breakdown(self, conn):
        record_observation(
            conn, day_window="2025-06-01", action=ACTION_INGESTED, total_elements=3
        )
        record_observation(
            conn, day_window="2025-06-02", action=ACTION_REPAGINATED, total_elements=4
        )
        record_observation(
            conn, day_window="2025-06-03", action=ACTION_UNCHANGED, total_elements=5
        )
        record_observation(
            conn,
            day_window="2025-06-04",
            action=ACTION_EMPTY,
            error="the source declares 0 records",
        )
        record_observation(
            conn, day_window="2025-06-05", action=ACTION_FAILED, error="the network failed"
        )
        conn.commit()

        breakdown = range_breakdown(
            conn, day_windows=[f"2025-06-{day:02d}" for day in range(1, 7)]
        )

        assert breakdown == {
            "2025-06-01": ACTION_INGESTED,
            "2025-06-02": ACTION_REPAGINATED,
            "2025-06-03": ACTION_UNCHANGED,
            "2025-06-04": ACTION_EMPTY,
            "2025-06-05": ACTION_FAILED,
            "2025-06-06": None,
        }

    def test_it_returns_the_most_recent_observation_of_each_window(self, conn):
        before = datetime(2026, 1, 1, tzinfo=timezone.utc)
        after = datetime(2026, 2, 1, tzinfo=timezone.utc)
        record_observation(
            conn,
            day_window="2025-07-04",
            action=ACTION_FAILED,
            error="the network failed",
            observed_at=before,
        )
        record_observation(
            conn,
            day_window="2025-07-04",
            action=ACTION_INGESTED,
            total_elements=9,
            observed_at=after,
        )
        conn.commit()

        assert range_breakdown(conn, day_windows=["2025-07-04"]) == {
            "2025-07-04": ACTION_INGESTED
        }

    def test_a_ledger_day_outside_the_calendar_is_left_out(self, conn):
        record_observation(
            conn, day_window="2025-08-15", action=ACTION_INGESTED, total_elements=2
        )
        conn.commit()

        assert range_breakdown(conn, day_windows=["2025-08-14"]) == {
            "2025-08-14": None
        }

    def test_it_does_not_mix_sources_or_endpoints(self, conn):
        record_observation(
            conn,
            day_window="2025-09-09",
            action=ACTION_INGESTED,
            total_elements=2,
            endpoint="/other",
        )
        conn.commit()

        assert range_breakdown(conn, day_windows=["2025-09-09"]) == {
            "2025-09-09": None
        }
        assert range_breakdown(
            conn, day_windows=["2025-09-09"], endpoint="/other"
        ) == {"2025-09-09": ACTION_INGESTED}

    def test_an_empty_calendar_is_refused(self, conn):
        """A breakdown of no days would report success."""
        with pytest.raises(ValueError):
            range_breakdown(conn, day_windows=[])
