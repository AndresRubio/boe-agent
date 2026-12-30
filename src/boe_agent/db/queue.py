"""The work queue, `work_queue (source, day_window)`: the lock and the counter between a range of
days and whoever processes them. What processing a day means is in `commands/queue.py`.

Invariants:
- A row is never deleted. `dead_letter` leaves only by `enqueue(reopen=True)`, and `done` returns
  to `pending` only by `enqueue(resweep=True)`.
- Only the holder of a claim changes the state (`InvalidTransition`).
- An expired lease can be claimed again and costs no attempt: only an observed failure does.
- Every instant comes from one clock, the caller's `now` or Postgres's `now()`, never Python's.
- Transaction: `enqueue`, `breakdown`, `unclosed` and `range_ends` use the caller's; `claim`,
  `complete`, `fail` and `give_back` commit their own and roll it back on any `BaseException`.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import psycopg
from psycopg import sql

from boe_agent.domain.errors import IngestError

#: Public so that a read-only caller can check the table exists.
TABLE_NAME = "work_queue"

#: The closed set of `state` (check `work_queue_state_in_closed_set`), in `breakdown`'s order.
STATE_PENDING = "pending"
STATE_IN_PROGRESS = "in_progress"
STATE_DONE = "done"
STATE_FAILED = "failed"
STATE_DEAD_LETTER = "dead_letter"

STATUSES = (
    STATE_PENDING,
    STATE_IN_PROGRESS,
    STATE_DONE,
    STATE_FAILED,
    STATE_DEAD_LETTER,
)

#: `breakdown`'s sixth bucket, a window with no row. No row carries it, so it is not in `STATUSES`.
NOT_QUEUED = "not_queued"

#: The failure that reaches it leaves the row in `dead_letter`. With `BASE_WAIT` that is retries at
#: 5, 10, 20 and 40 minutes, 75 minutes of margin for a source outage.
MAX_ATTEMPTS = 5

#: The wait after the first failure; the `k`-th waits `BASE_WAIT * 2 ** (k - 1)`.
BASE_WAIT = timedelta(minutes=5)

#: How long a claim holds. Four times the measured largest day (about 41 minutes), so that a live
#: 2025-11-03 is not taken over mid-pagination.
LEASING = timedelta(hours=3)


@dataclass(frozen=True)
class Job:
    """A claimed day. `attempts` counts the failures seen before this claim."""

    source: str
    day_window: str
    attempts: int


class InvalidTransition(IngestError):
    """`complete`, `fail` or `give_back` on a row that is not `in_progress`, or does not exist.

    Completing a `pending` would skip the day, and failing a `done` or `dead_letter` would reopen
    what only `enqueue`'s flags may."""


def _require_explicit_transaction(conn: psycopg.Connection, function: str) -> None:
    if conn.autocommit:
        raise ValueError(
            f"{function} needs a connection with autocommit=False: the claim and its "
            "UPDATE must share a transaction, and with autocommit=True there is none"
        )


def _require_zone(now: datetime | None) -> None:
    if now is not None and now.tzinfo is None:
        raise ValueError(
            f"now={now!r} carries no time zone: against a timestamptz it would be read "
            "in the session's zone, and there would be two clocks"
        )


#: `now` in SQL: the caller's, or Postgres's.
_NOW = sql.SQL("COALESCE(%(now)s::timestamptz, now())")

#: A `pending` or `failed` row whose `available_at` has passed, or an `in_progress` one whose lease
#: expired. One copy, so `claim` and `unclosed` agree.
_CLAIMABLE = sql.SQL(
    "((state IN ('pending', 'failed') AND available_at <= {now}) "
    "OR (state = 'in_progress' "
    "AND claimed_at < {now} - %(lease)s::interval))"
).format(now=_NOW)

#: `claim`'s optional window; NULL means the whole source. ISO days sort as strings.
_IN_WINDOW = sql.SQL(
    "(%(since)s::text IS NULL OR day_window BETWEEN %(since)s AND %(until)s)"
)


