"""The stored figures (the `mv_` materialized views) in a test database."""

from psycopg import sql

from boe_agent.db.stored_figures import STORED_RELATIONS


def _on_each_stored(conn, statement: str) -> None:
    for relation in STORED_RELATIONS:
        conn.execute(sql.SQL(statement).format(sql.Identifier(relation)))
    conn.commit()


def recompute(conn) -> None:
    """Refreshes the stored figures and commits. A test that seeds after migrating needs it,
    or it reads the rows of the migration."""
    _on_each_stored(conn, "REFRESH MATERIALIZED VIEW {}")


def remove(conn) -> None:
    """Drops them and commits, leaving a database without them."""
    _on_each_stored(conn, "DROP MATERIALIZED VIEW {}")
