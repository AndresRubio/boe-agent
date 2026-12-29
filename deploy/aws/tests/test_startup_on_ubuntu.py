"""The first boot script, run for real: the rendered script inside the local image `ubuntu:latest`,
with `--pull never` and `--network none`, and fake commands first on PATH that note each call.

It runs in a container because the script is bash 5 on Ubuntu, and awk, grep and SIGPIPE with
pipefail behave differently on macOS. The local image can differ from the AMI (24.04, amd64) in
version and architecture, and such a difference does not show here."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import infra

IMAGE = "ubuntu:latest"
OTHER_MODEL = "boe-demo-qwen25coder3b:000000000000"
#: What the fake `modelfile` writes to stderr besides the `ollama create` line, which shows whether
#: the log carries the whole file.
MODELFILE_TEXT = "modelfile-notice: the fingerprint comes from the frozen prompt"
FAILURE_TEXT = "Test-traceback: BOE_DEMO_CHAT_DSN is missing"

LOG = 'echo "$(basename "$0") $*" >>/tmp/calls\n'
#: A client of the database notes that the secret's password did not reach it, never the password.
NOTE_NO_PASSWORD = ('[ "${PGPASSWORD:-}" = fake-password ] '
                    '|| echo "$(basename "$0") without the secret password" >>/tmp/calls\n')
STUBS = {
    "apt-get": LOG + 'case " $* " in *" install "*) touch /tmp/apt-installed ;; esac\n',
    "systemctl": LOG,
    # `snap install aws-cli` leaves the fake `aws` where the real one would go.
    "snap": LOG + 'if [ "$1" = install ]; then\n'
            '  mkdir -p /snap/bin && cp /e/extra/aws /snap/bin/aws\nfi\n',
    # A clone leaves the real compose.sh and a fake `demo_roles.sh` that notes what it sees.
    "git": LOG + r'''case " $* " in *" clone "*)
  target="${@: -1}"; mkdir -p "$target/.git" "$target/deploy/aws"
  cp /e/extra/compose.sh "$target/deploy/aws/compose.sh"
  chmod 755 "$target/deploy/aws/compose.sh"
  printf '%s\n' '#!/bin/bash' \
    'echo "demo_roles.sh $POSTGRES_USER $POSTGRES_DB $PGHOST $PGSSLMODE $BOE_DEMO_CHAT_PASSWORD" >>/tmp/calls' \
    '[ "${PGPASSWORD:-}" = fake-password ] || echo "demo_roles.sh without the secret password" >>/tmp/calls' \
    >"$target/deploy/demo_roles.sh" ;;
esac
''',
    "openssl": 'echo 00112233445566778899aabbccddeeff0011223344556677\n',
    # It reads the secret's JSON: with sed it does what the code asks for,
    # `json.load(sys.stdin)["<field>"]`, so a wrong field shows.
    "python3": r'''field=$(printf '%s' "$2" | sed -n 's/.*\["\([a-z_]*\)"\].*/\1/p')
sed -n "s/.*\"$field\": \"\([^\"]*\)\".*/\1/p"
''',
    "curl": LOG + 'while [ "$1" != -o ]; do shift; done\necho certificate >"$2"\n',
    "psql": LOG + NOTE_NO_PASSWORD + r'''case "$*" in
  *shobj_description*) cat /tmp/comment 2>/dev/null || true ;;
  *"COMMENT ON DATABASE boe IS"*)
    all="$*"; c=${all#*IS \'}; echo "${c%\'*}" >/tmp/comment ;;
  *has_function_privilege*) echo "40 of 40" ;;
esac
''',
    "pg_restore": LOG + NOTE_NO_PASSWORD + r'''if [ "$SCENARIO" = restore_fails ] && [ ! -f /tmp/failed_once ]; then
  touch /tmp/failed_once; echo "pg_restore: error: fake" >&2; exit 1
fi
''',
    "sleep": "exit 0\n",
    # Docker must not get the password: the boot removes it first.
    "docker": LOG + '[ -z "${PGPASSWORD:-}" ] || echo "docker with the secret password"'
              ' >>/tmp/calls\n' + r'''case "$*" in
  "compose version") [ -f /tmp/apt-installed ] ;;
  *" exec -T ollama ollama pull "*)
    n=$(( $(cat /tmp/pull 2>/dev/null || echo 0) + 1 )); echo "$n" >/tmp/pull
    [ "$n" -ge 2 ] ;;
  *" exec -T ollama ollama list")
    echo "NAME ID SIZE MODIFIED"
    if [ -f /tmp/created ]; then echo "$(cat /tmp/created) 0123abcd 2.0 GB yesterday"; fi ;;
  *" exec -T ollama ollama create "*)
    all="$*"; name=${all##* create }; echo "${name%% *}" >/tmp/created ;;
  *" run --rm --no-deps -T web "*)
    if [ "$SCENARIO" = modelfile_fails ]; then echo "$FAILURE_TEXT" >&2; exit 1; fi
    name=$MODEL
    if [ "$SCENARIO" = prompt_changed ]; then name=$OTHER_MODEL; fi
    echo "FROM $BASE_MODEL"
    echo "$MODELFILE_TEXT" >&2
    echo "ollama create $name -f Modelfile" >&2 ;;
  *" build web" | *" up -d --wait --wait-timeout 900 ollama" | *" up -d --no-deps web") ;;
  *" cp "*"/Modelfile ollama:/tmp/Modelfile") ;;
  *" logs web")
    echo "web-1  | model $MODEL ready"
    # Over 1 MB after the match: a reader that stops there gives this command a SIGPIPE and, with
    # pipefail, the script's `if` would be false.
    if [ "$SCENARIO" = long_log ]; then exec seq 1 300000; fi ;;
  # A mistyped command in the script must not pass.
  *) echo "fake docker: unknown '$*'" >&2; exit 97 ;;
esac
''',
}
AWS = LOG + r'''case "$1 $2" in
  "s3 cp") echo content >"${@: -1}" ;;
  "secretsmanager get-secret-value") echo '{"username": "boe", "password": "fake-password"}' ;;
  "rds describe-db-instances")
    state=$(cat /tmp/db 2>/dev/null || echo "$INITIAL_DB_STATE")
    echo "$state"
    # What is starting is available on the next round; what is stopping stays so.
    case "$state" in starting) echo available >/tmp/db ;; esac ;;
  "rds start-db-instance") echo starting >/tmp/db ;;
esac
'''
#: Runs the boot `TIMES` times in the same container and leaves in /e/output each run's exit code and
#: calls, the log, and whether it left READY.
RUN_SCRIPT = r'''set -u
export PATH=/e/bin:$PATH
if [ "$SCENARIO" = already_baked ]; then echo "$MODEL" >/tmp/created; fi
if [ "$SCENARIO" = same_copy ]; then
  echo "boe-demo dump sha256 $(printf 'content\n' | sha256sum | cut -d' ' -f1)" >/tmp/comment
fi
if [ "$SCENARIO" = switch_off ]; then mkdir -p /opt/boe-demo && echo off >/opt/boe-demo/cloudwatch; fi
for i in $(seq 1 "$TIMES"); do
  rc=0; bash /e/boot.sh || rc=$?
  echo "$rc" >/e/output/rc.$i
  mv /tmp/calls /e/output/calls.$i
done
cp /var/log/boe-demo.log /e/output/log
cp /opt/boe-demo/keys.env /e/output/keys.env 2>/dev/null || true
cp /opt/boe-demo/cloudwatch /e/output/cloudwatch 2>/dev/null || true
if [ -f /opt/boe-demo/READY ]; then touch /e/output/READY; fi
# On Linux these files stay root's outside, and keys.env has mode 600, so the test could not read it.
# Docker Desktop on macOS hides this.
chown -R "$(stat -c %u:%g /e)" /e/output
'''


def _why_skipped() -> str | None:
    """Why the tests cannot run, or None if they can. `-rs` prints it."""
    if shutil.which("docker") is None:
        return "no docker"
    try:
        if subprocess.run(["docker", "info"], capture_output=True, timeout=20).returncode:
            return "docker does not answer"
    except subprocess.TimeoutExpired:
        return "docker did not answer in 20 s"
    try:
        if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True,
                          timeout=20).returncode:
            return f"the image {IMAGE} is not local (--pull never: it is not downloaded)"
    except subprocess.TimeoutExpired:
        return "docker did not answer in 20 s"
    return None


REASON = _why_skipped()
pytestmark = pytest.mark.skipif(REASON is not None, reason=REASON or "")


def start_up(tmp_path: Path, scenario: str, times: int = 1) -> dict:
    """Runs the rendered boot in `ubuntu:latest`. Returns each run's exit code and calls, the log, and
    whether it left READY."""
    for folder in ("bin", "extra", "output"):
        (tmp_path / folder).mkdir()
    for name, body in STUBS.items():
        (tmp_path / "bin" / name).write_text("#!/bin/bash\n" + body)
    (tmp_path / "extra" / "aws").write_text("#!/bin/bash\n" + AWS)
    shutil.copy(infra.TEMPLATE.with_name("compose.sh"), tmp_path / "extra" / "compose.sh")
    for command in [*(tmp_path / "bin").iterdir(), tmp_path / "extra" / "aws"]:
        command.chmod(0o755)
    (tmp_path / "boot.sh").write_text(infra.render_startup(
        bucket="boe-demo-x", region="eu-west-1", model=infra.MODEL,
        base_model=infra.BASE_MODEL, revision="abc123",
        db_host="database-test.x", db_id="database-test", secret="arn:test:secret"))
    (tmp_path / "run.sh").write_text(RUN_SCRIPT)
    environment = {"SCENARIO": scenario, "TIMES": str(times), "MODEL": infra.MODEL,
                   "BASE_MODEL": infra.BASE_MODEL, "OTHER_MODEL": OTHER_MODEL,
                   "MODELFILE_TEXT": MODELFILE_TEXT, "FAILURE_TEXT": FAILURE_TEXT,
                   "INITIAL_DB_STATE": {"database_stopped": "stopped",
                                        "database_stuck": "stopping"}.get(scenario, "available")}
    variables = [a for key, value in environment.items() for a in ("-e", f"{key}={value}")]
    # Docker does not accept every character pytest leaves in the name.
    clean = re.sub(r"[^A-Za-z0-9_.-]", "_", tmp_path.name)
    name = f"boe-demo-test-boot-{os.getpid()}-{clean}"
    try:
        subprocess.run(["docker", "run", "--rm", "--name", name, "--pull", "never",
                        "--network", "none", *variables, "-v", f"{tmp_path}:/e", IMAGE,
                        "bash", "/e/run.sh"],
                       check=True, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        # The timeout kills only the `docker run` client, not the container.
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
        raise
    output = tmp_path / "output"
    return {
        "rc": [int((output / f"rc.{i}").read_text()) for i in range(1, times + 1)],
        "calls": [(output / f"calls.{i}").read_text().splitlines()
                  for i in range(1, times + 1)],
        "log": (output / "log").read_text(),
        "ready": (output / "READY").exists(),
        "keys": (output / "keys.env").read_text() if (output / "keys.env").exists() else "",
        "cloudwatch": ((output / "cloudwatch").read_text()
                       if (output / "cloudwatch").exists() else ""),
    }


def containing(calls: list[str], text: str) -> list[str]:
    return [line for line in calls if text in line]


#: What `compose.sh` passes to docker, without and with the CloudWatch file.
DEMO_COMPOSE = ("docker compose --env-file /opt/boe-demo/keys.env"
                " -f deploy/docker-compose.demo.yml -f deploy/compose.aws.yml")
CLOUDWATCH = " -f deploy/compose.cloudwatch.yml"


def from_compose(calls: list[str]) -> list[str]:
    """The boot's calls to `docker compose`, less the check of the installation."""
    return [line for line in calls
            if line.startswith("docker compose ") and line != "docker compose version"]