def enqueue(
    conn: psycopg.Connection,
    *,
    source: str,
    day_windows: Sequence[str],
    reopen: bool = False,
    resweep: bool = False,
    now: datetime | None = None,
) -> dict[str, int]:
    """Adds each window with no row as `pending`, available from `now`.

    `reopen=True` also returns `dead_letter` rows to `pending`, and `resweep=True` returns `done` ones.
    Returns `{new, already_queued, reopened, rearmed}` over the distinct windows; reopened and rearmed
    are among the already queued. Raises `ValueError` in autocommit or with a naive `now`.
    Transaction: the caller's."""
    _require_explicit_transaction(conn, "enqueue")
    _require_zone(now)
    distinct = list(dict.fromkeys(day_windows))
    if not distinct:
        return {"new": 0, "already_queued": 0, "reopened": 0, "rearmed": 0}

    parameters = {"source": source, "day_windows": distinct, "now": now}
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {t} (source, day_window, state, available_at, updated_at) "
                "SELECT %(source)s, v, 'pending', {now}, {now} "
                "FROM unnest(%(day_windows)s::text[]) AS v "
                "ON CONFLICT (source, day_window) DO NOTHING "
                "RETURNING day_window"
            ).format(t=sql.Identifier(TABLE_NAME), now=_NOW),
            parameters,
        )
        new = len(cur.fetchall())

        reopened = 0
        if reopen:
            cur.execute(
                sql.SQL(
                    "UPDATE {t} SET state = 'pending', attempts = 0, "
                    "last_error = NULL, available_at = {now}, "
                    "updated_at = {now} "
                    "WHERE source = %(source)s AND day_window = ANY(%(day_windows)s) "
                    "AND state = 'dead_letter' "
                    "RETURNING day_window"
                ).format(t=sql.Identifier(TABLE_NAME), now=_NOW),
                parameters,
            )
            reopened = len(cur.fetchall())

        rearmed = 0
        if resweep:
            cur.execute(
                sql.SQL(
                    "UPDATE {t} SET state = 'pending', attempts = 0, "
                    "last_error = NULL, available_at = {now}, "
                    "updated_at = {now} "
                    "WHERE source = %(source)s AND day_window = ANY(%(day_windows)s) "
                    "AND state = 'done' "
                    "RETURNING day_window"
                ).format(t=sql.Identifier(TABLE_NAME), now=_NOW),
                parameters,
            )
            rearmed = len(cur.fetchall())

    return {
        "new": new,
        "already_queued": len(distinct) - new,
        "reopened": reopened,
        "rearmed": rearmed,
    }


def claim(
    conn: psycopg.Connection,
    *,
    source: str,
    n: int = 1,
    now: datetime | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[Job]:
    """Takes up to `n` claimable days of `source`, in window order, and leaves them `in_progress`.

    `since` and `until` (ISO days, inclusive) limit them; an empty list means nothing to do now.
    Raises `ValueError` in autocommit, on `n < 1`, a naive `now`, half a window or a reversed one.
    Transaction: commits before returning, so `SKIP LOCKED` hands other claimers other days."""
    _require_explicit_transaction(conn, "claim")
    _require_zone(now)
    if n < 1:
        raise ValueError(f"claim needs n >= 1, not {n!r}")
    if (since is None) != (until is None):
        raise ValueError(
            f"claim needs the whole window or none: since={since!r}, "
            f"until={until!r}"
        )
    if since is not None and until is not None and until < since:
        raise ValueError(
            f"the window is reversed: since={since} is after until={until}; "
            "nothing would be taken and it would look like there is nothing to do"
        )

    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "WITH chosen AS ("
                    "  SELECT source, day_window FROM {t} "
                    "  WHERE source = %(source)s AND {in_window} AND {claimable} "
                    "  ORDER BY day_window "
                    "  LIMIT %(n)s "
                    "  FOR UPDATE SKIP LOCKED"
                    ") "
                    "UPDATE {t} AS c SET state = 'in_progress', "
                    "claimed_at = {now}, updated_at = {now} "
                    "FROM chosen AS e "
                    "WHERE c.source = e.source AND c.day_window = e.day_window "
                    "RETURNING c.source, c.day_window, c.attempts"
                ).format(
                    t=sql.Identifier(TABLE_NAME),
                    now=_NOW,
                    claimable=_CLAIMABLE,
                    in_window=_IN_WINDOW,
                ),
                {
                    "source": source,
                    "now": now,
                    "lease": LEASING,
                    "n": n,
                    "since": since,
                    "until": until,
                },
            )
            rows = cur.fetchall()
        conn.commit()
    except BaseException:
        conn.rollback()
        raise

    # `RETURNING` promises no order.
    return [Job(*row) for row in sorted(rows, key=lambda row: row[1])]


