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
# Por qué leer las filas aparte y no en una tubería hacia awk: un fallo de docker (no
# corre, falta la imagen, el volcado no se lee) no debe decirse como un volcado viejo.
# Por qué `2>` antes de `<`: si el volcado no se puede abrir, ese error va al fichero.
ERRORES=$(mktemp "${TMPDIR:-/tmp}/preparar.XXXXXX")
trap 'rm -f "$ERRORES"' EXIT
rc=0
FILAS=$(docker run --rm -i --pull never pgvector/pgvector:pg16 \
  pg_restore --data-only --table=migracion -f - 2>"$ERRORES" <"$VOLCADO") || rc=$?
if [ "$rc" -ne 0 ]; then
  echo "no pude leer el volcado: docker run … pg_restore salió con $rc:" >&2
  cat "$ERRORES" >&2
  exit 2
fi
if ! awk -F'\t' -v m="$ULTIMA" '$1 == m {hay = 1} END {exit !hay}' <<<"$FILAS"; then
  echo "el volcado no tiene $ULTIMA: es anterior al código; rehazlo (ver despliegue/LEEME.md)" >&2
  exit 2
fi

mkdir -p despliegue/aws/salida
git bundle create despliegue/aws/salida/boe-agent.bundle HEAD
git rev-parse HEAD >despliegue/aws/salida/REVISION
echo "listo: bundle de $(cat despliegue/aws/salida/REVISION), volcado con $ULTIMA"
