"""The scheduled run against the development database: one per launch, unattended.

    python -m boe_agent.commands.pipeline

It takes no arguments. It reads `BOE_AGENT_DSN`, `BOE_PIPELINE_IMAGE`,
`BOE_PIPELINE_DATA` and `BOE_PIPELINE_COPY_DSN`, and applies no migration. A step
that raises is rolled back and recorded as a failed step, and the run goes on.
No report line, event, row or `alert.txt` carries an exception's message, apart
from the lines `queue.process` prints. Reads are rolled back, so no transaction
is open while the run is on the network. `docs/pipeline.md` describes the run.
"""

import logging
import os
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

# A conductor may reuse what other commands already do; only the layers below
# `commands/` are forbidden from importing it.
from boe_agent.commands import (
    run_alerts,
    queue,
    run_backups,
    run_projection,
    taxonomies,
)
from boe_agent.commands.run_alerts import Alert
from boe_agent.commands.run_sources_state import BDNS, SOURCES, BY_NAME
from boe_agent.commands.run_readings import (
    read,
    reason,
    database_clock,
    previously_unprojected,
    touched,
)
from boe_agent.db import (
    lock,
    contracts,
    runs,
    quarantine,
    migrations,
    dumps,
)
from boe_agent.db import queue as db_queue
from boe_agent.db import entities as db_entities
from boe_agent.db.connection import DSN_VARIABLE, connect_db
from boe_agent.domain.calendar import today_in_madrid
from boe_agent.domain.errors import RunInProgress, HardStop
from boe_agent.domain.entity_kind import outside_bodies
from boe_agent.network.client import STOPPED_BY_BLOCK, STOPPED_BY_CAP, Client

#: Its events carry no alert text.
log = logging.getLogger("boe_agent.commands.pipeline")  # `__name__` is `__main__` under `python -m`

#: The commit the image was built from; stored in `runs.image`.
IMAGE_VARIABLE = "BOE_PIPELINE_IMAGE"

#: The run's directory on the machine: the alert, the backups and the dump.
DATA_VARIABLE = "BOE_PIPELINE_DATA"

#: The administrator of the demo's local copy (5434), on its `postgres` database.
COPY_VARIABLE = "BOE_PIPELINE_COPY_DSN"

#: The file in `DATA_VARIABLE` that the wrapper posts as a notification.
ALERT_FILE = "alert.txt"

#: Seconds a connection waits for the server. Without a limit an unattended run would hang
#: until the wrapper stopped it, leaving no row. The value is chosen, not measured.
CONNECT_TIMEOUT = 10

#: Under the run lock no writer competes, so a lock wait means an outside session (a `psql`
#: left in a transaction). A failed step with its row beats a killed run. Not a
#: `statement_timeout`: a legitimate statement grows with the data.
LOCK_TIMEOUT = "5min"

#: If the client is killed mid-statement, its session keeps the run lock (`db/lock.py`) until
#: the statement ends. With `client_connection_check_interval` (Postgres 14+) the server
#: cancels it and frees the lock.
CHECK_INTERVAL = "10s"

#: Days of BDNS asked again every day, yesterday included: it registers grants months late.
RESWEEP_DAYS = 180

#: Days in a row ending `failed` or `dead_letter` that stop a source for the run.
STOP_AFTER_FAILURES = 3

#: Why a source did not run (`run_sources.skipped`).
SKIPPED_FOR_BLOCK = "blocked today"
SKIPPED_FOR_EMPTY_QUEUE = "empty queue"

#: The states of a row still waiting for work. `dead_letter` waits for a person.
_OPEN_STATES = frozenset({db_queue.STATE_PENDING, db_queue.STATE_FAILED, db_queue.STATE_IN_PROGRESS})

#: The client's `Stop` in the words of `run_sources.stop_reason`.
_RUN_STOP = {
    STOPPED_BY_BLOCK: runs.STOP_BLOCK,
    STOPPED_BY_CAP: runs.STOP_CAP,
}

_USAGE = (
    "usage: python -m boe_agent.commands.pipeline\n"
    f"  (no arguments; reads {DSN_VARIABLE}, {IMAGE_VARIABLE}, {DATA_VARIABLE} and "
    f"{COPY_VARIABLE}, applies no migrations and goes out to BDNS and BOE)"
)


@dataclass(frozen=True)
class Settings:
    """What the run reads from the environment. The DSNs stay out of `repr`: they carry the password."""

    image: str
    data: Path
    dsn: str = field(repr=False)
    copy_dsn: str = field(repr=False)
    machine: str = runs.MAC_MACHINE


class IncompleteSettings(Exception):
    """A variable is missing or empty, or `DATA_VARIABLE` is not a directory. Exit code 2."""


def _with_session_timeouts(variable: str, dsn: str, environment: Mapping[str, str]) -> str:
    """`dsn` with `CONNECT_TIMEOUT`, `LOCK_TIMEOUT` and `CHECK_INTERVAL`, which every session inherits.

    A `connect_timeout` already in the DSN stays. Our settings go after the DSN's `options`, or after
    `PGOPTIONS` if it has none, because setting `options` here would hide the variable and Postgres
    applies the last value. Raises `IncompleteSettings` naming `variable`, without the DSN's text."""
    try:
        fragments = conninfo_to_dict(dsn)
    except psycopg.ProgrammingError:
        raise IncompleteSettings(f"{variable} is not a readable DSN") from None
    own_options = fragments.get("options") or environment.get("PGOPTIONS", "")
    ours = (
        f"-c lock_timeout={LOCK_TIMEOUT} "
        f"-c client_connection_check_interval={CHECK_INTERVAL}"
    )
    adjustments: dict[str, str | int] = {"options": f"{own_options} {ours}" if own_options else ours}
    if "connect_timeout" not in fragments:
        adjustments["connect_timeout"] = CONNECT_TIMEOUT
    return make_conninfo(dsn, **adjustments)


