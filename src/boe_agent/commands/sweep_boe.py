"""The BOE sweep: collects each day of a range and leaves one row in the observations ledger
saying how it went. Projecting to L1 is `project_boe`.

A ledger is needed because in L0 "did not publish" and "was not attempted" are the same absence.
`without_5a` and `no_edition` are never merged. `UnreadableSummary` aborts the range.
Coverage is always named `COVERAGE`, never plain "complete".

`docs/ingestion.md` gives the reasons.
"""

import logging
import sys
import time
from collections.abc import Callable
from datetime import date
from typing import NamedTuple

import httpx
import psycopg

from boe_agent.commands import fetch_boe
from boe_agent.commands.arguments import read_range
from boe_agent.db import verbatim_documents as docs
from boe_agent.db import boe_observations as obs
from boe_agent.db.connection import connect_db
from boe_agent.db.writing import open_for_writing
from boe_agent.db.migrations import IncompleteSchema, require_tables
from boe_agent.domain.calendar import describe, range_days, consecutive_ranges
from boe_agent.domain.errors import IngestError
from boe_agent.sources import boe
from boe_agent.network.client import Client

#: Events `sweep.day` and `sweep.range` with `source` boe.
log = logging.getLogger("boe_agent.commands.sweep_boe")  # `__name__` is `__main__` under `python -m`

#: What a day may raise without stopping the sweep, as `sweep._DAY_FAILURES`.
_DAY_FAILURES = (IngestError, httpx.TransportError)

#: A problem of the range, not of a day: raised as it is. `NoSection5A` and `InconsistentDocument`
#: are left out, since they are outcomes of one day.
_UNRECORDED_BUGS = (boe.UnreadableSummary,)

#: The summary counter of each ledger outcome, explicit so that a new outcome fails here.
_COUNTER = {
    obs.OUTCOME_COMPLETE: "complete_days",
    obs.OUTCOME_INCOMPLETE: "incomplete",
    obs.OUTCOME_NO_5A: "no_5a",
    obs.OUTCOME_NO_EDITION: "no_edition",
    obs.OUTCOME_FAILED: "failures",
}

#: The outcomes claiming an edition was collected, which `range_completeness` checks in
#: `l0_documents`. A 404 leaves no bytes, so `no_edition` cannot be checked.
_EDITION_ASSERTING_OUTCOMES = frozenset({
    obs.OUTCOME_COMPLETE, obs.OUTCOME_INCOMPLETE, obs.OUTCOME_NO_5A,
})

#: The population of the coverage figure, with its caveat: there is no second witness of the
#: summary. Published text that a test requires.
COVERAGE = "complete against the summary the source served"

#: Why a day the ledger records as collected does not count as covered. Published text.
NO_BACKING_REASON = "are recorded as collected in the ledger and l0_documents does not back them"

#: What `--completeness` needs to read. Both: with an empty ledger `l0_documents` is never
#: queried, and a newly migrated database would pass.
COMPLETENESS_TABLES = (obs.TABLE_NAME, docs.TABLE_NAME)


class DayResult(NamedTuple):
    """What happened to a day, as the ledger records it, plus what the operator needs to see.

    `state` is what `record_observation` returned and `skipped` the notices already on disk and
    not asked again. Neither is stored."""

    day_window: str
    outcome: str
    summary_id: str | None
    declared: int | None
    stored: int | None
    error: str | None = None
    skipped: int = 0
    state: str | None = None


