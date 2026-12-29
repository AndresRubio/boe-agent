"""The read-only driver shared by the reports in `commands/`: it checks the schema, queries and
returns rows.

Invariants:
- It never opens or closes the connection, applies no migration and writes nothing.
- What is missing is reported as `IncompleteSchema` with its name, before the query runs.
- The transaction is always rolled back, because an `idle in transaction` connection pins `xmin`
  and holds back vacuum.
"""

from collections.abc import Mapping, Sequence

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus

from boe_agent.db.migrations import IncompleteSchema, require_tables

#: The functions of a list that do not exist, in the list's order. `require_tables` sees relations only.
MISSING_FUNCTIONS_QUERY = (
    "SELECT f FROM unnest(%s::text[]) WITH ORDINALITY AS u(f, sort_order)"
    " WHERE to_regprocedure(f) IS NULL ORDER BY sort_order"
)


def require_functions(
    conn: psycopg.Connection, *, tables: Sequence[str], signatures: Sequence[str]
) -> None:
    """Raises `IncompleteSchema` naming the missing `signatures`, in the order given.

    A missing table in `tables` is reported first. Transaction: `read`'s."""
    absent = read(
        conn,
        tables=tables,
        query=MISSING_FUNCTIONS_QUERY,
        parameters=(list(signatures),),
    )
    if absent:
        raise IncompleteSchema(f"the database is missing functions: {', '.join(f for (f,) in absent)}")


def read(
    conn: psycopg.Connection,
    *,
    tables: Sequence[str],
    query: str,
    parameters: Sequence | None = None,
) -> list[tuple]:
    """Returns the rows of `query`; `parameters` go to `execute` and are never interpolated.

    Raises `IncompleteSchema` before running anything if a table in `tables` is missing.
    Transaction: rolled back on the way out."""
    try:
        require_tables(conn, tables)
        with conn.cursor() as cur:
            cur.execute(query, parameters)
            return cur.fetchall()
    finally:
        conn.rollback()


def read_several(
    conn: psycopg.Connection,
    *,
    tables: Sequence[str],
    queries: Mapping[str, tuple[str, Sequence | Mapping | None]],
    adjustments: Mapping[str, str] | None = None,
) -> dict[str, list[tuple]]:
    """Runs `queries` (name -> `(query, parameters)`) in one `REPEATABLE READ, READ ONLY`
    transaction and returns `{name: rows}`, so a commit in between cannot mix two states.

    `adjustments` are settings local to that transaction, built from validated data only.
    Raises `ValueError` on autocommit or an open transaction, `IncompleteSchema` on a missing table.
    Transaction: opened here and rolled back on the way out."""
    if conn.autocommit:
        raise ValueError("read_several needs autocommit=False: there is no snapshot to hold")
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError(
            "read_several needs a connection with no open transaction:"
            " SET TRANSACTION is only valid as the first statement"
        )
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            # `deploy/demo_roles.sql` takes `set_config` from the demo roles, and `SET` takes no
            # parameters, so the name goes as an identifier and the value as a literal.
            for name, value in (adjustments or {}).items():
                cur.execute(
                    sql.SQL("SET LOCAL {} = {}").format(
                        sql.Identifier(*name.split(".")), sql.Literal(value)
                    )
                )
        require_tables(conn, tables)
        results: dict[str, list[tuple]] = {}
        with conn.cursor() as cur:
            for name, (query, parameters) in queries.items():
                cur.execute(query, parameters)
                results[name] = cur.fetchall()
        return results
    finally:
        conn.rollback()
