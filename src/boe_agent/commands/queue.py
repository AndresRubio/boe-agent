"""The driver of the work queue: it queues days, sweeps them one at a time with their source's
sweep, re-arms done ones, reopens `dead_letter` and shows a calendar.

A day is `done` only when its sweep's `exit_reasons` are empty, and every claimed day ends in a
recorded state. `close_orphans` belongs to the holder of the run lock. `state` applies no
migration. `enqueue`, `resweep` and `reopen` refuse a range that ends today or later in Madrid.
No figure is printed without its denominator.

`docs/ingestion.md` gives the reasons.
"""

import logging
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import httpx
import psycopg
from psycopg import sql

# `coverage` gives the format of a `v_coverage` row, so there is only one.
from boe_agent.commands import sweep, sweep_boe, coverage
from boe_agent.commands.arguments import read_range
from boe_agent.db import queue, counts
from boe_agent.db import boe_observations as obs
from boe_agent.db.connection import connect_db
from boe_agent.db.writing import open_for_writing
from boe_agent.db.migrations import IncompleteSchema, require_tables
from boe_agent.domain.calendar import describe, range_days, today_in_madrid
from boe_agent.domain.errors import HardStop
from boe_agent.network.client import Client, Stop, InvalidResponse

#: Event `queue.job`: each day that leaves the queue, with its state and failure reason.
log = logging.getLogger("boe_agent.commands.queue")  # `__name__` is `__main__` under `python -m`

#: How much of a failure reason `queue.job` copies; the row keeps all of it.
ERROR_LENGTH = 400

_STATE_LEVEL = {
    queue.STATE_DONE: logging.INFO,
    queue.STATE_FAILED: logging.WARNING,
    queue.STATE_DEAD_LETTER: logging.ERROR,
}


def _log_job(job: queue.Job, state: str, started: float,
             error: str | None = None) -> None:
    log.log(_STATE_LEVEL.get(state, logging.WARNING), "queue.job",
            extra={"fields": {"source": job.source, "day_window": job.day_window,
                              # Attempts made, this one included; a day given back keeps its own.
                              "state": state,
                              "attempts": job.attempts if state == queue.STATE_PENDING
                              else job.attempts + 1,
                              # Capped: an unreadable summary's error copies the element.
                              "error": None if error is None else error[:ERROR_LENGTH],
                              "seconds": round(time.monotonic() - started, 3)}})

#: Each source's sweep. Modules, so `sweep_range` and `exit_reasons` cannot be mismatched.
_SWEEPS = {"bdns": sweep, "boe": sweep_boe}

#: The `v_coverage` ledger that holds each source's `days in dead_letter` figure.
_LEDGERS = {"bdns": "grants", "boe": "contracts"}

#: Request cap per source of an unattended daily run, set by the owner. It fits the worst day
#: measured with every request sent three times: 663 for BDNS (2025-11-03, 220 pages and the
#: probe) and 504 for BOE (2025-12-19, with its summary). `queue process` by hand has no cap.
CAP_PER_SOURCE = {"bdns": 1000, "boe": 1000}


@dataclass(frozen=True)
class Pass:
    """What one `process` pass over a source's queue left.

    `closed` are `(day_window, state)` pairs in order. `returned` went back to `pending` without
    spending an attempt. `unclosed` are the window's rows that are not `done`, read only when
    nothing was left to claim. `cut_off` says `stop_after_failures` ended the loop."""

    closed: tuple[tuple[str, str], ...]
    returned: tuple[str, ...]
    stop: Stop | None
    unclosed: tuple[queue.OpenRow, ...]
    cut_off: bool = False

    @property
    def clean(self) -> bool:
        """True if every closed day is `done`, none came back, nothing is left open and the pass
        was neither stopped nor cut off. Only then does `process` exit 0."""
        return (
            all(state == queue.STATE_DONE for _, state in self.closed)
            and not self.returned
            and not self.unclosed
            and self.stop is None
            and not self.cut_off
        )