def _lock_in_progress(
    cur: psycopg.Cursor, job: Job, operation: str
) -> int:
    """Locks `job`'s row and returns its `attempts`; raises `InvalidTransition` if it is not
    `in_progress`."""
    cur.execute(
        sql.SQL(
            "SELECT state, attempts FROM {t} "
            "WHERE source = %s AND day_window = %s FOR UPDATE"
        ).format(t=sql.Identifier(TABLE_NAME)),
        (job.source, job.day_window),
    )
    row = cur.fetchone()
    if row is None:
        raise InvalidTransition(
            f"{operation} {job.source} {job.day_window}: the window is not in the queue"
        )
    state, attempts = row
    if state != STATE_IN_PROGRESS:
        raise InvalidTransition(
            f"{operation} {job.source} {job.day_window}: the row is {state!r}, "
            f"not {STATE_IN_PROGRESS!r}; only whoever claimed it may close it"
        )
    return attempts


def complete(conn: psycopg.Connection, job: Job) -> None:
    """Closes `job` as `done`, clearing the claim and `last_error`; `attempts` stays.

    Raises `InvalidTransition` if it is not `in_progress`, `ValueError` in autocommit. A process
    whose lease was taken over can still close it: same day, work done. Transaction: its own."""
    _require_explicit_transaction(conn, "complete")
    try:
        with conn.cursor() as cur:
            _lock_in_progress(cur, job, "complete")
            cur.execute(
                sql.SQL(
                    "UPDATE {t} SET state = 'done', claimed_at = NULL, "
                    "last_error = NULL, updated_at = now() "
                    "WHERE source = %s AND day_window = %s"
                ).format(t=sql.Identifier(TABLE_NAME)),
                (job.source, job.day_window),
            )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def fail(
    conn: psycopg.Connection,
    job: Job,
    *,
    error: str,
    now: datetime | None = None,
) -> str:
    """Records a failure of `job` and returns the new state: `dead_letter` once `attempts` reaches
    `MAX_ATTEMPTS`, else `failed` with a doubling wait.

    The row is kept so that coverage counts the dead day. Raises `InvalidTransition` if it is not
    `in_progress`, `ValueError` in autocommit or with a naive `now`. Transaction: its own."""
    _require_explicit_transaction(conn, "fail")
    _require_zone(now)
    try:
        with conn.cursor() as cur:
            attempts = _lock_in_progress(cur, job, "fail") + 1
            parameters = {
                "source": job.source,
                "day_window": job.day_window,
                "attempts": attempts,
                "error": error,
                "now": now,
            }
            if attempts >= MAX_ATTEMPTS:
                state = STATE_DEAD_LETTER
                cur.execute(
                    sql.SQL(
                        "UPDATE {t} SET state = 'dead_letter', "
                        "attempts = %(attempts)s, last_error = %(error)s, "
                        "claimed_at = NULL, updated_at = {now} "
                        "WHERE source = %(source)s AND day_window = %(day_window)s"
                    ).format(t=sql.Identifier(TABLE_NAME), now=_NOW),
                    parameters,
                )
            else:
                state = STATE_FAILED
                cur.execute(
                    sql.SQL(
                        "UPDATE {t} SET state = 'failed', "
                        "attempts = %(attempts)s, last_error = %(error)s, "
                        "claimed_at = NULL, "
                        "available_at = {now} + %(wait)s::interval, "
                        "updated_at = {now} "
                        "WHERE source = %(source)s AND day_window = %(day_window)s"
                    ).format(t=sql.Identifier(TABLE_NAME), now=_NOW),
                    {**parameters, "wait": BASE_WAIT * 2 ** (attempts - 1)},
                )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return state


