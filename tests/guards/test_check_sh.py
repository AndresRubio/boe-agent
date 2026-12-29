"""`scripts/check.sh` keeps each run's output in its own file, and a failed run says which one.

The script is copied to a repository in `tmp_path` and runs against a fake `uv` that notes each call,
fails at the step that contains `FAKE_UV_FAIL`, waits at the one that contains `FAKE_UV_WAIT`, and
exits 130 on Ctrl-C, like uv does.

check-gate, the Claude Code plugin that blocks a commit until this script passes, runs it in the
background, stops it with SIGTERM when it starts another run, and reads each line that starts with
`==> ` as a step.
"""

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None or shutil.which("git") is None,
                                reason="needs bash and git")

FAKE_UV = """#!/bin/sh
trap 'exit 130' INT
echo "$*" >>"$FAKE_UV_CALLS"
case "$*" in
  *"${FAKE_UV_WAIT:-no step waits}"*)
    : >"$FAKE_UV_READY"
    i=0
    while [ ! -e "$FAKE_UV_RESUME" ] && [ "$i" -lt 1200 ]; do sleep 0.05; i=$((i + 1)); done ;;
esac
case "$*" in
  *"${FAKE_UV_FAIL:-no step fails}"*)
    echo "FAILED tests/x/test_y.py::test_z - assert 1 == 2"
    exit 1 ;;
esac
echo "fake uv: $*"
echo "fake uv on stderr: $*" >&2
"""

RUFF = "run --locked --extra dev ruff check"


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "check.sh", repo / "scripts" / "check.sh")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    # Without an index the script cannot hash the tree and leaves no stamp.
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    uv = tmp_path / "bin" / "uv"
    uv.parent.mkdir()
    uv.write_text(FAKE_UV, encoding="utf-8")
    uv.chmod(0o755)
    return repo


def command(repo: Path, failing: str | None = None, wait: str | None = None,
            force: bool = True) -> tuple[list[str], dict[str, str]]:
    # Inside a git hook the `GIT_*` variables would point at the real repository.
    environment = {k: v for k, v in os.environ.items()
                   if not k.startswith(("GIT_", "FAKE_UV_"))}
    environment["PATH"] = f"{repo.parent / 'bin'}{os.pathsep}{os.environ['PATH']}"
    environment["FAKE_UV_CALLS"] = str(repo.parent / "calls")
    environment["FAKE_UV_READY"] = str(repo.parent / "ready")
    environment["FAKE_UV_RESUME"] = str(repo.parent / "resume")
    if failing:
        environment["FAKE_UV_FAIL"] = failing
    if wait:
        environment["FAKE_UV_WAIT"] = wait
    assert BASH is not None
    return [BASH, str(repo / "scripts" / "check.sh")] + (["--force"] if force else []), environment


def run(repo: Path, failing: str | None, force: bool = True) -> subprocess.CompletedProcess[str]:
    argv, environment = command(repo, failing, force=force)
    return subprocess.run(argv, env=environment, capture_output=True, text=True, timeout=60)


