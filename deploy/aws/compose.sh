#!/bin/bash
# The demo's only `docker compose` command on the instance: the boot script, demo.sh and the
# README use it. It reads the log switch in $ROOT/cloudwatch (on or off; no file means on), adds
# compose.cloudwatch.yml when it is on, and passes its arguments as given.
# There is one command because an `up` with other files would recreate the web with another log.
set -euo pipefail
# The tests point BOE_DEMO_ROOT at a temporary folder.
ROOT=${BOE_DEMO_ROOT:-/opt/boe-demo}
SWITCH=on
if [ -f "$ROOT/cloudwatch" ]; then
  SWITCH=$(cat "$ROOT/cloudwatch")
fi
FILES=(-f deploy/docker-compose.demo.yml -f deploy/compose.aws.yml)
case "$SWITCH" in
  on) FILES+=(-f deploy/compose.cloudwatch.yml) ;;
  off) ;;
  *)
    echo "compose.sh: $ROOT/cloudwatch says '$SWITCH' and only on or off is valid" >&2
    exit 2
    ;;
esac
cd "$ROOT/repo"
exec docker compose --env-file "$ROOT/keys.env" "${FILES[@]}" "$@"
