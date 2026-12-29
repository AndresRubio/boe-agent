"""The envelope of each event line and the life of a command (`commands/event_log.py`). No database
and no network."""

import contextlib
import io
import json
import logging
import os
import runpy
import signal
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

import boe_agent.commands as package
from boe_agent.commands import event_log
from boe_agent.db.lock import RunInProgress
from tests.support.event_log import captured

log = logging.getLogger("boe_agent.test")


def test_a_json_line_with_its_envelope_and_fields():
    with captured("sweep") as events:
        log.info("sweep.day", extra={"fields": {"day_window": "2025-01-03", "records": 12}})
    [line] = events.text.splitlines()
    data = json.loads(line)
    assert line.startswith("{")
    assert data["event"] == "sweep.day" and data["level"] == "INFO"
    assert data["logger"] == "boe_agent.test" and data["component"] == "sweep"
    assert len(data["execution"]) == 12 and data["ts"].endswith("Z")
    assert data["day_window"] == "2025-01-03" and data["records"] == 12


def test_a_field_does_not_overwrite_the_envelope():
    with captured("web") as events:
        log.info("x", extra={"fields": {"ts": "yesterday", "component": "other", "n": 1}})
    [data] = events.everything()
    assert data["ts"] != "yesterday" and data["component"] == "web" and data["n"] == 1


def test_an_exception_logs_its_class_not_its_message():
    with captured() as events:
        try:
            raise ValueError("postgresql://user:secret@host/boe")
        except ValueError:
            log.error("failure", exc_info=True)
    [data] = events.everything()
    assert data["exception"] == "ValueError" and "secret" not in events.text


def test_what_is_not_json_is_written_as_text():
    with captured() as events:
        log.info("x", extra={"fields": {"day": date(2025, 1, 3), "face_amount": Decimal("1.50")}})
    [data] = events.everything()
    assert data["day"] == "2025-01-03" and data["face_amount"] == "1.50"


def test_configuring_twice_does_not_duplicate_lines():
    with captured() as events:
        second = io.StringIO()
        event_log.configure("another", flow=second, environment={})
        log.info("one_of_them")
    assert events.text == "" and len(second.getvalue().splitlines()) == 1


def test_the_level_comes_from_the_environment_and_an_odd_one_stops():
    with captured(level="WARNING") as events:
        log.info("unheard")
        log.warning("heard")
    assert [e["event"] for e in events.everything()] == ["heard"]
    with pytest.raises(SystemExit, match=event_log.LEVEL_VARIABLE):
        event_log.configure("x", flow=io.StringIO(), environment={event_log.LEVEL_VARIABLE: "LOUD"})


@pytest.fixture
def run_command(monkeypatch):
    """`event_log.run_command` writing to the buffer of `captured`: `configure` would send the
    log to stderr, so here it does nothing. Returns the lines, also when `main` raises."""
    def run_(main, raises_it=None, **options):
        with captured() as events, monkeypatch.context() as patch_it:
            patch_it.setattr(event_log, "configure", lambda component: "test")
            if raises_it is None:
                event_log.run_command("test", main, usage="usage: test", **options)
            else:
                with pytest.raises(raises_it):
                    event_log.run_command("test", main, usage="usage: test", **options)
        return events.everything()

    return run_


def test_running_a_command_that_ends_well(run_command):
    instants = iter([10.0, 12.5])
    start, end_at = run_command(lambda: None, arguments=["2025-01-01", "2025-01-31"],
                                clock=lambda: next(instants))
    assert start["event"] == "command.start"
    assert start["arguments"] == ["2025-01-01", "2025-01-31"] and isinstance(start["pid"], int)
    assert end_at["event"] == "command.end" and end_at["exit_code"] == 0 and end_at["seconds"] == 2.5
    assert end_at["level"] == "INFO"


def test_without_arguments_they_are_not_logged(run_command):
    # `search` and `dossier` receive what someone typed.
    start, _end = run_command(lambda: None)
    assert "arguments" not in start


@pytest.mark.parametrize("code, output", ((2, 2), ("variables are missing", 1), (None, 0)))
def test_run_logs_the_exit_code(run_command, code, output):
    def main():
        raise SystemExit(code)

    *_, end_at = run_command(main, raises_it=SystemExit)
    assert end_at["event"] == "command.end" and end_at["exit_code"] == output
    assert end_at["level"] == ("INFO" if output == 0 else "ERROR")


def test_an_uncaught_exception_logs_its_class_and_exit_1(run_command):
    def main():
        raise KeyError("x")

    lines = run_command(main, raises_it=KeyError)
    assert [e["event"] for e in lines] == ["command.start", "command.exception", "command.end"]
    assert lines[1]["exception"] == "KeyError" and lines[2]["exit_code"] == 1


