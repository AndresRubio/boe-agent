#!/bin/bash
# The scheduled pipeline's wrapper on the Mac: waits for Docker and the 5433 database, runs the
# image `boe-pipeline:pinned`, keeps its output in the day's log and posts the `alert.txt` the
# container writes to Notification Center.
#
# It exits with the container's code, or 69 if it refused to run, 124 if the run passed its
# deadline, or 128 plus the signal's number if TERM, INT or HUP stopped the run. What each code
# means, and what to do after it: deploy/README.md, "The pipeline on the Mac".
#
# It runs under macOS's bash 3.2, with no `set -e`: the container's code is read after the run.
#
# Variables, with their defaults:
#   BOE_PIPELINE_ENV_FILE      $HOME/.config/boe-agent/pipeline.env
#   BOE_PIPELINE_LOGS          $HOME/Library/Logs/boe-agent
#   BOE_PIPELINE_WAIT          300 (seconds) for Docker and the database
#   BOE_PIPELINE_DEADLINE      21600 (one second steps, about 6 h) that the run may last
#   BOE_PIPELINE_GRACE         60 (seconds) that `docker stop` gives the container, and that
#                              `osascript` and the `docker run` client get
#   BOE_PIPELINE_DOCKER_PATHS  where to look for `docker` after PATH
# The plist's ExitTimeOut is 300 because launchd kills the job that long after its TERM, and a slow
# stop takes about 4 times the grace. A larger grace needs a larger ExitTimeOut.

set -u

# launchd's PATH lacks Docker Desktop's link. These go last, so that the tests' fake programs win.
PATH="$PATH:${BOE_PIPELINE_DOCKER_PATHS:-/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin}"

REPOSITORY=$(cd "$(dirname "$0")/../.." && pwd -P)
ENV_FILE=${BOE_PIPELINE_ENV_FILE:-$HOME/.config/boe-agent/pipeline.env}
LOGS=${BOE_PIPELINE_LOGS:-$HOME/Library/Logs/boe-agent}
WAIT=${BOE_PIPELINE_WAIT:-300}
RAW_DEADLINE=${BOE_PIPELINE_DEADLINE:-21600}
RAW_GRACE=${BOE_PIPELINE_GRACE:-60}
# A refusal before the validation already posts an alert, and `notify` needs a number.
GRACE=60
DATA=$REPOSITORY/deploy/data
DB_CONTAINER=boe-agent-db-1
PIPELINE_CONTAINER=boe-pipeline
LOG=$LOGS/pipeline-$(date +%Y-%m-%d).log

mkdir -p "$LOGS" "$DATA"

write_log() {
    printf '%s\n' "$1" >> "$LOG"
}

log_end() {
    write_log "== $(date '+%Y-%m-%d %H:%M:%S') pipeline: end with code $1"
}

# Waits for process $1 to die, up to $2 one second steps. Returns 0 if it died and 1 if it is still
# alive. It counts steps and not `$SECONDS`, so a Mac that sleeps does not use up the deadline. The
# first five probes, a tenth of a second each, do not count: a short command costs no whole second.
wait_for() {
    local pid=$1 limit=$2 steps=0 quick=0
    while kill -0 "$pid" 2> /dev/null; do
        if [ "$quick" -lt 5 ]; then
            sleep 0.1
            quick=$((quick + 1))
            continue
        fi
        if [ "$steps" -ge "$limit" ]; then
            return 1
        fi
        sleep 1
        steps=$((steps + 1))
    done
    return 0
}

# `with_deadline N command...` returns the command's code, or 124 if it used up its N one second
# steps: it then gets TERM and, a step later, KILL. The command goes to the background in here, so
# `$(with_deadline ...)` still reads its output.
with_deadline() {
    local limit=$1 pid
    shift
    "$@" &
    pid=$!
    if wait_for "$pid" "$limit"; then
        wait "$pid"
        return $?
    fi
    kill -TERM "$pid" 2> /dev/null
    if ! wait_for "$pid" 1; then
        kill -KILL "$pid" 2> /dev/null
    fi
    { wait "$pid"; } 2> /dev/null
    return 124
}

# Posts a text to Notification Center. The text is an argument (`on run argv`), so no quote in it can
# run anything. `system attribute` would read it as MacRoman and break the accents. A failure only
# leaves its code in the log.
notify() {
    with_deadline "$GRACE" osascript -e 'on run argv' \
        -e 'display notification (item 1 of argv) with title "boe-agent"' \
        -e 'end run' -- "$1" > /dev/null 2>&1
    posted=$?
    if [ "$posted" -ne 0 ]; then
        write_log "The alert could not be posted: osascript exited with code $posted."
    fi
}

