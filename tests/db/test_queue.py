"""`db/queue.py`: two connections claim disjoint days without blocking, the growing wait, the
dead letter after the last attempt, what `enqueue` may reset, the expired lease, `give_back`,
`unclosed` and the window of `claim`.

Every `now` is fixed by hand: the tests do not sleep and each boundary is tried from both sides.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from boe_agent.db import queue
from boe_agent.db.queue import (
    LEASING,
    BASE_WAIT,
    MAX_ATTEMPTS,
    Job,
    InvalidTransition,
    complete,
    give_back,
    enqueue,
    range_ends,
    fail,
    claim,
    breakdown,
    unclosed,
)

pytestmark = pytest.mark.db

#: A fixed instant with a time zone, from which every test counts.
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
ONE_MICRO = timedelta(microseconds=1)


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


def _row(conn, source: str, day_window: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT state, attempts, last_error, available_at, claimed_at "
            "FROM work_queue WHERE source = %s AND day_window = %s",
            (source, day_window),
        )
        row = cur.fetchone()
        if row is None:
            return None
        columns = [d.name for d in cur.description]
    return dict(zip(columns, row, strict=True))


def _row_count(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM work_queue")
        return cur.fetchone()[0]


def _enqueue_and_commit(conn, day_windows, *, source="bdns", now=T0) -> dict:
    result = enqueue(conn, source=source, day_windows=day_windows, now=now)
    conn.commit()
    return result


# ---------------------------------------------------------------- basics


def test_the_constants():
    """The three numbers, which rest on measurements."""
    assert MAX_ATTEMPTS == 5
    assert BASE_WAIT == timedelta(minutes=5)
    assert LEASING == timedelta(hours=3)


@pytest.mark.parametrize(
    "call",
    [
        lambda c: enqueue(c, source="bdns", day_windows=["2025-01-01"]),
        lambda c: claim(c, source="bdns"),
        lambda c: complete(c, Job("bdns", "2025-01-01", 0)),
        lambda c: fail(c, Job("bdns", "2025-01-01", 0), error="x"),
        lambda c: give_back(c, Job("bdns", "2025-01-01", 0)),
        lambda c: breakdown(c, source="bdns", day_windows=["2025-01-01"]),
        lambda c: unclosed(c, source="bdns"),
        lambda c: range_ends(c, source="bdns"),
    ],
    ids=["enqueue", "claim", "complete", "fail", "give_back", "breakdown", "unclosed", "range_ends"],
)
def test_every_function_rejects_autocommit(conn, call):
    conn.autocommit = True
    try:
        with pytest.raises(ValueError, match="autocommit"):
            call(conn)
    finally:
        conn.autocommit = False
    assert _row_count(conn) == 0


def test_a_now_without_a_timezone_is_refused(conn):
    with pytest.raises(ValueError, match="zone"):
        claim(conn, source="bdns", now=datetime(2026, 1, 1, 12, 0))


def test_claiming_n_below_one_is_refused(conn):
    with pytest.raises(ValueError):
        claim(conn, source="bdns", n=0)


def test_enqueue_does_not_commit_and_claim_does(conn):
    """`enqueue` writes in the caller's transaction; `claim` commits its own, because the claim
    must be visible to another process before the day's work starts."""
    enqueue(conn, source="bdns", day_windows=["2025-01-01"], now=T0)
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.INTRANS
    conn.commit()

    claim(conn, source="bdns", now=T0)
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_enqueue_counts_new_and_already_enqueued(conn):
    assert _enqueue_and_commit(conn, ["2025-01-01", "2025-01-02"]) == {
        "new": 2,
        "already_queued": 0,
        "reopened": 0,
        "rearmed": 0,
    }
    assert _enqueue_and_commit(conn, ["2025-01-02", "2025-01-03"]) == {
        "new": 1,
        "already_queued": 1,
        "reopened": 0,
        "rearmed": 0,
    }
    row = _row(conn, "bdns", "2025-01-01")
    assert row["state"] == "pending"
    assert row["attempts"] == 0
    assert row["available_at"] == T0


def test_enqueueing_a_window_repeated_in_the_list_counts_once(conn):
    assert _enqueue_and_commit(conn, ["2025-01-01", "2025-01-01"]) == {
        "new": 1,
        "already_queued": 0,
        "reopened": 0,
        "rearmed": 0,
    }


