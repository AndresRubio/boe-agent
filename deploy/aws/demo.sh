#!/bin/bash
# The demo on AWS from the Mac. Reads the instance, the region, the database and (`events`) the
# log group from `pulumi stack output` of the `demo` stack. Runs from any folder.
#   start              starts the database and the instance and waits for the web (20 min)
#   stop               stops the instance and then the database: you pay only for the disks
#   status             whether they are running, whether the first boot finished, and the switch
#   tunnel [port]      http://localhost:<port> (8080 by default) -> its 127.0.0.1:8000
#   logs               the last lines of the boot and of the web
#   cloudwatch on|off  sends or stops sending the web's log to CloudWatch; recreates the web
#   events [since]     the web's log in CloudWatch, live (since 1h by default)
set -euo pipefail
# The AWS CLI pipes its output through `less`, where `logs` would stop.
export AWS_PAGER=""
USAGE="usage: demo.sh start | stop | status | tunnel [local-port] | logs"
USAGE+=" | cloudwatch on|off | events [since]"
if [ $# -lt 1 ]; then echo "$USAGE" >&2; exit 2; fi
case "$1" in
  start | stop | status | tunnel | logs | cloudwatch | events) ;;
  *) echo "$USAGE" >&2; exit 2 ;;
esac
# Arguments are checked before asking Pulumi or AWS anything. No leading zeros: AWS may not read
# them the same way.
PORT=${2:-8080}
if [ "$1" = tunnel ]; then
  case "$PORT" in
    "" | 0* | *[!0-9]*) BAD_PORT=1 ;;
    *) if [ ${#PORT} -gt 5 ] || [ "$PORT" -gt 65535 ]; then BAD_PORT=1; fi ;;
  esac
  if [ -n "${BAD_PORT:-}" ]; then
    echo "demo.sh tunnel: the local port goes from 1 to 65535, not '$PORT'" >&2
    echo "$USAGE" >&2
    exit 2
  fi
fi
if [ "$1" = cloudwatch ]; then
  case "${2:-}" in
    on | off) ;;
    *)
      echo "demo.sh cloudwatch: on or off, not '${2:-}'" >&2
      echo "$USAGE" >&2
      exit 2
      ;;
  esac
fi
cd "$(dirname "$0")"
# `--stack demo`: the selected stack is noted per folder, and another clone or worktree has none.
ID=$(pulumi stack output --stack demo idInstancia)
REGION=$(pulumi stack output --stack demo region)
DB_ID=$(pulumi stack output --stack demo idBase)
COMPOSE=/opt/boe-demo/repo/deploy/aws/compose.sh
BOOT_STATE='test -f /opt/boe-demo/READY && echo "first boot: finished"'
BOOT_STATE+=' || echo "first boot: in progress"'

aws_() { aws --region "$REGION" "$@"; }

instance_state() {
  aws_ ec2 describe-instances --instance-ids "$ID" \
    --query 'Reservations[0].Instances[0].State.Name' --output text
}

database_state() {
  aws_ rds describe-db-instances --db-instance-identifier "$DB_ID" \
    --query 'DBInstances[0].DBInstanceStatus' --output text
}

# Leaves the database available: starts a stopped one, and lets one that is stopping finish first.
# 60 rounds of 30 s: 30 min. A passing AWS error is one more round.
start_database() {
  local state
  for _ in $(seq 1 60); do
    state=$(database_state) || state="no answer"
    case "$state" in
      available) return 0 ;;
      stopped) aws_ rds start-db-instance --db-instance-identifier "$DB_ID" >/dev/null || true ;;
    esac
    sleep 30
  done
  echo "the database did not become available in 30 min: demo.sh status" >&2
  return 1
}

# Stops the database. Only an available one can be stopped, so it waits for one that is starting,
# being modified or backed up. 60 rounds of 30 s: 30 min.
stop_database() {
  local state notified=""
  for _ in $(seq 1 60); do
    state=$(database_state) || state="no answer"
    case "$state" in
      available)
        if aws_ rds stop-db-instance --db-instance-identifier "$DB_ID" >/dev/null; then
          echo "database stopping: you pay only for the disks"
          return 0
        fi ;;
      stopped | stopping)
        echo "database stopped"
        return 0 ;;
      # AWS's error already went to stderr; the next round looks again.
      "no answer") ;;
      *)
        if [ -z "$notified" ]; then
          echo "the database is '$state': waiting until it can be stopped (up to 30 min)"
          notified=1
        fi ;;
    esac
    sleep 30
  done
  echo "the database is still '$state' after 30 min: run demo.sh stop again" >&2
  return 1
}

