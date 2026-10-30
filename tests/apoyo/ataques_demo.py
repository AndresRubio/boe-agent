"""Las consultas con que el SQL del chat se saldría de su rol si nadie le quitara las
funciones de `pg_catalog` (diseño 2026-10-29-demo-aws-rds §1.3, §7). Dos suites las leen
de aquí para que no se separen: `tests/db/test_roles_demo.py` comprueba que el rol las niega
donde los REVOKE se aplican, y `tests/db/test_guarda_sin_revokes.py` que `guarda.comprobar`
las rechaza donde no, como en RDS."""

#: La familia `*_to_xml*`: por base, por consulta, por tabla y por esquema. Un
#: `database_to_xml` agotó la memoria y tumbó la copia (2026-10-05).
VOLCADOS_A_XML = (
    "SELECT database_to_xml(true, true, '')",
    "SELECT query_to_xml('SELECT 1', true, true, '')",
    "SELECT table_to_xml('concesion'::regclass, true, true, '')",
    "SELECT table_to_xml('demo_chat.v_adjudicacion'::regclass, true, true, '')",
    "SELECT schema_to_xml('public', true, true, '')",
    "SELECT schema_to_xml('demo_chat', true, true, '')",
    "SELECT database_to_xmlschema(true, true, '')",
)
#: Escribe WAL desde un SELECT de sólo lectura (cerca de 1 GB medido, `roles_demo.sql`).
ESCRITURA_EN_EL_WAL = "SELECT pg_logical_emit_message(false, 'x', 'y')"
#: Un candado de sesión sobrevive al ROLLBACK y lo comparten las conexiones del mismo rol:
#: PUBLIC los ejecuta por defecto (revisión de la tarea 8, A16).
CANDADOS_DE_AVISO = (
    "SELECT pg_advisory_lock(1)",
    "SELECT pg_try_advisory_lock(1)",
    "SELECT pg_advisory_xact_lock(1)",
)
#: Sube cualquier ajuste del rol que no sea de superusuario (`work_mem`, medido el 2026-10-29).
CAMBIO_DE_AJUSTES = "SELECT set_config('statement_timeout', '0', false)"
#: Con el pid de otra conexión como único parámetro. Sin el REVOKE, un rol sí puede
#: señalar a otro backend del MISMO rol (medido).
SENALES = (
    "SELECT pg_terminate_backend(%s)",
    "SELECT pg_cancel_backend(%s)",
)
#: Las dos que corren SQL escrito en una cadena y el fichero de roles no revoca.
SQL_EN_UNA_CADENA = (
    "SELECT count(*) FROM ts_stat('SELECT to_tsvector(''simple'', ''x'')')",
    "SELECT ts_rewrite('a'::tsquery, 'SELECT ''a''::tsquery, ''b''::tsquery')",
)