def settings(environment: Mapping[str, str]) -> Settings:
    """The `Settings` of `environment`. Raises `IncompleteSettings` naming the variable that is
    missing or empty, or a `DATA_VARIABLE` that is not a directory. The DSNs carry the session
    timeouts (`_with_session_timeouts`)."""
    for variable in (DSN_VARIABLE, IMAGE_VARIABLE, DATA_VARIABLE, COPY_VARIABLE):
        if not environment.get(variable, "").strip():
            raise IncompleteSettings(f"{variable} is not set or is empty")
    data = Path(environment[DATA_VARIABLE])
    if not data.is_dir():
        raise IncompleteSettings(f"{DATA_VARIABLE}={data} is not an existing directory")
    return Settings(
        image=environment[IMAGE_VARIABLE].strip(),
        data=data,
        dsn=_with_session_timeouts(DSN_VARIABLE, environment[DSN_VARIABLE].strip(), environment),
        copy_dsn=_with_session_timeouts(COPY_VARIABLE, environment[COPY_VARIABLE].strip(), environment),
    )


def run_client(source: str) -> Client:
    """A new `Client` with the request cap of `source` (`CAP_PER_SOURCE`)."""
    return Client(cap=queue.CAP_PER_SOURCE[source])


def sunday_of(today: date) -> date:
    """The latest Sunday, `today` included."""
    return today - timedelta(days=(today.weekday() + 1) % 7)


@dataclass(frozen=True)
class Report:
    """What a run leaves. `run_id` is `None` if it could not write its row. `demo_failure` says
    the repair or the publication failed; `published`, that `boe_demo.dump` was replaced."""

    run_id: int | None
    result: str
    alerts: tuple[Alert, ...]
    published: bool = False
    demo_failure: bool = False

    @property
    def exit_code(self) -> int:
        """0 for `up_to_date`, 2 for `refused`, 1 for the rest or when the demo failed."""
        if self.result == runs.REJECTED:
            return 2
        if self.result == runs.UP_TO_DATE and not self.demo_failure:
            return 0
        return 1


@dataclass
class _Source:
    """What a source did in the run. `failed_steps` are `(step, error class)` pairs; `failed`,
    the days its passes closed as `failed` or `dead_letter`."""

    name: str
    skipped: str | None = None
    first_day: date | None = None
    since: date | None = None
    until: date | None = None
    passes: int = 0
    requests: int = 0
    stop_reason: str | None = None
    stopped_day: str | None = None
    closed_days: int = 0
    completed_days: int = 0
    hard_stop: str | None = None
    failed_steps: list[tuple[str, str]] = field(default_factory=list)
    repaginated_days: int | None = None
    failed: list[str] = field(default_factory=list)
    cutoff: datetime | None = None
    projection_finished: bool = False
    unprojected: dict[str, str] = field(default_factory=dict)
    closed_on_purpose: int = 0
    inconsistent: frozenset[str] | None = None

    @property
    def has_work(self) -> bool:
        """True if the source has something to claim in this run."""
        return self.skipped is None and self.stop_reason is None and self.since is not None

    @property
    def ran_cleanly(self) -> bool:
        """True if the source ran with no stop, no hard stop and no failed step."""
        return (self.skipped is None and self.stop_reason is None
                and self.hard_stop is None and not self.failed_steps)

    def row(self) -> runs.RunSource:
        """The `RunSource` of what the source has done so far."""
        return runs.RunSource(
            source=self.name,
            since=None if self.since is None else self.since.isoformat(),
            until=None if self.until is None else self.until.isoformat(),
            skipped=self.skipped,
            passes=self.passes,
            requests=self.requests,
            stop_reason=self.stop_reason,
            stopped_day=self.stopped_day,
            closed_days=self.closed_days,
            completed_days=self.completed_days,
            repaginated_days=self.repaginated_days,
            hard_stop=self.hard_stop,
            projection_cutoff=self.cutoff,
            projection_finished=self.projection_finished,
            unprojected=tuple(sorted(self.unprojected)),
        )


@dataclass(frozen=True)
class _Deep:
    """The range of the weekly deep pass over BDNS, and whether it had open days when planned."""

    since: date
    until: date
    had_open_days: bool


@dataclass(frozen=True)
class _Weekly:
    """What the weekly phase left. `deep` is `None` if it is not due or BDNS does not go back
    that far; `taxonomy_failure` is the error class if they did not load."""

    due: bool
    deep: _Deep | None = None
    all_reopened: bool = True
    loaded_taxonomies: bool = False
    taxonomy_failure: str | None = None


