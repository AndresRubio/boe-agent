"""The runs of the scheduled pipeline: `runs`, `run_sources` and `publications`.

`register` writes a run with one row per source, `record_publication` one row per destination the
demo dump reached, and the readers return what the next run needs. The demo web also reads
`stamp` and `last_run`, with the pages role.

Invariants:
- The three tables are insert only (`tests/guards/test_runs_insert_only.py`). Each run carries what
  it did not close forward (`unprojected`), so a source's newest row is the whole list.
- "Newest" means the highest `run_id`: the run's clock does not order, because tests freeze it.
- `register` commits one transaction with the run and all its sources, or leaves no row.
- The closed sets below are the table `CHECK`s; a test ties them to `pg_constraint`.
- Transaction: `register` and `record_publication` commit their own (with whatever was pending on
  the connection); the readers leave it to the caller and write nothing.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

#: The machine that runs the pipeline on the Mac. How an AWS run sets it is undecided.
MAC_MACHINE = "mac"

#: The closed set of `runs.result`.
UP_TO_DATE = "up_to_date"
INCOMPLETE = "incomplete"
FAILED = "failed"
HARD_STOP = "hard_stop"
REJECTED = "refused"

RESULTS = (UP_TO_DATE, INCOMPLETE, FAILED, HARD_STOP, REJECTED)

#: The closed set of `run_sources.stop_reason`.
STOP_BLOCK = "blocked"
STOP_CAP = "cap"
CONSECUTIVE_FAILURES_STOP = "consecutive_failures"

#: The closed set of `publications.destination`: `boe_demo.dump` and the local copy on 5434.
DUMP_DESTINATION = "dump"
LOCAL_COPY_DESTINATION = "local_copy"

DESTINATIONS = (DUMP_DESTINATION, LOCAL_COPY_DESTINATION)

#: The columns of `runs` the web reads, and the only ones `demo_roles.sql` grants to the pages role.
WEB_COLUMNS = ("id", "today", "finished_at", "result")

#: Why a reader returns no run (`NoRuns.reason`).
NO_TABLE = "no_table"  # the copy lacks the table
NO_PERMISSION = "no_permission"  # the role cannot read WEB_COLUMNS
EMPTY = "empty"  # the table has no rows


@dataclass(frozen=True)
class Run:
    """One row of `runs`. `started_at` is the database clock at the start and `today` the day in
    Madrid; the database sets `finished_at` on insert."""

    machine: str
    image: str
    started_at: datetime
    today: date
    weekly: bool
    result: str
    backup: str | None
    alerts: tuple[str, ...]
    tallies: dict[str, object]


@dataclass(frozen=True)
class Stamp:
    """What changes when the copy the web serves is replaced or grows: the cluster's start time, the
    database oid and the newest run. `run` is `None` with no table, permission or rows."""

    startup: datetime
    base: int
    run: int | None


@dataclass(frozen=True)
class LastRun:
    """The newest run, as the web shows it. `up_to_date_until` is the last day covered by the newest
    `up_to_date` run, or `None`. `read_at` is the database's `now()`, so the data's age is judged
    with the clock that wrote `finished_at`."""

    finished_at: datetime
    result: str
    up_to_date_until: date | None
    read_at: datetime


@dataclass(frozen=True)
class NoRuns:
    """No run to show; `reason` is `NO_TABLE`, `NO_PERMISSION` or `EMPTY`."""

    reason: str


@dataclass(frozen=True)
class RunSource:
    """One row of `run_sources`: what a source did in the run and what it leaves for the next one
    (`unprojected`, `projection_cutoff`)."""

    source: str
    since: str | None
    until: str | None
    skipped: str | None
    passes: int
    requests: int
    stop_reason: str | None
    stopped_day: str | None
    closed_days: int
    completed_days: int
    repaginated_days: int | None
    hard_stop: str | None
    projection_cutoff: datetime | None
    projection_finished: bool
    unprojected: tuple[str, ...]


def register(
    conn: psycopg.Connection, run: Run, sources: Sequence[RunSource]
) -> int:
    """Writes a run and one row per source and returns the new `id`.

    Raises `ValueError` in autocommit. Transaction: commits; any exception, Ctrl-C included, rolls
    it all back, because a partial run would tell the next one that a source did not run."""
    if conn.autocommit:
        raise ValueError(
            "register needs a connection with autocommit=False: the run and its sources "
            "must go in together, and with autocommit=True each INSERT would commit alone"
        )
    try:
        row = conn.execute(
            "INSERT INTO runs (machine, image, started_at, today, weekly, result,"
            " backup, alerts, tallies)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                run.machine,
                run.image,
                run.started_at,
                run.today,
                run.weekly,
                run.result,
                run.backup,
                list(run.alerts),
                Jsonb(run.tallies),
            ),
        ).fetchone()
        assert row is not None
        run_id: int = row[0]
        for source in sources:
            conn.execute(
                "INSERT INTO run_sources (run_id, source, since, until, skipped,"
                " passes, requests, stop_reason, stopped_day, closed_days, completed_days,"
                " repaginated_days, hard_stop, projection_cutoff, projection_finished,"
                " unprojected)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    run_id,
                    source.source,
                    source.since,
                    source.until,
                    source.skipped,
                    source.passes,
                    source.requests,
                    source.stop_reason,
                    source.stopped_day,
                    source.closed_days,
                    source.completed_days,
                    source.repaginated_days,
                    source.hard_stop,
                    source.projection_cutoff,
                    source.projection_finished,
                    list(source.unprojected),
                ),
            )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return run_id


def record_publication(
    conn: psycopg.Connection, *, run_id: int, destination: str, sha256: str, byte_count: int
) -> None:
    """Writes the `publications` row of `destination` for run `run_id`.

    It is separate and later than the run because the published dump carries the run's own row.
    `byte_count` goes to the column `bytes`. Transaction: commits, or rolls back and re-raises."""
    try:
        conn.execute(
            "INSERT INTO publications (run_id, destination, sha256, bytes) VALUES (%s, %s, %s, %s)",
            (run_id, destination, sha256, byte_count),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def blocked_today(conn: psycopg.Connection, *, today: date) -> frozenset[str]:
    """The sources where some run of `today` stopped on a block."""
    rows = conn.execute(
        "SELECT DISTINCT f.source FROM run_sources f"
        " JOIN runs c ON c.id = f.run_id"
        " WHERE c.today = %s AND f.stop_reason = %s",
        (today, STOP_BLOCK),
    ).fetchall()
    return frozenset(row[0] for row in rows)


def last_finished_projection(conn: psycopg.Connection, *, source: str) -> datetime | None:
    """`projection_cutoff` of the newest run whose projection of that source finished, or `None`."""
    row = conn.execute(
        "SELECT projection_cutoff FROM run_sources"
        " WHERE source = %s AND projection_finished AND projection_cutoff IS NOT NULL"
        " ORDER BY run_id DESC LIMIT 1",
        (source,),
    ).fetchone()
    return row[0] if row else None


def first_started_at(conn: psycopg.Connection) -> datetime | None:
    """`started_at` of the oldest run, whatever its result, or `None`.

    Until a source's projection has finished once, days fetched by earlier runs are only found by
    reading from the first of them."""
    row = conn.execute("SELECT min(started_at) FROM runs").fetchone()
    assert row is not None  # an aggregate without GROUP BY always returns a row
    return row[0]


def unprojected(conn: psycopg.Connection, *, source: str) -> tuple[str, ...]:
    """The days still to project, from the source's newest row, or `()`."""
    row = conn.execute(
        "SELECT unprojected FROM run_sources"
        " WHERE source = %s ORDER BY run_id DESC LIMIT 1",
        (source,),
    ).fetchone()
    return tuple(row[0]) if row else ()


