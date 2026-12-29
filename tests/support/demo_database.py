"""A test database with the migrations and the demo roles, and each role's DSN.

Roles belong to the cluster and not to the database: `demo_roles.sql` is idempotent, so each test
applies it to its own database without stepping on another."""

from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from psycopg import sql

from boe_agent.chat import schema
from boe_agent.db.connection import connect_db

ROLES_SQL = Path(__file__).parents[2] / "deploy" / "demo_roles.sql"
PASSWORD = "test-password"

def apply_roles(conn) -> None:
    """Runs `demo_roles.sql` on the database of the superuser `conn`, sets `PASSWORD` on the two
    roles and commits."""
    conn.execute(ROLES_SQL.read_text(encoding="utf-8"))
    for role in (schema.PAGES_ROLE, schema.CHAT_ROLE):
        conn.execute(
            sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(PASSWORD))
        )
    conn.commit()


def role_dsn(container_dsn: str, base: str, role: str) -> str:
    """The DSN of `role` (with `PASSWORD`) to database `base` of the container."""
    parts = urlsplit(container_dsn)
    netloc = f"{role}:{quote(PASSWORD)}@{parts.hostname}:{parts.port}"
    return urlunsplit(parts._replace(netloc=netloc, path=f"/{base}"))


def query_as(dsn: str, query: str, parameters=None) -> list[tuple]:
    """The rows of `query` on its own connection to `dsn`, usually a role's (`role_dsn`)."""
    conn = connect_db(dsn)
    try:
        return conn.execute(query, parameters).fetchall()
    finally:
        conn.rollback()
        conn.close()
