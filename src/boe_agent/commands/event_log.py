"""The event log: one JSON line per event, on stderr. `docs/logging.md` describes it.

Only entry points configure it; the modules below take a `logging.getLogger(__name__)` and emit:

    log.info("http.response", extra={"fields": {"status": 200, "ms": 812}})

A module in `commands/` gives its full name literally, because under `python -m` its `__name__`
is `__main__` and its events would reach no handler. A command's own output does not change.
No event carries unmasked typed text or a database row. Not an entry point.
"""

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
import json
import logging
import os
import signal
import sys
import time
import uuid

from boe_agent.domain.calendar import describe
from boe_agent.domain.errors import RunInProgress

#: The project's root logger: every `getLogger(__name__)` hangs from it.
ROOT = "boe_agent"

#: Sets the level from outside (`DEBUG`, `INFO`, `WARNING`, `ERROR`); INFO without it.
LEVEL_VARIABLE = "BOE_AGENT_LOG_LEVEL"

#: The exit code of a command that finds the run lock held. Not 1, so that a program launching it
#: knows nothing failed and another run is writing the same database.
EXIT_RUN_IN_PROGRESS = 3

log = logging.getLogger("boe_agent.commands.event_log")  # `__name__` is `__main__` under `python -m`


class JSONFormat(logging.Formatter):
    """One JSON line per record: the envelope, then the event's `fields`.

    `ts`, `level` and `logger` are the keys log tools (Loki, CloudWatch, `jq`) already expect."""

    def __init__(self, *, component: str, execution: str) -> None:
        super().__init__()
        self._component = component
        self._execution = execution

    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
            "component": self._component,
            "execution": self._execution,
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            # The envelope wins: a field called `ts` does not rewrite the time.
            line.update({k: v for k, v in fields.items() if k not in line})
        if record.exc_info and record.exc_info[0] is not None:
            # Only the class: a psycopg message can carry the DSN, and Python already prints
            # the traceback on stderr.
            line["exception"] = record.exc_info[0].__name__
        # `default=str`: a date or a Decimal in `fields` does not break the line.
        return json.dumps(line, ensure_ascii=False, default=str)


def _level(environment: Mapping[str, str]) -> int:
    raw = (environment.get(LEVEL_VARIABLE) or "INFO").strip().upper()
    level = logging.getLevelName(raw)
    if not isinstance(level, int):
        raise SystemExit(f"{LEVEL_VARIABLE} must be DEBUG, INFO, WARNING or ERROR, not {raw!r}")
    return level


def configure(component: str, *, flow=None, environment: Mapping[str, str] | None = None) -> str:
    """Puts a single JSON handler on `ROOT`, towards `flow` (stderr by default), and returns the
    identifier of this execution. Calling it again replaces the handler."""
    execution = uuid.uuid4().hex[:12]
    handler = logging.StreamHandler(sys.stderr if flow is None else flow)
    handler.setFormatter(JSONFormat(component=component, execution=execution))
    root = logging.getLogger(ROOT)
    for old_value in [h for h in root.handlers if isinstance(h, logging.StreamHandler)]:
        root.removeHandler(old_value)
    root.addHandler(handler)
    root.setLevel(_level(os.environ if environment is None else environment))
    # No propagation: the `logging` root would repeat the line in another format.
    root.propagate = False
    return execution


def _finish(signum: int, _frame) -> None:
    raise SystemExit(128 + signum)


def run_command(component: str, main: Callable[[], None], *,
                usage: str | None, without_arguments: bool = False,
                arguments: list[str] | None = None,
                clock: Callable[[], float] = time.monotonic) -> None:
    """Configures the log and runs `main` between `command.start` and `command.end`, re-raising
    what it raises. A `RunInProgress` exits with `EXIT_RUN_IN_PROGRESS`.

    `-h` or `--help` prints `usage` and runs nothing; `usage=None` is for `web`, whose argparse
    has its own help. `without_arguments` refuses any argument with `usage`. Only commands whose
    arguments are dates, sources and options pass `arguments`: typed text is not logged."""
    if usage is not None and sys.argv[1:] in (["-h"], ["--help"]):
        print(usage)
        return
    configure(component)
    # SIGTERM (`docker stop`, `kill`) becomes `SystemExit(143)`, so `finally` runs and the stop
    # is not counted as a crash. uvicorn installs its own while serving, then restores this one
    # and raises the signal again.
    signal.signal(signal.SIGTERM, _finish)
    fields: dict[str, object] = {"pid": os.getpid()}
    if arguments is not None:
        fields["arguments"] = arguments
    log.info("command.start", extra={"fields": fields})
    start = clock()
    exit_code: int | str = 0
    try:
        if without_arguments and sys.argv[1:]:
            raise SystemExit(usage)
        main()
    except RunInProgress as another:
        exit_code = EXIT_RUN_IN_PROGRESS
        print(describe(another), file=sys.stderr)
        raise SystemExit(EXIT_RUN_IN_PROGRESS) from another
    except SystemExit as exc:
        # `SystemExit("text")` exits with 1.
        exit_code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        raise
    except KeyboardInterrupt:
        exit_code = "interrupted"
        raise
    except BaseException:
        exit_code = 1
        log.error("command.exception", exc_info=True)
        raise
    finally:
        seconds = round(clock() - start, 3)
        # A requested stop or a held lock is not a crash: WARNING, not ERROR.
        level = (logging.INFO if exit_code == 0
                 else logging.WARNING
                 if exit_code in (128 + signal.SIGTERM, "interrupted", EXIT_RUN_IN_PROGRESS)
                 else logging.ERROR)
        log.log(level, "command.end", extra={"fields": {"exit_code": exit_code, "seconds": seconds}})
