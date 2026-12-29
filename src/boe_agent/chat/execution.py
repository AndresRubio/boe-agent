"""Runs the model's SQL as `boe_demo_chat`.

It takes an open connection of the chat role, never closes it and always leaves it without a
transaction, also when it raises: the next model call can outlast the role's
`idle_in_transaction_session_timeout` (30 s).

The model's SQL always runs as a prepared statement, which Postgres does not fill with two
commands. At most `MAX_ROWS + 1` rows leave Postgres, through a named cursor.
"""

from dataclasses import dataclass

import psycopg
from psycopg import errors
from psycopg.sql import SQL, Literal

MAX_ROWS = 200
TIMEOUT_MESSAGE = "the query took more than 10 s"

#: The same rows `commands/metrics.py` prints as companion figures, for the ledgers asked for.
COVERAGE_QUERY = (
    "SELECT ledger, figure, numerator, denominator, population FROM v_coverage"
    " WHERE day_window IS NULL AND ledger = ANY(%s) ORDER BY ledger DESC, figure"
)

#: The `statement_timeout` of `COVERAGE_QUERY`, inside its transaction only: the pages role's,
#: which reads that view whole, and the chat role's `idle_in_transaction_session_timeout`.
COVERAGE_LIMIT = "30s"


class QueryError(Exception):
    """Postgres could not run the query: `kind` is `"timeout"` (the role's `statement_timeout`)
    or `"postgres"` (anything else)."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass(frozen=True)
class Result:
    columns: tuple[str, ...]
    rows: tuple[tuple, ...]
    has_more: bool


def _undo(conn: psycopg.Connection) -> None:
    """Rolls back `conn`, also when `ROLLBACK` fails once: past the role's `temp_file_limit`,
    Postgres 16 repeats the error when the `ROLLBACK` closes the portal, and only the second
    one frees the connection."""
    try:
        conn.rollback()
    except psycopg.Error:
        conn.rollback()


def _as_error(exc: psycopg.Error) -> QueryError:
    if isinstance(exc, errors.QueryCanceled):
        return QueryError("timeout", TIMEOUT_MESSAGE)
    return QueryError("postgres", str(exc).strip())


def execute(conn: psycopg.Connection, sql: str) -> Result:
    """Runs `sql` read-only through a named cursor and returns at most `MAX_ROWS` rows, with
    `has_more` if there was another. Raises `QueryError`. Always rolls back."""
    try:
        conn.execute("SET TRANSACTION READ ONLY")
        with conn.cursor(name="demo_query") as cur:
            cur.execute(sql)
            rows = cur.fetchmany(MAX_ROWS + 1)
            # `DECLARE` takes only a SELECT or VALUES, so there is always a description.
            assert cur.description is not None
            columns = tuple(column_name.name for column_name in cur.description)
        return Result(columns, tuple(rows[:MAX_ROWS]), len(rows) > MAX_ROWS)
    except psycopg.Error as exc:
        raise _as_error(exc) from exc
    finally:
        _undo(conn)


def read_all(conn: psycopg.Connection, sql: str) -> list[tuple]:
    """All the rows of `sql`, read-only through a named cursor, for the evaluator, which
    compares both queries whole. Raises `QueryError`. Always rolls back."""
    try:
        conn.execute("SET TRANSACTION READ ONLY")
        with conn.cursor(name="evaluator_read") as cur:
            cur.execute(sql)
            return cur.fetchall()
    except psycopg.Error as exc:
        raise _as_error(exc) from exc
    finally:
        _undo(conn)


def plan(conn: psycopg.Connection, sql: str):
    """The decoded `EXPLAIN (FORMAT JSON)` plan of `sql`. Raises `QueryError`. Always rolls
    back. `prepare=True` because `sql` is pasted into the statement: prepared, two commands
    do not fit."""
    try:
        conn.execute("SET TRANSACTION READ ONLY")
        with conn.cursor() as cur:
            cur.execute(f"EXPLAIN (FORMAT JSON) {sql}", prepare=True)
            row = cur.fetchone()
            assert row is not None  # EXPLAIN always returns a row
            (content,) = row
        return content
    except psycopg.Error as exc:
        raise _as_error(exc) from exc
    finally:
        _undo(conn)


def coverage_of(conn: psycopg.Connection, ledgers) -> tuple[tuple, ...]:
    """The rows without a window of `v_coverage` for `ledgers`, under `COVERAGE_LIMIT`: the
    role's 10 s are for the model's SQL, and this fixed query can take longer. `SET LOCAL`
    ends with the rollback. It is `SET`, not `set_config`, which `demo_roles.sql` denies to
    the chat role so that the model cannot raise its own limit."""
    try:
        conn.execute(SQL("SET LOCAL statement_timeout = {}").format(Literal(COVERAGE_LIMIT)))
        return tuple(conn.execute(COVERAGE_QUERY, (sorted(ledgers),)).fetchall())
    finally:
        _undo(conn)