# Runs a shell command on the instance through SSM and prints `Status<TAB>output` (Status is
# Success, Failed...); the output's other lines follow as they are. Returns 1, with AWS's error on
# stderr, if SSM does not accept the command, for instance while its agent is not registered.
remote() {
  local parameters command_id
  parameters=$(python3 -c 'import json, sys; print(json.dumps({"commands": [sys.argv[1]]}))' "$1")
  command_id=$(aws_ ssm send-command --instance-ids "$ID" --document-name AWS-RunShellScript \
    --parameters "$parameters" --query Command.CommandId --output text) || return 1
  aws_ ssm wait command-executed --command-id "$command_id" --instance-id "$ID" 2>/dev/null || true
  aws_ ssm get-command-invocation --command-id "$command_id" --instance-id "$ID" \
    --query '[Status, StandardOutputContent]' --output text
}

# Waits for the web to answer, up to 40 attempts of 30 s (20 min), and ends the script: "ready"
# and 0, or the last AWS error and 1.
wait_for_web() {
  # The output is captured, with no pipe into `grep -q`: grep leaves at the first match and, with
  # pipefail, the writer's SIGPIPE makes the `if` false.
  ERRORS=$(mktemp "${TMPDIR:-/tmp}/demo-wait.XXXXXX")
  trap 'rm -f "$ERRORS"' EXIT
  LAST_ERROR=""
  PROBE='test -f /opt/boe-demo/READY && curl -fsS -o /dev/null http://127.0.0.1:8000/'
  for _ in $(seq 1 40); do
    RESULT=$(remote "$PROBE" 2>"$ERRORS") || RESULT=""
    # Always read, so that an attempt without an error clears the previous one.
    LAST_ERROR=$(cat "$ERRORS")
    case "$RESULT" in
      Success*)
        echo "ready: demo.sh tunnel"
        exit 0
        ;;
    esac
    sleep 30
  done
  echo "no answer in 20 min: demo.sh logs" >&2
  if [ -n "$LAST_ERROR" ]; then
    echo "the last AWS error:" >&2
    echo "$LAST_ERROR" >&2
  fi
  exit 1
}

# The switch's command on the instance ($1: on or off). An instance without compose.sh was booted
# with older code, and nothing is written there. If the web exists, `up` recreates it with the new
# switch (--no-deps, because the base file makes it depend on db, which does not exist on AWS). If
# not, no container is touched: the boot reads the switch when it creates the web.
# A failing `ps` is not "the web does not exist", so it stops the command. SSM only returns
# stdout, so the errors are printed there. That of `ps` goes through a file, so that a warning is
# not read as the container's id.
switch_command() {
  cat <<END
[ -x $COMPOSE ] || { echo "the instance has no $COMPOSE: pulumi up replaces it"; exit 1; }
printf '%s\n' $1 >/opt/boe-demo/cloudwatch || { echo "switch not written: could not write /opt/boe-demo/cloudwatch"; exit 1; }
E=\$(mktemp) || { echo "switch '$1' written; mktemp failed and the web was not touched"; exit 1; }
trap 'rm -f "\$E"' EXIT
if ! W=\$($COMPOSE ps -a -q web 2>"\$E"); then
  echo "switch '$1' written; compose.sh ps failed and the web was not touched:"
  cat "\$E"
  exit 1
fi
if [ -n "\$W" ]; then
  if ! U=\$($COMPOSE up -d --no-deps web 2>&1); then
    echo "switch '$1' written; the web was not recreated (compose.sh up failed):"
    printf '%s\n' "\$U"
    exit 1
  fi
fi
$BOOT_STATE
END
}

# What `status` asks the instance, in one SSM command: whether the boot finished, the switch as
# compose.sh reads it, and the driver the web was created with. The driver is what really sends;
# the switch only says what the next `up` will use. Without compose.sh, or when `ps` or `docker
# inspect` fails, the driver is "unknown": saying "not created", or advising a restart of the
# web, would have no evidence.
status_command() {
  cat <<END
$BOOT_STATE
S=\$(cat /opt/boe-demo/cloudwatch 2>/dev/null || echo on)
D="not created"
if [ ! -x $COMPOSE ]; then
  D="unknown (the instance has no compose.sh)"
elif ! W=\$($COMPOSE ps -a -q web 2>/dev/null); then
  D="unknown (compose.sh failed)"
elif [ -n "\$W" ]; then
  D=\$(docker inspect -f '{{.HostConfig.LogConfig.Type}}' "\$W" 2>/dev/null) || D="unknown (docker inspect failed)"
fi
echo "cloudwatch: switch \$S; web log: \$D"
case "\$S \$D" in
  "on awslogs" | "off json-file" | *" not created" | *" unknown "*) ;;
  *) echo "cloudwatch: they do not match; demo.sh cloudwatch \$S makes them match (restarts the web)" ;;