# Logs the reason, posts it and exits 69 without running the container.
refuse() {
    write_log "$1"
    notify "$1"
    exit 69
}

# The file's mode in octal: `stat -c` is Linux's form and `stat -f` macOS's.
mode_of() {
    stat -c %a "$1" 2> /dev/null || stat -f %Lp "$1" 2> /dev/null
}

# What is left of WAIT for the next probe, never less than MIN_PROBE: a healthy probe takes a second
# or two on a loaded Mac, and the last one must not be cut just for coming late.
MIN_PROBE=5
time_left() {
    local n=$((WAIT - (SECONDS - started)))
    if [ "$n" -lt "$MIN_PROBE" ]; then
        n=$MIN_PROBE
    fi
    echo "$n"
}

# Whether Docker answers and the 5433 database is healthy. If not, leaves the reason in `cause`.
cause=""
ready() {
    if ! with_deadline "$(time_left)" docker info > /dev/null 2>&1; then
        cause="Docker did not answer"
        return 1
    fi
    health=$(with_deadline "$(time_left)" docker inspect -f '{{.State.Health.Status}}' "$DB_CONTAINER" 2> /dev/null)
    if [ "$?" -eq 124 ]; then
        cause="Docker did not answer docker inspect"
        return 1
    fi
    if [ "$health" != "healthy" ]; then
        cause="$DB_CONTAINER was not healthy"
        return 1
    fi
    return 0
}

write_log "== $(date '+%Y-%m-%d %H:%M:%S') pipeline: start"

# Its modification time tells an alert of this run from an older one.
marker=$(mktemp "${TMPDIR:-/tmp}/boe-pipeline-marker.XXXXXX") || refuse "The pipeline did not run: the start marker could not be created."
trap 'rm -f "$marker"' EXIT

if [ ! -f "$ENV_FILE" ]; then
    refuse "The pipeline did not run: the environment file $ENV_FILE does not exist."
fi
mode=$(mode_of "$ENV_FILE")
if [ "$mode" != "600" ]; then
    refuse "The pipeline did not run: the environment file $ENV_FILE must have mode 600 and has ${mode:-unknown}."
fi

