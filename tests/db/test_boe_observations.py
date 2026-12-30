"""The BOE observation ledger: append only, and the unchanged path emits no SQL.

It answers what `l0_documents` cannot: which days of a range were ever tried. A day without edition
answers 404 and leaves nothing in L0."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import psycopg
import pytest

from boe_agent.db import boe_observations as obs

pytestmark = pytest.mark.db

#: The measured month, January 2025: 31 days, 4 Sundays, 27 publication days.
JANUARY = [(date(2025, 1, 1) + timedelta(days=n)).isoformat() for n in range(31)]
SUNDAYS = ["2025-01-05", "2025-01-12", "2025-01-19", "2025-01-26"]
NO_5A = ["2025-01-01", "2025-01-06", "2025-01-07"]


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _complete(conn, day_window="2025-01-08", **changes):
    arguments = {
        "day_window": day_window,
        "outcome": obs.OUTCOME_COMPLETE,
        "summary_id": "BOE-S-2025-7",
        "declared": 42,
        "stored": 42,
    }
    arguments.update(changes)
    return obs.record_observation(conn, **arguments)


class TestRecordAnObservation:
    # `"new"` is asserted after a rejection, in `test_after_the_rejection_the_connection_keeps_serving`.

    def test_what_is_recorded_comes_back_whole(self, conn):
        _complete(conn)
        o = obs.last_observation(conn, day_window="2025-01-08")
        assert (o["outcome"], o["summary_id"], o["declared"], o["stored"],
                o["error"]) == ("complete", "BOE-S-2025-7", 42, 42, None)

    def test_a_never_observed_day_is_none(self, conn):
        assert obs.last_observation(conn, day_window="2025-01-08") is None

    def test_the_day_without_edition_is_recorded_without_figures(self, conn):
        """It declares no zero: there was no edition to declare anything."""
        obs.record_observation(
            conn, day_window="2025-01-05", outcome=obs.OUTCOME_NO_EDITION
        )
        o = obs.last_observation(conn, day_window="2025-01-05")
        assert (o["outcome"], o["declared"], o["stored"],
                o["summary_id"]) == ("no_edition", None, None, None)

    def test_the_day_without_5a_declares_zero_and_is_not_the_same(self, conn):
        """An edition that declared zero contract notices is a different fact from no edition. It is checked by
        behaviour, since the CHECK does carry a `declared > 0` for other outcomes."""
        obs.record_observation(
            conn, day_window="2025-01-07", outcome=obs.OUTCOME_NO_5A,
            summary_id="BOE-S-2025-6", declared=0, stored=0,
        )
        o = obs.last_observation(conn, day_window="2025-01-07")
        assert (o["outcome"], o["declared"]) == ("no_5a", 0)

    def test_an_incomplete_day_keeps_both_figures(self, conn):
        """A partial day has to show as partial."""
        _complete(conn, outcome=obs.OUTCOME_INCOMPLETE, stored=41)
        o = obs.last_observation(conn, day_window="2025-01-08")
        assert (o["declared"], o["stored"]) == (42, 41)


class TestRerun:
    def test_the_same_observation_writes_nothing(self, conn):
        """`observed_at` does not move either: nothing was looked at again."""
        _complete(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT observed_at FROM boe_observations")
            before = cur.fetchone()[0]
        assert _complete(conn) == "unchanged"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(observed_at) FROM boe_observations")
            n, after = cur.fetchone()
        assert (n, after) == (1, before)

    def test_the_same_observation_does_not_leave_the_read_open(self, conn):
        _complete(conn)
        assert _complete(conn) == "unchanged"
        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE

    def test_the_same_observation_with_another_instant_does_not_write_either(self, conn):
        """The instant is not part of what is observed, or each sweep would add a row per unchanged day."""
        _complete(conn)
        assert _complete(
            conn, observed_at=datetime(2026, 9, 18, tzinfo=timezone.utc)
        ) == "unchanged"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM boe_observations")
            assert cur.fetchone()[0] == 1

    def test_a_different_outcome_adds_an_observation(self, conn):
        _complete(conn, outcome=obs.OUTCOME_INCOMPLETE, stored=41)
        assert _complete(conn) == "changed"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM boe_observations")
            assert cur.fetchone()[0] == 2

    def test_the_old_observation_is_kept_intact(self, conn):
        """Completing a day does not erase that it was incomplete."""
        _complete(conn, outcome=obs.OUTCOME_INCOMPLETE, stored=41)
        _complete(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT outcome, stored FROM boe_observations ORDER BY id"
            )
            assert cur.fetchall() == [("incomplete", 41), ("complete", 42)]

    def test_a_different_figure_with_the_same_outcome_also_writes(self, conn):
        """The outcome alone is not the observation: a worsening would be lost."""
        _complete(conn, outcome=obs.OUTCOME_INCOMPLETE, stored=41)
        assert _complete(
            conn, outcome=obs.OUTCOME_INCOMPLETE, stored=20
        ) == "changed"

    def test_a_failure_with_another_diagnosis_writes(self, conn):
        obs.record_observation(
            conn, day_window="2025-01-08", outcome=obs.OUTCOME_FAILED,
            error="TransportError",
        )
        assert obs.record_observation(
            conn, day_window="2025-01-08", outcome=obs.OUTCOME_FAILED,
            error="UnreadableSummary",
        ) == "changed"


class TestTheRangeCoverage:
    def test_the_calendar_rules_over_an_empty_ledger(self, conn):
        """31 days in, 31 out: no rows for an empty ledger would read as nothing to report."""
        coverage = obs.range_coverage(conn, day_windows=JANUARY)
        assert len(coverage) == 31
        assert list(coverage) == JANUARY
        assert all(v is None for v in coverage.values())

    def test_an_empty_calendar_is_refused(self, conn):
        """A coverage of no days would report success."""
        with pytest.raises(ValueError):
            obs.range_coverage(conn, day_windows=[])

    def test_it_returns_the_last_observation_of_each_day(self, conn):
        _complete(conn, outcome=obs.OUTCOME_INCOMPLETE, stored=41)
        _complete(conn)
        coverage = obs.range_coverage(conn, day_windows=JANUARY)
        assert coverage["2025-01-08"]["outcome"] == "complete"

    def test_days_outside_the_calendar_do_not_come_out(self, conn):
        _complete(conn, day_window="2025-02-03", summary_id="BOE-S-2025-29")
        assert "2025-02-03" not in obs.range_coverage(conn, day_windows=JANUARY)

    def test_the_measured_month_breaks_down_as_measured(self, conn):
        """January 2025: 4 Sundays without edition, 3 days without 5A and 24 complete ones."""
        for day_window in JANUARY:
            if day_window in SUNDAYS:
                obs.record_observation(
                    conn, day_window=day_window, outcome=obs.OUTCOME_NO_EDITION)
            elif day_window in NO_5A:
                obs.record_observation(
                    conn, day_window=day_window, outcome=obs.OUTCOME_NO_5A,
                    summary_id="BOE-S-2025-1", declared=0, stored=0)
            else:
                _complete(conn, day_window=day_window, summary_id="BOE-S-2025-7")

        coverage = obs.range_coverage(conn, day_windows=JANUARY)
        breakdown = {}
        for o in coverage.values():
            breakdown[o["outcome"]] = breakdown.get(o["outcome"], 0) + 1
        assert breakdown == {"no_edition": 4, "no_5a": 3, "complete": 24}
        assert obs.days_never_attempted(conn, day_windows=JANUARY) == []


class TestWhichDaysWereNeverAttempted:
    def test_over_an_empty_ledger_it_is_all_of_them(self, conn):
        assert obs.days_never_attempted(conn, day_windows=JANUARY) == JANUARY

    def test_a_recorded_sunday_stops_being_never_attempted(self, conn):
        obs.record_observation(
            conn, day_window="2025-01-05", outcome=obs.OUTCOME_NO_EDITION)
        missing = obs.days_never_attempted(conn, day_windows=JANUARY)
        assert "2025-01-05" not in missing
        assert len(missing) == 30

    def test_a_day_that_failed_still_counts_as_attempted(self, conn):
        """"Never looked at" and "looked at and failed" are different reports for the operator."""
        obs.record_observation(
            conn, day_window="2025-01-08", outcome=obs.OUTCOME_FAILED,
            error="TransportError")
        assert "2025-01-08" not in obs.days_never_attempted(conn, day_windows=JANUARY)

    def test_the_order_is_that_of_the_calendar(self, conn):
        _complete(conn)
        assert obs.days_never_attempted(conn, day_windows=JANUARY) == [
            v for v in JANUARY if v != "2025-01-08"
        ]

    def test_an_empty_calendar_is_refused(self, conn):
        with pytest.raises(ValueError):
            obs.days_never_attempted(conn, day_windows=[])


class TestWhatTheSourceCanBreak:
    @pytest.mark.parametrize("summary_id", ["BOE-S-2024-7", "BOE-B-2025-7"])
    def test_a_summary_the_table_refuses_is_an_incoherent_observation(self, conn, summary_id):
        """The summary declares the id, so this is an anomaly of the source and an `IngestError`."""
        with pytest.raises(obs.InconsistentObservation):
            _complete(conn, summary_id=summary_id)

    def test_an_invented_outcome_is_not_disguised_as_an_anomaly(self, conn):
        """Our code picks the outcome, so the violation stays raw and out of `IngestError`."""
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _complete(conn, outcome="empty")
        assert not isinstance(exc.value, obs.InconsistentObservation)

    def test_a_malformed_window_is_not_disguised_as_an_anomaly(self, conn):
        """On a `no_edition` day: with a `summary_id` the year CHECK, first by name, would fire instead."""
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            obs.record_observation(
                conn, day_window="08/01/2025", outcome=obs.OUTCOME_NO_EDITION)
        assert not isinstance(exc.value, obs.InconsistentObservation)
        assert exc.value.diag.constraint_name == "boe_observations_window_is_iso_date"

    def test_after_the_rejection_the_connection_keeps_serving(self, conn):
        """This module does the rollback, so the sweep can write the next day. `counts` does not."""
        with pytest.raises(obs.InconsistentObservation):
            _complete(conn, summary_id="BOE-S-2024-7")
        assert _complete(conn) == "new"
