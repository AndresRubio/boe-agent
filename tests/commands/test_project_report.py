"""What `python -m boe_agent.commands.project` prints, logs and returns."""

import re
from datetime import date, timedelta

import pytest

from boe_agent.commands import project
from boe_agent.commands.project import project_range, project_window
from boe_agent.db import versioned_grants, quarantine

from tests.support.connections import FakeConnection, open_without_lock
from tests.support.day_in_l0 import (
    GRANT_INSTRUMENT_ID,
    DAY_WINDOW,
    load_fixture_into_l0,
    load_instrument_taxonomy,
    seed_current,
)
from tests.support.window_plan import JANUARY, NEW_YEARS_EVE, printed_report, window_plan
from tests.support.event_log import captured


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


@pytest.mark.db
class TestCLI:
    def test_without_both_arguments_or_the_flag_it_does_nothing(self, monkeypatch):
        """Arguments are checked before connecting. Without the double of `open_for_writing`, a check
        moved after it would migrate whatever `BOE_AGENT_DSN` points at.
        """

        def do_not_connect():
            raise AssertionError("should not have connected")

        monkeypatch.setattr(project, "open_for_writing", do_not_connect)
        monkeypatch.setattr("sys.argv", ["projection", DAY_WINDOW])
        with pytest.raises(SystemExit):
            project._main()

    def test_it_exits_zero_when_no_window_fails(self, conn, monkeypatch):
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        monkeypatch.setattr(project, "open_for_writing", open_without_lock(conn))
        monkeypatch.setattr("sys.argv", ["projection", DAY_WINDOW, DAY_WINDOW])

        project._main()  # no SystemExit: the exit code is 0

        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 291

    def test_it_exits_non_zero_when_some_window_fails(self, conn, monkeypatch, capsys):
        seed_current(conn, id_=900000003, grant_date=date(2026, 9, 6), day_window="2026-09-06")
        monkeypatch.setattr(project, "open_for_writing", open_without_lock(conn))
        monkeypatch.setattr("sys.argv", ["projection", "2026-09-06", "2026-09-06"])

        with pytest.raises(SystemExit) as excinfo:
            project._main()

        assert excinfo.value.code != 0
        assert "2026-09-06" in capsys.readouterr().out

    def test_reprocess_quarantine_mode(self, conn, monkeypatch):
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))
        project_window(conn, day_window=DAY_WINDOW)
        load_instrument_taxonomy(conn)
        monkeypatch.setattr(project, "open_for_writing", open_without_lock(conn))
        monkeypatch.setattr("sys.argv", ["projection", "--reprocess-quarantine"])

        project._main()

        assert quarantine.quarantine_pending(conn) == []
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 291


def _main_with_plan(monkeypatch, plan, since: str, until: str) -> SystemExit:
    """`_main` over the window plan of `window_plan`, with no database. Returns its
    `SystemExit`.
    """
    window_plan(monkeypatch, plan)
    monkeypatch.setattr(project, "open_for_writing", lambda: FakeConnection())
    monkeypatch.setattr("sys.argv", ["projection", since, until])

    with pytest.raises(SystemExit) as excinfo:
        project._main()
    return excinfo.value