def previous_alerts(conn: psycopg.Connection) -> frozenset[str]:
    """The `alerts` of the newest run that looked at the sources: not refused, with some source row.

    A refused run, or one whose backup failed, ended before looking, and must not make the next
    run report every open alert as new."""
    row = conn.execute(
        "SELECT c.alerts FROM runs c WHERE c.result <> %s"
        " AND EXISTS (SELECT 1 FROM run_sources f WHERE f.run_id = c.id)"
        " ORDER BY c.id DESC LIMIT 1",
        (REJECTED,),
    ).fetchone()
    return frozenset(row[0]) if row else frozenset()


def recent_stops(conn: psycopg.Connection, *, source: str, n: int) -> list[str | None]:
    """The `stopped_day` of the source's last `n` rows, newest first."""
    rows = conn.execute(
        "SELECT stopped_day FROM run_sources"
        " WHERE source = %s ORDER BY run_id DESC LIMIT %s",
        (source, n),
    ).fetchall()
    return [row[0] for row in rows]


def weekly_done_since(conn: psycopg.Connection, *, sunday: date) -> bool:
    """Whether a `weekly` run has `today >= sunday`.

    `today` comes from the injected clock; `finished_at` is the database's and cannot be moved."""
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM runs WHERE weekly AND today >= %s)",
        (sunday,),
    ).fetchone()
    assert row is not None
    return bool(row[0])


def _reason_not_to_read(conn: psycopg.Connection) -> str | None:
    """`NO_TABLE` or `NO_PERMISSION` if the web cannot read `WEB_COLUMNS` of `runs`, else `None`.

    Checked first: an `InsufficientPrivilege` would turn `/` into a 500, and a copy restored with
    older roles has the table without the grant."""
    row = conn.execute(
        "SELECT bool_and(has_column_privilege(to_regclass('public.runs'), c, 'SELECT'))"
        " FROM unnest(%s::text[]) AS c",
        (list(WEB_COLUMNS),),
    ).fetchone()
    assert row is not None
    if row[0] is None:
        return NO_TABLE
    return None if row[0] else NO_PERMISSION


def stamp(conn: psycopg.Connection) -> Stamp:
    """The `Stamp` of the copy `conn` points at. A restore changes the oid and a new run the id.

    Transaction: the caller's."""
    row = conn.execute(
        "SELECT pg_postmaster_start_time(),"
        " (SELECT oid::bigint FROM pg_database WHERE datname = current_database())"
    ).fetchone()
    assert row is not None
    run = None
    if _reason_not_to_read(conn) is None:
        maximum = conn.execute("SELECT max(id) FROM runs").fetchone()
        assert maximum is not None
        run = maximum[0]
    return Stamp(startup=row[0], base=row[1], run=run)


def last_run(conn: psycopg.Connection) -> LastRun | NoRuns:
    """The run with the highest `id`, or `NoRuns` with its reason; never raises for a missing table
    or permission. Transaction: the caller's.

    `up_to_date_until` is `today - 1`, because a run's windows end at its yesterday."""
    reason = _reason_not_to_read(conn)
    if reason is not None:
        return NoRuns(reason)
    last = conn.execute(
        "SELECT finished_at, result FROM runs ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if last is None:
        return NoRuns(EMPTY)
    up_to_date = conn.execute(
        "SELECT today FROM runs WHERE result = %s ORDER BY id DESC LIMIT 1", (UP_TO_DATE,)
    ).fetchone()
    now = conn.execute("SELECT now()").fetchone()
    assert now is not None  # a SELECT without FROM always returns a row
    return LastRun(
        finished_at=last[0],
        result=last[1],
        up_to_date_until=up_to_date[0] - timedelta(days=1) if up_to_date else None,
        read_at=now[0],
    )