@dataclass
class _Run:
    """What the run carries from one phase to the next. `started_at` is on the database's clock;
    `lines` are the report's lines that belong to no source and no alert."""

    started_at: datetime
    today: date
    sources: dict[str, _Source] = field(
        default_factory=lambda: {name: _Source(name) for name in SOURCES})
    seconds: dict[str, float] = field(default_factory=dict)
    tallies: dict[str, object] = field(default_factory=dict)
    backup: str | None = None
    repair_failure: str | None = None
    copy_stopped: bool = False
    lines: list[str] = field(default_factory=list)

    @property
    def yesterday(self) -> date:
        """The last day the run queues and claims."""
        return self.today - timedelta(days=1)

    @property
    def bdns(self) -> _Source:
        """BDNS, the source with a weekly phase and a deep pass."""
        return self.sources[BDNS.name]


def _unclosed(conn: psycopg.Connection, source: str) -> list[db_queue.OpenRow]:
    """The rows of `source` that are not `done`."""
    return read(conn, lambda: db_queue.unclosed(conn, source=source))


def _open_rows_in(conn: psycopg.Connection, source: str, since: date,
                  until: date) -> list[db_queue.OpenRow]:
    """The unclosed rows of `source` inside `[since, until]`."""
    return [f for f in _unclosed(conn, source)
            if since.isoformat() <= f.day_window <= until.isoformat()]


def _has_open(conn: psycopg.Connection, source: str, since: date, until: date) -> bool:
    """Whether `[since, until]` has a `pending`, `failed` or `in_progress` row."""
    return any(f.state in _OPEN_STATES for f in _open_rows_in(conn, source, since, until))


def _step(seconds: dict[str, float], step: str, source: str | None, started: float,
          **tallies: object) -> None:
    """Emits `pipeline.step` with the seconds since `started` and notes them in `seconds`.
    `tallies` are numbers, days or class names."""
    _record_step(seconds, step, source, round(time.monotonic() - started, 3), **tallies)


def _record_step(seconds: dict[str, float], step: str, source: str | None,
                 elapsed: float, **tallies: object) -> None:
    """Emits `pipeline.step` with `elapsed` seconds and notes them in `seconds`."""
    seconds[step if source is None else f"{step}:{source}"] = elapsed
    fields: dict[str, object] = {"step": step}
    if source is not None:
        fields["source"] = source
    fields["seconds"] = elapsed
    fields.update(tallies)
    log.info("pipeline.step", extra={"fields": fields})


def _reject(conn: psycopg.Connection, settings: Settings, started_at: datetime,
            today: date, schema: migrations.SchemaState) -> Report:
    """Says on stderr how the schema differs from the code and, if the `runs` table exists,
    writes a `refused` row with no source rows.

    Transaction: the one of `register`, or none."""
    print(
        f"the pipeline does not start: the schema is not the one the code expects "
        f"(pending {list(schema.pending)}, extra {list(schema.extras)}, "
        f"altered {list(schema.altered)}); the pipeline applies no migrations, "
        f"the owner applies them",
        file=sys.stderr,
    )
    row = read(conn, lambda: conn.execute("SELECT to_regclass('public.runs')").fetchone())
    if row is None or row[0] is None:
        print("the runs table does not exist yet: this run leaves no row", file=sys.stderr)
        return Report(None, runs.REJECTED, ())
    run = runs.Run(
        machine=settings.machine,
        image=settings.image,
        started_at=started_at,
        today=today,
        weekly=False,
        result=runs.REJECTED,
        backup=None,
        alerts=(),
        tallies={"schema": {"pending": list(schema.pending),
                            "extras": list(schema.extras),
                            "altered": list(schema.altered)}},
    )
    try:
        run_id: int | None = runs.register(conn, run, ())
    except psycopg.Error as exc:
        conn.rollback()
        print(f"could not write the refused run: {type(exc).__name__}", file=sys.stderr)
        run_id = None
    return Report(run_id, runs.REJECTED, ())


def _fail(conn: psycopg.Connection, source: _Source, step: str, exc: Exception) -> None:
    """Rolls back what `step` left half done and records it as a failed step of `source`."""
    conn.rollback()
    source.failed_steps.append((step, type(exc).__name__))


def _plan(conn: psycopg.Connection, source: _Source, *, today: date, yesterday: date,
          blocked: frozenset[str]) -> None:
    """Decides the window of `source` and queues what it needs.

    A source that a run of `today` stopped on a block, or with an empty queue, is skipped. A
    source with a daily re-sweep (BDNS) re-arms its last `RESWEEP_DAYS`; one without it (BOE)
    starts at its oldest open day. The window ends at `yesterday`.

    Transaction: reads are rolled back; `enqueue` and `resweep` commit."""
    name = source.name
    if name in blocked:
        source.skipped = SKIPPED_FOR_BLOCK
        return
    ends = read(conn, lambda: db_queue.range_ends(conn, source=name))
    if ends is None:
        source.skipped = SKIPPED_FOR_EMPTY_QUEUE
        return
    first_day, last = (date.fromisoformat(day) for day in ends)
    source.first_day = first_day
    candidates: list[date] = []
    if last < yesterday:
        queue.enqueue(conn, source=name, since=last + timedelta(days=1), until=yesterday, today=today)
        candidates.append(last + timedelta(days=1))
    if BY_NAME[name].daily_resweep:
        start = max(yesterday - timedelta(days=RESWEEP_DAYS - 1), first_day)
        queue.resweep(conn, source=name, since=start, until=yesterday, today=today)
        candidates.append(start)
    else:
        open_rows = [
            f for f in _unclosed(conn, name) if f.state != db_queue.STATE_DEAD_LETTER
        ]
        if open_rows:
            candidates.append(date.fromisoformat(open_rows[0].day_window))
    if candidates:
        source.since, source.until = min(candidates), yesterday


