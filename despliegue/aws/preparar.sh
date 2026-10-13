#!/bin/bash
# Prepara en el Mac lo que `pulumi up` sube (diseño 2026-10-13-demo-aws §5): el
# código confirmado como bundle de git, su revisión, y comprueba que el volcado
# de la copia tiene la última migración del código.
# Uso: despliegue/aws/preparar.sh   (sale con 2, diciendo por qué, si algo falta)
set -euo pipefail
RAIZ=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
cd "$RAIZ"

if [ -n "$(git status --porcelain)" ]; then
  echo "hay cambios sin confirmar: el bundle sólo lleva lo confirmado; confirma o aparta antes" >&2
  exit 2
fi

VOLCADO=despliegue/datos/boe_demo.dump
ULTIMA=$(basename "$(ls migraciones/*.sql | tail -1)" .sql)
if [ ! -f "$VOLCADO" ]; then
  echo "falta $VOLCADO; hazlo (sólo lee 5433) con:" >&2
  echo "  mkdir -p despliegue/datos && docker exec boe-agent-db-1 pg_dump -Fc" \
    "--exclude-table=chunk -U boe -d boe > $VOLCADO" >&2
  exit 2
fi
if ! docker run --rm -i pgvector/pgvector:pg16 pg_restore --data-only --table=migracion -f - \
     <"$VOLCADO" | awk -F'\t' -v m="$ULTIMA" '$1 == m {hay = 1} END {exit !hay}'; then
  echo "el volcado no tiene $ULTIMA: es anterior al código; rehazlo (ver despliegue/LEEME.md)" >&2
  exit 2
fi

mkdir -p despliegue/aws/salida
git bundle create despliegue/aws/salida/boe-agent.bundle HEAD
git rev-parse HEAD >despliegue/aws/salida/REVISION
echo "listo: bundle de $(cat despliegue/aws/salida/REVISION), volcado con $ULTIMA"
