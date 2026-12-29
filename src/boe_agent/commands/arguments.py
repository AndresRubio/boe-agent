"""The dates a command receives, read before connecting.

A command that writes applies the pending migrations when it opens the database, and that cannot
be undone, so an impossible date or a reversed range stops here. Not an entry point.
"""

from datetime import date

from boe_agent.domain.calendar import range_days


def read_day(text: str, usage: str) -> date:
    """The ISO day in `text`. Raises `SystemExit` with the reason and `usage` if it is not one."""
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise SystemExit(f"{exc}\n{usage}") from exc


def read_range(since: str, until: str, usage: str) -> tuple[date, date]:
    """Both ends of the range. Raises `SystemExit` with the reason and `usage` if either is not a
    day or if they are reversed, which `range_days` decides."""
    ends = read_day(since, usage), read_day(until, usage)
    try:
        range_days(*ends)
    except ValueError as exc:
        raise SystemExit(f"{exc}\n{usage}") from exc
    return ends
