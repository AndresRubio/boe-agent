"""The run lock: one writing session per database at a time.

Every writing command takes it when it opens its connection (`writing.open_for_writing`). It is a session
advisory lock: it survives commits and rollbacks and is released when the connection closes
(`tests/db/test_lock.py`). A clone on the same server does not compete with its source.

The dimension recomputations also take a transaction lock (`take_for_recomputation`), which
protects callers that skip this one, such as a test.
"""

import psycopg

from boe_agent.domain.errors import RunInProgress

#: The run lock's key, in the same family as the recomputation ones.
RUN_KEY = 50_000_0001


def take(conn: psycopg.Connection) -> None:
    """Takes the run lock in `conn`'s session without waiting, and leaves it idle.

    Raises `RunInProgress` if another session holds it: a run that waited would repeat that work
    on data that is no longer its own. Raises `ValueError` if a transaction is open, because the
    rollback here would discard it.
    """
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise ValueError(
            "taking the run lock needs a connection with no open transaction: "
            "the function rolls it back when it ends"
        )
    row = conn.execute("SELECT pg_try_advisory_lock(%s)", (RUN_KEY,)).fetchone()
    conn.rollback()
    assert row is not None  # a SELECT without FROM always returns one row
    (taken,) = row
    if not taken:
        raise RunInProgress(
            f"another session holds this database's run lock (pg_try_advisory_lock {RUN_KEY}): "
            f"another command is writing. Wait for it to end; nothing was written"
        )


def take_for_recomputation(conn: psycopg.Connection, key: int, function: str) -> None:
    """Takes `pg_advisory_xact_lock(key)`, waiting, so that recomputations of a dimension run one by one.

    Without it two concurrent passes both succeed under `READ COMMITTED` and the last one wins with
    an older read. Raises `ValueError` naming `function` if `conn` is in autocommit, where no
    transaction would hold the lock. Transaction: the caller's, which releases it.
    """
    if conn.autocommit:
        raise ValueError(
            f"{function} requires conn.autocommit is False: the transaction is the caller's, "
            f"and without it a half projection would stay written"
        )
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (key,))
