#!/bin/bash
# Prepares on the Mac what `pulumi up` uploads: the committed code as a git bundle and its
# revision. Checks first that the dump has the code's last migration.
# Usage: deploy/aws/prepare.sh   (exits 2, saying why, if something is missing)
set -euo pipefail
ROOT=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
cd "$ROOT"

if [ -n "$(git status --porcelain)" ]; then
  echo "there are uncommitted changes and the bundle only carries commits: commit them or set them aside" >&2
  exit 2
fi

DUMP=deploy/data/boe_demo.dump
LATEST=$(basename "$(ls migrations/*.sql | tail -1)" .sql)
if [ ! -f "$DUMP" ]; then
  echo "$DUMP is missing; make it (this only reads 5433) with:" >&2
  echo "  mkdir -p deploy/data && docker exec boe-agent-db-1 pg_dump -Fc" \
    "--exclude-table=chunk --no-privileges -U boe -d boe > $DUMP" >&2
  exit 2
fi
# The rows are read apart, with no pipe into awk, so that a Docker failure is not reported as an
# old dump. `2>` goes before `<` so that a dump that cannot be opened leaves its error in the file.
ERRORS=$(mktemp "${TMPDIR:-/tmp}/prepare.XXXXXX")
trap 'rm -f "$ERRORS"' EXIT
rc=0
ROWS=$(docker run --rm -i --pull never pgvector/pgvector:pg16 \
  pg_restore --data-only --table=migrations -f - 2>"$ERRORS" <"$DUMP") || rc=$?
if [ "$rc" -ne 0 ]; then
  echo "could not read the dump: docker run ... pg_restore exited with $rc:" >&2
  cat "$ERRORS" >&2
  exit 2
fi
if ! awk -F'\t' -v m="$LATEST" '$1 == m {found = 1} END {exit !found}' <<<"$ROWS"; then
  echo "the dump does not have $LATEST: it is older than the code; make it again (see deploy/README.md)" >&2
  exit 2
fi

mkdir -p deploy/aws/output
git bundle create deploy/aws/output/boe-agent.bundle HEAD
git rev-parse HEAD >deploy/aws/output/REVISION
echo "ready: bundle of $(cat deploy/aws/output/REVISION), dump with $LATEST"
