"""`compose.sh`, the instance's compose command: which files it passes to `docker compose` for each
value of the CloudWatch switch. A fake `docker` notes its folder and its arguments."""

import os
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
BASE = ["-f", "deploy/docker-compose.demo.yml", "-f", "deploy/compose.aws.yml"]
CLOUDWATCH = ["-f", "deploy/compose.cloudwatch.yml"]


@pytest.fixture
def instance(tmp_path):
    """Runs `compose.sh` with `switch` in the file `cloudwatch` (None: no file). Returns the process
    and what `docker` saw, its folder and its arguments (None if it was not called)."""
    root = tmp_path / "boe-demo"
    (root / "repo").mkdir(parents=True)
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    docker = stubs / "docker"
    docker.write_text('#!/bin/bash\nprintf "%s\\n" "$PWD" "$@" >"$CALLS"\n')
    docker.chmod(0o755)
    calls = tmp_path / "calls"

    def run(*arguments, switch=None):
        if switch is not None:
            (root / "cloudwatch").write_text(switch)
        environment = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}",
                       "CALLS": str(calls), "BOE_DEMO_ROOT": str(root)}
        r = subprocess.run([str(HERE / "compose.sh"), *arguments], capture_output=True,
                           text=True, env=environment, timeout=30)
        seen = calls.read_text().splitlines() if calls.exists() else None
        return r, seen

    run.root = root
    return run


def test_bash_accepts_the_syntax():
    subprocess.run(["bash", "-n", str(HERE / "compose.sh")], check=True)


def test_git_stores_it_as_executable():
    # The instance gets it in a clone of the bundle, with the mode git stored.
    output = subprocess.run(["git", "-C", str(HERE), "ls-files", "-s", "compose.sh"],
                            check=True, capture_output=True, text=True).stdout
    assert output.startswith("100755 ")


@pytest.mark.parametrize(("switch", "files"), [
    ("on\n", BASE + CLOUDWATCH), (None, BASE + CLOUDWATCH), ("off\n", BASE)])
def test_the_switch_decides_the_files(instance, switch, files):
    r, seen = instance("ps", switch=switch)
    assert r.returncode == 0, r.stderr
    assert Path(seen[0]).resolve() == (instance.root / "repo").resolve()
    assert seen[1:] == ["compose", "--env-file", f"{instance.root}/keys.env",
                        *files, "ps"]


@pytest.mark.parametrize("switch", ["", "yes\n", "ON\n", "on off\n", "maybe\n"])
def test_a_switch_that_is_neither_on_nor_off_exits_2_without_calling_docker(
        instance, switch):
    r, seen = instance("up", "-d", "web", switch=switch)
    assert r.returncode == 2
    assert "only on or off is valid" in r.stderr
    assert seen is None


def test_the_arguments_arrive_as_given(instance):
    r, seen = instance("exec", "-T", "web", "echo", "two words", "", switch="off\n")
    assert r.returncode == 0, r.stderr
    assert seen[-5:] == ["-T", "web", "echo", "two words", ""]
