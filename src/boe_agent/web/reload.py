"""Reloads what the web read at startup and can change under it: the chat's period block,
the closed lists and the copy's stamp.

Standard library only: it opens no connection and runs the readers it is given. Every request
calls `touch`, which at most once per `interval` checks the stamp on a daemon thread.

Invariants:
- No visit waits for a check, one runs at a time, and each failure doubles the wait up to
  `interval * MAX_MULTIPLE`. A success brings it back.
- A failure keeps `current` as it was. Its event carries the step and the exception's class,
  never its text, and neither `touch` nor the check raises.
- Without a first stamp nothing is watched.
"""

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from boe_agent.db import runs

INTERVAL = 60.0  # seconds between two checks
#: A read that always fails (a copy slower than `LIST_LIMIT`, a role missing a relation) would
#: otherwise scan `grants` twice a minute and hold one of the chat's four connections.
MAX_MULTIPLE = 32
THREAD_NAME = "boe-reload"

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Loaded:
    """What the web read from the copy and can change: the stamp, the period lines and the
    chat's closed lists."""

    stamp: runs.Stamp | None
    period: tuple[str, ...]
    closed_lists: Mapping[str, Mapping[str, frozenset[str]]]


def in_thread(task: Callable[[], None]) -> None:
    """Runs `task` on a named daemon thread: a reload halfway must not keep the web from
    stopping."""
    threading.Thread(target=task, name=THREAD_NAME, daemon=True).start()


class Reload:
    """Holds the `Loaded` the web serves and replaces it when the copy changes."""

    def __init__(
        self,
        initial: Loaded,
        *,
        read_stamp: Callable[[], runs.Stamp],
        read: Callable[[], tuple[Loaded, float]],
        interval: float = INTERVAL,
        clock: Callable[[], float] = time.monotonic,
        start_up: Callable[[Callable[[], None]], None] = in_thread,
    ) -> None:
        self.current = initial
        self._read_stamp = read_stamp
        self._read = read
        self._interval = interval
        self._clock = clock
        self._start_up = start_up
        self._lock = threading.Lock()
        self._running = False
        self._last = clock()
        self._wait = interval

    def touch(self) -> None:
        """Starts a check if one is due; does not wait for it."""
        if self.current.stamp is None:
            return
        with self._lock:
            now = self._clock()
            if self._running or now - self._last < self._wait:
                return
            self._running = True
            self._last = now
        try:
            self._start_up(self._check)
        except Exception as e:
            # If the thread does not start, nothing else would clear the flag and checks would
            # stop for good.
            with self._lock:
                self._running = False
            self._failure("thread", e)

    def _check(self) -> None:
        """Compares the stamp and, if it changed, reads and replaces. Never raises."""
        step = "stamp"
        try:
            started = self._clock()
            stamp = self._read_stamp()
            if stamp == self.current.stamp:
                self._wait = self._interval
                return
            step = "reading"
            loaded, lists_s = self._read()
            change = [
                part for part in ("startup", "base", "run")
                if getattr(stamp, part) != getattr(self.current.stamp, part)
            ]
            self.current = loaded
            self._wait = self._interval
            log.info("web.reload", extra={"fields": {
                "change": change,
                "period_lines": len(loaded.period),
                "lists_s": lists_s,
                "seconds": round(self._clock() - started, 3),
            }})
        except Exception as e:
            # Everything: a thread that raises prints its traceback, with psycopg's message.
            self._failure(step, e)
        finally:
            with self._lock:
                self._running = False

    def _failure(self, step: str, error: Exception) -> None:
        """Doubles the wait up to its cap and emits `web.reload_failed`. The caller clears the
        running flag."""
        with self._lock:
            self._wait = min(self._wait * 2, self._interval * MAX_MULTIPLE)
            wait = self._wait
        log.warning("web.reload_failed", extra={"fields": {
            "step": step, "exception": type(error).__name__, "wait_s": wait}})