def test_a_normal_startup_retries_the_pull_and_leaves_it_ready(tmp_path):
    r = start_up(tmp_path, "normal")
    assert r["rc"] == [0]
    assert r["ready"]
    calls = r["calls"][0]
    assert len(containing(calls, f"ollama pull {infra.BASE_MODEL}")) == 2
    assert ("failed (1/5): /opt/boe-demo/repo/deploy/aws/compose.sh exec -T ollama ollama pull" in r["log"])
    assert "failed (2/5)" not in r["log"]
    # It installs, downloads from S3 and bakes once each.
    assert len(containing(calls, "apt-get -o DPkg::Lock::Timeout=600 install")) == 1
    assert containing(calls, "snap wait system seed.loaded") and containing(calls, "snap install")
    assert len(containing(calls, "aws s3 cp")) == 2
    assert len(containing(calls, f"ollama create {infra.MODEL}")) == 1


def test_with_the_model_already_baked_it_is_not_baked_again(tmp_path):
    r = start_up(tmp_path, "already_baked")
    assert r["rc"] == [0]
    assert r["ready"]
    assert not containing(r["calls"][0], "ollama create")
    assert not containing(r["calls"][0], "run --rm --no-deps")


def test_if_the_prompt_changed_it_stops_and_the_log_says_why(tmp_path):
    r = start_up(tmp_path, "prompt_changed")
    assert r["rc"] == [1]
    assert not r["ready"]
    assert f"modelfile gives '{OTHER_MODEL}'" in r["log"]
    assert MODELFILE_TEXT in r["log"]
    assert not containing(r["calls"][0], "ollama create")