#: What `state` needs to read: the queue and the view that publishes it.
STATE_TABLES = (queue.TABLE_NAME, "v_coverage")

_DEAD_LETTER_FIGURE = "days in dead_letter"

_COMPANION_QUERY = (
    "SELECT ledger, figure, day_window, numerator, denominator, population "
    "FROM v_coverage WHERE ledger = %s AND figure = %s "
    "ORDER BY day_window NULLS FIRST"
)

_USAGE = (
    "usage: python -m boe_agent.commands.queue enqueue bdns|boe YYYY-MM-DD YYYY-MM-DD\n"
    "       python -m boe_agent.commands.queue process bdns|boe [--max N]\n"
    "       python -m boe_agent.commands.queue state   bdns|boe YYYY-MM-DD YYYY-MM-DD\n"
    "       python -m boe_agent.commands.queue reopen  bdns|boe YYYY-MM-DD YYYY-MM-DD\n"
    "       python -m boe_agent.commands.queue resweep bdns|boe YYYY-MM-DD YYYY-MM-DD\n"
    "  (the range of enqueue, reopen and resweep ends yesterday or earlier, in Madrid; "
    "enqueue, process, reopen and resweep apply the pending migrations; state does not, "
    "and does not use the network; export BOE_AGENT_DSN: there is no default, "
    "and the development database listens on 5433)"
)


def _pairs(breakdown: dict[str, int], population: str) -> list[str]:
    """Each group of `breakdown` as `group_key: n/total [population]`, in the order given.

    The denominator is the calendar, not the rows."""
    total = sum(breakdown.values())
    return [f"{group_key}: {n}/{total} [{population}]" for group_key, n in breakdown.items()]


def _require_finished_day(until: date, today: date | None) -> None:
    """Raises `ValueError` if `until` has not ended in Madrid.

    A day queued before it ends is probed half published, and BOE is never asked again about a
    `done` day."""
    today = today_in_madrid() if today is None else today
    if until >= today:
        raise ValueError(
            f"until={until.isoformat()} has not ended in Madrid, where today is "
            f"{today.isoformat()}: the last day that can be queued is "
            f"{(today - timedelta(days=1)).isoformat()}"
        )


def enqueue(
    conn: psycopg.Connection, *, source: str, since: date, until: date,
    today: date | None = None,
) -> None:
    """Queues each day of `[since, until]` and prints `n/total new, m already queued`. It never
    reopens a day.

    Raises `ValueError` for a reversed range or one that reaches today. It commits."""
    _require_finished_day(until, today)
    day_windows = [day.isoformat() for day in range_days(since, until)]
    tally = queue.enqueue(conn, source=source, day_windows=day_windows)
    conn.commit()
    print(
        f"{tally['new']}/{len(day_windows)} new, "
        f"{tally['already_queued']} already queued"
    )


def reopen(
    conn: psycopg.Connection, *, source: str, since: date, until: date,
    today: date | None = None,
) -> None:
    """Reopens the `dead_letter` days of the range (`pending`, no attempts) and queues the
    missing ones. A subcommand, so that the decision to leave `dead_letter` is a person typing
    the range.

    Raises `ValueError` for a reversed range or one that reaches today. It commits."""
    _require_finished_day(until, today)
    day_windows = [day.isoformat() for day in range_days(since, until)]
    tally = queue.enqueue(conn, source=source, day_windows=day_windows, reopen=True)
    conn.commit()
    print(f"{tally['reopened']}/{len(day_windows)} reopened [days of the range]")


