"""Running what the model wrote, as the chat role."""

import pytest
from psycopg.pq import TransactionStatus

from boe_agent.db.connection import connect_db
from boe_agent.chat import execution, schema
from boe_agent.chat.execution import QueryError
from tests.support.demo_database import apply_roles, role_dsn

pytestmark = pytest.mark.db


@pytest.fixture
def chat(migrated_connection, container_dsn):
    apply_roles(migrated_connection)
    conn = connect_db(role_dsn(container_dsn, migrated_connection.info.dbname, schema.CHAT_ROLE))
    yield conn
    conn.close()


def _free(conn):
    return conn.info.transaction_status == TransactionStatus.IDLE


def test_rows_and_columns(chat):
    r = execution.execute(chat, "SELECT 1 AS one, 'a' AS letter")
    assert r == execution.Result(("one", "letter"), ((1, "a"),), False)
    assert _free(chat)


@pytest.mark.parametrize("n, shown, has_more", ((200, 200, False), (201, 200, True),
                                                (100_000, 200, True)))
def test_at_most_two_hundred(chat, n, shown, has_more):
    r = execution.execute(chat, f"SELECT g FROM generate_series(1, {n}) AS g")
    assert (len(r.rows), r.has_more) == (shown, has_more)


def test_the_server_sets_the_cap(chat):
    """A named cursor fetches only what is asked; an unnamed one would fetch everything before
    `fetchmany` cut it (measured: 300,000 rows)."""
    calls = []
    original = chat.cursor

    def spy(*args, **kwargs):
        calls.append(kwargs)
        return original(*args, **kwargs)

    chat.cursor = spy
    try:
        execution.execute(chat, "SELECT 1")
    finally:
        chat.cursor = original
    assert any(k.get("name") for k in calls)


def test_two_statements_do_not_run_even_if_they_skip_the_guard(chat):
    with pytest.raises(QueryError) as exc:
        execution.execute(chat, "SELECT 1; SELECT 2")
    assert exc.value.kind == "postgres"
    assert _free(chat)


def test_a_postgres_error_brings_its_message(chat):
    with pytest.raises(QueryError) as exc:
        execution.execute(chat, "SELECT no_such_column FROM grants")
    assert exc.value.kind == "postgres"
    assert "no_such_column" in exc.value.message
    assert _free(chat)


def test_a_denied_permission_is_a_postgres_error(chat):
    with pytest.raises(QueryError) as exc:
        execution.execute(chat, "SELECT * FROM l0_pages")
    assert exc.value.kind == "postgres"


def test_the_timeout(chat):
    """With a session limit of 200 ms: `TestTheSettings` in `test_demo_roles.py` pins the role's
    10 s, and what is tested here is what happens when a limit cuts."""
    _session_limit(chat, "200ms")
    with pytest.raises(QueryError) as exc:
        execution.execute(chat, "SELECT pg_sleep(0.5)")
    assert (exc.value.kind, exc.value.message) == ("timeout", execution.TIMEOUT_MESSAGE)
    assert _free(chat)


def test_a_batch_that_spills_past_disk_is_a_postgres_error(chat):
    # The query took 1.8 to 4.8 s unloaded and the role cuts at 10 s: under load the timeout fired
    # first. With five minutes only the disk limit fires.
    _session_limit(chat, "5min")
    # The FETCH passes temp_file_limit (256 MB) and Postgres repeats the error on the first
    # ROLLBACK: `execute` must still raise QueryError and free the connection.
    with pytest.raises(QueryError) as exc:
        execution.execute(chat, "SELECT repeat('x', 300000000)")
    assert exc.value.kind == "postgres"
    assert _free(chat)


def test_the_plan(chat):
    from boe_agent.chat.ledgers import by_plan

    assert by_plan(execution.plan(chat, "SELECT count(*) FROM grants")) == {"grants"}
    assert _free(chat)


def test_the_plan_does_not_run_two_statements_either(chat):
    with pytest.raises(QueryError):
        execution.plan(chat, "SELECT 1; SELECT 2")


def test_the_coverage_of_a_ledger(chat):
    rows = execution.coverage_of(chat, {"contracts"})
    assert rows and {f[0] for f in rows} == {"contracts"}
    assert _free(chat)


#: The coverage query with half a second of wait in front: over the limit the test sets on the
#: session, under the coverage one.
_SLOW_COVERAGE = (
    "SELECT ledger, figure, numerator, denominator, population"
    " FROM v_coverage CROSS JOIN pg_sleep(0.5)"
    " WHERE day_window IS NULL AND ledger = ANY(%s) ORDER BY ledger DESC, figure"
)


def _session_limit(conn, row_limit):
    conn.execute(f"SET statement_timeout = '{row_limit}'")
    conn.commit()


def test_coverage_has_its_own_limit(chat, monkeypatch):
    """With January to June the coverage of `grants` takes 10.3 s and the role cuts at 10. It is
    our query, not the model's, so it has its own limit."""
    _session_limit(chat, "200ms")
    monkeypatch.setattr(execution, "COVERAGE_QUERY", _SLOW_COVERAGE)
    rows = execution.coverage_of(chat, {"contracts"})
    assert rows and {f[0] for f in rows} == {"contracts"}
    assert _free(chat)


def test_the_coverage_limit_does_not_reach_the_model_sql(chat):
    _session_limit(chat, "200ms")
    execution.coverage_of(chat, {"contracts"})
    assert chat.execute("SHOW statement_timeout").fetchone() == ("200ms",)
    chat.rollback()
    with pytest.raises(QueryError) as exc:
        execution.execute(chat, "SELECT pg_sleep(0.5)")
    assert exc.value.kind == "timeout"
