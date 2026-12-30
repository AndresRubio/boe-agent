"""The pipeline's wrapper on the Mac and its launchd job.

`deploy/mac/pipeline.sh` runs for real, under the `/bin/bash` launchd uses, against fake programs
(`docker`, `caffeinate`, `osascript`) that note what they receive. Nothing touches Docker, a port or
Notification Center. Each test copies the script to `<tmp>/repo/deploy/mac/`, because it finds the
repository by its own path.
"""

import os
import plistlib
import shutil
import signal
import stat
import subprocess
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

#: launchd's `/bin/bash` (3.2 on the Mac) if it exists, and otherwise the one on PATH.
BASH = "/bin/bash" if Path("/bin/bash").exists() else shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is not on PATH")

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "mac" / "pipeline.sh"
PLIST = ROOT / "deploy" / "mac" / "es.boe-agent.pipeline.plist"

# Each fake program notes its arguments, one per line, and closes the call with a separator that no
# argument carries.
_NOTE_CALL = r"""
note_call() {
    { printf '%s\n' "$@"; echo "<<end-of-call>>"; } >> "$STUB_CALLS/$NAME"
}
"""

# A hung call notes its pid and becomes `sleep` through `exec`, so a signal to that pid leaves no
# child behind with the pipe open.
_HANG = r"""
hang() {
    echo $$ >> "$STUB_CALLS/hung"
    exec /bin/sleep 600
}
"""

# The one second steps so far: the `1` lines the fake `sleep` notes (`Harness.count_steps`).
_STEPS = r"""
steps() {
    grep -cx 1 "$STUB_CALLS/sleeps" 2>/dev/null || true
}
"""

_DOCKER = (
    "#!/bin/bash\nNAME=docker\n"
    + _NOTE_CALL
    + _HANG
    + _STEPS
    + r"""
note_call "$@"
case "${1:-}" in
    info)
        [ -n "${STUB_INFO_HANGS:-}" ] && hang
        n=$(cat "$STUB_CALLS/n_info" 2>/dev/null || echo 0)
        echo $((n + 1)) > "$STUB_CALLS/n_info"
        [ "$n" -lt "${STUB_INFO_FAILURES:-0}" ] && exit 1
        exit 0
        ;;
    inspect)
        [ -n "${STUB_INSPECT_HANGS:-}" ] && hang
        steps > "$STUB_CALLS/steps_at_inspect"
        echo "${STUB_HEALTH:-healthy}"
        exit 0
        ;;
    stop)
        steps > "$STUB_CALLS/steps_at_stop"
        [ -n "${STUB_STOP_HANGS:-}" ] && hang
        [ -f "$STUB_CALLS/run_pid" ] && kill "$(cat "$STUB_CALLS/run_pid")"
        exit 0
        ;;
    run)
        touch "$STUB_CALLS/running"
        mount=""
        previous=""
        for argument in "$@"; do
            [ "$previous" = "-v" ] && mount=$argument
            previous=$argument
        done
        if [ "${STUB_ALERT+x}" = "x" ]; then
            printf '%s' "$STUB_ALERT" > "${mount%%:*}/alert.txt"
        fi
        if [ -n "${STUB_RUN_HANGS:-}" ]; then
            echo $$ > "$STUB_CALLS/run_pid"
            hang
        fi
        if [ -n "${STUB_RUN_UNTIL_END:-}" ]; then
            echo $$ > "$STUB_CALLS/run_pid"
            while [ ! -f "$STUB_CALLS/end_run" ]; do /bin/sleep 0.05; done
            exit "${STUB_CODE:-0}"
        fi
        echo "container output"
        echo "container error" >&2
        exit "${STUB_CODE:-0}"
        ;;
esac
exit 0
"""
)

# Like the real `caffeinate`, it runs the command as a child, so a test sees whether the wrapper also
# kills the children of the `docker run` client.
_CAFFEINATE = (
    "#!/bin/bash\nNAME=caffeinate\n"
    + _NOTE_CALL
    + 'echo $$ > "$STUB_CALLS/caffeinate_pid"\nnote_call "$@"\nshift\n"$@"\nexit $?\n'
)

