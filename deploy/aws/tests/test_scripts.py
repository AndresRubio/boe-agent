"""The Mac's two scripts: `demo.sh` against a fake `pulumi` and a fake `aws`, and `prepare.sh` with a
fake `docker`. No call reaches the network."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("script", ["prepare.sh", "demo.sh"])
def test_bash_accepts_the_syntax(script):
    subprocess.run(["bash", "-n", str(HERE / script)], check=True)


@pytest.mark.parametrize("arguments", [[], ["fly"]])
def test_demo_without_a_valid_command_prints_usage_and_exits_2(arguments):
    r = subprocess.run([str(HERE / "demo.sh"), *arguments], capture_output=True, text=True)
    assert r.returncode == 2
    assert r.stderr.startswith("usage: demo.sh start | stop | status | tunnel")


def fake(folder: Path, name: str, body: str) -> None:
    """A fake command in `folder` that notes its call in `$CALLS` and runs `body`."""
    file = folder / name
    file.write_text(f'#!/bin/bash\necho "{name} $*" >>"$CALLS"\n{body}')
    file.chmod(0o755)


#: AWS's errors: the SSM agent is not registered yet, permissions are missing, and a passing one.
UNREGISTERED = ("An error occurred (InvalidInstanceId) when calling the SendCommand operation: "
                "Instances [[i-0test]] not in a valid state for account 123456789012")
DENIED = ("An error occurred (AccessDeniedException) when calling the SendCommand operation: "
          "User: arn:aws:sts::123456789012:assumed-role/x is not authorized to perform: "
          "ssm:SendCommand")
TRANSIENT = ("An error occurred (Throttling) when calling the DescribeDBInstances operation: "
             "Rate exceeded")


@pytest.fixture
def cloud(tmp_path):
    """Runs `demo.sh` with fakes first on PATH. `ssm` says what send-command does:

    - `ok`: SSM answers that the first boot finished.
    - `unregistered` or `denied`: AWS's error.
    - `slow`: unregistered twice, and then the instance answers `Failed`.
    - `execute`: runs the command with `dash` like the instance (or `sh`), with `demo.instance` in
      place of `/var/log` and `/opt/boe-demo`. Like SSM, it returns only the standard output.
    - a state of SSM (`Pending`, `Cancelled`...): answered with no output and running nothing.

    `demo.instance` holds the real `compose.sh`. The fake `docker` has a web container if `web-created`
    exists, whose log driver is in the file `driver`, and fails or warns if `ps-fails`, `ps-warns` or
    `up-fails` exist. `sleep` does not wait."""
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    fake(stubs, "pulumi", 'case "${@: -1}" in idInstancia) echo i-0test ;;'
                          ' idBase) echo database-test ;; region) echo eu-west-1 ;;'
                          ' grupoRegistro) echo /test/stack-group ;; esac\n')
    fake(stubs, "aws", f'''echo "[${{AWS_PAGER-undefined}}]" >>"$CALLS.pager"
case "$*" in
  *describe-instances*) echo "${{EC2_STATE:-running}}" ;;
  *describe-db-instances*)
    n=$(( $(cat "$CALLS.ndb" 2>/dev/null || echo 0) + 1 )); echo "$n" >"$CALLS.ndb"
    if [ "$n" = "$DB_FAILS_AT" ]; then echo "{TRANSIENT}" >&2; exit 254; fi
    s=$(cat "$CALLS.db" 2>/dev/null || echo "$DB_STATE"); echo "$s"
    case "$s" in starting) echo available >"$CALLS.db" ;;
                 stopping) echo stopped >"$CALLS.db" ;; esac ;;
  *start-db-instance*) echo starting >"$CALLS.db" ;;
  *stop-db-instance*)
    if [ -n "$STOP_FAILS" ] && [ ! -f "$CALLS.stop" ]; then
      touch "$CALLS.stop"; echo "{TRANSIENT}" >&2; exit 254
    fi
    echo stopping >"$CALLS.db" ;;
  *send-command*)
    case "$SSM" in
      unregistered) echo "{UNREGISTERED}" >&2; exit 254 ;;
      denied) echo "{DENIED}" >&2; exit 254 ;;
      slow)
        n=$(( $(cat "$CALLS.n" 2>/dev/null || echo 0) + 1 )); echo "$n" >"$CALLS.n"
        if [ "$n" -le 2 ]; then echo "{UNREGISTERED}" >&2; exit 254; fi ;;
      execute)
        while [ "$1" != --parameters ]; do shift; done
        c=$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["commands"][0])' "$2")
        c=$(printf '%s' "$c" | sed "s|/var/log|$INSTANCE|g; s|/opt/boe-demo|$INSTANCE|g")
        shell=sh; if command -v dash >/dev/null; then shell=dash; fi
        rc=0; "$shell" -c "$c" >"$CALLS.output" 2>"$CALLS.errors" || rc=$?
        echo "$rc" >"$CALLS.rc" ;;
    esac
    echo cmd-1 ;;
  *get-command-invocation*)
    if [ "$SSM" = slow ]; then printf 'Failed\\t\\n'; exit 0; fi
    case "$SSM" in
      Pending | InProgress | Delayed | Cancelled | TimedOut) printf '%s\\t\\n' "$SSM"; exit 0 ;;
    esac
    if [ "$SSM" = execute ]; then
      if [ "$(cat "$CALLS.rc")" = 0 ]; then printf 'Success\\t'; else printf 'Failed\\t'; fi
      cat "$CALLS.output"; exit 0
    fi
    printf 'Success\\tfirst boot: finished\\n' ;;
esac
''')
    fake(stubs, "sleep", "")
    fake(stubs, "curl", "")
    fake(stubs, "docker", '''case "$*" in
  *" ps -a -q web")
    if [ -f "$INSTANCE/ps-fails" ]; then echo "broken ps: no region" >&2; exit 1; fi
    if [ -f "$INSTANCE/ps-warns" ]; then echo "warning: undefined variable" >&2; fi
    if [ -f "$INSTANCE/web-created" ]; then echo c0ffee; fi ;;
  "inspect "*) cat "$INSTANCE/driver" ;;
  *" up -d --no-deps web")
    if [ -f "$INSTANCE/up-fails" ]; then echo "broken up: no image" >&2; exit 1; fi ;;
  *) echo "web  | model ready" ;;
esac
''')
    calls = tmp_path / "calls"
    instance = tmp_path / "instance"
    (instance / "repo" / "deploy" / "aws").mkdir(parents=True)
    shutil.copy(HERE / "compose.sh", instance / "repo" / "deploy" / "aws" / "compose.sh")

    def demo(*arguments, ssm="ok", ec2="running", database="available", database_fails_at="",
             stop_fails=""):
        environment = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}",
                       "CALLS": str(calls), "SSM": ssm, "INSTANCE": str(instance),
                       "BOE_DEMO_ROOT": str(instance), "EC2_STATE": ec2,
                       "DB_STATE": database, "DB_FAILS_AT": database_fails_at,
                       "STOP_FAILS": stop_fails}
        return subprocess.run([str(HERE / "demo.sh"), *arguments], capture_output=True,
                              text=True, env=environment, timeout=60)

    demo.calls = calls
    demo.instance = instance
    return demo


def test_demo_reads_the_demo_stack_outputs_not_the_selected_one(cloud):
    r = cloud("status")
    assert r.returncode == 0, r.stderr
    assert [line for line in cloud.calls.read_text().splitlines()
            if line.startswith("pulumi ")] == [
        "pulumi stack output --stack demo idInstancia", "pulumi stack output --stack demo region",
        "pulumi stack output --stack demo idBase"]


def test_status_with_the_agent_unregistered_says_in_progress(cloud):
    r = cloud("status", ssm="unregistered")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "instance i-0test: running", "database database-test: available",
        "first boot: in progress (SSM does not see it yet)"]
    assert r.stderr == ""


def test_status_with_another_aws_error_reports_it_and_fails(cloud):
    r = cloud("status", ssm="denied")
    assert r.returncode != 0
    assert DENIED in r.stderr
    assert "in progress" not in r.stdout


def test_status_with_ssm_answering_prints_what_the_instance_replies(cloud):
    r = cloud("status")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "Success\tfirst boot: finished"


def test_turn_on_says_ready_when_the_web_answers(cloud):
    r = cloud("start")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "ready: demo.sh tunnel"
    assert len([line for line in cloud.calls.read_text().splitlines()
                if "send-command" in line]) == 1


def test_turn_on_gives_up_after_40_tries_with_the_last_aws_error(cloud):
    r = cloud("start", ssm="denied")
    assert r.returncode == 1
    assert r.stderr.splitlines() == [
        "no answer in 20 min: demo.sh logs", "the last AWS error:", DENIED]
    assert len([line for line in cloud.calls.read_text().splitlines()
                if "send-command" in line]) == 40


def test_turn_on_that_gives_up_does_not_report_a_past_aws_error(cloud):
    r = cloud("start", ssm="slow")
    assert r.returncode == 1
    assert r.stderr.splitlines() == ["no answer in 20 min: demo.sh logs"]


def aws_calls(cloud) -> list[str]:
    return [line for line in cloud.calls.read_text().splitlines() if line.startswith("aws ")]


def test_turn_on_starts_the_stopped_database_before_the_instance(cloud):
    r = cloud("start", database="stopped")
    assert r.returncode == 0, r.stderr
    assert "ready: demo.sh tunnel" in r.stdout
    calls = aws_calls(cloud)
    database = next(i for i, line in enumerate(calls) if "start-db-instance" in line)
    instance = next(i for i, line in enumerate(calls) if "start-instances" in line)
    assert database < instance


def test_turn_on_with_the_database_available_does_not_start_it(cloud):
    r = cloud("start", database="available")
    assert r.returncode == 0, r.stderr
    assert not [line for line in aws_calls(cloud) if "start-db-instance" in line]


def test_turn_on_lets_a_stopping_database_stop_and_then_starts_it(cloud):
    r = cloud("start", database="stopping")
    assert r.returncode == 0, r.stderr
    assert len([line for line in aws_calls(cloud) if "start-db-instance" in line]) == 1


def test_shutdown_stops_the_instance_and_then_the_database(cloud):
    r = cloud("stop", database="available")
    assert r.returncode == 0, r.stderr
    calls = aws_calls(cloud)
    instance = next(i for i, line in enumerate(calls) if "stop-instances" in line)
    database = next(i for i, line in enumerate(calls) if "stop-db-instance" in line)
    assert instance < database


def test_turn_on_waits_for_a_starting_database_without_starting_it_again(cloud):
    r = cloud("start", database="starting")
    assert r.returncode == 0, r.stderr
    assert not [line for line in aws_calls(cloud) if "start-db-instance" in line]


def test_turn_on_goes_on_if_aws_fails_once_when_checking_the_database(cloud):
    # The first look is before starting the instance; the second is the loop's.
    r = cloud("start", database="available", database_fails_at="2")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "ready: demo.sh tunnel"


def test_shutdown_waits_for_a_starting_database_and_then_stops_it(cloud):
    r = cloud("stop", database="starting")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[1:] == [
        "the database is 'starting': waiting until it can be stopped (up to 30 min)",
        "database stopping: you pay only for the disks"]
    assert len([line for line in aws_calls(cloud) if "stop-db-instance" in line]) == 1


@pytest.mark.parametrize("database", ["stopped", "stopping"])
def test_shutdown_leaves_an_already_stopped_database_alone(cloud, database):
    r = cloud("stop", database=database)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "database stopped"
    assert not [line for line in aws_calls(cloud) if "stop-db-instance" in line]


def test_shutdown_gives_up_if_the_database_is_not_available_in_30_min(cloud):
    r = cloud("stop", database="modifying")
    assert r.returncode == 1
    assert r.stderr.splitlines() == [
        "the database is still 'modifying' after 30 min: run demo.sh stop again"]
    assert not [line for line in aws_calls(cloud) if "stop-db-instance" in line]


def test_shutdown_goes_on_if_aws_fails_once_when_checking_the_database(cloud):
    # AWS's error is already on stderr: it does not say it waits for a state that does not exist.
    r = cloud("stop", database="available", database_fails_at="1")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "instance stopped", "database stopping: you pay only for the disks"]
    assert len([line for line in aws_calls(cloud) if "stop-db-instance" in line]) == 1


def test_shutdown_stops_the_database_again_if_the_first_command_fails(cloud):
    r = cloud("stop", database="available", stop_fails="1")
    assert r.returncode == 0, r.stderr
    assert TRANSIENT in r.stderr
    assert r.stdout.splitlines()[-1] == "database stopping: you pay only for the disks"
    assert len([line for line in aws_calls(cloud) if "stop-db-instance" in line]) == 2


def test_status_reports_the_database_status(cloud):
    r = cloud("status", database="stopped")
    assert r.returncode == 0, r.stderr
    assert "database database-test: stopped" in r.stdout


@pytest.mark.parametrize("port", ["0", "abc", "65536", "08080", "-1", "123456"])
def test_tunnel_with_an_invalid_port_exits_2_without_calling_anyone(cloud, port):
    r = cloud("tunnel", port)
    assert r.returncode == 2
    assert f"the local port goes from 1 to 65535, not '{port}'" in r.stderr
    assert "usage: demo.sh start" in r.stderr
    assert not cloud.calls.exists()


@pytest.mark.parametrize(("arguments", "port"), [((), "8080"), (("1",), "1"),
                                                 (("65535",), "65535")])
def test_tunnel_with_a_valid_port_opens_the_tunnel(cloud, arguments, port):
    r = cloud("tunnel", *arguments)
    assert r.returncode == 0, r.stderr
    session = [line for line in cloud.calls.read_text().splitlines() if "start-session" in line]
    assert len(session) == 1
    assert f'"localPortNumber":["{port}"]' in session[0]


def test_no_aws_call_paginates_even_if_the_environment_asks_for_less(cloud, monkeypatch):
    monkeypatch.setenv("AWS_PAGER", "less")
    r = cloud("status")
    assert r.returncode == 0, r.stderr
    seen = (cloud.calls.parent / "calls.pager").read_text().splitlines()
    # describe-instances, describe-db-instances, send-command, wait, get-command-invocation
    assert len(seen) == 5
    assert set(seen) == {"[]"}


#: What `ollama pull` leaves in `/var/log/boe-demo.log`.
PROGRESS = ["pulling manifest", "pulling 5a3e1f: 100% ▕████████▏ 1.9 GB",
            "verifying sha256 digest", "writing manifest"]


def compose_in(instance: Path, *, cloudwatch: bool) -> str:
    """The docker call `compose.sh` makes on the fake instance, without its command."""
    base = (f"docker compose --env-file {instance}/keys.env"
            " -f deploy/docker-compose.demo.yml -f deploy/compose.aws.yml")
    return base + (" -f deploy/compose.cloudwatch.yml" if cloudwatch else "")


def test_log_drops_ollama_pull_progress_before_taking_the_50_lines(cloud):
    steps = [f"step {n}" for n in range(1, 61)]
    (cloud.instance / "boe-demo.log").write_text(
        "\n".join(steps[:30] + PROGRESS * 30 + steps[30:] + PROGRESS * 40) + "\n")
    r = cloud("logs", ssm="execute")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["Success\tstep 11", *steps[11:], "web  | model ready"]


def test_log_with_only_progress_does_not_fail_and_goes_on_to_the_web(cloud):
    (cloud.instance / "boe-demo.log").write_text("\n".join(PROGRESS) + "\n")
    r = cloud("logs", ssm="execute")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["Success\tweb  | model ready"]


def test_log_asks_compose_sh_for_the_web(cloud):
    # compose.sh reads the switch, and no file means on.
    (cloud.instance / "boe-demo.log").write_text("step 1\n")
    r = cloud("logs", ssm="execute")
    assert r.returncode == 0, r.stderr
    assert (compose_in(cloud.instance, cloudwatch=True) + " logs --tail 50 web"
            in cloud.calls.read_text().splitlines())


def test_events_follows_the_stack_group_from_an_hour_ago(cloud):
    r = cloud("events")
    assert r.returncode == 0, r.stderr
    calls = cloud.calls.read_text().splitlines()
    # `--stack demo`: another clone or worktree has no stack selected.
    assert "pulumi stack output --stack demo grupoRegistro" in calls
    assert ("aws --region eu-west-1 logs tail /test/stack-group --follow --since 1h"
            " --format short") in calls
    # It does not ask for the instance, so it works with it stopped.
    assert not [line for line in calls if "ec2 " in line or "ssm " in line]


def test_events_accepts_another_since(cloud):
    r = cloud("events", "2d")
    assert r.returncode == 0, r.stderr
    assert [line for line in cloud.calls.read_text().splitlines() if "logs tail" in line] == [
        "aws --region eu-west-1 logs tail /test/stack-group --follow --since 2d"
        " --format short"]


def sends(cloud) -> list[str]:
    return [line for line in cloud.calls.read_text().splitlines() if "send-command" in line]


def ups(cloud) -> list[str]:
    return [line for line in cloud.calls.read_text().splitlines()
            if line.startswith("docker compose ") and line.endswith(" up -d --no-deps web")]


@pytest.mark.parametrize("arguments", [(), ("yes",), ("ON",), ("",)])
def test_cloudwatch_without_on_or_off_prints_usage_and_calls_nobody(cloud, arguments):
    r = cloud("cloudwatch", *arguments)
    assert r.returncode == 2
    assert "demo.sh cloudwatch: on or off" in r.stderr
    assert "usage: demo.sh start" in r.stderr
    assert not cloud.calls.exists()


def test_cloudwatch_with_a_stopped_instance_asks_to_turn_on_and_sends_nothing(cloud):
    r = cloud("cloudwatch", "off", ec2="stopped")
    assert r.returncode == 1
    assert "demo.sh start" in r.stderr
    assert not sends(cloud)


def test_cloudwatch_before_the_web_exists_writes_the_switch_and_no_containers(cloud):
    r = cloud("cloudwatch", "off", ssm="execute")
    assert r.returncode == 0, r.stderr
    assert (cloud.instance / "cloudwatch").read_text() == "off\n"
    assert not ups(cloud)
    assert "the first boot has not finished" in r.stdout
    assert len(sends(cloud)) == 1


def test_cloudwatch_mid_startup_with_the_web_created_recreates_without_waiting(cloud):
    (cloud.instance / "web-created").touch()
    r = cloud("cloudwatch", "off", ssm="execute")
    assert r.returncode == 0, r.stderr
    assert ups(cloud) == [compose_in(cloud.instance, cloudwatch=False) + " up -d --no-deps web"]
    assert "the first boot has not finished" in r.stdout
    assert len(sends(cloud)) == 1


@pytest.mark.parametrize(("value", "before", "with_cloudwatch"), [
    ("on", "off\n", True), ("off", "on\n", False)])
def test_cloudwatch_with_the_demo_ready_recreates_the_web_and_waits_for_it(
        cloud, value, before, with_cloudwatch):
    (cloud.instance / "web-created").touch()
    (cloud.instance / "READY").touch()
    (cloud.instance / "cloudwatch").write_text(before)
    r = cloud("cloudwatch", value, ssm="execute")
    assert r.returncode == 0, r.stderr
    assert (cloud.instance / "cloudwatch").read_text() == f"{value}\n"
    assert ups(cloud) == [
        compose_in(cloud.instance, cloudwatch=with_cloudwatch) + " up -d --no-deps web"]
    # The second command is the wait for the web.
    assert len(sends(cloud)) == 2
    assert r.stdout.splitlines()[-1] == "ready: demo.sh tunnel"


def test_cloudwatch_on_an_instance_without_compose_sh_writes_nothing_and_says_so(cloud):
    # An instance booted with older code.
    (cloud.instance / "repo" / "deploy" / "aws" / "compose.sh").unlink()
    r = cloud("cloudwatch", "off", ssm="execute")
    assert r.returncode == 1
    assert "pulumi up replaces it" in r.stderr
    assert not (cloud.instance / "cloudwatch").exists()


def test_cloudwatch_with_broken_ps_writes_the_switch_and_fails_not_touching_web(cloud):
    # A failing `ps` is not "the web does not exist".
    (cloud.instance / "web-created").touch()
    (cloud.instance / "READY").touch()
    (cloud.instance / "ps-fails").touch()
    r = cloud("cloudwatch", "off", ssm="execute")
    assert r.returncode == 1
    assert (cloud.instance / "cloudwatch").read_text() == "off\n"
    assert not ups(cloud)
    assert "ready: demo.sh tunnel" not in r.stdout
    assert "switch 'off' written; compose.sh ps failed" in r.stderr
    assert "broken ps: no region" in r.stderr
    assert len(sends(cloud)) == 1


@pytest.mark.parametrize("state", ["Pending", "InProgress", "Delayed"])
def test_cloudwatch_with_the_command_still_running_does_not_say_it_failed(cloud, state):
    # SSM's `wait` gives up after 100 s and the command may go on.
    r = cloud("cloudwatch", "off", ssm=state)
    assert r.returncode == 1
    assert "still running on the instance" in r.stderr
    assert "demo.sh status" in r.stderr
    assert "failed" not in r.stderr
    assert "ready: demo.sh tunnel" not in r.stdout
    assert len(sends(cloud)) == 1


@pytest.mark.parametrize("state", ["Cancelled", "TimedOut"])
def test_cloudwatch_with_another_non_success_ssm_status_says_it_failed(cloud, state):
    r = cloud("cloudwatch", "off", ssm=state)
    assert r.returncode == 1
    assert "the switch command failed on the instance" in r.stderr
    assert "still running" not in r.stderr
    assert "ready: demo.sh tunnel" not in r.stdout


def test_cloudwatch_does_not_take_a_warning_in_ps_stderr_for_a_container(cloud):
    (cloud.instance / "ps-warns").touch()
    r = cloud("cloudwatch", "off", ssm="execute")
    assert r.returncode == 0, r.stderr
    assert not ups(cloud)
    assert "the first boot has not finished" in r.stdout


def test_cloudwatch_with_broken_up_writes_the_switch_and_says_web_not_recreated(cloud):
    (cloud.instance / "web-created").touch()
    (cloud.instance / "READY").touch()
    (cloud.instance / "up-fails").touch()
    r = cloud("cloudwatch", "off", ssm="execute")
    assert r.returncode == 1
    assert (cloud.instance / "cloudwatch").read_text() == "off\n"
    assert ups(cloud) == [compose_in(cloud.instance, cloudwatch=False) + " up -d --no-deps web"]
    assert "ready: demo.sh tunnel" not in r.stdout
    assert "switch 'off' written; the web was not recreated" in r.stderr
    assert "broken up: no image" in r.stderr
    assert "not touched" not in r.stderr
    assert len(sends(cloud)) == 1


@pytest.mark.parametrize(("switch", "web", "lines"), [
    ("off\n", "json-file", ["cloudwatch: switch off; web log: json-file"]),
    (None, "awslogs", ["cloudwatch: switch on; web log: awslogs"]),
    (None, None, ["cloudwatch: switch on; web log: not created"]),
    ("off\n", "awslogs", ["cloudwatch: switch off; web log: awslogs",
                          "cloudwatch: they do not match; demo.sh cloudwatch off makes them match"
                          " (restarts the web)"]),
])
def test_status_reports_the_switch_and_what_the_web_logs_with(cloud, switch, web, lines):
    (cloud.instance / "READY").touch()
    if switch is not None:
        (cloud.instance / "cloudwatch").write_text(switch)
    if web is not None:
        (cloud.instance / "web-created").touch()
        (cloud.instance / "driver").write_text(web + "\n")
    r = cloud("status", ssm="execute")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "instance i-0test: running", "database database-test: available",
        "Success\tfirst boot: finished", *lines]
    # A single SSM command: describe-instances, describe-db-instances, send-command, wait,
    # invocation.
    assert len([line for line in cloud.calls.read_text().splitlines()
                if line.startswith("aws ")]) == 5


def test_status_with_broken_docker_inspect_says_unknown_and_advises_no_restart(cloud):
    # `docker inspect` fails because there is no `driver` file.
    (cloud.instance / "READY").touch()
    (cloud.instance / "web-created").touch()
    r = cloud("status", ssm="execute")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "instance i-0test: running", "database database-test: available",
        "Success\tfirst boot: finished",
        "cloudwatch: switch on; web log: unknown (docker inspect failed)"]
    assert "do not match" not in r.stdout
    assert len([line for line in cloud.calls.read_text().splitlines()
                if line.startswith("aws ")]) == 5


@pytest.mark.parametrize(("breakage", "reason"), [
    ("ps-fails", "compose.sh failed"),
    ("no-compose", "the instance has no compose.sh")])
def test_status_with_broken_or_missing_compose_sh_says_unknown_not_uncreated(
        cloud, breakage, reason):
    # The web exists and logs with awslogs: not knowing it is neither "not created" nor a mismatch.
    (cloud.instance / "READY").touch()
    (cloud.instance / "web-created").touch()
    (cloud.instance / "driver").write_text("awslogs\n")
    (cloud.instance / "cloudwatch").write_text("off\n")
    if breakage == "no-compose":
        (cloud.instance / "repo" / "deploy" / "aws" / "compose.sh").unlink()
    else:
        (cloud.instance / breakage).touch()
    r = cloud("status", ssm="execute")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "instance i-0test: running", "database database-test: available",
        "Success\tfirst boot: finished",
        f"cloudwatch: switch off; web log: unknown ({reason})"]
    assert len([line for line in cloud.calls.read_text().splitlines()
                if line.startswith("aws ")]) == 5


@pytest.fixture
def repo(tmp_path):
    """A minimal repository with `prepare.sh` in place, one migration and, like the real one,
    `deploy/data/` and `deploy/aws/output/` out of git."""
    root = tmp_path / "repo"
    (root / "deploy" / "aws").mkdir(parents=True)
    shutil.copy(HERE / "prepare.sh", root / "deploy" / "aws" / "prepare.sh")
    (root / "migrations").mkdir()
    (root / "migrations" / "0001_base.sql").write_text("SELECT 1;\n")
    (root / ".gitignore").write_text("deploy/data/\ndeploy/aws/output/\n")
    git = ["git", "-C", str(root), "-c", "user.name=test", "-c", "user.email=p@example.org",
           "-c", "commit.gpgsign=false"]
    subprocess.run(git[:3] + ["init", "-q"], check=True)
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-qm", "base"], check=True)
    return root


def prepare(repo, docker: str | None = None):
    """Runs `prepare.sh`. With `docker`, a fake one goes first on PATH, reads the dump and runs that
    body."""
    environment = dict(os.environ)
    if docker is not None:
        stubs = repo.parent / "stubs"
        stubs.mkdir()
        fake(stubs, "docker", "cat >/dev/null\n" + docker)
        environment.update(PATH=f"{stubs}:{environment['PATH']}", CALLS=str(repo.parent / "calls"))
    return subprocess.run(["bash", str(repo / "deploy" / "aws" / "prepare.sh")],
                          capture_output=True, text=True, env=environment, timeout=60)


def with_dump(repo):
    (repo / "deploy" / "data").mkdir(parents=True)
    (repo / "deploy" / "data" / "boe_demo.dump").write_bytes(b"PGDMP test")
    return repo


def test_prepare_refuses_with_uncommitted_changes(repo):
    (repo / "migrations" / "0001_base.sql").write_text("SELECT 2;\n")
    r = prepare(repo)
    assert r.returncode == 2
    assert "uncommitted changes" in r.stderr
    assert not (repo / "deploy" / "aws" / "output").exists()


def test_prepare_without_a_dump_says_how_to_make_one(repo):
    r = prepare(repo)
    assert r.returncode == 2
    assert "pg_dump -Fc --exclude-table=chunk" in r.stderr
    assert not (repo / "deploy" / "aws" / "output").exists()


def test_prepare_says_so_when_docker_cannot_read_the_dump_and_not_that_it_is_old(repo):
    r = prepare(with_dump(repo), docker='echo "Cannot connect to the Docker daemon" >&2\n'
                                       "exit 1\n")
    assert r.returncode == 2
    assert "could not read the dump" in r.stderr
    assert "Cannot connect to the Docker daemon" in r.stderr
    assert "the dump does not have" not in r.stderr
    assert not (repo / "deploy" / "aws" / "output").exists()


def test_prepare_with_an_old_dump_says_it_predates_the_code(repo):
    r = prepare(with_dump(repo), docker="printf '0000_earlier\\t2026-01-01\\n'\n")
    assert r.returncode == 2
    assert "the dump does not have 0001_base: it is older than the code" in r.stderr
    assert "could not read" not in r.stderr
    assert not (repo / "deploy" / "aws" / "output").exists()


def test_prepare_with_the_latest_migration_leaves_bundle_and_revision(repo):
    r = prepare(with_dump(repo), docker="printf '0001_base\\t2026-10-01\\n'\n")
    assert r.returncode == 0, r.stderr
    output = repo / "deploy" / "aws" / "output"
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    assert (output / "REVISION").read_text().strip() == head
    subprocess.run(["git", "-C", str(repo), "bundle", "verify", str(output / "boe-agent.bundle")],
                   check=True, capture_output=True)
    assert r.stdout.strip() == f"ready: bundle of {head}, dump with 0001_base"
    # The whole command: without `--pull never` it would download an image.
    assert (repo.parent / "calls").read_text().splitlines() == [
        "docker run --rm -i --pull never pgvector/pgvector:pg16 pg_restore --data-only"
        " --table=migrations -f -"]