def give_back(conn: psycopg.Connection, job: Job) -> None:
    """Returns `job` to `pending` without spending an attempt, claimable at once.

    For a stopped client or a hard stop, which say nothing about the day.
    Raises `InvalidTransition` if it is not `in_progress`, `ValueError` in autocommit.
    Transaction: its own."""
    _require_explicit_transaction(conn, "give_back")
    try:
        with conn.cursor() as cur:
            _lock_in_progress(cur, job, "give_back")
            cur.execute(
                sql.SQL(
                    "UPDATE {t} SET state = 'pending', claimed_at = NULL, "
                    "updated_at = now() "
                    "WHERE source = %s AND day_window = %s"
                ).format(t=sql.Identifier(TABLE_NAME)),
                (job.source, job.day_window),
            )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


@dataclass(frozen=True)
class OpenRow:
    """A queue row that is not `done`; `claimable` says whether `claim` would take it now."""

    day_window: str
    state: str
    attempts: int
    last_error: str | None
    available_at: datetime
    claimable: bool


def unclosed(
    conn: psycopg.Connection, *, source: str, now: datetime | None = None
) -> list[OpenRow]:
    """The rows of `source` that are not `done`, by window, with whether `claim` would take each.

    "Nothing claimable" is not "nothing left". Raises `ValueError` in autocommit or with a naive
    `now`. Transaction: the caller's; reads only."""
    _require_explicit_transaction(conn, "unclosed")
    _require_zone(now)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT day_window, state, attempts, last_error, available_at, "
                "{claimable} FROM {t} "
                "WHERE source = %(source)s AND state <> 'done' "
                "ORDER BY day_window"
            ).format(t=sql.Identifier(TABLE_NAME), claimable=_CLAIMABLE),
            {"source": source, "now": now, "lease": LEASING},
        )
        return [OpenRow(*row) for row in cur.fetchall()]


def breakdown(
    conn: psycopg.Connection,
    *,
    source: str,
    day_windows: Sequence[str],
) -> dict[str, int]:
    """How many of `day_windows` are in each state of `source`'s queue, plus `NOT_QUEUED`.

    The six keys always come, in order, and add up to `len(day_windows)`. The calendar is on the left
    of the join, so a day nobody queued still counts. Raises `ValueError` on an empty list or in
    autocommit. Transaction: the caller's; reads only."""
    _require_explicit_transaction(conn, "breakdown")
    if not day_windows:
        raise ValueError(
            "breakdown needs at least one window: a breakdown of zero days "
            "would say nothing is missing without having looked at anything"
        )

    listing = list(day_windows)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT coalesce(c.state, %s), count(*) "
                "FROM unnest(%s::text[]) AS v(day_window) "
                "LEFT JOIN {t} AS c ON c.source = %s AND c.day_window = v.day_window "
                "GROUP BY 1"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (NOT_QUEUED, listing, source),
        )
        counted: dict[str, int] = dict(cur.fetchall())

    result = {key: counted.pop(key, 0) for key in (*STATUSES, NOT_QUEUED)}
    if counted or sum(result.values()) != len(listing):
        raise ValueError(
            f"the breakdown does not add up to the calendar of {len(listing)} days: "
            f"{result}, and outside the set {counted}"
        )
    return result


def range_ends(conn: psycopg.Connection, *, source: str) -> tuple[str, str] | None:
    """The oldest and newest window of `source`, whatever the state, or `None`.

    The state is ignored so that a re-armed day does not move the newest one back.
    Raises `ValueError` in autocommit. Transaction: the caller's; reads only."""
    _require_explicit_transaction(conn, "range_ends")
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT min(day_window), max(day_window) FROM {t} WHERE source = %s").format(
                t=sql.Identifier(TABLE_NAME)
            ),
            (source,),
        )
        row = cur.fetchone()
    # An aggregate without `GROUP BY` always returns a row.
    assert row is not None
    minimal, maximum = row
    return None if minimal is None else (minimal, maximum)