# A fake `date` that puts an event in a gap no test could hit by waiting. Once `docker inspect` has
# been called, its first call notes the steps so far in `steps_at_date`: with the run launched, that is
# the call the wrapper makes as the deadline runs out, before touching anything else. If a `date_hook`
# is armed (`Harness.arm_hook`), that call first does what the file says. It waits for the `running`
# file of the fake `docker run`, not for a time.
_DATE = (
    "#!/bin/bash\n"
    + _STEPS
    + r"""
c="$STUB_CALLS"
if [ -f "$c/steps_at_inspect" ]; then
    [ -f "$c/steps_at_date" ] || steps > "$c/steps_at_date"
    if [ -f "$c/date_hook" ]; then
        action=$(cat "$c/date_hook")
        rm -f "$c/date_hook"
        attempts=0
        while [ ! -f "$c/running" ] && [ "$attempts" -lt 400 ]; do
            /bin/sleep 0.05
            attempts=$((attempts + 1))
        done
        case "$action" in
            end_the_run)
                touch "$c/end_run"
                attempts=0
                while kill -0 "$(cat "$c/caffeinate_pid")" 2> /dev/null && [ "$attempts" -lt 200 ]; do
                    /bin/sleep 0.05
                    attempts=$((attempts + 1))
                done
                ;;
            signal_the_wrapper)
                kill -TERM "$(cat "$c/wrapper_pid")"
                ;;
        esac
    fi
fi
exec /bin/date "$@"
"""
)

_OSASCRIPT = (
    "#!/bin/bash\nNAME=osascript\n"
    + _NOTE_CALL
    + _HANG
    + 'note_call "$@"\n[ -n "${STUB_OSASCRIPT_HANGS:-}" ] && hang\nexit "${STUB_OSASCRIPT_CODE:-0}"\n'
)

# A step of 1 s waits up to 10 s while the fake `osascript` is alive, and does not sleep if it waited.
# There is one per pytest process because macOS examines each new executable on its first call (about
# 0.2 s).
_SLEEP = r"""#!/bin/bash
[ -e "$STUB_CALLS/count_sleeps" ] && echo "$1" >> "$STUB_CALLS/sleeps"
if [ "$1" = 1 ]; then
    for _ in $(seq 100); do
        pgrep -f "${STUB_CALLS%/*}/bin/osascript" > /dev/null || break
        /bin/sleep 0.1
        waited=1
    done
    [ -n "${waited:-}" ] && exit 0
fi
exec /bin/sleep "$@"
"""

# The AppleScript the wrapper always passes. The text goes last, after `--`.
ALERT_SCRIPT = [
    "-e",
    "on run argv",
    "-e",
    'display notification (item 1 of argv) with title "boe-agent"',
    "-e",
    "end run",
    "--",
]