class TestReportOfAStoppedRun:
    """From the guard deciding to stop to the operator reading why.

    The range is 2025-03-01..10: two windows fail, two project 1,000 reads with 100
    quarantined, and the quota trips on 2025-03-04 at 200 of 2,000. No figure is two
    things at once, and the window that stops is not an end of the range.
    """

    SINCE = date(2025, 3, 1)
    UNTIL = date(2025, 3, 10)
    REQUESTED_WINDOWS = 10
    FAILED = ("2025-03-01", "2025-03-02")
    PROJECTED = ("2025-03-03", "2025-03-04")

    def _plan(self, day_window):
        if day_window in self.FAILED:
            return versioned_grants.EmptyBatch(f"{day_window}: L1 holds what L0 no longer brings")
        return (1000, 100)

    def _stop_run(self, monkeypatch) -> project.RangeQuarantineShareExceeded:
        window_plan(monkeypatch, self._plan)
        with pytest.raises(project.RangeQuarantineShareExceeded) as excinfo:
            # `window_plan` replaces everything that would touch the database.
            project_range(object(), self.SINCE, self.UNTIL)  # type: ignore[arg-type] # `object()` stands in for a connection that is never used
        return excinfo.value

    def test_the_message_names_the_window_where_it_stopped_not_another(self, monkeypatch):
        """It must be the last committed window, the one the operator will look at."""
        error = self._stop_run(monkeypatch)
        message = str(error)

        assert error.projected == self.PROJECTED
        assert "the run stops at '2025-03-04'" in message
        # The first projected window appears nowhere else in the message.
        assert "2025-03-03" not in message

    def test_the_attempted_tally_also_counts_the_failed_ones(self, monkeypatch):
        error = self._stop_run(monkeypatch)
        message = str(error)

        published = re.search(
            r"(\d+) window\(s\) were attempted \((\d{4}-\d\d-\d\d)\.\.(\d{4}-\d\d-\d\d)\)",
            message,
        )
        assert published is not None, message
        attempted = int(published.group(1))
        first, last = published.group(2, 3)

        assert attempted == len(error.projected) + len(error.with_failure) == 4
        assert (first, last) == ("2025-03-01", "2025-03-04")
        # No window called failed may fall outside the interval called attempted.
        for failed_window in error.with_failure:
            assert first <= failed_window <= last

    def test_the_population_name_is_checked_against_the_arithmetic(self, monkeypatch):
        """The text is written by hand, not compared with the constant: the denominator is the
        2 windows projected, not the 10 asked for or the 4 attempted.
        """
        error = self._stop_run(monkeypatch)
        message = str(error)

        # Only what was projected adds denominator.
        assert error.records_read == 2000
        assert len(error.projected) == 2
        assert len(error.projected) + len(error.with_failure) == 4  # nor what was attempted

        # And the text names it, figure included.
        assert (
            "200 of the 2000 organisation records that L0 held for the "
            "2 window(s) of the range that were projected in quarantine "
            "(10.000%)"
        ) in message

    def test_the_partial_report_travels_whole_with_the_exception(self, monkeypatch):
        """The partial summary is the only place with the written rows: compared whole."""
        error = self._stop_run(monkeypatch)

        assert error.summary == {
            "day_windows": 2,
            "records_read": 2000,
            "new": 1800,
            "unchanged": 0,
            "corrected": 0,
            "reparsed": 0,
            "displaced": 0,
            "tombstones": 0,
            "quarantined": 200,
            "reopened": 0,
            "replaced": 0,
            "failures": 2,
            "windows_with_failure": list(self.FAILED),
            "failure_reasons": {
                day_window: f"EmptyBatch: {day_window}: L1 holds what L0 no longer brings"
                for day_window in self.FAILED
            },
        }

    def test_main_prints_the_whole_partial_report_not_the_word_None(
        self, monkeypatch, capsys
    ):
        """Asserts on `day_windows` and `new`, which the per-window line does not print."""
        system_exit = _main_with_plan(
            monkeypatch, self._plan, self.SINCE.isoformat(), self.UNTIL.isoformat()
        )
        output = capsys.readouterr().out

        fragment = printed_report(output, "PARTIAL summary")
        assert fragment["day_windows"] == 2
        assert fragment["new"] == 1800
        assert fragment["records_read"] == 2000
        assert fragment["quarantined"] == 200
        assert fragment["failures"] == 2
        assert fragment["windows_with_failure"] == list(self.FAILED)
        assert system_exit.code != 0

    def test_main_does_not_label_PARTIAL_a_range_attempted_in_full(self, monkeypatch, capsys):
        """Both windows were attempted, so calling it PARTIAL would send the operator to
        resume from a window that does not exist. It still exits non-zero.
        """
        system_exit = _main_with_plan(
            monkeypatch,
            lambda day_window: (4596, 0) if day_window == "2025-01-01" else (4596, 500),
            "2025-01-01",
            "2025-01-02",
        )
        output = capsys.readouterr().out

        assert "PARTIAL" not in output
        fragment = printed_report(output, "COMPLETE summary BUT ABOVE THE QUOTA")
        assert fragment["day_windows"] == 2
        assert fragment["records_read"] == 9192
        assert fragment["quarantined"] == 500
        assert system_exit.code != 0
        assert "resuming from the first window that was not attempted" not in str(
            system_exit.code
        )

    def test_a_run_stop_is_not_downgraded_to_a_window_failure(self, monkeypatch):
        """Raised from inside the `try` that records window failures: the type keeps it
        propagating, not the position of the call.
        """

        def plan(day_window):
            return project.RangeQuarantineShareExceeded(
                f"{day_window}: raised from inside the window's try",
                records_read=1000,
                quarantined=1000,
                projected=(day_window,),
                not_attempted=(),
                with_failure=(),
            )

        window_plan(monkeypatch, plan)

        with pytest.raises(project.RangeQuarantineShareExceeded):
            project_range(object(), JANUARY, NEW_YEARS_EVE)


