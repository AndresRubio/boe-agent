"""The freshness line of `/` and `/coverage`.

Pure: it takes what `db.runs.last_run` read and returns the text. It judges one thing,
whether the data is further behind than the daily run leaves it (`TOLERATED_LAG`).
"""

from boe_agent.db import runs
from boe_agent.domain.calendar import MADRID_ZONE, today_in_madrid

RESULT_TEXT = {
    runs.UP_TO_DATE: "up to date",
    runs.INCOMPLETE: "incomplete",
    runs.FAILED: "failed",
    runs.HARD_STOP: "stopped by inconsistent data",
    runs.REJECTED: "refused",
}

# Days of delay that are not flagged. After the 09:00 run the data reaches yesterday and
# before it the day before, so more than two days means the daily run stopped arriving.
TOLERATED_LAG = 2

_BY_HAND = "This copy records no pipeline run: its data was loaded by hand."
_NO_PERMISSION = "This copy does not let the web read its runs."


def line(state: runs.LastRun | runs.NoRuns) -> str:
    """The text of the freshness line for what the copy shows of its runs."""
    if isinstance(state, runs.NoRuns):
        return _NO_PERMISSION if state.reason == runs.NO_PERMISSION else _BY_HAND
    finished = state.finished_at.astimezone(MADRID_ZONE).strftime("%Y-%m-%d %H:%M")
    if state.up_to_date_until is None:
        detail = "No run has been up to date yet."
    else:
        # The Madrid day of `read_at`, the database's clock: the one that wrote the row.
        days = (today_in_madrid(state.read_at) - state.up_to_date_until).days
        until = state.up_to_date_until.isoformat()
        if days > TOLERATED_LAG:
            detail = (f"Data up to date through {until}, {days} days ago: "
                      "further behind than the daily run allows.")
        else:
            detail = f"Data up to date through {until}."
    return (f"Last pipeline run: {finished} (Madrid time), "
            f"{RESULT_TEXT[state.result]}. {detail}")