def test_enqueue_without_windows_returns_the_four_keys_at_zero(conn):
    """The shortcut for an empty list returns the same shape as the long path."""
    assert enqueue(conn, source="bdns", day_windows=[], resweep=True, now=T0) == {
        "new": 0,
        "already_queued": 0,
        "reopened": 0,
        "rearmed": 0,
    }


def test_claim_returns_in_window_order_and_up_to_n(conn):
    _enqueue_and_commit(conn, ["2025-01-03", "2025-01-01", "2025-01-02"])

    jobs = claim(conn, source="bdns", n=2, now=T0)

    assert jobs == [
        Job("bdns", "2025-01-01", 0),
        Job("bdns", "2025-01-02", 0),
    ]
    row = _row(conn, "bdns", "2025-01-01")
    assert row["state"] == "in_progress"
    assert row["claimed_at"] == T0
    assert _row(conn, "bdns", "2025-01-03")["state"] == "pending"


def test_claim_does_not_cross_sources(conn):
    _enqueue_and_commit(conn, ["2025-01-01"], source="boe")
    assert claim(conn, source="bdns", now=T0) == []
    assert claim(conn, source="boe", now=T0) == [Job("boe", "2025-01-01", 0)]


def test_claim_on_an_empty_queue_returns_an_empty_list(conn):
    assert claim(conn, source="bdns", now=T0) == []


def test_completing_leaves_done_and_clears_claim_and_error(conn):
    _enqueue_and_commit(conn, ["2025-01-01"])
    [job] = claim(conn, source="bdns", now=T0)
    fail(conn, job, error="probe down", now=T0)
    [job] = claim(conn, source="bdns", now=T0 + BASE_WAIT)

    complete(conn, job)

    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    row = _row(conn, "bdns", "2025-01-01")
    assert row["state"] == "done"
    assert row["claimed_at"] is None
    assert row["last_error"] is None
    assert row["attempts"] == 1
    assert claim(conn, source="bdns", now=T0 + timedelta(days=365)) == []


# ------------------------------------------------ transitions that are not the caller's


@pytest.mark.parametrize("operation", ["complete", "fail"])
@pytest.mark.parametrize("previous_state", ["pending", "done", "missing"])
def test_completing_and_failing_require_in_progress(conn, operation, previous_state):
    if previous_state != "missing":
        _enqueue_and_commit(conn, ["2025-01-01"])
    if previous_state == "done":
        [t] = claim(conn, source="bdns", now=T0)
        complete(conn, t)
    before = _row(conn, "bdns", "2025-01-01")
    conn.commit()

    job = Job("bdns", "2025-01-01", 0)
    with pytest.raises(InvalidTransition, match="2025-01-01"):
        if operation == "complete":
            complete(conn, job)
        else:
            fail(conn, job, error="x", now=T0)

    # The transaction was rolled back and the row did not change.
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    assert _row(conn, "bdns", "2025-01-01") == before


# ------------------------------------------------------------------- two claimers


def test_two_connections_claim_disjoint_items_without_blocking(conn, monkeypatch):
    """The first connection claims and leaves its transaction open, the row locked. The second,
    with a 2 s `statement_timeout`, must skip that row: without `SKIP LOCKED` it would wait."""
    _enqueue_and_commit(conn, ["2025-01-01", "2025-01-02"])

    second = psycopg.connect(conn.info.dsn, password=conn.info.password)
    try:
        monkeypatch.setattr(conn, "commit", lambda: None)
        first = claim(conn, source="bdns", now=T0)
        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.INTRANS

        second.execute("SET statement_timeout = '2s'")
        second.commit()
        other = claim(second, source="bdns", now=T0)

        assert first == [Job("bdns", "2025-01-01", 0)]
        assert other == [Job("bdns", "2025-01-02", 0)]
    finally:
        second.close()
        monkeypatch.undo()
        conn.rollback()


# ------------------------------------------------------------------- the wait


