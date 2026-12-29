"""The day sweep of BDNS: probes each day, compares it with what L0 holds and re-paginates only
what changed. It commits once per day and does not decide what is valid data.

The baseline of "did this day change?" is `redacted_pages.coverage()`, never a ledger count. A 0
from the probe is never a count: it is `empty` or `failure`. A day never attempted has no row, so
the exit code is decided over the range and not over the loop. `--completeness` is read-only.
The sweep guarantees the number of records of each window, not their content.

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

from boe_agent.commands.arguments import read_range
from boe_agent.commands.ingest_day import ingest_day
from boe_agent.db import counts, shrinkages, redacted_pages
from boe_agent.db.connection import connect_db
from boe_agent.db.writing import open_for_writing
from boe_agent.db.migrations import IncompleteSchema, require_tables
from boe_agent.domain.calendar import describe, range_days, consecutive_ranges
from boe_agent.domain.errors import IngestError
from boe_agent.sources import bdns
from boe_agent.network.client import Client, InvalidResponse

#: Events `sweep.day` and `sweep.range`: what the ledger records, plus each day's seconds.
log = logging.getLogger("boe_agent.commands.sweep")  # `__name__` is `__main__` under `python -m`

#: What a day may raise without stopping the sweep. A transport error is not an `IngestError`
#: and has to be named, or a network cut would leave the rest of the range unswept.
_DAY_FAILURES = (IngestError, httpx.TransportError)

#: `IngestError`s that mean a bug of ours (the scope filter not applied, or L0 returning other
#: bytes than it hashed). They are caught first and raised as they are.
_UNRECORDED_BUGS = (
    redacted_pages.NaturalPersonInL0,
    redacted_pages.AlteredContent,
)

#: The summary counter of each ledger `action`, explicit so that a new action fails here.
_COUNTER = {
    counts.ACTION_INGESTED: "ingested",
    counts.ACTION_REPAGINATED: "repaginated",
    counts.ACTION_UNCHANGED: "unchanged",
    counts.ACTION_EMPTY: "empty",
    counts.ACTION_FAILED: "failures",
}


class DayResult(NamedTuple):
    """What happened to a day, as the ledger records it.

    `error` is why the probe gave no number. `error_action` is why what followed a successful
    probe failed; its count is recorded anyway. The text has to tell a timeout, which is retried,
    from a day that still does not match after one pass."""

    day_window: str
    action: str
    total_elements: int | None
    error: str | None = None
    error_action: str | None = None


def _probe(client: Client, day: date) -> int:
    """The count the source declares for `day`. One request.

    Raises `bdns.EmptyWindow` on a 0, which L0 cannot represent and which looks the same as a
    silent failure of this API, and `InvalidResponse` on a negative."""
    total = bdns.count_day(client, day)
    if total == 0:
        raise bdns.EmptyWindow(
            f"the source declares 0 records for the window "
            f"{day.isoformat()}: an empty result is an error, "
            f"not a datum, and a 0 is never stored as a count"
        )
    if total < 0:
        raise InvalidResponse(
            f"the source declares {total} records for the window "
            f"{day.isoformat()}: that is not a count"
        )
    return total


def _has_observations(conn: psycopg.Connection, *, day_window: str) -> bool:
    """Whether L0 has any observation of `day_window`, matching or not.

    It decides between `ingested` and `repaginated`, and whether a declared 0 is a fact or a
    contradiction."""
    return redacted_pages.has_observations(
        conn,
        day_window=day_window,
        source=redacted_pages.SOURCE_BDNS,
        endpoint=bdns.GRANTS_ENDPOINT,
    )


def _accepted_zero(conn: psycopg.Connection, *, day_window: str) -> bool:
    """Whether a person accepted that `day_window` is empty and that still holds (see
    `db/shrinkages.py`). Only then does a 0 stop contradicting L0, which keeps the old day."""
    acceptance = shrinkages.current_acceptance(conn, day_window=day_window)
    return acceptance is not None and acceptance.total_elements == 0


def _sweep_day(
    conn: psycopg.Connection, client: Client, day: date, *, page_size: int
) -> DayResult:
    """Probes `day`, compares it with L0, re-paginates it once if needed and returns what to
    record, failures included.

    `_UNRECORDED_BUGS` go up. Transaction: rolls back that of a failed day."""
    day_window = day.isoformat()

    try:
        declared = _probe(client, day)
    except bdns.EmptyWindow as exc:
        # A zero means two opposite things. On a window L0 never saw it is a fact (`empty`). If
        # L0 holds records it contradicts them: `failure`, until a person accepts that the day is
        # empty. Never re-paginated: that could only raise `EmptyWindow` again.
        if _has_observations(conn, day_window=day_window) and not _accepted_zero(
            conn, day_window=day_window
        ):
            return DayResult(
                day_window, counts.ACTION_FAILED, None, error=describe(exc)
            )
        return DayResult(day_window, counts.ACTION_EMPTY, None, error=describe(exc))
    except _DAY_FAILURES as exc:
        # The probe is one request and a comparison, so it cannot raise `_UNRECORDED_BUGS`.
        return DayResult(day_window, counts.ACTION_FAILED, None, error=describe(exc))

    try:
        return _resolve_day(conn, client, day, declared, page_size=page_size)
    except _UNRECORDED_BUGS:
        # Before the clause below: only the order separates "record it" from "this is ours".
        raise
    except _DAY_FAILURES as exc:
        # `coverage` may have left the transaction open, or aborted: without this the failure
        # could not be recorded.
        conn.rollback()
        return DayResult(
            day_window,
            counts.ACTION_FAILED,
            declared,
            error_action=describe(exc),
        )


def _resolve_day(
    conn: psycopg.Connection,
    client: Client,
    day: date,
    declared: int,
    *,
    page_size: int,
) -> DayResult:
    """Compares `declared` with what L0 holds and acts. `_sweep_day` records what it raises."""
    day_window = day.isoformat()
    try:
        stored = redacted_pages.coverage(conn, day_window=day_window)
    except redacted_pages.IrreconcilableCoverage:
        # The connection is used again after this: a database failure would leave the
        # transaction aborted. Nothing of this day has been written yet.
        conn.rollback()
        stored = None

    if stored is not None and stored["total_elements"] == declared:
        return DayResult(day_window, counts.ACTION_UNCHANGED, declared, None)

    action = (
        counts.ACTION_REPAGINATED
        if _has_observations(conn, day_window=day_window)
        else counts.ACTION_INGESTED
    )
    summary = ingest_day(conn, client, day, page_size=page_size)
    # If this raises, the day is recorded as failed: one re-pagination and still no coverage.
    redacted_pages.coverage(conn, day_window=day_window)
    return DayResult(day_window, action, summary["total_elements"], None)


#: The ledger actions that claim the day was fetched; `range_completeness` checks them in L0.
_COVERAGE_ASSERTING_ACTIONS = frozenset(
    {counts.ACTION_INGESTED, counts.ACTION_REPAGINATED, counts.ACTION_UNCHANGED}
)

#: What `range_completeness` needs to read. Both: with an empty ledger L0 is not touched, and
#: asking only for the ledger would pass a new database that then fails once it has data.
COMPLETENESS_TABLES = (counts.TABLE_NAME, redacted_pages.TABLE_NAME)


def range_completeness(
    conn: psycopg.Connection,
    *,
    since: date,
    until: date,
    source: str = redacted_pages.SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> dict:
    """The state of each day of `[since, until]`: `covered`, `empty`, `failed`,
    `never_attempted` or `unbacked`, which add up to `requested_days`.

    Raises `ValueError` if they stop adding up. Transaction: the caller's, left open."""
    days = range_days(since, until)
    day_windows = [day.isoformat() for day in days]
    breakdown = counts.range_breakdown(
        conn, day_windows=day_windows, source=source, endpoint=endpoint
    )

    covered: list[str] = []
    empty: list[str] = []
    failed: list[str] = []
    never: list[str] = []
    unbacked: list[str] = []

    for day_window in day_windows:
        action = breakdown[day_window]
        if action is None:
            never.append(day_window)
        elif action == counts.ACTION_EMPTY:
            empty.append(day_window)
        elif action == counts.ACTION_FAILED:
            failed.append(day_window)
        elif action in _COVERAGE_ASSERTING_ACTIONS:
            try:
                redacted_pages.coverage(
                    conn, day_window=day_window, source=source, endpoint=endpoint
                )
            except redacted_pages.IrreconcilableCoverage:
                unbacked.append(day_window)
            else:
                covered.append(day_window)
        else:  # pragma: no cover - the set of actions is closed
            # A new action must fail here, or the five states would stop adding up.
            raise ValueError(
                f"the window {day_window!r} has the action {action!r}, which "
                f"this function cannot classify"
            )

    # Apart and typed: the result mixes types and the check below only adds integers.
    figure_values: dict[str, int] = {
        "requested_days": len(days),
        "covered": len(covered),
        "empty": len(empty),
        "failed": len(failed),
        "never_attempted": len(never),
        "unbacked": len(unbacked),
    }
    result = {
        "since": since.isoformat(),
        "until": until.isoformat(),
        **figure_values,
        "failed_windows": failed,
        "unbacked_windows": unbacked,
        "never_attempted_ranges": consecutive_ranges(never),
        "complete": not (never or failed or unbacked),
    }

    # If the five states did not add up to the denominator, the figure would have a silent hole.
    distributed = (
        figure_values["covered"]
        + figure_values["empty"]
        + figure_values["failed"]
        + figure_values["never_attempted"]
        + figure_values["unbacked"]
    )
    if distributed != figure_values["requested_days"]:
        raise ValueError(
            f"the breakdown of [{since.isoformat()}, {until.isoformat()}] "
            f"classifies {distributed} days of the {figure_values['requested_days']} "
            f"in the calendar: {figure_values['requested_days'] - distributed} are missing"
        )
    return result


