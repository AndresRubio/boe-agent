"""A client of the run that dies mid-statement does not keep the run lock
(`commands/pipeline.CHECK_INTERVAL`).

Killing a client does not stop its server process, which runs the statement to the end while its
session holds the lock of `db/lock.py`. With `client_connection_check_interval` the server sees the
client is gone, cancels the statement and frees the lock. The test starts a real client, with the
DSN `pipeline._with_session_timeouts` gives, and kills it with SIGKILL.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import time

import pytest

from boe_agent.commands import pipeline
from boe_agent.db import lock
from boe_agent.db.connection import connect_db
from boe_agent.domain.errors import RunInProgress
from tests.support.connections import database_dsn

pytestmark = pytest.mark.db

#: The client: takes the lock with the project's function, says so and stays inside a statement
#: longer than the test waits, so that finishing it does not count.
CLIENT = """
import sys
from boe_agent.db import lock
from boe_agent.db.connection import connect_db

conn = connect_db(sys.argv[1])
lock.take(conn)
print("ready", flush=True)
conn.execute("SELECT pg_sleep(120)")
"""

MAX_WAIT = 30.0


def _wait(condition, maximum: float) -> bool:
    deadline = time.monotonic() + maximum
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.2)
    return False


def _can_be_taken(dsn: str) -> bool:
    """Whether another session can take the lock now; closing it frees the lock."""
    conn = connect_db(dsn)
    try:
        lock.take(conn)
    except RunInProgress:
        return False
    finally:
        conn.close()
    return True


def _kill_group(client: subprocess.Popen) -> None:
    """SIGKILL to the client's process group."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(client.pid, signal.SIGKILL)


def _kill_a_client_inside_a_statement(client_dsn: str, dsn_for_test: str) -> None:
    """Starts a client with `client_dsn`, waits until it is inside `pg_sleep` holding the lock
    and kills it with SIGKILL."""
    with subprocess.Popen(
        [sys.executable, "-I", "-c", CLIENT, client_dsn],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as client:
        try:
            assert client.stdout is not None and client.stderr is not None
            if client.stdout.readline().strip() != "ready":
                _kill_group(client)     # or reading stderr would wait for the statement
                pytest.fail(f"the client did not take the lock: {client.stderr.read()}")
            # `ready` comes before the statement: wait to see it active, or the test would kill
            # a client that is not asleep yet.
            watcher = connect_db(dsn_for_test)
            try:
                assert _wait(
                    lambda: watcher.execute(
                        "SELECT 1 FROM pg_stat_activity "
                        "WHERE query LIKE 'SELECT pg_sleep(120)%' AND state = 'active'"
                    ).fetchone()
                    is not None,
                    10.0,
                )
            finally:
                watcher.close()
            assert not _can_be_taken(dsn_for_test)
        finally:
            _kill_group(client)


@pytest.fixture
def clean_db_dsn(db_connection, container_dsn):
    """The DSN of `db_connection`'s database. Afterwards it ends the sleeping sessions, because
    `db_connection` drops the database and `DROP DATABASE` refuses open sessions."""
    name = db_connection.info.dbname
    yield database_dsn(container_dsn, name)
    db_connection.execute(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE datname = %s AND pid <> pg_backend_pid()",
        (name,),
    )
    db_connection.commit()
    _wait(
        lambda: db_connection.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        ).fetchone()
        == (0,),
        10.0,
    )


def test_without_interval_server_keeps_running_statement_and_holds_lock(
    clean_db_dsn,
):
    """The control, the premise of the test below. 15 s because with the run's interval the lock
    is free after about 10 s, so looking earlier would not tell the two cases apart."""
    _kill_a_client_inside_a_statement(clean_db_dsn, clean_db_dsn)

    time.sleep(15.0)
    assert not _can_be_taken(clean_db_dsn)


def test_with_the_run_dsn_the_lock_is_freed_when_the_client_dies(
    clean_db_dsn,
):
    run_dsn = pipeline._with_session_timeouts("BOE_AGENT_DSN", clean_db_dsn, {})

    _kill_a_client_inside_a_statement(run_dsn, clean_db_dsn)

    assert _wait(lambda: _can_be_taken(clean_db_dsn), MAX_WAIT)