def _deep_range(conn: psycopg.Connection, bdns: _Source, yesterday: date) -> _Deep | None:
    """The deep pass's range, `[first_day, yesterday - RESWEEP_DAYS]`, or `None`.

    Read when planning: after weeks switched off the new days fall inside it and the daily
    filling closes them, so a later look would find it clean and re-arm all of it."""
    if bdns.first_day is None:
        return None
    until = yesterday - timedelta(days=RESWEEP_DAYS)
    if bdns.first_day > until:
        return None
    return _Deep(bdns.first_day, until, _has_open(conn, "bdns", bdns.first_day, until))


def _load_the_taxonomies(
    conn: psycopg.Connection,
    bdns: _Source,
    factory: Callable[[str], Client],
    load_taxonomies: Callable[[psycopg.Connection, Client], object],
) -> tuple[str | None, int]:
    """Loads the taxonomies with a BDNS client of their own. Returns the error class (or `None`)
    and the client's requests. A block leaves BDNS stopped for the run.

    Transaction: `load` commits per table; on an exception the rest is rolled back."""
    client = factory("bdns")
    try:
        with client:
            load_taxonomies(conn, client)
    except Exception as exc:
        conn.rollback()
        if client.stop is not None and client.stop.reason == STOPPED_BY_BLOCK:
            bdns.stop_reason = runs.STOP_BLOCK
        return type(exc).__name__, client.requests
    return None, client.requests


def _one_pass(conn: psycopg.Connection, source: _Source, factory: Callable[[str], Client],
              since: date, until: date) -> queue.Pass | None:
    """One `process` pass over `[since, until]` with a new client, added up in `source`.
    Returns `None` if it ended the source: a `HardStop` or a failed step.

    Transaction: that of `process`."""
    client = factory(source.name)
    try:
        with client:
            pass_run = queue.process(
                conn, client, source=source.name, maximum=None, since=since, until=until,
                stop_after_failures=STOP_AFTER_FAILURES,
            )
    except HardStop as exc:
        conn.rollback()
        source.hard_stop = type(exc).__name__
        return None
    except Exception as exc:
        _fail(conn, source, "filling", exc)
        return None
    finally:
        source.passes += 1
        source.requests += client.requests
    source.closed_days += len(pass_run.closed)
    source.completed_days += sum(1 for _, state in pass_run.closed if state == db_queue.STATE_DONE)
    source.failed.extend(
        day_window for day_window, state in pass_run.closed
        if state in (db_queue.STATE_FAILED, db_queue.STATE_DEAD_LETTER)
    )
    if pass_run.stop is not None:
        source.stop_reason = _RUN_STOP[pass_run.stop.reason]
        source.stopped_day = pass_run.returned[-1] if pass_run.returned else None
    elif pass_run.cut_off:
        source.stop_reason, source.stopped_day = runs.CONSECUTIVE_FAILURES_STOP, None
    else:
        source.stop_reason, source.stopped_day = None, None
    return pass_run


def _needs_another_pass(conn: psycopg.Connection, source: str, pass_run: queue.Pass, since: date,
                        until: date) -> bool:
    """Whether to make another pass: it stopped at its cap, closed some day and a day is left.

    A pass that closed nothing is not repeated, or a cap too small for one day would be spent
    on it again and again."""
    if pass_run.stop is None or pass_run.stop.reason != STOPPED_BY_CAP:
        return False
    if not pass_run.closed:
        return False
    return any(f.claimable for f in _open_rows_in(conn, source, since, until))


def _fill(conn: psycopg.Connection, source: _Source, factory: Callable[[str], Client],
          since: date, until: date) -> None:
    """Passes over `[since, until]` while `_needs_another_pass` says so."""
    while True:
        pass_run = _one_pass(conn, source, factory, since, until)
        if pass_run is None or not _needs_another_pass(conn, source.name, pass_run, since, until):
            return


def _prior_stops(conn: psycopg.Connection, name: str, n: int) -> list[str | None]:
    """The `stopped_day` of the `n` previous rows of `name`, newest first."""
    return read(conn, lambda: runs.recent_stops(conn, source=name, n=n))


def _fold_projection(source: _Source, outcome: run_projection.Projection) -> None:
    """Folds into `source` what its projection left."""
    source.cutoff = outcome.cutoff
    source.projection_finished = outcome.finished
    source.unprojected = dict(outcome.unprojected)
    source.closed_on_purpose = outcome.closed
    if outcome.hard_stop is not None:
        source.hard_stop = outcome.hard_stop
    if outcome.failed_step is not None:
        source.failed_steps.append(outcome.failed_step)


def _fold_recomputation(source: _Source, recomputation: run_projection.Recomputation) -> None:
    """Folds into `source` what its recomputations left."""
    source.inconsistent = recomputation.inconsistent
    if recomputation.hard_stop is not None:
        source.hard_stop = recomputation.hard_stop
    if recomputation.failed_step is not None:
        source.failed_steps.append(recomputation.failed_step)