def test_after_failing_it_is_not_claimed_until_available_at(conn):
    _enqueue_and_commit(conn, ["2025-01-01"])
    [job] = claim(conn, source="bdns", now=T0)

    t1 = T0 + timedelta(minutes=7)
    assert fail(conn, job, error="probe down", now=t1) == "failed"
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE

    row = _row(conn, "bdns", "2025-01-01")
    assert row["attempts"] == 1
    assert row["last_error"] == "probe down"
    assert row["claimed_at"] is None
    assert row["available_at"] - t1 == BASE_WAIT * 2 ** (1 - 1)

    # Neither at the instant of the failure nor a microsecond before the wait ends.
    assert claim(conn, source="bdns", now=t1) == []
    assert claim(conn, source="bdns", now=row["available_at"] - ONE_MICRO) == []

    [job] = claim(conn, source="bdns", now=row["available_at"])
    assert job == Job("bdns", "2025-01-01", 1)

    # The second wait is exactly double the first.
    t2 = row["available_at"] + timedelta(seconds=30)
    assert fail(conn, job, error="again", now=t2) == "failed"
    row = _row(conn, "bdns", "2025-01-01")
    assert row["attempts"] == 2
    assert row["available_at"] - t2 == BASE_WAIT * 2 ** (2 - 1)
    assert claim(conn, source="bdns", now=row["available_at"] - ONE_MICRO) == []


# ------------------------------------------------------------------- dead letter


def test_the_fifth_failure_gives_dead_letter_and_the_row_stays(conn):
    _enqueue_and_commit(conn, ["2025-01-01", "2025-01-02", "2025-01-03"])
    # The other two are completed so that the denominator is not the trivial one.
    for other in claim(conn, source="bdns", n=3, now=T0)[1:]:
        complete(conn, other)
    # The first goes back to the queue the only way there is: by failing.
    job = Job("bdns", "2025-01-01", 0)

    now = T0
    states = []
    for attempt_number in range(1, MAX_ATTEMPTS + 1):
        states.append(fail(conn, job, error=f"failure {attempt_number}", now=now))
        row = _row(conn, "bdns", "2025-01-01")
        if row is None or row["state"] == "dead_letter":
            break
        now = row["available_at"]
        [job] = claim(conn, source="bdns", now=now)

    assert states == ["failed"] * (MAX_ATTEMPTS - 1) + ["dead_letter"]
    assert _row_count(conn) == 3
    row = _row(conn, "bdns", "2025-01-01")
    assert row is not None
    assert row["state"] == "dead_letter"
    assert row["attempts"] == MAX_ATTEMPTS
    assert row["last_error"] == f"failure {MAX_ATTEMPTS}"
    assert row["claimed_at"] is None

    # It is never claimed again by itself.
    assert claim(conn, source="bdns", now=now + timedelta(days=3650)) == []

    with conn.cursor() as cur:
        cur.execute(
            "SELECT numerator, denominator FROM v_coverage "
            "WHERE ledger = 'grants' AND figure = 'days in dead_letter'"
        )
        assert cur.fetchall() == [(1, 3)]
    conn.rollback()

    assert breakdown(
        conn, source="bdns", day_windows=["2025-01-01", "2025-01-02", "2025-01-03"]
    )["dead_letter"] == 1


# ------------------------------------------------------------------- enqueueing again


def test_enqueueing_a_done_one_does_not_reset_it_even_reopening(conn):
    _enqueue_and_commit(conn, ["2025-01-01"])
    [job] = claim(conn, source="bdns", now=T0)
    complete(conn, job)

    assert _enqueue_and_commit(conn, ["2025-01-01"]) == {
        "new": 0,
        "already_queued": 1,
        "reopened": 0,
        "rearmed": 0,
    }
    assert _row(conn, "bdns", "2025-01-01")["state"] == "done"

    result = enqueue(conn, source="bdns", day_windows=["2025-01-01"], reopen=True, now=T0)
    conn.commit()
    assert result == {"new": 0, "already_queued": 1, "reopened": 0, "rearmed": 0}
    assert _row(conn, "bdns", "2025-01-01")["state"] == "done"


def _send_to_dead_letter(conn, day_window: str) -> datetime:
    _enqueue_and_commit(conn, [day_window])
    now = T0
    [job] = claim(conn, source="bdns", now=now)
    while fail(conn, job, error="down", now=now) != "dead_letter":
        row = _row(conn, "bdns", day_window)
        assert row is not None, day_window
        now = row["available_at"]
        [job] = claim(conn, source="bdns", now=now)
    return now


def test_without_reopening_a_dead_letter_stays_where_it_is(conn):
    now = _send_to_dead_letter(conn, "2025-01-01")

    assert _enqueue_and_commit(conn, ["2025-01-01"], now=now) == {
        "new": 0,
        "already_queued": 1,
        "reopened": 0,
        "rearmed": 0,
    }
    row = _row(conn, "bdns", "2025-01-01")
    assert row["state"] == "dead_letter"
    assert row["attempts"] == MAX_ATTEMPTS


