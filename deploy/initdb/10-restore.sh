#!/bin/bash
# First start of an empty volume: restores the copy of 5433. The postgres entrypoint does not run
# a .dump by itself.
set -euo pipefail
pg_restore --exit-on-error -U "$POSTGRES_USER" -d "$POSTGRES_DB" /data/boe_demo.dump
# A dump of unfilled views restores without an error, and the web would answer 503.
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "DO \$\$ BEGIN IF EXISTS (SELECT FROM pg_matviews WHERE schemaname = 'public' AND NOT ispopulated) THEN RAISE EXCEPTION 'unfilled materialized views after the restore'; END IF; END \$\$"
# pg_restore leaves no statistics and no visibility map, and the coverage page is slow without
# them. No parallel workers: they do not fit in the container's 64 MB of /dev/shm.
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c 'SET max_parallel_maintenance_workers = 0' -c 'VACUUM (ANALYZE)'
