#!/bin/bash
# Throwaway check: what despliegue/roles_demo.sql does on a real RDS PostgreSQL 16 when its
# master user runs it. Runs inside pgvector/pgvector:pg16 with despliegue/ mounted read-only
# at /despliegue. Writes only to the database server at $HOST.
set -uo pipefail
: "${HOST:?set HOST}" "${PGPASSWORD:?set PGPASSWORD}"
CONN="host=$HOST port=${PORT:-5432} user=${ADMIN:-boe_admin} sslmode=${SSL:-require}"
DEMO="$CONN dbname=boe_demo"
# The functions roles_demo.sql takes away from PUBLIC in pg_catalog.
FUNCIONES="pronamespace = 'pg_catalog'::regnamespace AND (proname IN ('set_config',
  'pg_terminate_backend', 'pg_cancel_backend', 'pg_logical_emit_message')
  OR proname LIKE '%\_to\_xml' OR proname LIKE '%\_to\_xmlschema'
  OR proname LIKE '%\_to\_xml\_and\_xmlschema'
  OR proname LIKE 'pg\_advisory%' OR proname LIKE 'pg\_try\_advisory%')"

# The WARNING and ERROR lines of a psql run, counted per script line and message.
problemas() {
    grep 'WARNING\|ERROR' \
        | sed -E 's/^psql:[^:]+:([0-9]+): /line \1: /; s/for "[^"]+"/for <a function>/' \
        | sort | uniq -c
}

estado() {
    echo "-- pg_catalog functions the chat role can still execute (signatures, executable):"
    psql "$DEMO" -Atc "SELECT count(*), count(*) FILTER (WHERE has_function_privilege(
        'boe_demo_chat', oid, 'EXECUTE')) FROM pg_proc WHERE $FUNCIONES"
    echo "-- the chat role's settings:"
    psql "$DEMO" -Atc "SELECT unnest(setconfig) FROM pg_db_role_setting
        WHERE setrole = 'boe_demo_chat'::regrole"
    echo "-- owners of what demo_chat holds (relations, then functions):"
    psql "$DEMO" -Atc "SELECT pg_get_userbyid(relowner), count(*) FROM pg_class
        WHERE relnamespace = 'demo_chat'::regnamespace GROUP BY 1" \
        -c "SELECT pg_get_userbyid(proowner), count(*) FROM pg_proc
        WHERE pronamespace = 'demo_chat'::regnamespace GROUP BY 1"
}

echo "== 1. The master user and the server"
psql "$CONN dbname=postgres" -At \
    -c "SELECT version()" \
    -c "SELECT rolname, rolsuper, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = current_user" \
    -c "SELECT 'member of: ' || coalesce(string_agg(r.rolname, ', ' ORDER BY r.rolname), 'no role') FROM pg_auth_members m
        JOIN pg_roles r ON r.oid = m.roleid WHERE m.member = current_user::regrole" \
    -c "SELECT name || ' = ' || setting || coalesce(unit, '') || ' (' || context || ')' FROM pg_settings
        WHERE name IN ('temp_file_limit', 'work_mem', 'maintenance_work_mem', 'shared_buffers',
                       'max_connections', 'createrole_self_grant') ORDER BY name"

echo "== 2. Database, pgvector and the schema without data"
psql "$CONN dbname=postgres" -c "CREATE DATABASE boe_demo"
psql "$DEMO" -c "CREATE EXTENSION IF NOT EXISTS vector"
pg_restore -l /despliegue/datos/boe_demo.dump | grep -v EXTENSION > /tmp/lista
pg_restore --schema-only --no-owner --exit-on-error -L /tmp/lista -d "$DEMO" \
    /despliegue/datos/boe_demo.dump && echo "schema restored"

echo "== 3. roles_demo.sql as it is (lines 32, 79 and 86 are pgvector's functions in public)"
psql "$DEMO" -f /despliegue/roles_demo.sql 2>&1 | problemas
estado

echo "== 4. roles_demo.sql again, with the two grants the ownership step needed locally"
psql "$DEMO" -c "GRANT boe_demo_definidor TO current_user"
awk '{print}
     /^GRANT USAGE ON SCHEMA demo_chat TO boe_demo_definidor;$/ {
         print "GRANT CREATE ON SCHEMA demo_chat TO boe_demo_definidor;"}
     END {print "REVOKE CREATE ON SCHEMA demo_chat FROM boe_demo_definidor;"}' \
    /despliegue/roles_demo.sql > /tmp/roles_demo_rds.sql
psql "$DEMO" -f /tmp/roles_demo_rds.sql 2>&1 | problemas
estado

echo "== 5. The other databases, as roles_demo.sh closes them"
for otra in postgres template1; do
    echo "-- REVOKE on $otra:"
    psql "$DEMO" -c "REVOKE CONNECT, TEMPORARY ON DATABASE $otra FROM PUBLIC" 2>&1
done
psql "$DEMO" -At -c "SELECT datname || ': connect ' || has_database_privilege('boe_demo_chat', datname, 'CONNECT')
    || ', temporary ' || has_database_privilege('boe_demo_chat', datname, 'TEMPORARY')
    FROM pg_database WHERE datallowconn ORDER BY datname"
echo "== done"
