"""The event log's lines read as a dashboard would: one JSON per line, through the real
handler. One reader, so a change of envelope is followed once.
"""

from collections.abc import Iterator
from contextlib import contextmanager
import io
import json
import logging

from boe_agent.commands import event_log


class Events:
    """What the log wrote while `captured` lasted."""

    def __init__(self, stream: io.StringIO) -> None:
        self._stream = stream

    @property
    def text(self) -> str:
        """The raw lines, to search for what must not appear."""
        return self._stream.getvalue()

    def everything(self) -> list[dict]:
        return [json.loads(line) for line in self.text.splitlines() if line.strip()]

    def named(self, event: str) -> list[dict]:
        return [e for e in self.everything() if e["event"] == event]


@contextmanager
def captured(component: str = "tests", level: str = "DEBUG") -> Iterator[Events]:
    """Points the log at a buffer and restores it on leaving."""
    root = logging.getLogger(event_log.ROOT)
    before = (list(root.handlers), root.level, root.propagate)
    stream = io.StringIO()
    event_log.configure(component, flow=stream, environment={event_log.LEVEL_VARIABLE: level})
    try:
        yield Events(stream)
    finally:
        handlers, level_before, propagates = before
        for h in list(root.handlers):
            root.removeHandler(h)
        for h in handlers:
            root.addHandler(h)
        root.setLevel(level_before)
        root.propagate = propagates
