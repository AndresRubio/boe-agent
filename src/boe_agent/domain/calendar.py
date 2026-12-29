"""The project's only calendar arithmetic: a range of days, its compression into stretches and today in Madrid.

- Contiguity is decided with `date` arithmetic, never with strings.
- A reversed range raises instead of returning an empty list, which would report that all is well.
- "Today" is the day in Madrid, not the machine's nor the database's, which runs in `Etc/UTC`."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

#: The system supplies the zone data: macOS and the base image of `deploy/Dockerfile` ship it.
MADRID_ZONE = ZoneInfo("Europe/Madrid")


def range_days(since: date, until: date) -> list[date]:
    """The days of `[since, until]`, both ends included. Raises `ValueError` on a reversed range."""
    if until < since:
        raise ValueError(
            f"the range is reversed: since={since.isoformat()} is after "
            f"until={until.isoformat()}; a sweep of zero days would "
            f"report that all is well without having looked at anything"
        )
    return [since + timedelta(days=n) for n in range((until - since).days + 1)]


def consecutive_ranges(day_windows: list[str]) -> list[tuple[str, str]]:
    """Groups sorted ISO days into contiguous stretches, the form the sweep takes back."""
    grouped: list[tuple[str, str]] = []
    for day_window in day_windows:
        present = date.fromisoformat(day_window)
        if grouped and date.fromisoformat(grouped[-1][1]) + timedelta(days=1) == present:
            grouped[-1] = (grouped[-1][0], day_window)
        else:
            grouped.append((day_window, day_window))
    return grouped


def describe(exc: BaseException) -> str:
    """The text that goes into the ledger. It carries the type because `ConnectError('')` exists."""
    return f"{type(exc).__name__}: {exc}"


def today_in_madrid(now: datetime | None = None) -> date:
    """The calendar day in Madrid at `now`, or by the clock.

    Raises `ValueError` if `now` has no time zone, or the day would depend on where the process runs. A day is not
    over until it is over there, and one queued earlier is probed half published."""
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        raise ValueError(
            f"now={now!r} has no time zone: without one the day in Madrid "
            f"is unknown"
        )
    return now.astimezone(MADRID_ZONE).date()


def yesterday_in_madrid(now: datetime | None = None) -> date:
    """The day before `today_in_madrid(now)`: the last one a window can end on."""
    return today_in_madrid(now) - timedelta(days=1)
