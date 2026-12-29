"""The web's reload: at most one check a minute, one at a time, and nothing served changes if
it fails. No database: clock and readers are fake."""

from datetime import UTC, datetime
import threading

import psycopg
import pytest

from boe_agent.db.runs import Stamp
from boe_agent.web.reload import INTERVAL, MAX_MULTIPLE, Loaded, Reload, in_thread
from tests.support.event_log import captured
from tests.support.clock import Clock

STARTUP = datetime(2026, 11, 14, 8, 0, tzinfo=UTC)
STAMP_A = Stamp(startup=STARTUP, base=16384, run=None)
STAMP_B = Stamp(startup=STARTUP, base=16384, run=7)
SECRET_LINE = "Period: a line that must not reach the log"


def _loaded(stamp, period=("a", "b")):
    return Loaded(stamp=stamp, period=period, closed_lists={})


class Reader:
    """A reader that counts calls and returns (or raises) what it holds."""

    def __init__(self, result):
        self.result = result
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _reload(initial, stamp, reading=None, start_up=lambda task: task()):
    clock = Clock()
    read_stamp = Reader(stamp)
    read = Reader(reading if reading is not None else (_loaded(STAMP_B), 1.5))
    r = Reload(initial, read_stamp=read_stamp, read=read, clock=clock, start_up=start_up)
    return r, read_stamp, read, clock


def test_does_not_check_before_the_interval():
    r, read_stamp, _, clock = _reload(_loaded(STAMP_A), STAMP_A)
    clock.t += INTERVAL - 0.001
    r.touch()
    assert read_stamp.calls == 0


def test_checks_right_when_the_interval_elapses():
    r, read_stamp, _, clock = _reload(_loaded(STAMP_A), STAMP_A)
    clock.t += INTERVAL
    r.touch()
    assert read_stamp.calls == 1


def test_after_a_check_waits_another_interval():
    r, read_stamp, _, clock = _reload(_loaded(STAMP_A), STAMP_A)
    clock.t += INTERVAL
    r.touch()
    clock.t += INTERVAL - 0.001
    r.touch()
    assert read_stamp.calls == 1
    clock.t += 0.001
    r.touch()
    assert read_stamp.calls == 2


def test_the_same_stamp_reads_nothing_else_and_does_not_log():
    initial = _loaded(STAMP_A)
    r, _, read, clock = _reload(initial, STAMP_A)
    clock.t += INTERVAL
    with captured() as events:
        r.touch()
    assert read.calls == 0
    assert r.current is initial
    assert events.everything() == []


def test_a_different_stamp_changes_what_is_served_and_logs_it():
    loaded = _loaded(STAMP_B, period=(SECRET_LINE, "x", "y"))
    r, _, read, clock = _reload(_loaded(STAMP_A), STAMP_B, reading=(loaded, 1.5))
    clock.t += INTERVAL
    with captured() as events:
        r.touch()
    assert r.current is loaded
    assert read.calls == 1
    [e] = events.named("web.reload")
    assert e["level"] == "INFO"
    assert e["change"] == ["run"]
    assert e["period_lines"] == 3
    assert e["lists_s"] == 1.5
    assert isinstance(e["seconds"], float) and e["seconds"] >= 0
    assert SECRET_LINE not in events.text


def test_the_change_names_every_differing_part_in_order():
    other = Stamp(startup=datetime(2026, 11, 15, tzinfo=UTC), base=99, run=7)
    r, _, _, clock = _reload(_loaded(STAMP_A), other, reading=(_loaded(other), 0.1))
    clock.t += INTERVAL
    with captured() as events:
        r.touch()
    [e] = events.named("web.reload")
    assert e["change"] == ["startup", "base", "run"]


def test_seconds_are_measured_from_the_start_of_the_check():
    clock = Clock()

    def read():
        clock.t += 2.3456
        return _loaded(STAMP_B), 1.0

    r = Reload(_loaded(STAMP_A), read_stamp=lambda: STAMP_B, read=read, clock=clock,
               start_up=lambda task: task())
    clock.t += INTERVAL
    with captured() as events:
        r.touch()
    [e] = events.named("web.reload")
    assert e["seconds"] == pytest.approx(2.346, abs=1e-9)


@pytest.mark.parametrize("error", (psycopg.OperationalError("SECRET-MARK"),
                                   RuntimeError("SECRET-MARK")))
def test_if_the_stamp_fails_current_data_stays_and_no_message_leaks(error):
    initial = _loaded(STAMP_A)
    r, read_stamp, read, clock = _reload(initial, error)
    clock.t += INTERVAL
    with captured() as events:
        r.touch()
    assert r.current is initial
    [e] = events.named("web.reload_failed")
    assert e["level"] == "WARNING"
    assert e["step"] == "stamp" and e["exception"] == type(error).__name__
    assert "SECRET-MARK" not in events.text
    assert read.calls == 0
    # The next attempt, once the doubled wait passes, runs and reloads.
    read_stamp.result = STAMP_B
    clock.t += 2 * INTERVAL
    r.touch()
    assert read_stamp.calls == 2
    assert r.current.stamp == STAMP_B


