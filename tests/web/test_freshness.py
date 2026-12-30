"""The freshness line: pure, one text per state."""

from datetime import UTC, date, datetime

from boe_agent.db import runs
from boe_agent.db.runs import NoRuns, LastRun
from boe_agent.web.freshness import TOLERATED_LAG, RESULT_TEXT, line

WINTER = datetime(2026, 11, 14, 8, 12, tzinfo=UTC)  # 09:12 in Madrid (UTC+1)
SUMMER = datetime(2026, 7, 14, 8, 12, tzinfo=UTC)  # 10:12 in Madrid (UTC+2)
READ_AT = datetime(2026, 11, 15, 10, 0, tzinfo=UTC)  # two days after 2026-11-13 in Madrid


def test_there_is_a_text_for_every_outcome_the_pipeline_records():
    assert set(RESULT_TEXT) == set(runs.RESULTS)


def test_every_outcome_says_its_text():
    expected = {
        runs.UP_TO_DATE: "up to date",
        runs.INCOMPLETE: "incomplete",
        runs.FAILED: "failed",
        runs.HARD_STOP: "stopped by inconsistent data",
        runs.REJECTED: "refused",
    }
    assert RESULT_TEXT == expected
    for result, text in expected.items():
        state = LastRun(WINTER, result, date(2026, 11, 13), READ_AT)
        assert line(state) == (
            f"Last pipeline run: 2026-11-14 09:12 (Madrid time), {text}. "
            "Data up to date through 2026-11-13."
        )


def test_without_any_up_to_date_run_it_says_so():
    state = LastRun(WINTER, runs.FAILED, None, READ_AT)
    assert line(state) == (
        "Last pipeline run: 2026-11-14 09:12 (Madrid time), failed. "
        "No run has been up to date yet."
    )


def test_the_time_is_madrid_time_in_summer():
    summer = line(LastRun(SUMMER, runs.UP_TO_DATE, date(2026, 7, 13), SUMMER))
    assert "2026-07-14 10:12 (Madrid time)" in summer


def test_the_time_crosses_madrid_midnight():
    late = datetime(2026, 11, 14, 23, 30, tzinfo=UTC)
    text = line(LastRun(late, runs.UP_TO_DATE, date(2026, 11, 14), late))
    assert "2026-11-15 00:30" in text


def test_without_table_or_empty_the_copy_was_loaded_by_hand():
    expected = "This copy records no pipeline run: its data was loaded by hand."
    assert line(NoRuns(runs.NO_TABLE)) == expected
    assert line(NoRuns(runs.EMPTY)) == expected


def test_without_permission_it_says_reading_is_not_allowed():
    assert line(NoRuns(runs.NO_PERMISSION)) == (
        "This copy does not let the web read its runs."
    )


def test_at_two_days_the_line_says_nothing_about_lag():
    assert TOLERATED_LAG == 2
    state = LastRun(WINTER, runs.UP_TO_DATE, date(2026, 11, 13), READ_AT)
    assert line(state).endswith("Data up to date through 2026-11-13.")


def test_at_three_days_the_line_says_they_are_behind():
    read_at = datetime(2026, 11, 16, 10, 0, tzinfo=UTC)
    state = LastRun(WINTER, runs.UP_TO_DATE, date(2026, 11, 13), read_at)
    assert line(state).endswith(
        "Data up to date through 2026-11-13, 3 days ago: "
        "further behind than the daily run allows.")


def test_lag_is_counted_in_the_madrid_day_not_the_utc_one():
    # 23:30 UTC in winter is already the next day in Madrid: one more day of delay.
    read_at = datetime(2026, 11, 15, 23, 30, tzinfo=UTC)
    state = LastRun(WINTER, runs.UP_TO_DATE, date(2026, 11, 13), read_at)
    assert "3 days ago" in line(state)


def test_with_none_up_to_date_the_lag_does_not_change_the_sentence():
    read_at = datetime(2027, 1, 1, 10, 0, tzinfo=UTC)
    state = LastRun(WINTER, runs.FAILED, None, read_at)
    assert line(state).endswith("No run has been up to date yet.")
