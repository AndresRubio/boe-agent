#!/bin/bash
# Primer arranque de un volumen vacío: restaura la copia de 5433. El
# entrypoint de postgres no ejecuta un .dump por sí solo.
set -euo pipefail
pg_restore --exit-on-error -U "$POSTGRES_USER" -d "$POSTGRES_DB" /datos/boe_demo.dump
# Un volcado de vistas sin llenar se restaura sin error, y la web daría 503.
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "DO \$\$ BEGIN IF EXISTS (SELECT FROM pg_matviews WHERE schemaname = 'public' AND NOT ispopulated) THEN RAISE EXCEPTION 'vistas materializadas sin llenar tras la restauración'; END IF; END \$\$"
# pg_restore no deja estadísticas ni mapa de visibilidad, y sin ellos la cobertura va
# lenta (PROGRESS §81, §127); así la copia no sale "sana" sin ellos. Sin trabajadores
# paralelos, que no caben en los 64 MB de /dev/shm del contenedor.
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c 'SET max_parallel_maintenance_workers = 0' -c 'VACUUM (ANALYZE)'