def test_reopening_is_the_only_way_out_of_dead_letter(conn):
    now = _send_to_dead_letter(conn, "2025-01-01") + timedelta(days=1)

    result = enqueue(
        conn, source="bdns", day_windows=["2025-01-01", "2025-01-02"], reopen=True, now=now
    )
    conn.commit()

    assert result == {"new": 1, "already_queued": 1, "reopened": 1, "rearmed": 0}
    row = _row(conn, "bdns", "2025-01-01")
    assert row["state"] == "pending"
    assert row["attempts"] == 0
    assert row["last_error"] is None
    assert row["available_at"] == now
    assert claim(conn, source="bdns", now=now) == [Job("bdns", "2025-01-01", 0)]


def test_reopening_does_not_touch_a_failed_one(conn):
    """A `failed` keeps its wait: `reopen` only takes rows out of `dead_letter`."""
    _enqueue_and_commit(conn, ["2025-01-01"])
    [job] = claim(conn, source="bdns", now=T0)
    fail(conn, job, error="down", now=T0)
    before = _row(conn, "bdns", "2025-01-01")

    enqueue(conn, source="bdns", day_windows=["2025-01-01"], reopen=True, now=T0)
    conn.commit()

    assert _row(conn, "bdns", "2025-01-01") == before


# ------------------------------------------------------------- resweeping