class Harness:
    """A fake repository with the wrapper, the fake programs and the test's paths."""

    def __init__(self, tmp_path: Path, shared: Path) -> None:
        self.root = tmp_path / "repo"
        self.data = self.root / "deploy" / "data"
        self.script = self.root / "deploy" / "mac" / "pipeline.sh"
        self.script.parent.mkdir(parents=True)
        shutil.copy(SCRIPT, self.script)
        self.script.chmod(0o755)
        self.logs = tmp_path / "logs"
        self.env_file = tmp_path / "pipeline.env"
        self.env_file.write_text("BOE_AGENT_DSN=postgresql://nobody\n")
        self.env_file.chmod(0o600)
        self.calls = tmp_path / "calls"
        self.calls.mkdir()
        self.temporary = tmp_path / "temporary"
        self.temporary.mkdir()
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        for name, text in (
            ("docker", _DOCKER),
            ("caffeinate", _CAFFEINATE),
            ("osascript", _OSASCRIPT),
        ):
            program = self.bin / name
            program.write_text(text)
            program.chmod(0o755)
        self.shared = shared
        self.home = tmp_path / "home"
        self.home.mkdir()

    def _wrapper_environment(self, path: str | None, **extra: str) -> dict[str, str]:
        """The wrapper's environment. `path` replaces PATH, which by default has the fake programs
        first, and `extra` overrides the rest."""
        return {
            **os.environ,
            "PATH": path
            if path is not None
            else os.pathsep.join([str(self.bin), str(self.shared), os.environ["PATH"]]),
            "HOME": str(self.home),
            "TMPDIR": str(self.temporary),
            "BOE_PIPELINE_ENV_FILE": str(self.env_file),
            "BOE_PIPELINE_LOGS": str(self.logs),
            # Each probe gets what is left of the wait, and with 1 a slow stub on a loaded machine
            # was cut.
            "BOE_PIPELINE_WAIT": "30",
            "STUB_CALLS": str(self.calls),
            **extra,
        }

    def run(self, path: str | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        """Runs the wrapper to its end; `path` replaces PATH."""
        return subprocess.run(
            [str(BASH), str(self.script)],
            env=self._wrapper_environment(path, **extra),
            capture_output=True,
            text=True,
            timeout=60,
        )

    def calls_of(self, program: str) -> list[list[str]]:
        """The calls a fake program received, each as its list of arguments."""
        file = self.calls / program
        if not file.exists():
            return []
        result: list[list[str]] = []
        current: list[str] = []
        for line in file.read_text().splitlines():
            if line == "<<end-of-call>>":
                result.append(current)
                current = []
            else:
                current.append(line)
        return result

    def alerts(self) -> list[str]:
        """The texts that reached `osascript`, one per notification."""
        return [call[-1] for call in self.calls_of("osascript")]

    def runs(self) -> list[list[str]]:
        return [call for call in self.calls_of("docker") if call[0] == "run"]

    def install_fake_date(self) -> None:
        """Puts the fake `date` (see `_DATE`) first on PATH."""
        program = self.bin / "date"
        program.write_text(_DATE)
        program.chmod(0o755)

    def arm_hook(self, action: str) -> None:
        """Makes the next call to `date` with the run under way do `action`: `end_the_run` (and wait
        until it is reaped) or `signal_the_wrapper` (a TERM)."""
        (self.calls / "date_hook").write_text(action)

    def launch(self, **extra: str) -> subprocess.Popen[bytes]:
        """Starts the wrapper without waiting for it, with a grace of 1 s, to send it signals."""
        environment = self._wrapper_environment(None, **{"BOE_PIPELINE_GRACE": "1", **extra})
        return subprocess.Popen(
            [str(BASH), str(self.script)], env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )

    def wait_for_file(self, name: str, seconds: float = 15) -> bool:
        """Waits until a fake program leaves the file `name` in the calls directory."""
        deadline = time.monotonic() + seconds
        while not (self.calls / name).exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        return (self.calls / name).exists()

    def stops(self) -> list[list[str]]:
        return [call for call in self.calls_of("docker") if call[0] == "stop"]

    def count_steps(self) -> None:
        """Makes the fake `sleep` note its arguments in `sleeps`."""
        (self.calls / "count_sleeps").touch()

    def one_second_steps(self) -> int:
        """The wrapper's `sleep 1` calls (needs `count_steps`). Fails if it slept anything other than
        those steps and the 0.1 s probes."""
        file = self.calls / "sleeps"
        waits = file.read_text().split() if file.exists() else []
        assert set(waits) <= {"0.1", "1"}
        return waits.count("1")

    def number(self, name: str) -> int:
        return int((self.calls / name).read_text().strip() or 0)

    def hung(self) -> list[int]:
        """The pids of the fake programs that hung (each is now a `sleep`)."""
        file = self.calls / "hung"
        return [int(line) for line in file.read_text().split()] if file.exists() else []

    def live_processes(self) -> list[int]:
        alive = []
        for pid in self.hung():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                continue
            alive.append(pid)
        return alive

    def log(self) -> Path:
        return self.logs / f"pipeline-{datetime.now().strftime('%Y-%m-%d')}.log"


@pytest.fixture(scope="session")
def shared_programs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The directory with the fake `sleep`, written once per pytest process (see `_SLEEP`)."""
    directory = tmp_path_factory.mktemp("shared")
    program = directory / "sleep"
    program.write_text(_SLEEP)
    program.chmod(0o755)
    return directory


@pytest.fixture
def harness(tmp_path: Path, shared_programs: Path) -> Iterator[Harness]:
    built = Harness(tmp_path, shared_programs)
    yield built
    # A failed test may leave a fake program asleep.
    for pid in built.live_processes():
        os.kill(pid, signal.SIGKILL)


def test_it_posts_the_alert_the_container_left(harness: Harness) -> None:
    text = "There are 3 new grantors without a NIF."
    result = harness.run(STUB_ALERT=text, STUB_CODE="1")
    assert result.returncode == 1
    assert harness.alerts() == [text]


def test_it_runs_the_container_with_the_documented_command(harness: Harness) -> None:
    result = harness.run(STUB_ALERT="")
    assert result.returncode == 0
    assert harness.calls_of("caffeinate") == [
        [
            "-is",
            "docker",
            "run",
            "--rm",
            "--pull",
            "never",
            "--name",
            "boe-pipeline",
            "--env-file",
            str(harness.env_file),
            "-v",
            f"{harness.root.resolve()}/deploy/data:/data",
            "boe-pipeline:pinned",
        ]
    ]
    assert harness.calls_of("docker")[1] == [
        "inspect",
        "-f",
        "{{.State.Health.Status}}",
        "boe-agent-db-1",
    ]


def test_it_exits_with_the_container_code(harness: Harness) -> None:
    for code in (0, 1, 2, 3):
        assert harness.run(STUB_CODE=str(code)).returncode == code


def test_a_failure_without_an_alert_posts_the_fixed_text_with_the_code(harness: Harness) -> None:
    result = harness.run(STUB_CODE="1")
    assert result.returncode == 1
    (text,) = harness.alerts()
    assert "code 1" in text
    assert "log" in text


def test_code_2_says_the_run_refused_to_start(harness: Harness) -> None:
    """Without an `alert.txt`, a 2 is a missing variable or an unexpected schema, not Docker."""
    result = harness.run(STUB_CODE="2")
    assert result.returncode == 2
    (text,) = harness.alerts()
    assert "refused to start" in text
    assert "configuration" in text and "schema" in text
    assert "log" in text
    assert "Docker" not in text


def test_code_3_says_another_command_held_the_lock(harness: Harness) -> None:
    result = harness.run(STUB_CODE="3")
    assert result.returncode == 3
    (text,) = harness.alerts()
    assert "another command" in text
    assert "lock" in text


def test_an_empty_alert_with_code_0_posts_nothing(harness: Harness) -> None:
    result = harness.run(STUB_ALERT="", STUB_CODE="0")
    assert result.returncode == 0
    assert harness.calls_of("osascript") == []


def test_code_0_without_an_alert_posts_nothing(harness: Harness) -> None:
    assert harness.run(STUB_CODE="0").returncode == 0
    assert harness.calls_of("osascript") == []


def test_an_alert_from_an_earlier_run_is_not_posted(harness: Harness) -> None:
    harness.data.mkdir(parents=True)
    old_alert = harness.data / "alert.txt"
    old_alert.write_text("alert from yesterday")
    an_hour_ago = time.time() - 3600
    os.utime(old_alert, (an_hour_ago, an_hour_ago))
    result = harness.run(STUB_CODE="1")
    assert result.returncode == 1
    (text,) = harness.alerts()
    assert "alert from yesterday" not in text
    assert "code 1" in text


def test_an_old_alert_with_code_0_posts_nothing(harness: Harness) -> None:
    harness.data.mkdir(parents=True)
    old_alert = harness.data / "alert.txt"
    old_alert.write_text("alert from yesterday")
    an_hour_ago = time.time() - 3600
    os.utime(old_alert, (an_hour_ago, an_hour_ago))
    assert harness.run(STUB_CODE="0").returncode == 0
    assert harness.calls_of("osascript") == []


def test_without_docker_it_alerts_and_does_not_run(harness: Harness) -> None:
    result = harness.run(STUB_INFO_FAILURES="1000", BOE_PIPELINE_WAIT="1")
    assert result.returncode == 69
    assert harness.runs() == []
    assert harness.calls_of("caffeinate") == []
    (text,) = harness.alerts()
    assert "Docker" in text
    assert "did not run" in text


def test_it_waits_for_docker_to_answer(harness: Harness) -> None:
    # 8, because the first probe fails and the loop sleeps 5 s; with 2, on a loaded machine the first
    # probe used up the whole wait.
    result = harness.run(STUB_INFO_FAILURES="1", STUB_ALERT="", BOE_PIPELINE_WAIT="8")
    assert result.returncode == 0
    assert len(harness.runs()) == 1
    assert [call[0] for call in harness.calls_of("docker")].count("info") == 2


def test_an_unhealthy_5433_container_alerts_and_does_not_run(harness: Harness) -> None:
    result = harness.run(STUB_HEALTH="starting", BOE_PIPELINE_WAIT="1")
    assert result.returncode == 69
    assert harness.runs() == []
    (text,) = harness.alerts()
    assert "boe-agent-db-1" in text
    assert "did not run" in text


def test_it_refuses_an_environment_file_with_mode_644(harness: Harness) -> None:
    harness.env_file.chmod(0o644)
    result = harness.run()
    assert result.returncode == 69
    assert harness.calls_of("docker") == []
    (text,) = harness.alerts()
    assert "600" in text


@pytest.mark.parametrize(
    "wait", ["abc", "5s", "-1", "1.5", "1234567890", "9223372036854775808"]
)
def test_it_refuses_a_wait_that_is_not_digits(harness: Harness, wait: str) -> None:
    result = harness.run(BOE_PIPELINE_WAIT=wait)
    assert result.returncode == 69
    assert harness.calls_of("docker") == []
    (text,) = harness.alerts()
    assert "BOE_PIPELINE_WAIT" in text
    assert wait in text


def test_a_wait_with_a_leading_zero_is_read_as_decimal(harness: Harness) -> None:
    """Bash reads `08` as octal: the arithmetic of the wait would fail, the loop would break and the
    run would go on with Docker down."""
    result = harness.run(BOE_PIPELINE_WAIT="08", STUB_INFO_FAILURES="1000")
    assert result.returncode == 69
    assert harness.runs() == []
    (text,) = harness.alerts()
    assert "Docker" in text
    assert "after 8 s" in text


def test_it_refuses_an_environment_file_that_does_not_exist(harness: Harness) -> None:
    harness.env_file.unlink()
    result = harness.run()
    assert result.returncode == 69
    assert harness.calls_of("docker") == []
    (text,) = harness.alerts()
    assert "does not exist" in text


def test_it_accepts_the_environment_file_with_mode_600(harness: Harness) -> None:
    assert stat.S_IMODE(harness.env_file.stat().st_mode) == 0o600
    assert harness.run(STUB_ALERT="").returncode == 0
    assert len(harness.runs()) == 1


def test_a_text_with_quotes_and_backslash_arrives_whole_and_runs_nothing(harness: Harness) -> None:
    text = "He said \"hello\" and 'adiós' \\ \\\" $(touch injected) `touch injected` ; do shell script"
    result = harness.run(STUB_ALERT=text, STUB_CODE="1")
    assert result.returncode == 1
    (call,) = harness.calls_of("osascript")
    assert call == [*ALERT_SCRIPT, text]
    assert not (Path.cwd() / "injected").exists()
    assert not (harness.data / "injected").exists()


def test_the_alert_title_is_fixed(harness: Harness) -> None:
    harness.run(STUB_CODE="1")
    (call,) = harness.calls_of("osascript")
    assert 'with title "boe-agent"' in call[3]


def test_a_failing_osascript_leaves_its_code_in_the_log_and_keeps_the_exit_code(
    harness: Harness,
) -> None:
    result = harness.run(STUB_CODE="1", STUB_OSASCRIPT_CODE="7")
    assert result.returncode == 1
    assert "The alert could not be posted: osascript exited with code 7." in harness.log().read_text()


def test_with_the_launchd_path_it_finds_docker_in_the_docker_paths(
    harness: Harness, tmp_path: Path
) -> None:
    if shutil.which("docker", path="/usr/bin:/bin:/usr/sbin:/sbin") is not None:
        pytest.skip("there is a real docker on launchd's PATH")
    from_launchd = tmp_path / "from_launchd"
    from_launchd.mkdir()
    docker_paths = tmp_path / "docker_paths"
    docker_paths.mkdir()
    for name in ("caffeinate", "osascript"):
        shutil.copy(harness.bin / name, from_launchd / name)
    shutil.move(harness.bin / "docker", docker_paths / "docker")
    result = harness.run(
        path=f"{from_launchd}{os.pathsep}/usr/bin:/bin:/usr/sbin:/sbin",
        BOE_PIPELINE_DOCKER_PATHS=str(docker_paths),
        STUB_ALERT="",
    )
    assert result.returncode == 0
    assert len(harness.runs()) == 1


@pytest.mark.skipif(shutil.which("osascript") is None, reason="osascript only exists on macOS")
def test_osascript_returns_intact_the_utf8_bytes_of_a_text_with_accents() -> None:
    """The wrapper's own `on run argv`, with `return` so that nothing is posted."""
    text = "3 new grantors: \"Ñandú\" \\ í ó"
    result = subprocess.run(
        [
            "osascript",
            "-e",
            "on run argv",
            "-e",
            "return (item 1 of argv)",
            "-e",
            "end run",
            "--",
            text,
        ],
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == 0
    assert result.stdout == (text + "\n").encode("utf-8")


def test_the_day_log_receives_header_output_and_errors(harness: Harness) -> None:
    harness.run(STUB_ALERT="")
    harness.run(STUB_ALERT="")
    lines = harness.log().read_text().splitlines()
    assert sum(1 for line in lines if line.startswith("== ") and "pipeline: start" in line) == 2
    assert sum(1 for line in lines if line.startswith("== ") and "with code 0" in line) == 2
    assert lines.count("container output") == 2
    assert lines.count("container error") == 2


def test_it_does_not_leave_the_start_marker_in_the_temporary_directory(harness: Harness) -> None:
    harness.run(STUB_ALERT="")
    harness.run(STUB_CODE="1")
    assert list(harness.temporary.iterdir()) == []


def test_a_hung_docker_info_is_cut_by_the_wait_and_leaves_no_processes(harness: Harness) -> None:
    harness.count_steps()
    result = harness.run(STUB_INFO_HANGS="1", BOE_PIPELINE_WAIT="2")
    # The probe gets MIN_PROBE (5) steps. One more may fall after the TERM, and another in the alert if
    # the fake `osascript` is slow to start.
    assert 5 <= harness.one_second_steps() <= 7
    assert result.returncode == 69
    assert harness.runs() == []
    (text,) = harness.alerts()
    assert "Docker did not answer after 2 s" in text
    assert harness.hung() != []
    assert harness.live_processes() == []


def test_a_hung_docker_inspect_is_cut_by_the_wait_and_leaves_no_processes(
    harness: Harness,
) -> None:
    result = harness.run(STUB_INSPECT_HANGS="1", BOE_PIPELINE_WAIT="2")
    assert result.returncode == 69
    assert harness.runs() == []
    (text,) = harness.alerts()
    assert "Docker did not answer docker inspect after 2 s" in text
    assert "healthy" not in text
    assert harness.hung() != []
    assert harness.live_processes() == []


def test_a_run_past_its_deadline_stops_the_container_and_exits_with_124(
    harness: Harness,
) -> None:
    harness.count_steps()
    harness.install_fake_date()
    result = harness.run(
        STUB_RUN_HANGS="1", BOE_PIPELINE_DEADLINE="2", BOE_PIPELINE_GRACE="1"
    )
    assert result.returncode == 124
    assert harness.stops() == [["stop", "-t", "1", "boe-pipeline"]]
    # Exactly the deadline's two steps. They are counted from `docker inspect`, the last command before
    # the run, to the `date` the wrapper calls as the deadline runs out. The fake `docker run` and
    # `docker stop` would not do as ends: on a loaded machine they start late.
    assert harness.number("steps_at_date") - harness.number("steps_at_inspect") == 2
    log = harness.log().read_text()
    assert "the deadline of 2 one second steps with the Mac awake ran out; stopping the container" in log
    assert log.splitlines()[-1].endswith("pipeline: end with code 124")
    (text,) = harness.alerts()
    assert "deadline of 2 one second steps with the Mac awake" in text
    assert str(harness.log()) in text
    assert "may still be running" not in text
    assert harness.live_processes() == []


def test_a_hung_docker_stop_does_not_delay_exit_and_the_alert_says_it_may_still_run(
    harness: Harness,
) -> None:
    harness.count_steps()
    result = harness.run(
        STUB_RUN_HANGS="1",
        STUB_STOP_HANGS="1",
        BOE_PIPELINE_DEADLINE="2",
        BOE_PIPELINE_GRACE="1",
    )
    # From `docker inspect`: 2 of the deadline, 2 of `docker stop` (twice the grace) and 1 waiting for
    # the client. One more may fall after the TERM to `docker stop`, and another in the alert.
    assert 5 <= harness.one_second_steps() - harness.number("steps_at_inspect") <= 7
    assert result.returncode == 124
    (text,) = harness.alerts()
    assert "boe-pipeline may still be running" in text
    assert harness.live_processes() == []
    log = harness.log().read_text()
    assert "The docker run client was still alive after the grace (BOE_PIPELINE_GRACE=1); it was killed with its children." in log
    assert log.splitlines()[-1].endswith("pipeline: end with code 124")


def _finish(process: subprocess.Popen[bytes]) -> None:
    """Waits for the wrapper, and kills it if it does not exit."""
    try:
        process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


@pytest.mark.parametrize(
    ("signal_name", "code"),
    [(signal.SIGTERM, 143), (signal.SIGINT, 130), (signal.SIGHUP, 129)],
)
def test_a_signal_to_the_wrapper_stops_the_container_and_exits_128_plus_its_number(
    harness: Harness, signal_name: signal.Signals, code: int
) -> None:
    process = harness.launch(STUB_RUN_HANGS="1")
    try:
        assert harness.wait_for_file("run_pid")
        process.send_signal(signal_name)
    finally:
        _finish(process)
    assert process.returncode == code
    assert harness.stops() == [["stop", "-t", "1", "boe-pipeline"]]
    (text,) = harness.alerts()
    assert f"signal {signal_name.name.removeprefix('SIG')}" in text
    assert harness.live_processes() == []
    assert list(harness.temporary.iterdir()) == []
    assert harness.log().read_text().splitlines()[-1].endswith(f"pipeline: end with code {code}")


def test_a_second_signal_during_the_stop_does_not_repeat_it(harness: Harness) -> None:
    process = harness.launch(STUB_RUN_HANGS="1", STUB_STOP_HANGS="1")
    try:
        assert harness.wait_for_file("run_pid")
        process.send_signal(signal.SIGTERM)
        assert harness.wait_for_file("steps_at_stop")
        process.send_signal(signal.SIGINT)
    finally:
        _finish(process)
    assert process.returncode == 143
    assert harness.stops() == [["stop", "-t", "1", "boe-pipeline"]]
    assert len(harness.alerts()) == 1
    assert harness.live_processes() == []
    assert list(harness.temporary.iterdir()) == []


def test_a_run_ending_as_the_deadline_runs_out_is_not_stopped_and_keeps_its_code(
    harness: Harness,
) -> None:
    """The fake `date` ends the run in the gap between the last step and the stop."""
    harness.install_fake_date()
    harness.arm_hook("end_the_run")
    result = harness.run(
        STUB_RUN_UNTIL_END="1", STUB_CODE="5", BOE_PIPELINE_DEADLINE="1", BOE_PIPELINE_GRACE="5"
    )
    assert result.returncode == 5
    assert harness.stops() == []
    log = harness.log().read_text()
    assert "the run ended just as the deadline ran out; nothing to stop" in log
    assert log.splitlines()[-1].endswith("pipeline: end with code 5")
    (text,) = harness.alerts()
    assert "code 5" in text
    assert "may still be running" not in text
    assert harness.live_processes() == []


def test_a_signal_after_the_run_ended_is_noted_and_exits_with_the_run_code(
    harness: Harness,
) -> None:
    """The fake `date` sends it while the wrapper writes the end line, after `wait` returned."""
    harness.install_fake_date()
    process = harness.launch(STUB_RUN_UNTIL_END="1", STUB_CODE="1")
    try:
        assert harness.wait_for_file("running")
        (harness.calls / "wrapper_pid").write_text(str(process.pid))
        harness.arm_hook("signal_the_wrapper")
        (harness.calls / "end_run").touch()
    finally:
        _finish(process)
    assert process.returncode == 1
    assert harness.stops() == []
    log = harness.log().read_text()
    assert "signal TERM received after the run ended; there is no container to stop" in log
    assert "pipeline: end with code 1" in log
    (text,) = harness.alerts()
    assert "code 1" in text
    assert "may still be running" not in text
    assert list(harness.temporary.iterdir()) == []


@pytest.mark.parametrize("variable", ["BOE_PIPELINE_DEADLINE", "BOE_PIPELINE_GRACE"])
@pytest.mark.parametrize(
    "value", ["x", "0", "00", "-1", "1.5", "1234567890", "9223372036854775808"]
)
def test_it_refuses_a_deadline_or_grace_that_is_not_a_positive_integer(
    harness: Harness, variable: str, value: str
) -> None:
    result = harness.run(**{variable: value})
    assert result.returncode == 69
    assert harness.calls_of("docker") == []
    (text,) = harness.alerts()
    assert variable in text
    assert value in text


@pytest.mark.parametrize("variable", ["BOE_PIPELINE_DEADLINE", "BOE_PIPELINE_GRACE"])
def test_a_deadline_or_grace_with_a_leading_zero_is_read_as_decimal(
    harness: Harness, variable: str
) -> None:
    result = harness.run(STUB_ALERT="", **{variable: "08"})
    assert result.returncode == 0
    assert len(harness.runs()) == 1


def test_a_hung_osascript_is_cut_by_the_grace_and_leaves_its_code_in_the_log(
    harness: Harness,
) -> None:
    result = harness.run(
        STUB_CODE="1", STUB_OSASCRIPT_HANGS="1", BOE_PIPELINE_GRACE="1"
    )
    assert result.returncode == 1
    assert "The alert could not be posted: osascript exited with code 124." in (
        harness.log().read_text()
    )
    assert harness.hung() != []
    assert harness.live_processes() == []


def test_the_launchd_plist_starts_at_nine_and_on_login() -> None:
    with PLIST.open("rb") as file:
        data = plistlib.load(file)
    assert data["Label"] == "es.boe-agent.pipeline"
    assert data["StartCalendarInterval"] == {"Hour": 9, "Minute": 0}
    assert data["RunAtLoad"] is True
    # launchd kills the job 300 s after its TERM, which covers a slow stop: 4 times the 60 s grace.
    assert data["ExitTimeOut"] == 300
    assert data["ProgramArguments"] == ["/bin/bash", "@REPOSITORY@/deploy/mac/pipeline.sh"]
    assert data["StandardOutPath"] == "@LOGS@/launchd.log"
    assert data["StandardErrorPath"] == "@LOGS@/launchd.log"
    assert "EnvironmentVariables" not in data
