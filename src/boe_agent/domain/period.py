"""The period of whole months that the `metrics` and `coverage` reports take.

It lives here because `metrics` imports `coverage`, which therefore cannot import from `metrics`.
`first` and `last` are day 1 of the two months, both included; the database reads `since <= date < until`.
The settings `v_period` reads come from the dates, never from what someone typed."""

import re
from collections.abc import Sequence
from datetime import date
from typing import NamedTuple

#: The two settings `v_period` reads: first day of the first month and first day after the last. Tied to the
#: SQL by `tests/db/test_coverage_text.py`.
SINCE_SETTING = "boe.period_since"
UNTIL_SETTING = "boe.period_until"

#: Four ASCII digits, a hyphen and 01 to 12. `[0-9]` and not `\d`, which matches other scripts.
_MONTH = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")

#: The two ledgers are dated by different events, which is stated and not corrected.
DATES_LINE = (
    "dates: a grant counts in the month of its award day, and a contract in the month"
    " of the day the BOE published its notice (two different events)"
)


class InvalidPeriod(ValueError):
    """The arguments are not a period; the message says why."""


class Period(NamedTuple):
    """Whole months: `first` and `last` are day 1 of the two requested months."""

    first: date
    last: date

    @property
    def since(self) -> date:
        """First day of the period."""
        return self.first

    @property
    def until(self) -> date:
        """First day outside the period. Raises `ValueError` after December 9999."""
        return _next_month(self.last)

    def months(self) -> list[str]:
        """The months of the period as `YYYY-MM`, in order."""
        months, month = [], self.first
        while month <= self.last:
            # Padded by hand: glibc `strftime` writes year 1 as `1`, macOS as `0001`, and CI runs on Linux.
            months.append(f"{month.year:04d}-{month.month:02d}")
            month = _next_month(month)
        return months

    def adjustments(self) -> dict[str, str]:
        """The two settings of `v_period`."""
        return {SINCE_SETTING: self.since.isoformat(), UNTIL_SETTING: self.until.isoformat()}

    def caption(self) -> str:
        """`2025-02 (1 month requested)` or `2025-01..2025-03 (3 months requested)`."""
        months = self.months()
        if len(months) == 1:
            return f"{months[0]} (1 month requested)"
        return f"{months[0]}..{months[-1]} ({len(months)} months requested)"


def _next_month(month: date) -> date:
    return date(month.year + 1, 1, 1) if month.month == 12 else date(month.year, month.month + 1, 1)


def _read_month(text: str) -> date:
    if not _MONTH.fullmatch(text):
        raise InvalidPeriod(f"{text!r} is not a YYYY-MM month (01 to 12)")
    try:
        return date(int(text[:4]), int(text[5:]), 1)
    except ValueError as exc:  # year 0000
        raise InvalidPeriod(f"{text!r} is not a YYYY-MM month (01 to 12)") from exc


def read_period(arguments: Sequence[str]) -> Period | None:
    """`None` without arguments, one month with one, the range with two, both included.

    Raises `InvalidPeriod` on a misspelt month, the first after the second or more than two. Months are whole because
    every coverage figure with a period is monthly or daily, and a cut month would make them partial in silence."""
    if len(arguments) > 2:
        raise InvalidPeriod(f"at most two months, and {len(arguments)} arguments arrived")
    if not arguments:
        return None
    first = _read_month(arguments[0])
    last = _read_month(arguments[-1])
    if first > last:
        raise InvalidPeriod(f"{arguments[0]} is after {arguments[-1]}")
    try:
        _next_month(last)
    except ValueError as exc:  # December 9999: there is no next month
        raise InvalidPeriod(f"{arguments[-1]} has no next month") from exc
    return Period(first, last)
