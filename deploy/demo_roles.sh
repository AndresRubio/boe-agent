#!/bin/bash
# Applies demo_roles.sql to "$POSTGRES_DB" and sets the two roles' passwords from the environment
# (BOE_DEMO_PAGES_PASSWORD, BOE_DEMO_CHAT_PASSWORD). For the demo's copy only, never for 5433.
set -euo pipefail
cd "$(dirname "$0")"
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f demo_roles.sql
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -v pages_password="$BOE_DEMO_PAGES_PASSWORD" -v chat_password="$BOE_DEMO_CHAT_PASSWORD" <<'SQL'
ALTER ROLE boe_demo_pages PASSWORD :'pages_password';
ALTER ROLE boe_demo_chat PASSWORD :'chat_password';
SQL
# demo_roles.sql only closes its own database, and the two roles could still connect to these. It
# is done here because the tests apply the .sql to a shared cluster.
for other in postgres template1; do
    psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
        -c "REVOKE CONNECT, TEMPORARY ON DATABASE $other FROM PUBLIC"
done