def resweep(
    conn: psycopg.Connection, *, source: str, since: date, until: date,
    today: date | None = None,
) -> None:
    """Re-arms the `done` days of the range and queues the missing ones. Open and dead days are
    left alone.

    A `done` day is never claimed again, yet the source keeps moving behind it: BDNS has
    registered a grant 562 days after its date and withdraws others.
    Raises `ValueError` for a reversed range or one that reaches today. It commits."""
    _require_finished_day(until, today)
    day_windows = [day.isoformat() for day in range_days(since, until)]
    tally = queue.enqueue(conn, source=source, day_windows=day_windows, resweep=True)
    conn.commit()
    print(
        f"{tally['new']}/{len(day_windows)} new, "
        f"{tally['rearmed']}/{len(day_windows)} rearmed [days of the range]"
    )


def _with_subclasses(cls: type) -> set[type]:
    return {cls}.union(*(_with_subclasses(child) for child in cls.__subclasses__()))


#: The causes a retry can change, by class name: a malformed response (which a rejected request
#: also raises) and any transport failure, so a new httpx subclass joins by itself. `WAFBlock`
#: gives the day back and `ExpectedAbsence` waits for a person.
TEMPORARY_CAUSES = frozenset(
    cls.__name__
    for cls in {InvalidResponse, *_with_subclasses(httpx.TransportError)}
)


#: The cause `close_orphans` fails a dead process's day with. Not temporary: a day that kills the
#: process is not fixed by retrying, and ends in `dead_letter` for a person.
INTERRUPTED_CAUSE = "RunInterrupted"


@dataclass(frozen=True)
class Reopening:
    """The days `reopen_temporary` reopened and those staying in `dead_letter`, each
    `(day_window, last_error)`."""

    reopened: tuple[tuple[str, str | None], ...]
    staying: tuple[tuple[str, str | None], ...]


def cause_name(last_error: str | None) -> str:
    """The class at the start of `last_error` (before the colon `describe` writes), or `""`."""
    return "" if last_error is None else last_error.split(":", 1)[0]


def error_class(last_error: str | None) -> str:
    """The bare class of `last_error`, without the SQLSTATE `failure_text` appends, so that
    failures can be grouped by class."""
    return cause_name(last_error).split(" (", 1)[0]


def reopen_temporary(conn: psycopg.Connection, *, source: str) -> Reopening:
    """Reopens the `dead_letter` days whose cause is in `TEMPORARY_CAUSES`: a retry can fix a
    timeout, not a key the code did not expect.

    Transaction: its own, committed; rolled back if it raises."""
    try:
        dead = [
            row for row in queue.unclosed(conn, source=source)
            if row.state == queue.STATE_DEAD_LETTER
        ]
        reopened = [
            row for row in dead
            if cause_name(row.last_error) in TEMPORARY_CAUSES
        ]
        if reopened:
            queue.enqueue(
                conn, source=source, day_windows=[f.day_window for f in reopened],
                reopen=True,
            )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    staying = [row for row in dead if row not in reopened]
    return Reopening(
        tuple((f.day_window, f.last_error) for f in reopened),
        tuple((f.day_window, f.last_error) for f in staying),
    )


def close_orphans(conn: psycopg.Connection, *, source: str) -> tuple[str, ...]:
    """Fails, spending one attempt, each day still `in_progress`, and returns their windows.

    Only the holder of the run lock may call it: under it no live process owns such a day.
    Spending the attempt takes a day that kills the process to `dead_letter` on the fifth run.

    Transaction: the read is rolled back and each `fail` commits."""
    try:
        open_rows = queue.unclosed(conn, source=source)
    finally:
        conn.rollback()
    orphans = [row for row in open_rows if row.state == queue.STATE_IN_PROGRESS]
    error = (
        f"{INTERRUPTED_CAUSE}: the day was still in_progress when a run took the "
        "lock, so the process that claimed it had died"
    )
    for row in orphans:
        queue.fail(conn, queue.Job(source, row.day_window, row.attempts), error=error)
    return tuple(row.day_window for row in orphans)


