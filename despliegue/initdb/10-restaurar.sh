#!/bin/bash
# Primer arranque de un volumen vacío: restaura la copia de 5433. El
# entrypoint de postgres no ejecuta un .dump por sí solo.
set -euo pipefail
pg_restore --exit-on-error -U "$POSTGRES_USER" -d "$POSTGRES_DB" /datos/boe_demo.dump