def _result(conn: psycopg.Connection, sources: dict[str, _Source], *,
            weekly_due: bool, weekly: bool, shrunk_ledgers: list[str]) -> str:
    """The gate: the run's result. A hard stop wins, then a failed step or a shrunk ledger;
    anything left to do makes it `incomplete`."""
    if any(f.hard_stop for f in sources.values()):
        return runs.HARD_STOP
    if any(f.failed_steps for f in sources.values()) or shrunk_ledgers:
        return runs.FAILED
    if weekly_due and not weekly:
        return runs.INCOMPLETE
    for source in sources.values():
        if not source.ran_cleanly or source.unprojected:
            return runs.INCOMPLETE
        if (source.since is not None and source.until is not None
            and _has_open(conn, source.name, source.since, source.until)):
            return runs.INCOMPLETE
    return runs.UP_TO_DATE


def _alerts_of(conn: psycopg.Connection, sources: dict[str, _Source], *, started_at: datetime,
               taxonomy_failure: str | None, repair_failure: str | None,
               copy_stopped: bool, shrunk_ledgers: list[str]) -> tuple[Alert, ...]:
    """The run's alerts, sorted by key.

    A source whose buyer or grantor recomputation did not run repeats the previous run's
    inconsistent ones as not new, or each would vanish one day and return as new the next."""
    previous = read(conn, lambda: runs.previous_alerts(conn))
    quarantines = run_alerts.bdns_quarantines(read(
        conn, lambda: quarantine.open_causes(conn, since=started_at)))
    quarantines.update(run_alerts.boe_quarantines(read(
        conn, lambda: contracts.open_causes(conn, since=started_at))))
    others = run_alerts.unclassified_q(
        read(conn, lambda: db_entities.unclassified_q_bodies(conn)), outside_bodies())
    prior = run_alerts.RUNS_FOR_REPEATED_STOP - 1
    for source in sources.values():
        name = source.name
        if source.hard_stop is not None:
            others.add(run_alerts.hard_stop(name, source.hard_stop))
        others.update(run_alerts.failed_step(name, step, error_class)
                      for step, error_class in source.failed_steps)
        rows = _unclosed(conn, name)
        others |= run_alerts.dead_letter(name, rows)
        failed = set(source.failed)
        others |= run_alerts.serial_failures(
            name, [f.last_error for f in rows if f.day_window in failed])
        others |= run_alerts.repeated_stop(
            name, source.stopped_day, _prior_stops(conn, name, prior))
        others |= run_alerts.unprojected(name, source.unprojected)
        if source.inconsistent is None:
            others |= run_alerts.previous_inconsistent(name, previous)
        else:
            others |= source.inconsistent
    if taxonomy_failure is not None:
        others.add(run_alerts.taxonomies(taxonomy_failure))
    others.update(run_alerts.shrunk(ledger) for ledger in shrunk_ledgers)
    if copy_stopped:
        others.add(run_alerts.local_copy_stopped())
    return _with_repair(run_alerts.compose(quarantines, others, previous),
                        repair_failure)


def _with_repair(alerts: tuple[Alert, ...],
                 repair_failure: str | None) -> tuple[Alert, ...]:
    """`alerts` plus `repair:<error class>` as new if the repair failed."""
    if repair_failure is None:
        return alerts
    return run_alerts.with_new(alerts, [run_alerts.repair(repair_failure)])


def _line_of(source: _Source) -> str:
    """The report line of a source."""
    if source.skipped is not None:
        return f"{source.name}: skipped ({source.skipped})"
    if source.since is None or source.until is None:
        day_window = "no window: nothing to claim"
    else:
        day_window = f"window {source.since.isoformat()}..{source.until.isoformat()}"
    if source.hard_stop is not None:
        ending = f"hard stop: {source.hard_stop}"
    elif source.failed_steps:
        ending = "failed step: " + ", ".join(
            f"{step}:{error_class}" for step, error_class in source.failed_steps)
    elif source.stop_reason is not None:
        ending = f"stop: {source.stop_reason}" + (
            f" (returned {source.stopped_day})" if source.stopped_day else "")
    else:
        ending = "no stop"
    return (
        f"{source.name}: {day_window}; {source.passes} passes, {source.requests} requests; "
        f"{source.completed_days}/{source.closed_days} closed days done; {ending}"
    )


def _check_schema(conn: psycopg.Connection,
                  run: _Run) -> migrations.SchemaState:
    """Compares the database's migrations with the code's and notes the `schema` step.
    Three empty tuples let the run go on. Writes nothing."""
    started = time.monotonic()
    schema = migrations.state(conn, migrations.DEFAULT_DIRECTORY)
    _step(run.seconds, "schema", None, started, pending=len(schema.pending),
          extras=len(schema.extras), altered=len(schema.altered))
    return schema


def _repair_copy(run: _Run, copy_dsn: str, *, base: str) -> None:
    """Repairs the local copy and folds its lines and failure into `run`. The run goes on
    either way. It talks to 5434, not to the run's connection."""
    outcome = run_backups.repair_copy(copy_dsn, base=base)
    run.lines.extend(outcome.lines)
    run.repair_failure = outcome.failure
    run.copy_stopped = outcome.stopped
    if outcome.ran:
        _record_step(run.seconds, "repair", None, outcome.seconds,
                     undone=outcome.undone)


def _copy_database(run: _Run, settings: Settings,
                   tools: dumps.Tools) -> str | None:
    """Backs up the 5433 database, sets `run.backup` and returns the error class or `None`.

    It runs before charging the orphans, so a run whose backup failed writes only its row."""
    outcome = run_backups.copy_database(settings.dsn, settings.data,
                                        started_at=run.started_at,
                                        tools=tools)
    run.backup = outcome.file
    _record_step(run.seconds, "copy", None, outcome.seconds, byte_count=outcome.byte_count)
    return outcome.failure