#: Published text, apart so that a test can require it: no other reason says it.
NO_BACKING_REASON = "are recorded as fetched in the ledger and L0 does not back them"


def exit_reasons(summary: dict) -> list[str]:
    """Why this sweep cannot exit 0; empty if it can. Each reason carries its denominator."""
    completeness = summary["completeness"]
    reasons: list[str] = []

    if summary["failures"]:
        reasons.append(
            f"{summary['failures']} of {summary['days']} days failed: "
            f"{', '.join(summary['windows_with_failure'])}"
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
            f"{completeness['never_attempted']} of the "
            f"{completeness['requested_days']} days of "
            f"[{completeness['since']}, {completeness['until']}] were never "
            f"attempted: {gaps}"
        )
    # These include the ones an earlier run left failed, not only this run's.
    if completeness["failed"]:
        reasons.append(
            f"{completeness['failed']} of the "
            f"{completeness['requested_days']} days of "
            f"[{completeness['since']}, {completeness['until']}] are recorded as "
            f"failed in the ledger: "
            f"{', '.join(completeness['failed_windows'])}"
        )
    if completeness["unbacked"]:
        reasons.append(
            f"{completeness['unbacked']} of the "
            f"{completeness['requested_days']} days "
            f"{NO_BACKING_REASON}: "
            f"{', '.join(completeness['unbacked_windows'])}"
        )
    # A guard so that a new branch cannot exit 0 over an incomplete range.
    if not completeness["complete"] and not reasons:
        reasons.append(
            f"the range [{completeness['since']}, {completeness['until']}] is not "
            f"complete: {completeness['covered']} covered and "
            f"{completeness['empty']} empty of {completeness['requested_days']}"
        )
    return reasons