class TestEventLog:
    """`projection.window` per window, `projection.range` at the end, and
    `projection.window_failed` or `projection.stopped` when something goes wrong.
    """

    def test_clean_range_logs_a_window_projection_per_day_and_range_as_info(
        self, monkeypatch
    ):
        window_plan(monkeypatch, lambda _day: (291, 1))

        with captured() as events:
            project_range(object(), JANUARY, JANUARY + timedelta(days=2))

        day_windows = events.named("projection.window")
        assert [e["day_window"] for e in day_windows] == ["2025-01-01", "2025-01-02", "2025-01-03"]
        assert {e["level"] for e in day_windows} == {"INFO"}
        assert {e["source"] for e in day_windows} == {"bdns"}
        assert {(e["records_read"], e["new"], e["quarantined"]) for e in day_windows} == {(291, 290, 1)}
        assert events.named("projection.window_failed") == []

        (date_range,) = events.named("projection.range")
        assert date_range["level"] == "INFO"
        assert date_range["source"] == "bdns"
        assert (date_range["since"], date_range["until"]) == ("2025-01-01", "2025-01-03")
        assert date_range["day_windows"] == 3
        assert date_range["failures"] == 0
        assert date_range["records_read"] == 3 * 291

    @pytest.mark.db
    def test_failing_window_logs_reason_as_error_and_range_as_warning(self, conn):
        seed_current(conn, id_=900000002, grant_date=date(2026, 9, 5), day_window="2026-09-05")
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)

        with captured() as events:
            project_range(conn, date(2026, 9, 3), date(2026, 9, 5))

        assert [e["day_window"] for e in events.named("projection.window")] == ["2026-09-03", "2026-09-04"]
        (failed_window,) = events.named("projection.window_failed")
        assert failed_window["level"] == "ERROR"
        assert failed_window["source"] == "bdns"
        assert failed_window["day_window"] == "2026-09-05"
        assert failed_window["reason"] == "EmptyBatch"
        assert "error" not in failed_window

        (date_range,) = events.named("projection.range")
        assert date_range["level"] == "WARNING"
        assert date_range["failures"] == 1
        assert date_range["windows_with_failure"] == ["2026-09-05"]
        assert "failure_reasons" not in date_range

    def test_a_failed_window_message_is_cut_to_400_characters(self, monkeypatch):
        def plan(day_window):
            return versioned_grants.EmptyBatch("x" * 1000)

        window_plan(monkeypatch, plan)
        with captured() as events:
            summary = project_range(object(), JANUARY, JANUARY)

        (failed_window,) = events.named("projection.window_failed")
        assert failed_window["reason"] == "EmptyBatch"
        assert "error" not in failed_window and "x" * 50 not in str(failed_window)
        (date_range,) = events.named("projection.range")
        assert "failure_reasons" not in date_range and "x" * 50 not in str(date_range)
        # The message goes on, truncated, in the returned summary.
        message = summary["failure_reasons"][JANUARY.isoformat()]
        assert len(message) == project.ERROR_LENGTH
        assert message.endswith("x" * 100)

    def test_the_range_quarantine_share_leaves_projection_stopped_in_error(self, monkeypatch):
        window_plan(monkeypatch, lambda _day: (4596, 4573))

        with captured() as events:
            with pytest.raises(project.RangeQuarantineShareExceeded) as stopped:
                project_range(object(), JANUARY, NEW_YEARS_EVE)

        assert [e["day_window"] for e in events.named("projection.window")] == [
            "2025-01-01",
            "2025-01-02",
        ]
        (stop,) = events.named("projection.stopped")
        # The event carries no reasons; the exception's summary does.
        assert "failure_reasons" not in stop
        assert "failure_reasons" in stopped.value.summary
        assert stop["level"] == "ERROR"
        assert stop["source"] == "bdns"
        assert stop["reason"] == "RangeQuarantineShareExceeded"
        assert stop["day_window"] == "2025-01-02"
        assert stop["day_windows"] == 2
        assert stop["records_read"] == 2 * 4596
        # The run did not reach the end, so there is no range summary.
        assert events.named("projection.range") == []