def _day_result(day_window: str, r: fetch_boe.Result) -> DayResult:
    """Turns a collected day's `Result` into the outcome to record. `stored` is
    `declared - len(missing)`, not `Result.stored`.

    Raises `ValueError` for a contradiction: both flags, or zero declared with neither."""
    if r.without_edition and r.without_5a:
        raise ValueError(
            f"{day_window}: the day says both no edition and no section 5A, which are "
            f"never true together: one says BOE did not publish, the other that it "
            f"published with no contracting"
        )
    if r.without_edition:
        # No figures: there was no edition to declare them.
        return DayResult(
            day_window, obs.OUTCOME_NO_EDITION, None, None, None,
            skipped=r.skipped,
        )
    if r.without_5a:
        return DayResult(
            day_window, obs.OUTCOME_NO_5A, r.summary_id, 0, 0,
            skipped=r.skipped,
        )
    if r.declared > 0:
        stored = r.declared - len(r.missing)
        outcome = (
            obs.OUTCOME_COMPLETE if not r.missing else obs.OUTCOME_INCOMPLETE
        )
        return DayResult(
            day_window, outcome, r.summary_id, r.declared, stored,
            skipped=r.skipped,
        )
    raise ValueError(
        f"{day_window}: the day declares {r.declared} notices without being without_5a or "
        f"without_edition, which is none of the outcomes {sorted(obs.OUTCOMES)}: "
        f"a declared zero is 'without_5a' with an edition and 'without_edition' "
        f"without one; this is a contradiction, not a complete day"
    )


def _observe_day(
    conn: psycopg.Connection,
    client: Client,
    day: date,
    *,
    reobserve: bool,
) -> DayResult:
    """Collects `day` and returns what to record, failures included, so that one bad day does not
    leave the rest of a month unswept. `_UNRECORDED_BUGS` go up. A failed day is rolled back.

    A `failure` carries no `summary_id`, even if the summary reached `l0_documents`."""
    day_window = day.isoformat()
    try:
        result = fetch_boe.fetch_day(
            conn, client, day, reobserve=reobserve
        )
    except _UNRECORDED_BUGS:
        # Before the clause below: `UnreadableSummary` is an `IngestError`, and would otherwise
        # be recorded as one more bad day.
        conn.rollback()
        raise
    except _DAY_FAILURES as exc:
        conn.rollback()
        return DayResult(
            day_window, obs.OUTCOME_FAILED, None, None, None,
            error=describe(exc),
        )
    return _day_result(day_window, result)


def _l0_backs(
    conn: psycopg.Connection, *, day_window: str, summary_id: str | None, stored: int
) -> bool:
    """Whether `l0_documents` backs what the ledger says of the day: the same summary, and at
    least as many notices. A comparison of counts, not of sets."""
    summaries = docs.documents_of(conn, day_window, endpoint=docs.SUMMARY_ENDPOINT)
    if summary_id is None or summary_id not in summaries:
        return False
    return len(docs.documents_of(conn, day_window)) >= stored


#: The `range_completeness` state of each ledger outcome when L0 backs it or need not.
_STATE = {
    obs.OUTCOME_COMPLETE: "complete_days",
    obs.OUTCOME_NO_5A: "no_5a",
    obs.OUTCOME_NO_EDITION: "no_edition",
    obs.OUTCOME_INCOMPLETE: "incomplete",
    obs.OUTCOME_FAILED: "failed",
}


def _state_of_day(conn: psycopg.Connection, day_window: str, observation: dict | None) -> str:
    """Which of the seven states of `range_completeness` `day_window` is in."""
    if observation is None:
        return "never_attempted"
    outcome = observation["outcome"]
    if outcome not in _STATE:  # pragma: no cover - closed set
        # A new outcome must fail here, not vanish from the breakdown.
        raise ValueError(
            f"the window {day_window!r} has the outcome {outcome!r}, which "
            f"this function cannot classify"
        )
    if outcome in _EDITION_ASSERTING_OUTCOMES and not _l0_backs(
        conn,
        day_window=day_window,
        summary_id=observation["summary_id"],
        stored=observation["stored"] or 0,
    ):
        return "unbacked"
    return _STATE[outcome]