def test_if_modelfile_fails_it_stops_and_the_log_carries_its_error(tmp_path):
    r = start_up(tmp_path, "modelfile_fails")
    assert r["rc"] == [1]
    assert not r["ready"]
    assert "commands.modelfile failed" in r["log"]
    assert FAILURE_TEXT in r["log"]


def test_a_web_log_over_1_mb_after_ready_does_not_hide_it(tmp_path):
    # Regression: `logs web | grep -q` was false with pipefail because of SIGPIPE.
    r = start_up(tmp_path, "long_log")
    assert r["rc"] == [0]
    assert r["ready"]
    assert len(containing(r["calls"][0], " logs web")) == 1


def test_running_it_again_neither_pulls_nor_clones_what_it_already_has(tmp_path):
    r = start_up(tmp_path, "normal", times=2)
    assert r["rc"] == [0, 0]
    assert r["ready"]
    first, second = r["calls"]
    assert len(containing(first, "boe-agent.bundle")) == 2  # the download and the clone
    assert not containing(second, "aws s3 cp")
    assert not containing(second, " clone ")
    assert not containing(second, "apt-get")
    assert not containing(second, "ollama create")
    assert not containing(second, "pg_restore")


#: The steps of a restore, in the order they have to happen.
STEPS = ("DROP DATABASE IF EXISTS boe WITH (FORCE)", "pg_restore --exit-on-error -d boe",
         "unfilled materialized views", "VACUUM (ANALYZE)",
         "demo_roles.sh boe boe database-test.x verify-full",
         "COMMENT ON DATABASE boe IS", "run --rm --no-deps -T web")