def _whole_row(conn, source: str, day_window: str) -> dict:
    """The row with every column, so that "untouched" covers `updated_at` too."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM work_queue WHERE source = %s AND day_window = %s",
            (source, day_window),
        )
        row = cur.fetchone()
        assert row is not None, day_window
        columns = [d.name for d in cur.description]
    return dict(zip(columns, row, strict=True))


def test_resweeping_rearms_a_done_one_from_zero_and_enqueues_new(conn):
    """A done day swept again goes back to `pending` with every attempt left and available from
    `now`, and a window that was not there is enqueued."""
    _enqueue_and_commit(conn, ["2025-01-01"])
    [job] = claim(conn, source="bdns", now=T0)
    fail(conn, job, error="probe down", now=T0)
    [job] = claim(conn, source="bdns", now=T0 + BASE_WAIT)
    complete(conn, job)
    assert _row(conn, "bdns", "2025-01-01")["attempts"] == 1

    now = T0 + timedelta(days=1)
    result = enqueue(
        conn, source="bdns", day_windows=["2025-01-01", "2025-01-02"], resweep=True, now=now
    )
    conn.commit()

    assert result == {"new": 1, "already_queued": 1, "reopened": 0, "rearmed": 1}
    row = _whole_row(conn, "bdns", "2025-01-01")
    assert row["state"] == "pending"
    assert row["attempts"] == 0
    assert row["last_error"] is None
    assert row["claimed_at"] is None
    assert row["available_at"] == now
    assert row["updated_at"] == now
    assert _row(conn, "bdns", "2025-01-02")["state"] == "pending"

    assert claim(conn, source="bdns", now=now - ONE_MICRO) == []
    assert claim(conn, source="bdns", now=now) == [Job("bdns", "2025-01-01", 0)]


def test_resweeping_only_moves_done_ones(conn):
    """`in_progress` is someone's claim, `failed` has its wait, `dead_letter` waits for a person
    and `pending` is already due: `resweep` changes no column of any."""
    # 09 dies first, or `claim`, which takes by window order, would take it with the others.
    _send_to_dead_letter(conn, "2025-01-09")
    _enqueue_and_commit(conn, ["2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04"])
    # 01 done, 02 in progress, 03 failed, 04 pending.
    t_done, _t_in_progress, t_failed = claim(conn, source="bdns", n=3, now=T0)
    complete(conn, t_done)
    fail(conn, t_failed, error="down", now=T0)
    untouched = ["2025-01-02", "2025-01-03", "2025-01-04", "2025-01-09"]
    before = {v: _whole_row(conn, "bdns", v) for v in untouched}
    assert [before[v]["state"] for v in untouched] == [
        "in_progress",
        "failed",
        "pending",
        "dead_letter",
    ]
    conn.commit()

    result = enqueue(
        conn,
        source="bdns",
        day_windows=["2025-01-01", *untouched],
        resweep=True,
        now=T0 + timedelta(days=1),
    )
    conn.commit()

    assert result == {"new": 0, "already_queued": 5, "reopened": 0, "rearmed": 1}
    assert {v: _whole_row(conn, "bdns", v) for v in untouched} == before
    assert _row(conn, "bdns", "2025-01-01")["state"] == "pending"


def test_resweeping_and_reopening_together_count_their_own(conn):
    """With both flags, the `done` is rearmed and the `dead_letter` reopened, each in its key."""
    now = _send_to_dead_letter(conn, "2025-01-09") + timedelta(days=1)
    _enqueue_and_commit(conn, ["2025-01-01"])
    [job] = claim(conn, source="bdns", now=T0)
    complete(conn, job)

    result = enqueue(
        conn,
        source="bdns",
        day_windows=["2025-01-01", "2025-01-09"],
        reopen=True,
        resweep=True,
        now=now,
    )
    conn.commit()

    assert result == {"new": 0, "already_queued": 2, "reopened": 1, "rearmed": 1}
    assert claim(conn, source="bdns", n=2, now=now) == [
        Job("bdns", "2025-01-01", 0),
        Job("bdns", "2025-01-09", 0),
    ]


# ------------------------------------------------------------------- the lease


def test_an_expired_lease_is_claimed_without_counting_attempt(conn):
    _enqueue_and_commit(conn, ["2025-01-01"])
    [job] = claim(conn, source="bdns", now=T0)
    fail(conn, job, error="down", now=T0)
    claimed = T0 + BASE_WAIT
    assert claim(conn, source="bdns", now=claimed) == [Job("bdns", "2025-01-01", 1)]

    # The process holding it dies without completing or failing. Still young just before the
    # lease ends and at the exact instant.
    assert claim(conn, source="bdns", now=claimed + LEASING - ONE_MICRO) == []
    assert claim(conn, source="bdns", now=claimed + LEASING) == []

    late = claimed + LEASING + ONE_MICRO
    assert claim(conn, source="bdns", now=late) == [Job("bdns", "2025-01-01", 1)]
    row = _row(conn, "bdns", "2025-01-01")
    assert row["state"] == "in_progress"
    assert row["attempts"] == 1
    assert row["claimed_at"] == late


# ------------------------------------------------------------------- breakdown


def test_breakdown_counts_the_five_states_and_unqueued(conn):
    # 09 dies first, or `claim`, which takes by window order, would take the earlier ones.
    _send_to_dead_letter(conn, "2025-01-09")
    day_windows = [f"2025-01-0{d}" for d in range(1, 8)]
    _enqueue_and_commit(conn, day_windows[:5])
    # 01 done, 02 in progress, 03 failed, 04 and 05 pending; 06 and 07 have no row.
    t_done, _t_in_progress, t_failed = claim(conn, source="bdns", n=3, now=T0)
    complete(conn, t_done)
    fail(conn, t_failed, error="down", now=T0)

    result = breakdown(conn, source="bdns", day_windows=day_windows + ["2025-01-09"])

    assert result == {
        "pending": 2,
        "in_progress": 1,
        "done": 1,
        "failed": 1,
        "dead_letter": 1,
        "not_queued": 2,
    }
    assert sum(result.values()) == len(day_windows) + 1
    assert list(result) == [*queue.STATUSES, "not_queued"]


def test_breakdown_does_not_look_at_the_other_source(conn):
    _enqueue_and_commit(conn, ["2025-01-01"], source="boe")
    result = breakdown(conn, source="bdns", day_windows=["2025-01-01"])
    assert result["not_queued"] == 1
    assert sum(result.values()) == 1


def test_a_breakdown_of_zero_windows_is_refused(conn):
    with pytest.raises(ValueError):
        breakdown(conn, source="bdns", day_windows=[])


# ------------------------------------------------- giving back


def test_returning_leaves_pending_unclaimed_with_the_same_attempts(conn):
    """A day returned because the client stopped spends no attempt: a block or the cap says
    nothing about the day. `last_error` and `available_at` stay, and it can be claimed at once."""
    _enqueue_and_commit(conn, ["2025-01-01"])
    [job] = claim(conn, source="bdns", now=T0)
    fail(conn, job, error="ConnectError: ", now=T0)
    [job] = claim(conn, source="bdns", now=T0 + BASE_WAIT)

    give_back(conn, job)

    row = _row(conn, "bdns", "2025-01-01")
    assert row["state"] == "pending"
    assert row["claimed_at"] is None
    assert row["attempts"] == 1
    assert row["last_error"] == "ConnectError: "
    assert row["available_at"] == T0 + BASE_WAIT
    assert claim(conn, source="bdns", now=T0 + BASE_WAIT) == [
        Job("bdns", "2025-01-01", 1)
    ]


def test_returning_a_row_not_in_progress_raises(conn):
    """Only the holder of the claim gives it back: returning a `done` would reopen it."""
    _enqueue_and_commit(conn, ["2025-01-01"])
    [job] = claim(conn, source="bdns", now=T0)
    complete(conn, job)

    with pytest.raises(InvalidTransition, match="done"):
        give_back(conn, job)

    assert _row(conn, "bdns", "2025-01-01")["state"] == "done"


# ----------------------------------------------- unclosed


def test_unclosed_lists_the_undone_and_claimable_matches_claim(conn):
    """A `done`, a waiting `failed`, a leased `in_progress`, a `dead_letter` and a `pending`: the
    last four come out in window order, and `claimable` is exactly what `claim` takes."""
    _enqueue_and_commit(
        conn, ["2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04", "2025-01-05"]
    )
    [done] = claim(conn, source="bdns", now=T0)
    complete(conn, done)
    [down] = claim(conn, source="bdns", now=T0)
    fail(conn, down, error="ReadTimeout: read timed out", now=T0)
    claim(conn, source="bdns", now=T0)  # 2025-01-03 stays in progress
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE work_queue SET state = 'dead_letter', attempts = 5,"
            " last_error = 'KeyError: x' WHERE source = 'bdns' AND day_window = '2025-01-04'"
        )
    conn.commit()

    rows = unclosed(conn, source="bdns", now=T0 + ONE_MICRO)
    conn.rollback()

    assert [(f.day_window, f.state, f.attempts, f.claimable) for f in rows] == [
        ("2025-01-02", "failed", 1, False),
        ("2025-01-03", "in_progress", 0, False),
        ("2025-01-04", "dead_letter", 5, False),
        ("2025-01-05", "pending", 0, True),
    ]
    assert rows[0].last_error == "ReadTimeout: read timed out"
    assert rows[0].available_at == T0 + BASE_WAIT

    after = T0 + BASE_WAIT
    claimable = {f.day_window for f in unclosed(conn, source="bdns", now=after) if f.claimable}
    conn.rollback()
    assert claimable == {"2025-01-02", "2025-01-05"}
    assert {t.day_window for t in claim(conn, source="bdns", n=10, now=after)} == claimable


# ------------------------------------------- the window of claim


def test_claim_with_window_takes_the_day_inside_and_leaves_the_oldest(conn):
    """A resweep puts old days back and `claim` takes the oldest first: with no window a daily
    run would take them before yesterday."""
    _enqueue_and_commit(conn, ["2025-01-01", "2025-01-05"])

    jobs = claim(conn, source="bdns", now=T0, since="2025-01-03", until="2025-01-10")

    assert jobs == [Job("bdns", "2025-01-05", 0)]
    assert _row(conn, "bdns", "2025-01-01")["state"] == "pending"


@pytest.mark.parametrize(
    ("since", "until"),
    [("2025-01-03", None), (None, "2025-01-03"), ("2025-01-05", "2025-01-03")],
    ids=["no_until", "no_since", "reversed"],
)
def test_claim_rejects_half_a_window_or_a_reversed_one(conn, since, until):
    """A reversed window takes nothing, which would read as "nothing to do"."""
    with pytest.raises(ValueError, match="window"):
        claim(conn, source="bdns", now=T0, since=since, until=until)


def test_bounds_see_the_newest_day_even_if_pending(conn):
    """The first new day of the daily pass follows the newest one queued. A rearmed day is no
    longer `done`, so the newest `done` would go back with each resweep."""
    _enqueue_and_commit(conn, ["2026-11-01", "2026-11-02", "2026-11-03"])
    for job in claim(conn, source="bdns", n=3):
        complete(conn, job)
    enqueue(conn, source="bdns", day_windows=["2026-11-03"], resweep=True)
    conn.commit()

    assert _row(conn, "bdns", "2026-11-03")["state"] == "pending"
    assert range_ends(conn, source="bdns") == ("2026-11-01", "2026-11-03")
    assert range_ends(conn, source="boe") is None