def range_completeness(
    conn: psycopg.Connection, *, since: date, until: date
) -> dict:
    """The state of each day of `[since, until]`, without asking BOE. Seven states that partition
    the calendar.

    Raises `ValueError` for a reversed range, if the ledger disagrees with itself about the days
    never attempted, or if the states stop adding up. Reads only and closes nothing."""
    days = range_days(since, until)
    day_windows = [day.isoformat() for day in days]
    coverage = obs.range_coverage(conn, day_windows=day_windows)
    never_per_ledger = obs.days_never_attempted(conn, day_windows=day_windows)

    breakdown: dict[str, list[str]] = {
        "complete_days": [], "no_5a": [], "no_edition": [], "incomplete": [],
        "failed": [], "never_attempted": [], "unbacked": [],
    }
    for day_window in day_windows:
        breakdown[_state_of_day(conn, day_window, coverage[day_window])].append(day_window)

    never = breakdown["never_attempted"]
    if sorted(never) != sorted(never_per_ledger):
        raise ValueError(
            f"the ledger gives two answers about which days of "
            f"[{since.isoformat()}, {until.isoformat()}] were never "
            f"attempted: {len(never)} by coverage and "
            f"{len(never_per_ledger)} by days_never_attempted"
        )

    # If the states did not add up to the denominator, the figure would have a silent hole.
    requested_days = len(days)
    distributed = sum(len(days_of_state) for days_of_state in breakdown.values())
    if distributed != requested_days:
        raise ValueError(
            f"the breakdown of [{since.isoformat()}, {until.isoformat()}] "
            f"classifies {distributed} days of the {requested_days} "
            f"in the calendar: {requested_days - distributed} are missing"
        )
    pending = ("never_attempted", "incomplete", "failed", "unbacked")
    return {
        "since": since.isoformat(),
        "until": until.isoformat(),
        "requested_days": requested_days,
        "population": COVERAGE,
        **{state: len(days_of_state) for state, days_of_state in breakdown.items()},
        "incomplete_windows": breakdown["incomplete"],
        "failed_windows": breakdown["failed"],
        "unbacked_windows": breakdown["unbacked"],
        "never_attempted_ranges": consecutive_ranges(never),
        "complete": not any(breakdown[state] for state in pending),
    }


def exit_reasons(summary: dict) -> list[str]:
    """Why this sweep cannot exit 0; empty if it can. All but the first two read `completeness`,
    and each reason carries its denominator."""
    completeness = summary["completeness"]
    total = completeness["requested_days"]
    date_range = f"[{completeness['since']}, {completeness['until']}]"
    reasons: list[str] = []

    if summary["failures"]:
        reasons.append(
            f"{summary['failures']} of {summary['days']} swept days "
            f"failed: {', '.join(summary['windows_with_failure'])}"
        )
    if summary["days"] != summary["requested_days"]:
        reasons.append(
            f"the sweep covered {summary['days']} days of the "
            f"{summary['requested_days']} in the requested range"
        )
    if completeness["never_attempted"]:
        gaps = ", ".join(
            since if since == until else f"{since}..{until}"
            for since, until in completeness["never_attempted_ranges"]
        )
        reasons.append(
            f"{completeness['never_attempted']} of the {total} days of "
            f"{date_range} were never attempted: {gaps}"
        )
    if completeness["incomplete"]:
        reasons.append(
            f"{completeness['incomplete']} of the {total} days of {date_range} "
            f"are recorded as incomplete in the ledger (the summary declared notices "
            f"that are not in L0): "
            f"{', '.join(completeness['incomplete_windows'])}"
        )
    # The range's failed days, not those of `summary["failures"]`.
    if completeness["failed"]:
        reasons.append(
            f"{completeness['failed']} of the {total} days of {date_range} "
            f"are recorded as failed in the ledger: "
            f"{', '.join(completeness['failed_windows'])}"
        )
    if completeness["unbacked"]:
        reasons.append(
            f"{completeness['unbacked']} of the {total} days of "
            f"{date_range} {NO_BACKING_REASON}: "
            f"{', '.join(completeness['unbacked_windows'])}"
        )
    # A guard so that a new branch cannot exit 0 over an incomplete range.
    if not completeness["complete"] and not reasons:
        reasons.append(
            f"the range {date_range} is not {COVERAGE}: "
            f"{completeness['complete_days']} complete, {completeness['no_5a']} "
            f"without section 5A and {completeness['no_edition']} without edition of "
            f"{total}"
        )
    return reasons


