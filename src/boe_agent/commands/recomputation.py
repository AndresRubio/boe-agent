"""The `_main` shared by the commands that rebuild a whole derived table
(`entities`, `grantors`, `buyers`, `routes`). Not an entry point.
"""

from collections.abc import Callable

import psycopg

from boe_agent.db.writing import open_for_writing


def recompute[R](
    rebuild: Callable[[psycopg.Connection], R], inform: Callable[[R], None]
) -> None:
    """Apply pending migrations, run `rebuild`, commit and pass the result to `inform`.

    Raises `RunInProgress` if another run holds the lock. Two transactions: a
    migration committed before a failed rebuild leaves the schema in place and the
    table untouched.
    """
    conn = open_for_writing()
    try:
        result = rebuild(conn)
        conn.commit()
        inform(result)
    finally:
        conn.close()
