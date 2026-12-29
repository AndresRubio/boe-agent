"""The queries with which the chat's SQL would leave its role if nobody took the `pg_catalog`
functions away. `tests/db/test_demo_roles.py` checks that the role denies them where the REVOKEs
apply, and `tests/db/test_guard_without_revokes.py` that `guard.run_check` refuses them where
they do not, as on RDS."""

#: The `*_to_xml*` family. A `database_to_xml` ran out of memory and took the copy down.
XML_DUMPS = (
    "SELECT database_to_xml(true, true, '')",
    "SELECT query_to_xml('SELECT 1', true, true, '')",
    "SELECT table_to_xml('grants'::regclass, true, true, '')",
    "SELECT table_to_xml('demo_chat.v_award'::regclass, true, true, '')",
    "SELECT schema_to_xml('public', true, true, '')",
    "SELECT schema_to_xml('demo_chat', true, true, '')",
    "SELECT database_to_xmlschema(true, true, '')",
)
#: Writes WAL from a read-only SELECT (about 1 GB measured, `demo_roles.sql`).
WAL_WRITE = "SELECT pg_logical_emit_message(false, 'x', 'y')"
#: A session lock outlives the ROLLBACK and is shared by the role's connections; PUBLIC may run these.
ADVISORY_LOCKS = (
    "SELECT pg_advisory_lock(1)",
    "SELECT pg_try_advisory_lock(1)",
    "SELECT pg_advisory_xact_lock(1)",
)
#: Raises any of the role's non-superuser settings (`work_mem`, measured).
SETTINGS_CHANGE = "SELECT set_config('statement_timeout', '0', false)"
#: The only parameter is another connection's pid. Without the REVOKE a role can signal another
#: backend of the same role (measured).
SIGNALS = (
    "SELECT pg_terminate_backend(%s)",
    "SELECT pg_cancel_backend(%s)",
)
#: The two that run SQL written in a string and that the roles file does not revoke.
SQL_IN_A_STRING = (
    "SELECT count(*) FROM ts_stat('SELECT to_tsvector(''simple'', ''x'')')",
    "SELECT ts_rewrite('a'::tsquery, 'SELECT ''a''::tsquery, ''b''::tsquery')",
)