def sweep_range(
    conn: psycopg.Connection,
    client: Client,
    *,
    since: date,
    until: date,
    reobserve: bool = False,
    on_complete: Callable[[DayResult], None] | None = None,
) -> dict:
    """Sweeps `[since, until]` day by day and returns the summary. Only its `completeness`
    decides the exit code. It leaves the loop when `Client.stop` is set.

    Raises `ValueError` if `conn.autocommit` is True; `UnreadableSummary` goes up. Each day
    commits or rolls back its own. `on_complete(result)` runs after each commit."""
    if conn.autocommit:
        raise ValueError(
            "sweeping needs a connection with autocommit=False: the sweep rolls "
            "back the failed day so that the next one can write its row, and "
            "with autocommit=True there is no transaction to roll back"
        )
    days = range_days(since, until)

    # Apart and typed while the loop moves them; the summary mixes types.
    counters: dict[str, int] = {
        "days": 0,
        "complete_days": 0,
        "incomplete": 0,
        "no_5a": 0,
        "no_edition": 0,
        "failures": 0,
        "skipped": 0,
    }
    windows_with_failure: list[str] = []

    for day in days:
        started = time.monotonic()
        result = _observe_day(conn, client, day, reobserve=reobserve)
        # Outside any `except`: `_observe_day` has turned every failure of the source into a
        # `DayResult`, so a failure to record it is a bug of ours.
        state = obs.record_observation(
            conn,
            day_window=result.day_window,
            outcome=result.outcome,
            summary_id=result.summary_id,
            declared=result.declared,
            stored=result.stored,
            error=result.error,
        )
        result = result._replace(state=state)

        counters["days"] += 1
        counters[_COUNTER[result.outcome]] += 1
        counters["skipped"] += result.skipped
        if result.outcome == obs.OUTCOME_FAILED:
            windows_with_failure.append(result.day_window)
        log.log(
            logging.WARNING if result.outcome in (obs.OUTCOME_FAILED,
                                                  obs.OUTCOME_INCOMPLETE)
            else logging.INFO,
            "sweep.day",
            extra={"fields": {"source": "boe", **result._asdict(),
                              "seconds": round(time.monotonic() - started, 3)}})
        if on_complete is not None:
            on_complete(result)
        # With the client stopped every remaining day would only record a `StoppedClient` row.
        # `exit_reasons` reports the days left over.
        if client.stop is not None:
            break

    # The denominator comes from the calendar, not from the loop's turns.
    summary: dict[str, object] = {**counters, "windows_with_failure": windows_with_failure}
    summary["since"] = since.isoformat()
    summary["until"] = until.isoformat()
    summary["requested_days"] = len(days)
    # Read back from the ledger and L0: a figure that checks itself checks nothing.
    completeness = range_completeness(conn, since=since, until=until)
    summary["completeness"] = completeness
    complete = bool(completeness["complete"])
    log.log(logging.INFO if complete else logging.WARNING, "sweep.range",
            extra={"fields": {"source": "boe", **summary}})
    # The completeness read leaves a transaction open.
    conn.rollback()
    return summary


def _inform(result: DayResult) -> None:
    """One line per day, after its commit, worded so that no outcome can be read as another."""
    if result.outcome == obs.OUTCOME_FAILED:
        print(f"{result.day_window}: FAILED -- {result.error}")
        return
    if result.outcome == obs.OUTCOME_NO_EDITION:
        print(f"{result.day_window}: no edition (404 observed, not assumed)")
        return
    if result.outcome == obs.OUTCOME_NO_5A:
        print(
            f"{result.day_window}: edition published without section 5A: "
            f"0 contracting notices declared"
        )
        return
    skipped = (
        f", {result.skipped} already on disk" if result.skipped else ""
    )
    print(
        f"{result.day_window}: {result.outcome} "
        f"({result.stored} of {result.declared} declared "
        f"notices{skipped})"
    )


