"""The calendar arithmetic of the domain: explicit ranges and grouping days into them. No database, no network."""

from datetime import date, datetime, timezone

import pytest

from boe_agent.domain.calendar import (
    yesterday_in_madrid,
    describe,
    range_days,
    today_in_madrid,
    consecutive_ranges,
)


class TestDaysOfTheRange:
    def test_a_single_day_is_one_day(self):
        """Both ends are included, so `[d, d]` is `[d]`."""
        assert range_days(date(2025, 1, 31), date(2025, 1, 31)) == [date(2025, 1, 31)]

    def test_it_crosses_the_month_end_by_date_arithmetic(self):
        assert range_days(date(2024, 2, 28), date(2024, 3, 1)) == [
            date(2024, 2, 28),
            date(2024, 2, 29),
            date(2024, 3, 1),
        ]

    def test_an_inverted_range_raises_instead_of_returning_empty(self):
        """Walking zero days would report "0 days, 0 failures" over a range nobody looked at."""
        with pytest.raises(ValueError, match="reversed"):
            range_days(date(2025, 2, 2), date(2025, 1, 30))


class TestConsecutiveRanges:
    def test_it_groups_the_contiguous_and_cuts_at_the_gap(self):
        assert consecutive_ranges(
            ["2025-01-31", "2025-02-01", "2025-02-03"]
        ) == [("2025-01-31", "2025-02-01"), ("2025-02-03", "2025-02-03")]

    def test_without_days_there_are_none(self):
        assert consecutive_ranges([]) == []


class TestDescribe:
    def test_it_carries_the_type_besides_the_message(self):
        """An exception can have no message, and a ledger row with only `''` decides nothing."""
        assert describe(ValueError("")) == "ValueError: "
        assert describe(KeyError("k")) == "KeyError: 'k'"


def _utc(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


class TestTodayInMadrid:
    """A day is not over until it is over in Madrid, and the database runs in `Etc/UTC`."""

    def test_23_30_utc_in_november_is_already_the_next_day_in_madrid(self):
        assert today_in_madrid(_utc(2026, 11, 11, 23, 30)) == date(2026, 11, 12)

    def test_in_summer_the_day_changes_at_22_utc(self):
        assert today_in_madrid(_utc(2026, 7, 1, 21, 59)) == date(2026, 7, 1)
        assert today_in_madrid(_utc(2026, 7, 1, 22, 0)) == date(2026, 7, 2)

    def test_a_now_without_a_timezone_is_refused(self):
        """`astimezone` would read a naive value in the machine's local time."""
        with pytest.raises(ValueError, match="time zone"):
            today_in_madrid(datetime(2026, 11, 11, 23, 30))

    def test_without_now_it_reads_the_clock(self):
        assert type(today_in_madrid()) is date


class TestYesterdayInMadrid:
    def test_it_is_the_day_before_that_of_madrid_and_not_that_of_utc(self):
        """At 23:30 UTC on 11 November it is already the 12th in Madrid, so yesterday is the 11th."""
        assert yesterday_in_madrid(_utc(2026, 11, 11, 23, 30)) == date(2026, 11, 11)