def test_if_the_read_fails_current_data_stays_and_it_retries():
    initial = _loaded(STAMP_A)
    r, _, read, clock = _reload(initial, STAMP_B,
                                reading=psycopg.OperationalError("SECRET-MARK"))
    clock.t += INTERVAL
    with captured() as events:
        r.touch()
    assert r.current is initial
    [e] = events.named("web.reload_failed")
    assert e["step"] == "reading" and e["exception"] == "OperationalError"
    assert "SECRET-MARK" not in events.text
    loaded = _loaded(STAMP_B)
    read.result = (loaded, 0.2)
    clock.t += 2 * INTERVAL
    r.touch()
    assert read.calls == 2
    assert r.current is loaded


def test_a_thread_that_fails_to_start_breaks_no_request_or_check():
    # Unless the running flag is cleared, no check would ever start again.
    attempts = []

    def start_up(task):
        attempts.append(task)
        if len(attempts) == 1:
            raise RuntimeError("SECRET-MARK: can't start new thread")
        task()

    r, read_stamp, _, clock = _reload(_loaded(STAMP_A), STAMP_B, start_up=start_up)
    clock.t += INTERVAL
    with captured() as events:
        r.touch()                                   # does not raise
    [e] = events.named("web.reload_failed")
    assert e["step"] == "thread" and e["exception"] == "RuntimeError"
    assert "SECRET-MARK" not in events.text and read_stamp.calls == 0
    clock.t += 2 * INTERVAL
    r.touch()
    assert len(attempts) == 2 and r.current.stamp == STAMP_B


def test_a_failure_after_reading_does_not_escape_or_leave_the_flag():
    # A read that returns something that is not the pair fails after reading.
    r, _, read, clock = _reload(_loaded(STAMP_A), STAMP_B, reading=("not a pair",))
    clock.t += INTERVAL
    with captured() as events:
        r.touch()
    assert events.named("web.reload_failed")[0]["step"] == "reading"
    read.result = (_loaded(STAMP_B), 0.1)
    clock.t += 2 * INTERVAL
    r.touch()
    assert r.current.stamp == STAMP_B


def test_two_touches_with_a_check_running_start_only_one():
    pending = []
    r, _, _, clock = _reload(_loaded(STAMP_A), STAMP_A, start_up=pending.append)
    clock.t += INTERVAL
    r.touch()
    clock.t += INTERVAL * 5
    r.touch()
    assert len(pending) == 1


def test_without_stamp_it_never_checks():
    r, read_stamp, read, clock = _reload(_loaded(None), STAMP_B)
    for _ in range(3):
        clock.t += INTERVAL * 100
        r.touch()
    assert read_stamp.calls == 0 and read.calls == 0


def test_in_thread_runs_the_task_in_a_named_daemon_thread():
    seen = {}
    done = threading.Event()

    def task():
        thread = threading.current_thread()
        seen["name"], seen["daemon"] = thread.name, thread.daemon
        done.set()

    in_thread(task)
    assert done.wait(5)
    assert seen == {"name": "boe-reload", "daemon": True}
    for h in threading.enumerate():
        if h.name == "boe-reload":
            h.join(5)


def test_after_a_failure_the_wait_doubles_and_success_restores_it():
    r, read_stamp, read, clock = _reload(_loaded(STAMP_A), RuntimeError("x"))
    clock.t += INTERVAL
    with captured() as events:
        r.touch()                                   # fails: the wait is two intervals
    assert events.named("web.reload_failed")[0]["wait_s"] == 2 * INTERVAL
    clock.t += 2 * INTERVAL - 0.001
    r.touch()
    assert read_stamp.calls == 1
    clock.t += 0.001
    r.touch()                                       # fails again: four intervals
    assert read_stamp.calls == 2
    clock.t += 4 * INTERVAL - 0.001
    r.touch()
    assert read_stamp.calls == 2
    read_stamp.result = STAMP_A                     # the copy answers again
    clock.t += 0.001
    r.touch()
    assert read_stamp.calls == 3
    clock.t += INTERVAL                             # a success brings the wait back to one
    r.touch()
    assert read_stamp.calls == 4 and read.calls == 0


def test_the_wait_does_not_exceed_its_cap():
    r, read_stamp, _, clock = _reload(_loaded(STAMP_A), RuntimeError("x"))
    cap = INTERVAL * MAX_MULTIPLE
    clock.t += INTERVAL
    for _ in range(10):                             # 2, 4, ... up to the cap, and stays
        with captured() as events:
            r.touch()
        clock.t += cap
    assert events.named("web.reload_failed")[0]["wait_s"] == cap
    assert read_stamp.calls == 10


def test_a_successful_reload_restores_the_wait_to_one_interval():
    r, read_stamp, read, clock = _reload(
        _loaded(STAMP_A), STAMP_B, reading=psycopg.OperationalError("x"))
    clock.t += INTERVAL
    r.touch()                                       # the read fails: two intervals
    read.result = (_loaded(STAMP_B), 0.1)
    clock.t += 2 * INTERVAL
    r.touch()                                       # reloads
    assert r.current.stamp == STAMP_B and read_stamp.calls == 2
    clock.t += INTERVAL
    r.touch()
    assert read_stamp.calls == 3