def _report_completeness(completeness: dict) -> None:
    """The range's report, with its denominator on every line. The coverage is named `COVERAGE`
    in full."""
    total = completeness["requested_days"]
    print(
        f"completeness of [{completeness['since']}, {completeness['until']}] "
        f"-- {total} days:"
    )
    for key, name in (
        ("complete_days", f"days that are {COVERAGE}"),
        ("no_5a", "with an edition and no section 5A (0 notices declared)"),
        ("no_edition", "without edition (404 observed, not assumed)"),
        ("incomplete", "incomplete (the summary declared notices that are missing)"),
        ("failed", "failed"),
        ("unbacked", NO_BACKING_REASON),
        ("never_attempted", "NEVER ATTEMPTED (no row in the ledger)"),
    ):
        print(f"  {completeness[key]:>6} of {total}  {name}")
    for since, until in completeness["never_attempted_ranges"]:
        print(f"  never attempted: {since} .. {until}")
    print(f"  {COVERAGE}: {completeness['complete']}")


USAGE = (
    "usage: python -m boe_agent.commands.sweep_boe YYYY-MM-DD YYYY-MM-DD\n"
    "       python -m boe_agent.commands.sweep_boe --re-observe "
    "YYYY-MM-DD YYYY-MM-DD\n"
    "       python -m boe_agent.commands.sweep_boe --completeness "
    "YYYY-MM-DD YYYY-MM-DD\n"
    "  (--re-observe asks BOE again for the notices already"
    " on disk; --completeness sweeps nothing, applies no"
    " migrations and makes no request;"
    " export BOE_AGENT_DSN: there is no default, and the"
    " development database listens on 5433)"
)


def _main() -> None:
    """Entry point against `BOE_AGENT_DSN`: sweeps a range of BOE days, or with `--completeness`
    reports it read-only. The sweep takes the run lock (exit 3 if held) and applies the pending
    migrations.

    Flags are compared whole: a mistyped one shows the usage instead of being ignored."""
    completeness_mode = len(sys.argv) == 4 and sys.argv[1] == "--completeness"
    reobserve = len(sys.argv) == 4 and sys.argv[1] == "--re-observe"
    if not (completeness_mode or reobserve) and len(sys.argv) != 3:
        raise SystemExit(USAGE)
    since, until = read_range(sys.argv[-2], sys.argv[-1], USAGE)

    conn = connect_db() if completeness_mode else open_for_writing()
    try:
        if completeness_mode:
            # Checked, not applied.
            try:
                require_tables(conn, COMPLETENESS_TABLES)
            except IncompleteSchema as missing:
                raise SystemExit(str(missing)) from missing
            completeness = range_completeness(conn, since=since, until=until)
            conn.rollback()
            _report_completeness(completeness)
            reasons = exit_reasons(
                {
                    "days": completeness["requested_days"],
                    "requested_days": completeness["requested_days"],
                    "failures": 0,
                    "windows_with_failure": [],
                    "completeness": completeness,
                }
            )
        else:
            # `open_for_writing` took the run lock and applied the pending migrations.
            with Client() as client:
                summary = sweep_range(
                    conn, client, since=since, until=until,
                    reobserve=reobserve, on_complete=_inform,
                )
            print({c: v for c, v in summary.items() if c != "completeness"})
            _report_completeness(summary["completeness"])
            reasons = exit_reasons(summary)
    finally:
        conn.close()

    if reasons:
        raise SystemExit("; ".join(reasons))


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("sweep_boe", _main, usage=USAGE, arguments=sys.argv[1:])