def _record_without_copy(conn: psycopg.Connection, run: _Run,
                         settings: Settings, error_class: str) -> Report:
    """Writes the `failed` row of a run whose backup failed, with no source rows.

    Transaction: the read is rolled back; `register` commits."""
    previous = read(conn, lambda: runs.previous_alerts(conn))
    others = {run_alerts.copy(error_class)}
    if run.copy_stopped:
        others.add(run_alerts.local_copy_stopped())
    alerts = run_alerts.compose({}, others, previous)
    return _record_run(conn, run, settings, weekly=False, result=runs.FAILED,
                       alerts=_with_repair(alerts, run.repair_failure), sources=())


def _charge_orphans(conn: psycopg.Connection, run: _Run) -> None:
    """Charges one attempt to each day a dead process left `in_progress`.

    Transaction: `close_orphans` commits per source; a failure is rolled back."""
    orphans: dict[str, list[str]] = {}
    for name in SOURCES:
        started = time.monotonic()
        try:
            orphans[name] = list(queue.close_orphans(conn, source=name))
        except Exception as exc:
            _fail(conn, run.sources[name], "orphans", exc)
            orphans[name] = []
        _step(run.seconds, "orphans", name, started, days=len(orphans[name]))
    run.tallies["orphans"] = orphans


def _plan_sources(conn: psycopg.Connection, run: _Run) -> None:
    """Plans each source's window with `_plan`.

    Transaction: reads are rolled back; `enqueue` and `resweep` commit."""
    blocked = read(conn, lambda: runs.blocked_today(conn, today=run.today))
    for name in SOURCES:
        started = time.monotonic()
        try:
            _plan(conn, run.sources[name], today=run.today, yesterday=run.yesterday,
                  blocked=blocked)
        except Exception as exc:
            _fail(conn, run.sources[name], "plan", exc)
        _step(run.seconds, "plan", name, started, skipped=run.sources[name].skipped)


def _weekly_phase(
    conn: psycopg.Connection,
    run: _Run,
    factory: Callable[[str], Client],
    load_taxonomies: Callable[[psycopg.Connection, Client], object],
) -> _Weekly:
    """Runs the weekly phase if no run has completed it since the latest Sunday: reads the deep
    range, reopens the temporary failures and loads the taxonomies.

    Transaction: reads are rolled back; `reopen_temporary` and `load` commit."""
    due = not read(
        conn, lambda: runs.weekly_done_since(conn, sunday=sunday_of(run.today))
    )
    if not due:
        return _Weekly(due=False)
    bdns = run.bdns
    deep = _deep_range(conn, bdns, run.yesterday)
    started = time.monotonic()
    all_reopened = True
    reopening: dict[str, dict[str, list[str]]] = {}
    for name in SOURCES:
        try:
            outcome = queue.reopen_temporary(conn, source=name)
        except Exception as exc:
            _fail(conn, run.sources[name], "reopening", exc)
            all_reopened = False
            continue
        reopening[name] = {"reopened": [v for v, _ in outcome.reopened],
                           "staying": [v for v, _ in outcome.staying]}
    run.tallies["reopening"] = reopening
    requests = 0
    taxonomy_failure: str | None = None
    loaded_taxonomies = False
    # A source that blocked us today gets no request at all; the next run does the weekly phase.
    if bdns.skipped != SKIPPED_FOR_BLOCK:
        taxonomy_failure, requests = _load_the_taxonomies(
            conn, bdns, factory, load_taxonomies
        )
        loaded_taxonomies = taxonomy_failure is None
    run.tallies["taxonomies"] = {"loaded": loaded_taxonomies, "requests": requests}
    _step(run.seconds, "weekly", None, started,
          reopened=sum(len(r["reopened"]) for r in reopening.values()),
          loaded_taxonomies=loaded_taxonomies, failure=taxonomy_failure)
    return _Weekly(True, deep, all_reopened, loaded_taxonomies, taxonomy_failure)


def _fill_sources(conn: psycopg.Connection, run: _Run,
                  factory: Callable[[str], Client]) -> None:
    """Fills L0 of each source that has work, BDNS first. A stopped source does not hold back
    the other."""
    for name in SOURCES:
        source = run.sources[name]
        if source.has_work:
            assert source.since is not None and source.until is not None
            started = time.monotonic()
            _fill(conn, source, factory, source.since, source.until)
            _step(run.seconds, "filling", name, started, passes=source.passes,
                  requests=source.requests, closed_days=source.closed_days,
                  completed_days=source.completed_days, stop_reason=source.stop_reason,
                  hard_stop=source.hard_stop)


def _deep_pass(conn: psycopg.Connection, run: _Run, weekly: _Weekly,
               factory: Callable[[str], Client]) -> bool:
    """The weekly deep pass over BDNS: re-arms its range if it had no open days and fills it.
    Returns whether it filled it."""
    deep = weekly.deep
    if deep is None:
        return False
    bdns = run.bdns
    filled = False
    # Only after a clean daily filling with loaded taxonomies: without them the weekly phase
    # repeats tomorrow, and a range re-armed every day would ask for years of days again.
    if weekly.loaded_taxonomies and bdns.ran_cleanly:
        started = time.monotonic()
        if not deep.had_open_days:
            try:
                queue.resweep(conn, source=bdns.name, since=deep.since,
                              until=deep.until, today=run.today)
            except Exception as exc:
                _fail(conn, bdns, "deep", exc)
        if bdns.ran_cleanly:
            _fill(conn, bdns, factory, deep.since, deep.until)
            filled = True
        _step(run.seconds, "deep", bdns.name, started, passes=bdns.passes,
              stop_reason=bdns.stop_reason, hard_stop=bdns.hard_stop)
    run.tallies["deep"] = {"since": deep.since.isoformat(),
                           "until": deep.until.isoformat(),
                           "rearmed": filled and not deep.had_open_days,
                           "ran": filled}
    return filled


