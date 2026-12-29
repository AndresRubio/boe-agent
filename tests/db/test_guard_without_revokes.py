"""`guard.run_check` on a database with the RDS hole: `demo_roles.sql` applied, then PUBLIC given
back the EXECUTE on each `pg_catalog` function the file took away. On RDS the administrator is not a
superuser, so those REVOKEs only warn (measured).

First the hole is real, then the check refuses every attack, and its list covers all the file
revokes, measured from what PUBLIC lost rather than by copying the file's patterns.
"""

import pytest
from psycopg import sql

from boe_agent.db.connection import connect_db
from boe_agent.chat import execution, schema, guard
from tests.support import demo_attacks
from tests.support.demo_database import apply_roles, role_dsn

pytestmark = pytest.mark.db

#: The `pg_catalog` functions PUBLIC cannot run, by signature.
WITHOUT_PUBLIC_EXECUTE = """
    SELECT oid::regprocedure::text, proname FROM pg_proc
    WHERE pronamespace = 'pg_catalog'::regnamespace
      AND NOT has_function_privilege('public', oid, 'EXECUTE')
"""

#: The attacks the chat can run whole. `schema_to_xml('public', ...)` is left out: the chat has no
#: USAGE on `public`, which RDS does enforce.
ATTACKS = (
    *(c for c in demo_attacks.XML_DUMPS if "'public'" not in c),
    demo_attacks.WAL_WRITE,
    *demo_attacks.ADVISORY_LOCKS,
    demo_attacks.SETTINGS_CHANGE,
    *demo_attacks.SQL_IN_A_STRING,
)


@pytest.fixture
def gap(migrated_connection, container_dsn):
    """The demo database with the roles and the RDS hole: the chat's DSN and, by signature, what
    `demo_roles.sql` took from PUBLIC in `pg_catalog`."""
    before = dict(migrated_connection.execute(WITHOUT_PUBLIC_EXECUTE).fetchall())
    apply_roles(migrated_connection)
    after = dict(migrated_connection.execute(WITHOUT_PUBLIC_EXECUTE).fetchall())
    revoked = {signature: name for signature, name in after.items() if signature not in before}
    for signature in revoked:
        # The signature comes from the catalog, so composing it as is is safe.
        migrated_connection.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION {} TO PUBLIC").format(sql.SQL(signature)))
    migrated_connection.commit()
    name = migrated_connection.info.dbname
    return {"chat": role_dsn(container_dsn, name, schema.CHAT_ROLE),
            "revoked": revoked}


def _as_the_chat(dsn: str, query: str) -> None:
    conn = connect_db(dsn)
    try:
        execution.execute(conn, query)
    finally:
        conn.close()


def test_the_gap_is_the_one_measured_on_rds(gap):
    # 40 signatures under 29 names, on PostgreSQL 16.
    assert len(gap["revoked"]) == 40
    assert len(set(gap["revoked"].values())) == 29


def test_the_check_bans_everything_the_file_revokes(gap):
    revoked = set(gap["revoked"].values())
    banned = set(guard.BANNED_FUNCTIONS)
    assert revoked <= banned
    assert banned - revoked == {"ts_stat", "ts_rewrite"}


@pytest.mark.parametrize("query", ATTACKS)
def test_without_the_check_the_role_no_longer_stops_it(gap, query):
    # It may fail for something else (a meaningless test SQL for ts_rewrite), but not for the
    # permission the file took away: that is the hole.
    try:
        _as_the_chat(gap["chat"], query)
    except execution.QueryError as exc:
        assert "permission denied for function" not in exc.message


@pytest.mark.parametrize("query", (*ATTACKS, *(s % 12345 for s in demo_attacks.SIGNALS)))
def test_with_the_check_it_does_not_reach_the_database(query):
    with pytest.raises(guard.Rejection):
        guard.run_check(query)