def _available_at(conn: psycopg.Connection, job: queue.Job) -> datetime:
    """The `available_at` that `fail` just wrote on Postgres's clock. Rolls the read back."""
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT available_at FROM {t} WHERE source = %s AND day_window = %s"
                ).format(t=sql.Identifier(queue.TABLE_NAME)),
                (job.source, job.day_window),
            )
            row = cur.fetchone()
            # The job was claimed from the queue, which never deletes.
            assert row is not None
            (available,) = row
    finally:
        conn.rollback()
    return available


def _report_job(
    conn: psycopg.Connection, job: queue.Job, state: str
) -> None:
    """One line per processed day, such as `bdns 2025-01-03: done (attempts 1)`. A day given
    back shows the failures it already had."""
    head = f"{job.source} {job.day_window}: {state}"
    attempts = f"(attempts {job.attempts + 1})"
    if state == queue.STATE_FAILED:
        available = _available_at(conn, job).astimezone(timezone.utc)
        print(f"{head}, available {available.isoformat()} {attempts}")
    elif state == queue.STATE_PENDING:
        print(f"{head}, returned without spending an attempt (attempts {job.attempts})")
    else:
        print(f"{head} {attempts}")


def _cause(results: list[object]) -> str | None:
    """The cause the ledger recorded for the day (`describe(exc)`), or `None` if it did not fail
    or `sweep_range` did not get to record it."""
    for result in results:
        if (isinstance(result, sweep.DayResult)
            and result.action == counts.ACTION_FAILED):
            return result.error_action or result.error
        if (isinstance(result, sweep_boe.DayResult)
            and result.outcome == obs.OUTCOME_FAILED):
            return result.error
    return None


def failure_text(exc: Exception) -> str:
    """The reason of a failure the sweep did not expect: `describe(exc)`, except a
    `psycopg.Error`, whose message can quote a row or the DSN and goes as class and SQLSTATE."""
    if isinstance(exc, psycopg.Error):
        name = type(exc).__name__
        return name if exc.sqlstate is None else f"{name} (sqlstate {exc.sqlstate})"
    return describe(exc)


def _give_back(conn: psycopg.Connection, job: queue.Job, started: float,
               reason: str) -> None:
    """Returns `job` to `pending` and logs `reason`, which the row does not keep."""
    queue.give_back(conn, job)
    _log_job(job, queue.STATE_PENDING, started, reason)


def _process_one(
    conn: psycopg.Connection, client: Client, job: queue.Job
) -> str:
    """Sweeps `job`, closes it and returns the row's state. A `HardStop` or a stopped client
    gives it back; empty exit reasons complete it; the rest fails it.

    `KeyboardInterrupt`, `SystemExit` and a database failure while closing leave it
    `in_progress` until the lease expires. Each step commits its own transaction."""
    module = _SWEEPS[job.source]
    day = date.fromisoformat(job.day_window)
    started = time.monotonic()
    results: list[object] = []
    unexpected: Exception | None = None
    summary: dict = {}
    try:
        summary = module.sweep_range(
            conn, client, since=day, until=day, on_complete=results.append
        )
    except HardStop as hard_stop:
        conn.rollback()
        _give_back(conn, job, started, describe(hard_stop))
        _report_job(conn, job, queue.STATE_PENDING)
        raise
    except Exception as exc:
        conn.rollback()
        unexpected = exc

    if client.stop is not None:
        _give_back(conn, job, started,
                   f"client stopped: {client.stop.reason} after "
                   f"{client.stop.requests} requests")
        return queue.STATE_PENDING

    if unexpected is not None:
        error = failure_text(unexpected)
    else:
        reasons = module.exit_reasons(summary)
        if not reasons:
            queue.complete(conn, job)
            _log_job(job, queue.STATE_DONE, started)
            return queue.STATE_DONE
        cause = _cause(results)
        error = "; ".join([cause, *reasons] if cause else reasons)
    state = queue.fail(conn, job, error=error)
    _log_job(job, state, started, error)
    return state


