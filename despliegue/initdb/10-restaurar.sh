#!/bin/bash
# Primer arranque de un volumen vacío: restaura la copia de 5433. El
# entrypoint de postgres no ejecuta un .dump por sí solo.
set -euo pipefail
pg_restore --exit-on-error -U "$POSTGRES_USER" -d "$POSTGRES_DB" /datos/boe_demo.dump
# pg_restore no deja estadísticas: sin ANALYZE la copia sale "sana" y la lectura
# de cobertura de concesiones tarda 26,9 s en vez de 7,0 s hasta que autovacuum
# la analiza (PROGRESS §81). Así "sana" quiere decir también "con estadísticas".
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c ANALYZE
