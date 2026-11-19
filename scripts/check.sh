#!/usr/bin/env bash
# Runs the offline checks of .github/workflows/comprobaciones.yml, for work not yet pushed.
# Every step runs even after one fails, and the failed ones are listed last.
#
# Not covered, because it needs Docker, a database or the network:
#   - the `suite` job runs `uv run pytest -n auto`, which includes the `db` tests (Docker).
#     Here only the smoke layer runs: not db, not red, not modelo, not imagen.
#   - the `aws` job (`docker pull ubuntu:latest`, then the despliegue/aws suite) needs Docker.
#   - `uv sync --locked` is replaced by `uv run --locked --extra dev`, which also fails on a stale uv.lock.
#
# A pass is recorded against the hash of the working tree, in the git directory, so a second
# run on an unchanged tree ends at once. --force runs the checks anyway.
#
# Each run that checks writes its whole output, stderr included, to a file of its own in
# boe-agent-check-logs/, in this checkout's own git directory, and the newest 20 stay. A failed run
# prints that file's path last, so a failing test's name is still there when the terminal output
# was cut. Outside a checkout the file comes from mktemp. The output goes through tee, so ruff and
# pytest print no colours.
set -u
cd "$(dirname "$0")/.." || exit 2

force=
case "${1:-}" in
  "") ;;
  --force) force=1 ;;
  *)
    echo "usage: scripts/check.sh [--force]" >&2
    exit 2
    ;;
esac

git_dir="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || git_dir=
stamps="$git_dir/boe-agent-checked"

# The tree a commit of everything here would have, ignored files aside. It works on a copy of
# the index, so the real index stays as it is. Prints nothing and fails outside a checkout.
working_tree() {
  local index copy status=1
  [ -n "$git_dir" ] || return 1
  index="$(git rev-parse --git-path index 2>/dev/null)" || return 1
  copy="$(mktemp "$git_dir/boe-agent-check-index.XXXXXX")" || return 1
  if { [ ! -f "$index" ] || cp -p "$index" "$copy"; } &&
    GIT_INDEX_FILE="$copy" git add -A >/dev/null 2>&1; then
    GIT_INDEX_FILE="$copy" git write-tree
    status=$?
  fi
  rm -f "$copy"
  return $status
}

tree="$(working_tree)" || tree=

if [ -z "$force" ] && [ -n "$tree" ] && [ -e "$stamps/$tree" ]; then
  echo "==> already checked: this exact tree passed; --force runs the checks again"
  exit 0
fi

keep=20
# Leaves the newest $keep logs. Their names start with the time, so the oldest sort first.
prune_logs() {
  set -- "$logs"/*
  while [ "$#" -gt "$keep" ]; do
    rm -f "$1"
    shift
  done
}

log=
own_git_dir="$(git rev-parse --path-format=absolute --git-dir 2>/dev/null)" || own_git_dir=
if [ -n "$own_git_dir" ]; then
  logs="$own_git_dir/boe-agent-check-logs"
  # In UTC, so the names keep their order across a change of clocks.
  mkdir -p "$logs" && log="$(mktemp "$logs/$(date -u '+%Y%m%d-%H%M%S')-XXXXXX")" && prune_logs
fi
[ -n "$log" ] || log="$(mktemp "${TMPDIR:-/tmp}/boe-agent-check.XXXXXX")" || log=/dev/null
echo "==> tree ${tree:-unknown}, $(date '+%Y-%m-%d %H:%M:%S')" >"$log" || log=/dev/null

say() {
  printf '%s\n' "$1"
  printf '%s\n' "$1" >>"$log"
}

failed=
# The pipeline runs in this shell, so a run stopped with SIGTERM starts no further step.
step() {
  local line
  line="$(printf '%q ' "$@")"
  say "==> $line"
  "$@" 2>&1 | tee -a "$log"
  [ "${PIPESTATUS[0]}" -eq 0 ] || failed="$failed
    $line"
}

# Ctrl-C reaches uv too, which exits 130 instead of dying of the signal (measured 2026-11-19), and
# bash would then go on to the next step.
trap 'exit 130' INT
step uv run --locked --extra dev ruff check
step uv run --locked --extra dev mypy
step uv run --locked --extra dev pytest -n auto -m "not db and not red and not modelo and not imagen"
if [ -n "$failed" ]; then
  say "==> failed:$failed"
  # A forced run that fails takes back an earlier pass on this tree.
  [ -n "$tree" ] && rm -f "$stamps/$tree"
  # No "==> " here: the commit gate reads every such line as a step.
  echo "full output: $log"
  exit 1
fi
say "==> all checks passed"

# The hash is taken again because a file edited during the run may not be what the checks saw.
if [ -z "$tree" ]; then
  echo "==> could not hash the working tree, so this pass is not recorded"
elif [ "$(working_tree)" != "$tree" ]; then
  echo "==> the working tree changed during the run, so this pass is not recorded"
elif ! { mkdir -p "$stamps" && touch "$stamps/$tree"; }; then
  echo "==> could not record this pass in $stamps"
fi