def positions(calls: list[str], steps) -> list[int]:
    return [next(i for i, line in enumerate(calls) if step in line) for step in steps]


def test_without_a_checksum_it_restores_and_writes_the_checksum_last(tmp_path):
    r = start_up(tmp_path, "normal")
    assert r["rc"] == [0] and r["ready"]
    calls = r["calls"][0]
    assert positions(calls, STEPS) == sorted(positions(calls, STEPS))
    assert all(len(containing(calls, step)) == 1 for step in STEPS)
    assert "pg_catalog functions PUBLIC can still execute: 40 of 40" in r["log"]
    assert not containing(calls, "start-db-instance")
    # The log dates the start and the end of the restore.
    lines = re.findall(r"^== \S+ (restoring the copy into the database|copy restored and analyzed)$",
                       r["log"], re.M)
    assert lines == ["restoring the copy into the database", "copy restored and analyzed"]


def test_with_the_same_copy_it_skips_the_restore_but_sets_the_passwords(tmp_path):
    r = start_up(tmp_path, "same_copy")
    assert r["rc"] == [0] and r["ready"]
    calls = r["calls"][0]
    for step in ("pg_restore", "DROP DATABASE", "COMMENT ON DATABASE"):
        assert not containing(calls, step), step
    assert len(containing(calls, "demo_roles.sh boe boe")) == 1


