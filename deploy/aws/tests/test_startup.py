"""The text of the first boot script. `test_startup_on_ubuntu.py` runs it."""

import json
import re
import subprocess
import sys

import pytest

import infra

VALUES = {"bucket": "boe-demo-x", "region": "eu-west-1", "model": infra.MODEL,
          "base_model": infra.BASE_MODEL, "revision": "abc123",
          "db_host": "database-test.x", "db_id": "database-test", "secret": "arn:test:secret"}


def test_no_mark_is_left_and_bash_accepts_it(tmp_path):
    script = infra.render_startup(**VALUES)
    assert "@@" not in script
    # Each value in its own variable: two swapped marks would leave no `@@` either.
    lines = script.splitlines()
    for line in ('BUCKET="boe-demo-x"', 'REGION="eu-west-1"', f'MODEL="{infra.MODEL}"',
                 f'BASE_MODEL="{infra.BASE_MODEL}"', "# Code revision: abc123",
                 'DB_HOST="database-test.x"', 'DB_ID="database-test"', 'SECRET="arn:test:secret"'):
        assert line in lines, line
    file = tmp_path / "boot.sh"
    file.write_text(script)
    subprocess.run(["bash", "-n", str(file)], check=True)


def test_an_unfilled_mark_is_an_error(monkeypatch, tmp_path):
    template = tmp_path / "p.sh"
    template.write_text(infra.TEMPLATE.read_text() + "\n# @@OTHER@@\n")
    monkeypatch.setattr(infra, "TEMPLATE", template)
    with pytest.raises(ValueError, match="mark"):
        infra.render_startup(**VALUES)


def test_no_password_travels_in_the_script():
    script = infra.render_startup(**VALUES)
    # The web's two come from openssl on the instance.
    for key in ("BOE_DEMO_PAGES_PASSWORD", "BOE_DEMO_CHAT_PASSWORD"):
        assert re.findall(rf"{key}=(\S+)", script) == ["$(openssl"]
    # The administrator's is read from the RDS secret.
    assert "BOE_DEMO_ADMIN_PASSWORD" not in script
    assert re.findall(r"PGPASSWORD=(\S+)", script) == ["$(printf"]


def test_the_password_comes_from_the_secret_json_with_the_real_python():
    # test_startup_on_ubuntu.py fakes python3; this runs the code as it is.
    script = infra.render_startup(**VALUES)
    snippets = re.findall(r"python3 -c '([^']*)'", script)
    assert len(snippets) == 1
    secret = json.dumps({"username": "boe", "password": "a$b!c#d%e"})
    output = subprocess.run([sys.executable, "-c", snippets[0]], input=secret,
                            capture_output=True, text=True, check=True).stdout
    assert output == "a$b!c#d%e\n"


def test_the_database_is_ready_before_the_web_and_the_fingerprint_goes_last():
    script = infra.render_startup(**VALUES)
    order = [script.index(step) for step in (
        "if ! database_available; then", "pg_restore --exit-on-error", "demo_roles.sh",
        "pg_catalog functions PUBLIC", "COMMENT ON DATABASE boe",
        "up -d --wait --wait-timeout 900 ollama", "ollama pull", "run --rm --no-deps -T web",
        "ollama create", "up -d --no-deps web", 'touch "$ROOT/READY"')]
    assert order == sorted(order)


def test_a_copy_with_unfilled_views_is_refused_before_the_vacuum():
    script = infra.render_startup(**VALUES)
    order = [script.index(step) for step in (
        "pg_restore --exit-on-error", "FROM pg_matviews WHERE schemaname = 'public'"
        " AND NOT ispopulated) THEN RAISE EXCEPTION", "-c 'VACUUM (ANALYZE)'")]
    assert order == sorted(order)


def test_compose_never_starts_db():
    script = infra.render_startup(**VALUES)
    assert not re.search(r"\bup\b[^\n]*\bdb\b", script)


def test_it_stops_if_the_prompt_changed():
    script = infra.render_startup(**VALUES)
    assert 'if [ "$NAME" != "$MODEL" ]; then' in script


def test_aws_is_on_the_path_before_it_is_used():
    script = infra.render_startup(**VALUES)
    assert script.index('export PATH="$PATH:/snap/bin"') < script.index("command -v aws")


def test_it_retries_what_goes_out_to_the_network():
    script = infra.render_startup(**VALUES)
    lines = [line.strip() for line in script.splitlines()]
    for command in ("aws s3 cp", "ollama pull", "apt-get update", "apt-get -o", "snap install",
                    "build web", "curl -fsS", "aws secretsmanager"):
        uses = [line for line in lines if command in line and not line.startswith("#")]
        # `retry` starts the line or a `NAME=$(...)`, and the command is in that same call, with no
        # `;`, `|` or `&` in between.
        retried = re.compile(rf"(?:[A-Z_]+=\$\()?retry [^;|&]*{re.escape(command)}")
        assert uses and all(retried.match(line) for line in uses), command
    assert sum("aws s3 cp" in line for line in lines) == 2


def test_no_pipe_ends_in_grep():
    # `cmd | grep -q` leaves at the first match: SIGPIPE in cmd and, with pipefail, a false `if`.
    script = infra.render_startup(**VALUES)
    assert not re.search(r"\|\s*grep\b", script)


@pytest.mark.parametrize(("succeeds_at", "rc", "failures"), [(3, 0, 2), (None, 1, 5)])
def test_retry_repeats_and_gives_up_under_set_e(tmp_path, succeeds_at, rc, failures):
    script = infra.render_startup(**VALUES)
    function = re.search(r"^retry\(\) \{\n.*?^\}\n", script, re.S | re.M).group(0)
    counter = tmp_path / "attempts"
    command = tmp_path / "command.sh"
    # An external command, not a bash function. It succeeds at attempt `succeeds_at`.
    command.write_text(f'n=$(( $(cat {counter} 2>/dev/null || echo 0) + 1 )); echo $n >{counter}\n'
                       f'[ "$n" -ge {succeeds_at or 99} ]\n')
    harness = tmp_path / "harness.sh"
    harness.write_text("set -euo pipefail\nsleep() { :; }\n" + function
                       + f"retry bash {command}\necho WENT ON\n")
    r = subprocess.run(["bash", str(harness)], capture_output=True, text=True)
    assert r.returncode == rc
    assert r.stderr.count("failed (") == failures
    assert ("WENT ON" in r.stdout) == (rc == 0)


def test_every_compose_command_goes_through_compose_sh():
    # An `up` with other files would recreate the web with another log. Only the check of the
    # installation is left.
    script = infra.render_startup(**VALUES)
    assert [line.strip() for line in script.splitlines() if "docker compose" in line] == [
        "if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1 \\"]
    assert 'C="$REPO/deploy/aws/compose.sh"' in script.splitlines()


def test_the_switch_is_written_before_the_first_compose_command():
    script = infra.render_startup(**VALUES)
    assert script.index('if [ ! -f "$ROOT/cloudwatch" ]; then') < script.index('"$C" build web')
