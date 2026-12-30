"""Reading a view under a period set as the real reader sets it: `SET LOCAL` with a literal,
since `SET` takes no parameters."""

from collections import Counter

from psycopg import sql


def read_with_period(conn, query: str, period: tuple[str, str] | None = None) -> list:
    """The rows of `query`, in a transaction of its own, rolled back."""
    try:
        if period is not None:
            since, until = period
            conn.execute(sql.SQL("SET LOCAL boe.period_since = {}").format(sql.Literal(since)))
            conn.execute(sql.SQL("SET LOCAL boe.period_until = {}").format(sql.Literal(until)))
        return conn.execute(query).fetchall()
    finally:
        conn.rollback()


def view_rows(conn, view_name: str, since: str | None, until: str | None) -> Counter:
    """The rows of `view_name`, counted, in a rolled back transaction. A `None` end is left
    unset."""
    try:
        for setting, value in (("boe.period_since", since), ("boe.period_until", until)):
            if value is not None:
                conn.execute(sql.SQL("SET LOCAL {} = {}").format(sql.SQL(setting), sql.Literal(value)))
        return Counter(conn.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(view_name))).fetchall())
    finally:
        conn.rollback()