def _unclosed_in(conn: psycopg.Connection, source: str, since: str | None,
                 until: str | None) -> tuple[queue.OpenRow, ...]:
    """The unclosed rows of `source` inside the window, or all of them without one, so a
    windowed pass is not judged by days it could not touch. Rolls the read back."""
    try:
        rows = queue.unclosed(conn, source=source)
    finally:
        conn.rollback()
    if since is None or until is None:
        return tuple(rows)
    return tuple(f for f in rows if since <= f.day_window <= until)


def _open_line(row: queue.OpenRow) -> str:
    """One line per unclosed day, with its `available_at` if `failed` or its `last_error`."""
    if row.state == queue.STATE_FAILED:
        detail = f"available {row.available_at.astimezone(timezone.utc).isoformat()}"
    else:
        detail = (row.last_error or "no error recorded")[:ERROR_LENGTH]
    return f"  {row.day_window} {row.state} (attempts {row.attempts}): {detail}"


def _trailing_failures(closed: tuple[tuple[str, str], ...]) -> int:
    """How many of the last closed days did not end `done`."""
    streak = 0
    for _, state in reversed(closed):
        if state == queue.STATE_DONE:
            break
        streak += 1
    return streak


def _report_pass(conn: psycopg.Connection, source: str, pass_run: Pass) -> None:
    """The final lines of `process`: the breakdown of the windows processed, the client's stop
    and what stays unclosed. Rolls its reads back."""
    processed = list(dict.fromkeys(
        [day_window for day_window, _ in pass_run.closed] + list(pass_run.returned)
    ))
    if processed:
        try:
            breakdown = queue.breakdown(conn, source=source, day_windows=processed)
        finally:
            conn.rollback()
        print("; ".join(_pairs(breakdown, "processed windows")))
    if pass_run.stop is not None:
        print(
            f"client stopped: {pass_run.stop.reason}; back to pending without "
            f"spending an attempt: {', '.join(pass_run.returned) or 'none'}"
        )
    if pass_run.cut_off:
        print(f"pass cut off after {_trailing_failures(pass_run.closed)} failed days in a row")
    if pass_run.unclosed:
        tallies = ", ".join(
            f"{sum(1 for f in pass_run.unclosed if f.state == state)}"
            f"/{len(pass_run.unclosed)} {state}"
            for state in (queue.STATE_FAILED, queue.STATE_IN_PROGRESS, queue.STATE_DEAD_LETTER)
        )
        print(f"nothing claimable: {tallies} [unclosed days of {source}]")
        for row in pass_run.unclosed:
            print(_open_line(row))
    elif not processed and pass_run.stop is None:
        print("nothing to process")


def process(
    conn: psycopg.Connection,
    client: Client,
    *,
    source: str,
    maximum: int | None,
    since: date | None = None,
    until: date | None = None,
    stop_after_failures: int | None = None,
) -> Pass:
    """Claims and sweeps one day at a time, inside the window if given, until none is left,
    `maximum` is reached, the client stops or `stop_after_failures` days in a row fail. A day
    given back neither counts nor resets that count.

    Raises `ValueError` before claiming if `stop_after_failures` is below 1, and the `HardStop`
    of a day. Every queue step and every sweep commits."""
    if stop_after_failures is not None and stop_after_failures < 1:
        raise ValueError(
            f"stop_after_failures must be >= 1 or None, not {stop_after_failures!r}: "
            "with 0 the pass would stop before claiming any day"
        )
    since_iso = None if since is None else since.isoformat()
    until_iso = None if until is None else until.isoformat()
    closed: list[tuple[str, str]] = []
    returned: list[str] = []
    consecutive_failed: int = 0
    exhausted = False
    cut_off = False
    while client.stop is None and (
        maximum is None or len(closed) + len(returned) < maximum
    ):
        claimed = queue.claim(
            conn, source=source, n=1, since=since_iso, until=until_iso
        )
        if not claimed:
            exhausted = True
            break
        [job] = claimed
        state = _process_one(conn, client, job)
        _report_job(conn, job, state)
        if state == queue.STATE_PENDING:
            returned.append(job.day_window)
        else:
            closed.append((job.day_window, state))
            if state == queue.STATE_DONE:
                consecutive_failed = 0
            else:
                consecutive_failed += 1
            if stop_after_failures is not None and consecutive_failed >= stop_after_failures:
                cut_off = True
                break

    unclosed = _unclosed_in(conn, source, since_iso, until_iso) if exhausted else ()
    pass_run = Pass(tuple(closed), tuple(returned), client.stop, unclosed, cut_off)
    _report_pass(conn, source, pass_run)
    return pass_run


