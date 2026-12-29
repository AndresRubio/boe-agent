"""The errors ingestion expects, under one base so that the orchestrator writes one `except`.

The source errors live here and not in `network/client.py`, so that catching them does not load `httpx`.
`HardStop` marks our own bugs; `tests/guards/test_hard_stops.py` fixes the closed list of its subclasses."""


class IngestError(Exception):
    """An expected ingestion failure: a source that did not answer as it should, a migration that no longer matches its
    file, a batch that is not acceptable. Usage errors of our API and bugs stay out, to be fixed and not reported."""


class SourceError(IngestError):
    """Base of the errors while getting data from a source."""


class WAFBlock(SourceError):
    """The WAF refused the request: an HTML body, whatever the status."""


class ExpectedAbsence(SourceError):
    """The resource legitimately does not exist (e.g. the BOE on a Sunday)."""


class InvalidResponse(SourceError):
    """There was a response and its body does not have the required shape.

    `repeatable` is `False` when the source rejected the request itself (400, 403). `requested_wait` is its
    `Retry-After` in seconds, or `None`."""

    def __init__(self, message: str, *, repeatable: bool = True,
                 requested_wait: float | None = None) -> None:
        super().__init__(message)
        self.repeatable = repeatable
        self.requested_wait = requested_wait


class StoppedClient(SourceError):
    """The client refused to ask: a WAF block or its cap had stopped it.

    It is a `SourceError` on purpose, so the existing day handlers record the refused request as that day's failure."""


class HardStop(IngestError):
    """Our bug, not a source anomaly: what was or would be written contradicts a rule the code had to keep.

    Under the queue the day goes back to `pending` without spending an attempt, and the exception propagates: counting
    attempts would settle the stop by exhaustion."""


class RunInProgress(IngestError):
    """Another session holds the run lock of this database and nothing was written. A command run by hand exits with 3."""