def _does_not_run():
    raise AssertionError("the command ran")


@pytest.mark.parametrize("option", ["-h", "--help"])
def test_asking_for_help_prints_usage_and_neither_runs_nor_logs(
        run_command, monkeypatch, capsys, option):
    monkeypatch.setattr("sys.argv", ["test", option])
    assert run_command(_does_not_run) == []
    assert capsys.readouterr().out == "usage: test\n"


def test_an_extra_argument_shows_usage_and_does_not_run(run_command, monkeypatch):
    monkeypatch.setattr("sys.argv", ["test", "2025-01"])
    lines = run_command(_does_not_run, raises_it=SystemExit, without_arguments=True)
    assert [e["event"] for e in lines] == ["command.start", "command.end"]
    assert lines[-1]["exit_code"] == 1


def test_a_command_with_arguments_receives_its_own(run_command, monkeypatch):
    monkeypatch.setattr("sys.argv", ["test", "2025-01"])
    assert [e["event"] for e in run_command(lambda: None)] == ["command.start", "command.end"]


def test_a_run_in_progress_exits_3_says_so_and_is_not_a_crash(run_command, capsys):
    """A held lock is not a crash: WARNING, as for a requested stop."""
    def main():
        raise RunInProgress("another session holds the run lock")

    lines = run_command(main, raises_it=SystemExit)

    assert lines[-1]["event"] == "command.end" and lines[-1]["exit_code"] == 3
    assert lines[-1]["level"] == "WARNING"
    assert "command.exception" not in [e["event"] for e in lines]
    assert "RunInProgress: another session holds the run lock" in capsys.readouterr().err


def test_a_run_in_progress_exits_with_exit_code_3(monkeypatch):
    def main():
        raise RunInProgress("another session")

    with captured(), monkeypatch.context() as patch_it:
        patch_it.setattr(event_log, "configure", lambda component: "test")
        with pytest.raises(SystemExit) as output:
            event_log.run_command("test", main, usage=None)
    assert output.value.code == event_log.EXIT_RUN_IN_PROGRESS == 3


def _python(*arguments):
    return subprocess.run([sys.executable, *arguments], capture_output=True, text=True,
                          timeout=120, check=False)


def test_unconfigured_a_warning_skips_stderr_outside_pytest():
    # A process of its own, without the handler pytest hangs on the root: without the package's
    # `NullHandler`, `logging` would print this WARNING on stderr.
    done = _python("-c", "import logging, boe_agent;"
                   " logging.getLogger('boe_agent.network.client').warning('http.retry')")
    assert done.returncode == 0 and done.stderr == ""


def test_a_real_command_logs_its_start_and_end_on_stderr():
    # `evaluate_route` opens no database and no network: the whole `__main__` block.
    done = _python("-m", "boe_agent.commands.evaluate_route")
    assert done.returncode == 0
    lines = [json.loads(line) for line in done.stderr.splitlines() if line.startswith("{")]
    assert [e["event"] for e in lines] == ["command.start", "command.end"]
    assert {e["component"] for e in lines} == {"evaluate_route"}
    assert len({e["execution"] for e in lines}) == 1 and lines[-1]["exit_code"] == 0
    assert '"event"' not in done.stdout                  # the command's own output has no log


def _commands_with_logger():
    folder = Path(package.__file__).parent
    return sorted(p for p in folder.glob("*.py") if "logging.getLogger(" in p.read_text())


@pytest.mark.parametrize("file", _commands_with_logger(), ids=lambda p: p.stem)
def test_a_command_logger_hangs_from_the_project_under_python_m_too(file):
    # Under `python -m` the module is `__main__`, so a `getLogger(__name__)` would fall outside
    # `boe_agent`. `run_path` with another name reproduces that without running `_main`.
    space = runpy.run_path(str(file), run_name="__not_main__")
    assert space["log"].name == f"boe_agent.commands.{file.stem}"


def test_a_sigterm_logs_the_command_end_with_143():
    script = ("import time\nfrom boe_agent.commands import event_log\n"
              "event_log.run_command('test', "
              "lambda: (print('ready', flush=True), time.sleep(30)), usage=None)\n")
    with subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, start_new_session=True) as process:
        try:
            assert process.stdout is not None
            assert process.stdout.readline().strip() == "ready"
            process.send_signal(signal.SIGTERM)
            _output, error = process.communicate(timeout=20)
        finally:
            # The whole group, so that nothing the child started outlives the test.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
    lines = [json.loads(line) for line in error.splitlines() if line.startswith("{")]
    assert process.returncode == 143
    assert lines[-1]["event"] == "command.end" and lines[-1]["exit_code"] == 143
    assert lines[-1]["level"] == "WARNING"            # a requested stop, not a crash
