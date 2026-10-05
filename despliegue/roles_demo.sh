#!/bin/bash
# Aplica roles_demo.sql a "$POSTGRES_DB" y pone las claves de los dos roles
# desde el entorno (BOE_DEMO_CLAVE_PAGINAS, BOE_DEMO_CLAVE_CHAT). Corre dentro
# del contenedor de la copia (despliegue/initdb/20-roles.sh); nunca contra 5433.
set -euo pipefail
cd "$(dirname "$0")"
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f roles_demo.sql
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -v clave_paginas="$BOE_DEMO_CLAVE_PAGINAS" -v clave_chat="$BOE_DEMO_CLAVE_CHAT" <<'SQL'
ALTER ROLE boe_demo_paginas PASSWORD :'clave_paginas';
ALTER ROLE boe_demo_chat PASSWORD :'clave_chat';
SQL
# Las otras bases del clúster de la copia: roles_demo.sql sólo cierra la suya, y sin esto
# los dos roles podrían conectar a `postgres` (verificación, 2026-10-03). Aquí y no en el
# .sql porque los tests aplican el .sql a un clúster compartido.
for otra in postgres template1; do
    psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
        -c "REVOKE CONNECT, TEMPORARY ON DATABASE $otra FROM PUBLIC"
done