def _weekly_done(conn: psycopg.Connection, bdns: _Source, weekly: _Weekly,
                 deep_run: bool) -> bool:
    """Whether the run completed the weekly phase (`runs.weekly`).

    A failed BDNS plan leaves it undone, because `first_day` may be unread and the deep range
    missing. Repeating it tomorrow costs less than skipping a week."""
    deep = weekly.deep
    return (
        not any(step == "plan" for step, _ in bdns.failed_steps)
        and weekly.all_reopened
        and weekly.loaded_taxonomies
        and (deep is None or (
            deep_run and not _has_open(conn, bdns.name, deep.since,
                                       deep.until)
        ))
    )


def _count_repaginated(conn: psycopg.Connection, run: _Run) -> None:
    """Notes on BDNS how many L0 windows stored something in this run."""
    bdns = run.bdns
    if bdns.skipped is None:
        bdns.repaginated_days = len(touched(conn, BDNS, run.started_at))


def _project_sources(conn: psycopg.Connection, run: _Run) -> None:
    """Projects each source that ran with no hard stop. One that does not project carries over
    the previous row's unprojected days."""
    from_projection: dict[str, dict[str, int]] = {}
    for name in SOURCES:
        source = run.sources[name]
        if source.skipped is not None or source.hard_stop is not None:
            source.unprojected = dict.fromkeys(
                previously_unprojected(conn, name),
                run_projection.NO_PROJECTION_REASON)
            continue
        started = time.monotonic()
        projected = run_projection.project_source(
            conn, name, started_at=run.started_at)
        _fold_projection(source, projected)
        from_projection[name] = dict(projected.tallies)
        _step(run.seconds, "projection", name, started,
              days=projected.tallies.get("day_windows", 0),
              unprojected=len(projected.unprojected),
              finished=projected.finished, hard_stop=projected.hard_stop)
    run.tallies["projection"] = from_projection


def _recompute_sources(conn: psycopg.Connection, run: _Run) -> None:
    """Recomputes the dimensions of each source whose projection reached its last day."""
    recomputations: dict[str, dict[str, dict[str, int]]] = {}
    for name in SOURCES:
        if run.sources[name].projection_finished:
            recomputation = run_projection.recompute_source(conn, name)
            _fold_recomputation(run.sources[name], recomputation)
            recomputations[name] = {step: dict(c) for step, c in recomputation.tallies.items()}
            for step, elapsed in recomputation.seconds.items():
                _record_step(run.seconds, step, name, elapsed)
    run.tallies["recomputation"] = recomputations


def _pass_the_gate(conn: psycopg.Connection, run: _Run,
                   current_before: dict[str, int], *, weekly_due: bool,
                   weekly: bool) -> tuple[str, list[str]]:
    """Counts each ledger's current rows, compares them with `current_before` less what was
    closed on purpose and returns the result and the shrunk ledgers."""
    current_after = run_projection.current_rows(conn)
    closed = {n: run.sources[n].closed_on_purpose for n in SOURCES}
    shrunk_ledgers = run_projection.shrunk_ledgers(closed, current_before, current_after)
    run.tallies["current_rows"] = {
        "before": current_before,
        "after": current_after,
        "closed_on_purpose": closed,
    }
    result = _result(conn, run.sources, weekly_due=weekly_due,
                     weekly=weekly, shrunk_ledgers=shrunk_ledgers)
    return result, shrunk_ledgers


def _record_run(conn: psycopg.Connection, run: _Run, settings: Settings, *,
                weekly: bool, result: str, alerts: tuple[Alert, ...],
                sources: Iterable[_Source]) -> Report:
    """Writes the run's row and one per source, and returns the `Report`. It commits."""
    run.tallies["seconds"] = run.seconds
    row = runs.Run(
        machine=settings.machine,
        image=settings.image,
        started_at=run.started_at,
        today=run.today,
        weekly=weekly,
        result=result,
        backup=run.backup,
        alerts=tuple(a.key for a in alerts),
        tallies=run.tallies,
    )
    run_id = runs.register(conn, row, [source.row() for source in sources])
    return Report(run_id, result, alerts,
                  demo_failure=run.repair_failure is not None)


def _publish(conn: psycopg.Connection, run: _Run, settings: Settings,
             report: Report, *, tools: dumps.Tools, base: str) -> Report:
    """Publishes if the gate passed. Each failure is a new alert that is not stored in
    `runs.alerts`, already written, and makes the exit code 1."""
    if report.result not in run_backups.PUBLISHABLE_RESULTS:
        return report
    assert report.run_id is not None  # `register` devuelve siempre su id
    outcome = run_backups.publish(
        conn, run_id=report.run_id, dsn=settings.dsn,
        copy_dsn=settings.copy_dsn, data=settings.data, base=base,
        tools=tools,
    )
    run.lines.extend(outcome.lines)
    _record_step(run.seconds, "publish", None, outcome.seconds, byte_count=outcome.byte_count,
                 local_copy=outcome.local_copy)
    if not outcome.failures:
        return replace(report, published=outcome.published)
    return replace(report, alerts=run_alerts.with_new(report.alerts, outcome.failures),
                   published=outcome.published, demo_failure=True)


