"""The chat's quota: questions per address per minute, in total per UTC day, and a single
slot in front of the model.

Pure and standard library only: `app.py` passes the address and turns a refusal into a 429 or
a 503. The clock is epoch seconds, because the day is the UTC one.

Invariants:
- A refused question spends nothing, and the minute is sliding, not the clock's.
- The slot does not wait, and a `with` that raises releases it.
- Once a day, addresses with no question in the last minute are forgotten.
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass

PER_MINUTE = 6
PER_DAY = 500
SECONDS_PER_DAY = 86_400
SLOT_WAIT = 5


@dataclass(frozen=True)
class Rejection:
    """Why it is refused (`"minute"` or `"day"`) and the whole seconds left to wait."""

    reason: str
    wait: int


class Quota:
    def __init__(self, *, per_minute: int = PER_MINUTE, per_day: int = PER_DAY,
                 clock: Callable[[], float] = time.time):
        self.per_minute = per_minute
        self.per_day = per_day
        self._clock = clock
        self._by_address: dict[str, deque[float]] = {}
        self._day: int | None = None
        self._today_count = 0
        self._lock = threading.Lock()
        self._slot = threading.Lock()

    def count(self, address: str) -> Rejection | None:
        """Records a question from `address` and returns `None`, or returns the `Rejection`
        and records nothing."""
        now = self._clock()
        with self._lock:
            day = int(now // SECONDS_PER_DAY)
            if day != self._day:
                self._day, self._today_count = day, 0
                # Without this every address that asked once would stay as long as the app.
                self._by_address = {
                    d: queue for d, queue in self._by_address.items() if queue[-1] > now - 60}
            queue = self._by_address.get(address)
            if queue is not None:
                while queue and queue[0] <= now - 60:
                    queue.popleft()
                if not queue:
                    del self._by_address[address]
                    queue = None
            if queue is not None and len(queue) >= self.per_minute:
                return Rejection("minute", math.ceil(queue[0] + 60 - now))
            if self._today_count >= self.per_day:
                return Rejection("day", math.ceil((day + 1) * SECONDS_PER_DAY - now))
            self._by_address.setdefault(address, deque()).append(now)
            self._today_count += 1
            return None

    @contextmanager
    def slot(self):
        """Yields `True` if the slot was free, and holds it until the `with` ends, or `False`
        if it was taken."""
        is_free = self._slot.acquire(blocking=False)
        try:
            yield is_free
        finally:
            if is_free:
                self._slot.release()