def state(conn: psycopg.Connection, *, source: str, since: date, until: date) -> None:
    """Prints the queue's breakdown over `[since, until]`, then the `days in dead_letter`
    figure of `v_coverage`, which covers the source's whole queue.

    Raises `IncompleteSchema` before reading if a `STATE_TABLES` is missing. Rolls back."""
    day_windows = [day.isoformat() for day in range_days(since, until)]
    try:
        require_tables(conn, STATE_TABLES)
        breakdown = queue.breakdown(conn, source=source, day_windows=day_windows)
        with conn.cursor() as cur:
            cur.execute(_COMPANION_QUERY, (_LEDGERS[source], _DEAD_LETTER_FIGURE))
            companions = cur.fetchall()
    finally:
        conn.rollback()

    for line in _pairs(breakdown, "days of the range"):
        print(line)
    coverage.inform(companions)


def _arguments(argv: list[str]) -> tuple[str, str, dict]:
    """`(subcommand, source, options)` of `argv`, or `SystemExit` with the usage.

    By hand, not argparse: a mistyped `--max` must not process the whole queue."""
    if len(argv) < 2 or argv[1] not in _SWEEPS:
        raise SystemExit(_USAGE)
    subcommand, source, rest = argv[0], argv[1], argv[2:]
    if subcommand in ("enqueue", "state", "reopen", "resweep") and len(rest) == 2:
        since, until = read_range(rest[0], rest[1], _USAGE)
        return subcommand, source, {"since": since, "until": until}
    if subcommand == "process" and not rest:
        return subcommand, source, {"maximum": None}
    if subcommand == "process" and len(rest) == 2 and rest[0] == "--max":
        try:
            maximum = int(rest[1])
        except ValueError:
            maximum = 0
        if maximum < 1:
            raise SystemExit(f"--max needs an integer >= 1, not {rest[1]!r}\n{_USAGE}")
        return subcommand, source, {"maximum": maximum}
    raise SystemExit(_USAGE)


def _main() -> None:
    """Entry point against the database of `BOE_AGENT_DSN`.

    The writing subcommands apply the pending migrations under the run lock and exit 3 if it is
    held. `state` does neither, since applying a migration freezes its checksum; a missing table
    exits 2. `process` exits 0 only for a clean `Pass`, else 1."""
    subcommand, source, options = _arguments(sys.argv[1:])

    conn = connect_db() if subcommand == "state" else open_for_writing()
    try:
        if subcommand == "state":
            # `connect_db`, not `open_for_writing`: no lock and no migrations.
            try:
                state(conn, source=source, **options)
            except IncompleteSchema as missing:
                print(f"cannot read the queue: {missing}", file=sys.stderr)
                raise SystemExit(2) from missing
            return
        if subcommand == "enqueue":
            enqueue(conn, source=source, **options)
            return
        if subcommand == "reopen":
            reopen(conn, source=source, **options)
            return
        if subcommand == "resweep":
            resweep(conn, source=source, **options)
            return
        with Client() as client:
            pass_run = process(conn, client, source=source, **options)
    finally:
        conn.close()

    if not pass_run.clean:
        raise SystemExit(1)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("queue", _main, usage=_USAGE, arguments=sys.argv[1:])