def sweep_range(
    conn: psycopg.Connection,
    client: Client,
    *,
    since: date,
    until: date,
    page_size: int = redacted_pages.DEFAULT_PAGE_SIZE,
    on_complete: Callable[[DayResult], None] | None = None,
) -> dict:
    """Sweeps `[since, until]` day by day and returns the summary. Only its `completeness`
    decides the exit code. It leaves the loop when `Client.stop` is set.

    Raises `ValueError` unless `autocommit` is False and no transaction is in progress.
    Transaction: commits once per day. `on_complete(result)` runs after each commit."""
    if conn.autocommit:
        raise ValueError(
            "sweeping needs a connection with autocommit=False: the sweep "
            "commits once per day, and with autocommit=True there is no "
            "transaction to control"
        )
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise ValueError(
            "sweeping needs a connection with no transaction in progress: it "
            "commits once per day and rolls back the failed one, so it would "
            "commit or discard the caller's pending work"
        )
    days = range_days(since, until)

    # Apart and typed while the loop moves them; the summary mixes types.
    counters: dict[str, int] = {
        "days": 0,
        "ingested": 0,
        "repaginated": 0,
        "unchanged": 0,
        "empty": 0,
        "failures": 0,
    }
    windows_with_failure: list[str] = []

    for day in days:
        started = time.monotonic()
        result = _sweep_day(conn, client, day, page_size=page_size)
        # Outside any `except`: `_sweep_day` has turned every failure of the source into a
        # `DayResult`, so a failure to record it is a bug of ours.
        counts.record_observation(
            conn,
            day_window=result.day_window,
            action=result.action,
            total_elements=result.total_elements,
            error=result.error,
            error_action=result.error_action,
        )
        conn.commit()

        counters["days"] += 1
        counters[_COUNTER[result.action]] += 1
        if result.action == counts.ACTION_FAILED:
            windows_with_failure.append(result.day_window)
        # After the commit: what is reported is already durable.
        log.log(
            logging.WARNING if result.action == counts.ACTION_FAILED else logging.INFO,
            "sweep.day",
            extra={"fields": {"source": "bdns", **result._asdict(),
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
    # WARNING if the range is incomplete, which is what makes the exit non-zero.
    complete = bool(completeness["complete"])
    log.log(logging.INFO if complete else logging.WARNING, "sweep.range",
            extra={"fields": {"source": "bdns", **summary}})
    # The completeness read leaves a transaction open.
    conn.rollback()
    return summary


def _inform(result: DayResult) -> None:
    """One line per day, after its commit: its count, or why it has none."""
    reason = result.error_action or result.error
    if result.action == counts.ACTION_FAILED:
        count_value = (
            "" if result.total_elements is None
            else f" (the probe declared {result.total_elements})"
        )
        print(f"{result.day_window}: FAILED{count_value} -- {reason}")
    elif result.action == counts.ACTION_EMPTY:
        print(f"{result.day_window}: empty -- {reason}")
    else:
        print(
            f"{result.day_window}: {result.action} "
            f"({result.total_elements} records)"
        )


def _report_completeness(completeness: dict) -> None:
    """The range's report, with its denominator on every line."""
    total = completeness["requested_days"]
    print(
        f"completeness of [{completeness['since']}, {completeness['until']}] "
        f"-- {total} days:"
    )
    for key, name in (
        ("covered", "covered (L0 backs them)"),
        ("empty", "empty, confirmed by the source"),
        ("failed", "failed"),
        ("unbacked", "fetched per the ledger, not backed by L0"),
        ("never_attempted", "NEVER ATTEMPTED (no row in the ledger)"),
    ):
        print(f"  {completeness[key]:>6} of {total}  {name}")
    for since, until in completeness["never_attempted_ranges"]:
        print(f"  never attempted: {since} .. {until}")
    print(f"  complete: {completeness['complete']}")


USAGE = (
    "usage: python -m boe_agent.commands.sweep YYYY-MM-DD YYYY-MM-DD\n"
    "       python -m boe_agent.commands.sweep --completeness "
    "YYYY-MM-DD YYYY-MM-DD"
)


def _main() -> None:
    """Entry point against `BOE_AGENT_DSN`: sweeps a range of days, or with `--completeness`
    reports it read-only, with no request to BDNS and no migration.

    The sweep takes the run lock (exit 3 if held) and applies the pending migrations. It exits
    non-zero if a day failed or the range stayed incomplete."""
    completeness_mode = len(sys.argv) == 4 and sys.argv[1] == "--completeness"
    if not completeness_mode and len(sys.argv) != 3:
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
                    conn, client, since=since, until=until, on_complete=_inform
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

    event_log.run_command("sweep", _main, usage=USAGE, arguments=sys.argv[1:])
