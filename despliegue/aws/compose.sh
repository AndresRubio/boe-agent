#!/bin/bash
# La orden `docker compose` de la demo en la instancia, la única (diseño
# 2026-10-29-registro-cloudwatch §5): la usan el arranque, demo.sh y el LEEME. Lee el
# interruptor del registro en $RAIZ/cloudwatch (si o no; sin fichero, si) y añade
# compose.cloudwatch.yml cuando dice si. Pasa sus argumentos tal cual.
# Por qué una sola orden: un `up` con otros ficheros recrearía la web con otro registro.
set -euo pipefail
# Por qué la variable: las pruebas ponen una carpeta temporal en lugar de /opt/boe-demo.
RAIZ=${BOE_DEMO_RAIZ:-/opt/boe-demo}
INTERRUPTOR=si
if [ -f "$RAIZ/cloudwatch" ]; then
  INTERRUPTOR=$(cat "$RAIZ/cloudwatch")
fi
FICHEROS=(-f despliegue/docker-compose.demo.yml -f despliegue/compose.aws.yml)
case "$INTERRUPTOR" in
  si) FICHEROS+=(-f despliegue/compose.cloudwatch.yml) ;;
  no) ;;
  *)
    echo "compose.sh: $RAIZ/cloudwatch dice '$INTERRUPTOR' y sólo vale si o no" >&2
    exit 2
    ;;
esac
cd "$RAIZ/repo"
exec docker compose --env-file "$RAIZ/claves.env" "${FICHEROS[@]}" "$@"