def launch(repo: Path, wait: str, failing: str | None = None) -> subprocess.Popen[str]:
    """A run that stays in the step `wait` until the test calls `release`."""
    argv, environment = command(repo, failing, wait)
    # In its own group, so that a Ctrl-C to the group does not reach pytest.
    proc = subprocess.Popen(argv, env=environment, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    deadline = time.monotonic() + 30
    while not (repo.parent / "ready").exists():
        assert time.monotonic() < deadline and proc.poll() is None, "the step never started to wait"
        time.sleep(0.02)
    return proc


def release(repo: Path) -> None:
    (repo.parent / "resume").touch()


def path_of(output: str) -> Path:
    last = output.splitlines()[-1]
    assert last.startswith("full output: ")
    return Path(last.removeprefix("full output: ")).resolve()


def logs(repo: Path) -> list[Path]:
    folder = repo / ".git" / "boe-agent-check-logs"
    return sorted(p.resolve() for p in folder.iterdir()) if folder.exists() else []


def calls(repo: Path) -> list[str]:
    return (repo.parent / "calls").read_text(encoding="utf-8").splitlines()


def stamps(repo: Path) -> list[Path]:
    folder = repo / ".git" / "boe-agent-checked"
    return list(folder.iterdir()) if folder.exists() else []


def test_a_failing_run_says_at_the_end_where_its_output_is(repo):
    r = run(repo, failing="pytest")
    assert r.returncode == 1
    path = path_of(r.stdout)
    assert logs(repo) == [path]
    text = path.read_text(encoding="utf-8")
    assert text.startswith("==> tree ")
    assert "FAILED tests/x/test_y.py::test_z" in text
    assert "==> failed:" in text


def test_the_last_line_is_not_a_step_for_check_gate(repo):
    r = run(repo, failing="pytest")
    assert not r.stdout.splitlines()[-1].startswith("==> ")


def test_the_other_steps_run_after_one_fails(repo):
    r = run(repo, failing="mypy")
    assert r.returncode == 1
    assert "fake uv: run --locked --extra dev pytest" in path_of(r.stdout).read_text(encoding="utf-8")


def test_a_passing_run_leaves_its_output_and_its_stamp(repo):
    r = run(repo, failing=None)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "full output" not in r.stdout
    [log] = logs(repo)
    text = log.read_text(encoding="utf-8")
    assert "fake uv: run --locked --extra dev mypy" in text
    assert "fake uv on stderr: run --locked --extra dev mypy" in text
    assert "==> all checks passed" in text
    assert len(stamps(repo)) == 1


def test_a_tree_that_already_passed_does_not_run_again(repo):
    run(repo, failing=None)
    r = run(repo, failing="pytest", force=False)
    assert r.returncode == 0
    assert r.stdout.startswith("==> already checked")
    assert len(logs(repo)) == 1


def test_a_failing_forced_run_withdraws_the_stamp(repo):
    run(repo, failing=None)
    assert len(stamps(repo)) == 1
    assert run(repo, failing="pytest").returncode == 1
    assert stamps(repo) == []


def test_a_passing_run_does_not_delete_a_failed_runs_output(repo):
    path = path_of(run(repo, failing="pytest").stdout)
    assert run(repo, failing=None).returncode == 0
    assert "FAILED tests/x/test_y.py::test_z" in path.read_text(encoding="utf-8")
    assert len(logs(repo)) == 2


def test_two_simultaneous_runs_do_not_mix_their_output(repo):
    slow = launch(repo, wait="ruff", failing="pytest")
    fast = run(repo, failing=None)
    release(repo)
    output, _ = slow.communicate(timeout=60)
    assert (slow.returncode, fast.returncode) == (1, 0)
    own = path_of(output)
    [another] = [r for r in logs(repo) if r != own]
    text = own.read_text(encoding="utf-8")
    assert text.count("==> tree ") == 1
    assert "FAILED" in text and "all checks passed" not in text
    assert text.count(f"fake uv: {RUFF}") == 1
    text = another.read_text(encoding="utf-8")
    assert "all checks passed" in text and "FAILED" not in text


def test_a_stopped_run_does_not_start_another_step(repo):
    """`communicate` waits for everything that writes to the output, so a step that started later
    would have noted its call by then."""
    proc = launch(repo, wait="ruff")
    proc.send_signal(signal.SIGTERM)
    proc.wait(timeout=10)
    release(repo)
    proc.communicate(timeout=60)
    assert proc.returncode == -signal.SIGTERM
    assert calls(repo) == [RUFF]


def test_ctrl_c_stops_the_run(repo):
    """Ctrl-C reaches the terminal's whole process group."""
    proc = launch(repo, wait="ruff")
    os.killpg(proc.pid, signal.SIGINT)
    proc.communicate(timeout=60)
    assert proc.returncode == 130
    assert calls(repo) == [RUFF]


def test_the_twenty_newest_runs_remain(repo):
    folder = repo / ".git" / "boe-agent-check-logs"
    folder.mkdir()
    older = [folder / f"20000101-0000{i:02d}-aaaaaa" for i in range(25)]
    for log in older:
        log.write_text("old", encoding="utf-8")
    newest = path_of(run(repo, failing="pytest").stdout)
    assert logs(repo) == [v.resolve() for v in older[6:]] + [newest]