# `check_integer NAME VALUE WHAT [no_zero]` refuses unless VALUE is only digits, 9 at most (more can
# overflow bash 3.2's arithmetic) and, with `no_zero`, not 0. With `set -u`, a value that is no
# integer would end the script with 1 and no alert.
check_integer() {
    local bad=0
    case "$2" in
        ''|*[!0-9]*) bad=1 ;;
    esac
    if [ "$bad" -eq 0 ] && [ "${#2}" -gt 9 ]; then
        bad=1
    fi
    if [ "$bad" -eq 0 ] && [ "${4:-}" = no_zero ] && [ "$((10#$2))" -eq 0 ]; then
        bad=1
    fi
    if [ "$bad" -eq 1 ]; then
        refuse "The pipeline did not run: $1 must be $3 and is $2."
    fi
}
check_integer BOE_PIPELINE_WAIT "$WAIT" "a whole number of seconds, of up to 9 digits,"
check_integer BOE_PIPELINE_DEADLINE "$RAW_DEADLINE" "a positive whole number of up to 9 digits" no_zero
check_integer BOE_PIPELINE_GRACE "$RAW_GRACE" "a positive whole number of up to 9 digits" no_zero
# `10#`: bash reads `08` and `09` as invalid octal.
WAIT=$((10#$WAIT))
DEADLINE=$((10#$RAW_DEADLINE))
GRACE=$((10#$RAW_GRACE))

started=$SECONDS
while ! ready; do
    remaining=$((WAIT - (SECONDS - started)))
    if [ "$remaining" -le 0 ]; then
        refuse "The pipeline did not run: $cause after ${WAIT} s."
    fi
    pause=5
    if [ "$remaining" -lt "$pause" ]; then
        pause=$remaining
    fi
    sleep "$pause"
done

# Stops the container and the `docker run` client, for the deadline and the signals. `docker stop -t`
# sends TERM and, after the grace, KILL; if the daemon does not answer in twice the grace it is given
# up. The client then gets the grace, and is killed with its children if it is still alive.
run_pid=""
run_ended=0
stopping=0
stop_failed=0
stop_run() {
    stopping=1
    with_deadline $((2 * GRACE)) docker stop -t "$GRACE" "$PIPELINE_CONTAINER" >> "$LOG" 2>&1
    stop_code=$?
    write_log "docker stop exited with code $stop_code."
    if [ "$stop_code" -ne 0 ]; then
        stop_failed=1
    fi
    if [ -n "$run_pid" ]; then
        if ! wait_for "$run_pid" "$GRACE"; then
            write_log "The docker run client was still alive after the grace (BOE_PIPELINE_GRACE=$GRACE); it was killed with its children."
            pkill -KILL -P "$run_pid" 2> /dev/null
            kill -KILL "$run_pid" 2> /dev/null
        fi
        { wait "$run_pid"; } 2> /dev/null
    fi
}

# Whether there is a run to stop. While its pid is unknown it counts as alive: it may be starting.
run_alive() {
    if [ "$run_ended" -eq 1 ]; then
        return 1
    fi
    if [ -z "$run_pid" ]; then
        return 0
    fi
    kill -0 "$run_pid" 2> /dev/null
}

# The sentence the alert adds when `docker stop` failed or did not answer.
may_still_run() {
    if [ "$stop_failed" -eq 1 ]; then
        printf ' %s may still be running.' "$PIPELINE_CONTAINER"
    fi
}

# Signal $1, number $2. If the run already ended there is nothing to stop: it is logged and the
# wrapper goes on with the run's code. A second signal during the stop does not restart it.
on_signal() {
    if [ "$stopping" -eq 1 ]; then
        return
    fi
    if ! run_alive; then
        write_log "== $(date '+%Y-%m-%d %H:%M:%S') pipeline: signal $1 received after the run ended; there is no container to stop"
        return
    fi
    write_log "== $(date '+%Y-%m-%d %H:%M:%S') pipeline: signal $1 received; stopping the container"
    stop_run
    log_end $((128 + $2))
    notify "The pipeline stopped because the wrapper received signal $1. If it had not written its row yet, the runs table does not have it, and the next run charges an attempt to the day it had in progress. See the log $LOG.$(may_still_run)"
    exit $((128 + $2))
}

# Trapped only from here: before the run there is no container to stop.
trap 'on_signal TERM 15' TERM
trap 'on_signal INT 2' INT
trap 'on_signal HUP 1' HUP

# `--pull never`: without `boe-pipeline:pinned` it fails at once and does not search Docker Hub.
caffeinate -is docker run --rm --pull never --name "$PIPELINE_CONTAINER" --env-file "$ENV_FILE" \
    -v "$DATA:/data" boe-pipeline:pinned >> "$LOG" 2>&1 &
run_pid=$!
if ! wait_for "$run_pid" "$DEADLINE"; then
    now=$(date '+%Y-%m-%d %H:%M:%S')
    # Checked again: the run may have ended since the last step, and stopping a container that is gone
    # would post a false "may still be running".
    if run_alive; then
        write_log "== $now pipeline: the deadline of $DEADLINE one second steps with the Mac awake ran out; stopping the container"
        stop_run
        log_end 124
        notify "The pipeline passed its deadline of $DEADLINE one second steps with the Mac awake and was stopped. If it had not written its row yet, the runs table does not have it, and the next run charges an attempt to the day it had in progress. See the log $LOG.$(may_still_run)"
        exit 124
    fi
    write_log "== $now pipeline: the run ended just as the deadline ran out; nothing to stop"
fi
wait "$run_pid"
code=$?
run_ended=1
log_end "$code"

# The container's alert, if it belongs to this run and is not empty. `! -ot` and not `-nt`: an alert
# written in the same second as the marker still counts.
alert=$DATA/alert.txt
if [ -s "$alert" ] && [ ! "$alert" -ot "$marker" ]; then
    notify "$(cat "$alert")"
elif [ "$code" -eq 2 ]; then
    notify "The pipeline refused to start (code 2): a configuration variable is missing or the schema is not the expected one. See the log $LOG."
elif [ "$code" -eq 3 ]; then
    notify "The pipeline did not run: another command held the run lock (code 3)."
elif [ "$code" -ne 0 ]; then
    notify "The pipeline ended with code $code and left no alert: Docker or the container failed. See the log $LOG."
fi

exit "$code"