def test_it_starts_a_stopped_database_before_touching_it(tmp_path):
    r = start_up(tmp_path, "database_stopped")
    assert r["rc"] == [0] and r["ready"]
    calls = r["calls"][0]
    assert len(containing(calls, "aws rds start-db-instance")) == 1
    assert positions(calls, ("start-db-instance", "pg_restore")) == sorted(
        positions(calls, ("start-db-instance", "pg_restore")))


def test_a_database_that_never_becomes_available_stops_the_startup(tmp_path):
    r = start_up(tmp_path, "database_stuck")
    assert r["rc"] == [1] and not r["ready"]
    assert "the database did not become available in 30 min" in r["log"]
    assert not containing(r["calls"][0], "pg_restore")


def test_a_failed_restore_leaves_no_checksum_and_the_next_pass_restores(tmp_path):
    r = start_up(tmp_path, "restore_fails", times=2)
    assert r["rc"] == [1, 0] and r["ready"]
    first, second = r["calls"]
    assert not containing(first, "COMMENT ON DATABASE")
    assert len(containing(second, "pg_restore")) == 1
    assert len(containing(second, "COMMENT ON DATABASE")) == 1


def test_the_secret_password_reaches_the_database_and_not_docker(tmp_path):
    r = start_up(tmp_path, "normal")
    assert r["rc"] == [0] and r["ready"]
    calls = r["calls"][0]
    assert containing(calls, "psql ") and containing(calls, "pg_restore ") and containing(calls, "docker ")
    assert not containing(calls, "without the secret password")
    assert not containing(calls, "with the secret password")


def test_the_admin_password_reaches_no_file(tmp_path):
    r = start_up(tmp_path, "normal")
    assert "fake-password" not in r["keys"]
    assert "fake-password" not in r["log"]
    assert "BOE_DEMO_ADMIN_PASSWORD" not in r["keys"]
    assert "BOE_DEMO_DB_HOST=database-test.x" in r["keys"]


def test_a_new_startup_turns_the_switch_on_and_compose_reads_it(tmp_path):
    r = start_up(tmp_path, "normal")
    assert r["rc"] == [0]
    assert r["cloudwatch"] == "on\n"
    calls = from_compose(r["calls"][0])
    assert calls and all(line.startswith(DEMO_COMPOSE + CLOUDWATCH + " ")
                         for line in calls)
    assert "BOE_DEMO_REGION=eu-west-1" in r["keys"].splitlines()


def test_an_off_switch_is_respected_and_compose_does_not_add_cloudwatch(tmp_path):
    r = start_up(tmp_path, "switch_off")
    assert r["rc"] == [0]
    assert r["ready"]
    assert r["cloudwatch"] == "off\n"
    calls = from_compose(r["calls"][0])
    assert calls and all(line.startswith(DEMO_COMPOSE + " ")
                         and CLOUDWATCH not in line for line in calls)