esac
END
}

case "$1" in
  start)
    # The database first: starting both at once shortens the wait, and a web that arrives before
    # the database exits 2 and Docker starts it again.
    if [ "$(database_state)" = stopped ]; then
      aws_ rds start-db-instance --db-instance-identifier "$DB_ID" >/dev/null
    fi
    aws_ ec2 start-instances --instance-ids "$ID" >/dev/null
    aws_ ec2 wait instance-running --instance-ids "$ID"
    echo "running; waiting for the database"
    start_database
    echo "running; waiting for the web (up to 20 min; longer the first time: it downloads and bakes)"
    wait_for_web
    ;;
  stop)
    aws_ ec2 stop-instances --instance-ids "$ID" >/dev/null
    aws_ ec2 wait instance-stopped --instance-ids "$ID"
    echo "instance stopped"
    stop_database
    ;;
  status)
    STATE=$(instance_state)
    echo "instance $ID: $STATE"
    echo "database $DB_ID: $(database_state)"
    if [ "$STATE" = running ]; then
      # InvalidInstanceId is send-command's error while the SSM agent is not registered; any other
      # is reported. An agent that will never register (no instance profile, no route to SSM)
      # gives it too: more than 10 min after the start, it is not a slow boot.
      ERRORS=$(mktemp "${TMPDIR:-/tmp}/demo-status.XXXXXX")
      trap 'rm -f "$ERRORS"' EXIT
      if ! remote "$(status_command)" 2>"$ERRORS"; then
        if grep -qF '(InvalidInstanceId) when calling the SendCommand operation' "$ERRORS"; then
          echo "first boot: in progress (SSM does not see it yet)"
        else
          cat "$ERRORS" >&2
          exit 1
        fi
      fi
    fi
    ;;
  tunnel)
    echo "open http://localhost:$PORT (Ctrl-C closes the tunnel)"
    aws_ ssm start-session --target "$ID" --document-name AWS-StartPortForwardingSession \
      --parameters "{\"portNumber\":[\"8000\"],\"localPortNumber\":[\"$PORT\"]}"
    ;;
  logs)
    # Filtered before `tail` and on the instance: the progress of `ollama pull` fills the log, and
    # this way the 50 lines are steps. There is no pipefail there, so grep's exit does not count.
    NO_PROGRESS="grep -v -E 'pulling|verifying sha256|writing manifest' /var/log/boe-demo.log"
    remote "$NO_PROGRESS | tail -n 50; $COMPOSE logs --tail 50 web"
    ;;
  cloudwatch)
    STATE=$(instance_state)
    if [ "$STATE" != running ]; then
      echo "instance $ID: $STATE; the switch lives on it: run demo.sh start first" >&2
      exit 1
    fi
    RESULT=$(remote "$(switch_command "$2")") || exit 1
    case "$RESULT" in
      Success*) ;;
      Pending* | InProgress* | Delayed*)
        # `remote` gives up on SSM after 100 s (5 s x 20) and the command may go on with the web's
        # `up`, so this is not a failure and nothing is confirmed.
        echo "the switch command is still running on the instance (SSM stopped waiting for it):" >&2
        echo "in a few minutes demo.sh status will show the switch and what the web logs with" >&2
        exit 1
        ;;
      *)
        echo "the switch command failed on the instance:" >&2
        echo "$RESULT" >&2
        exit 1
        ;;
    esac
    echo "CloudWatch switch: $2"
    case "$RESULT" in
      *"first boot: finished"*)
        echo "waiting for the web to answer (a minute, or about 4 if Ollama unloaded the model from memory)"
        wait_for_web
        ;;
      *) echo "the first boot has not finished: the web will use this switch (if the boot stopped: README, \"If the first boot stops\")" ;;
    esac
    ;;
  events)
    # Read here and not above: an older stack lacks this output, and that would break every
    # command until the next `pulumi up`.
    GROUP=$(pulumi stack output --stack demo grupoRegistro)
    aws_ logs tail "$GROUP" --follow --since "${2:-1h}" --format short
    ;;
esac