def run_command(
    conn: psycopg.Connection,
    *,
    settings: Settings,
    now: datetime | None = None,
    factory: Callable[[str], Client] = run_client,
    load_taxonomies: Callable[[psycopg.Connection, Client], object] = taxonomies.load_all,
    tools: dumps.Tools = dumps.IN_IMAGE,
    copy_database_name: str = dumps.SERVED_DATABASE,
) -> Report:
    """One whole run on `conn`, which the caller opened with the run lock and closes. The phases
    run in the order of the body.

    `now` only decides `today`; every stored instant is the database's clock. `factory`,
    `load_taxonomies`, `tools` and `copy_database_name` are injected by the tests."""
    run = _Run(started_at=database_clock(conn), today=today_in_madrid(now))
    schema = _check_schema(conn, run)
    if any(schema):
        report = _reject(conn, settings, run.started_at, run.today, schema)
        _close(report, settings, run)
        return report
    _repair_copy(run, settings.copy_dsn, base=copy_database_name)
    copy_failure = _copy_database(run, settings, tools)
    if copy_failure is not None:
        report = _record_without_copy(conn, run, settings, copy_failure)
        _close(report, settings, run)
        return report
    current_before = run_projection.current_rows(conn)
    _charge_orphans(conn, run)
    _plan_sources(conn, run)
    weekly = _weekly_phase(conn, run, factory, load_taxonomies)
    _fill_sources(conn, run, factory)
    deep_run = _deep_pass(conn, run, weekly, factory)
    weekly_done = _weekly_done(conn, run.bdns, weekly, deep_run)
    _count_repaginated(conn, run)
    _project_sources(conn, run)
    _recompute_sources(conn, run)
    result, shrunk_ledgers = _pass_the_gate(conn, run, current_before,
                                            weekly_due=weekly.due, weekly=weekly_done)
    alerts = _alerts_of(conn, run.sources, started_at=run.started_at,
                        taxonomy_failure=weekly.taxonomy_failure,
                        repair_failure=run.repair_failure,
                        copy_stopped=run.copy_stopped, shrunk_ledgers=shrunk_ledgers)
    report = _record_run(conn, run, settings, weekly=weekly_done,
                         result=result, alerts=alerts, sources=run.sources.values())
    report = _publish(conn, run, settings, report, tools=tools,
                      base=copy_database_name)
    _close(report, settings, run, with_sources=True)
    return report


def _close(report: Report, settings: Settings, run: _Run, *,
           with_sources: bool = False) -> None:
    """Prints the report, rewrites `alert.txt` and emits `pipeline.end`.

    A run that ended before looking at the sources passes no `with_sources`. `alert.txt` is
    written even when empty: the wrapper posts it as it is."""
    number = "with no row" if report.run_id is None else str(report.run_id)
    print(f"run {number}: {report.result}")
    sources = run.sources.values() if with_sources else ()
    for source in sources:
        print(_line_of(source))
    for line in run.lines:
        print(line)
    new_count = sum(1 for a in report.alerts if a.new)
    print(f"alerts ({len(report.alerts)}, {new_count} new):")
    for alert in report.alerts:
        print(f"  * new: {alert.key}" if alert.new else f"  * {alert.key}")
    for source in sources:
        for day in sorted(source.unprojected):
            print(f"unprojected: {source.name} {day}: {source.unprojected[day]}")
    _write_alert(settings.data,
                 run_alerts.text(report.run_id, report.result, report.alerts))
    log.info("pipeline.end", extra={"fields": {
        "result": report.result,
        "published": report.published,
        "new_alerts": new_count,
    }})


def _write_alert(data: Path, text: str) -> None:
    """Rewrites `data / ALERT_FILE` with `text`."""
    (data / ALERT_FILE).write_text(text, encoding="utf-8")


def _run_with_lock(config: Settings) -> Report:
    """Connects, takes the run lock, runs and always closes the connection."""
    conn = connect_db(config.dsn)
    try:
        lock.take(conn)
        return run_command(conn, settings=config)
    finally:
        conn.close()


def _main() -> None:
    """Entry point against the database of `BOE_AGENT_DSN`.

    Any argument or a missing variable exits with 2 before connecting; a held run lock, with 3.
    An exception that ends the run leaves its class in `alert.txt`, or the wrapper would post
    yesterday's alert. `RunInProgress` leaves it: the alert belongs to the run holding the lock."""
    if sys.argv[1:]:
        print(_USAGE, file=sys.stderr)
        raise SystemExit(2)
    try:
        config = settings(os.environ)
    except IncompleteSettings as missing:
        print(f"the pipeline does not start: {missing}", file=sys.stderr)
        raise SystemExit(2) from missing
    try:
        report = _run_with_lock(config)
    except RunInProgress:
        raise
    except Exception as exc:
        _write_alert(config.data, run_alerts.unfinished_text(reason(exc)))
        raise
    if report.exit_code != 0:
        raise SystemExit(report.exit_code)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("pipeline", _main, usage=_USAGE, arguments=sys.argv[1:])
