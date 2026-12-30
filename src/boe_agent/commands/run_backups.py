"""The copies of a pipeline run: the repair of the demo's local copy, the backup of 5433 and the
publication of the demo's dump.

Not an entry point. Each function returns a frozen value and leaves the run's state alone.

A failure before the local copy is switched leaves `boe_demo.dump` and the copy as they were;
after it, the dump follows the copy. 5434 "does not answer" only when nothing accepts its TCP
connection. No returned value carries a DSN, a password, an exception's message or a program's
error output: a failure goes as its class.
"""

import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import psycopg

from boe_agent.commands import run_alerts
from boe_agent.db import runs, migrations, dumps
from boe_agent.db.connection import connect_db
from boe_agent.network import probe

#: The directory in `BOE_PIPELINE_DATA` with the backups of 5433.
BACKUP_DIRECTORY = "copies"

#: The demo's dump, which `pulumi up` takes to AWS, and the one that replaces it.
DUMP_FILE = "boe_demo.dump"
NEW_DUMP_FILE = "boe_demo.dump.new"

#: The tables the demo's dump leaves out, as `deploy/README.md` does.
EXCLUDED_FROM_DUMP = ("chunk",)

#: The demo's roles, run inside the restored copy. The Dockerfile copies `deploy/demo_roles.sql`
#: here; the tests change it.
DEMO_ROLES = Path("/app/deploy/demo_roles.sql")

#: The report line when 5434 does not answer.
NO_LOCAL_COPY_LINE = "local copy: 5434 does not answer; only the dump is published"

#: The report line when the copy already serves the new database but deleting the old one failed.
OLD_NOT_DELETED_LINE = "local copy: the old database stayed on 5434 and the next run deletes it"

#: The results that allow publishing: the gate passed.
PUBLISHABLE_RESULTS = frozenset({runs.UP_TO_DATE, runs.INCOMPLETE})

@dataclass(frozen=True)
class Repair:
    """What repairing the local copy left. `ran` is true if 5434 answered or the DSN was
    unreadable; `stopped`, if nothing accepted the connection; `undone` is `None` if it failed."""

    ran: bool = False
    stopped: bool = False
    lines: tuple[str, ...] = ()
    failure: str | None = None
    seconds: float = 0.0
    undone: int | None = None


@dataclass(frozen=True)
class BackupCopy:
    """What the backup left. `file` and `byte_count` are `None` if it failed."""

    file: str | None
    failure: str | None
    seconds: float
    byte_count: int | None


@dataclass(frozen=True)
class Publication:
    """What publishing left. `published` says it replaced `boe_demo.dump`; `local_copy`, that it
    rebuilt the local copy; `failures` are `publish:<destination>:<class>` keys."""

    published: bool
    local_copy: bool
    failures: tuple[str, ...]
    lines: tuple[str, ...]
    seconds: float
    byte_count: int | None


def _copy_stopped(copy_dsn: str) -> bool:
    """Whether 5434 is stopped: nothing accepts a TCP connection where `copy_dsn` points. A DSN
    with no TCP host does not count. Raises if the DSN or the host cannot be read."""
    address = dumps.tcp_address(copy_dsn)
    return address is not None and not probe.listens(*address)


def _elapsed(started: float) -> float:
    return round(time.monotonic() - started, 3)


def repair_copy(copy_dsn: str, *, base: str) -> Repair:
    """Undoes in the local copy what a switch stopped half way left. Failures come back as their
    class.

    It runs every time, not only on a publishing run: a run that fails the gate restores nothing,
    and the demo must not stay without a database until one passes. It goes out to 5434."""
    started = time.monotonic()
    try:
        if _copy_stopped(copy_dsn):
            return Repair(stopped=True)
        undone = dumps.repair(copy_dsn, base=base)
    except Exception as exc:
        return Repair(ran=True, failure=type(exc).__name__, seconds=_elapsed(started))
    return Repair(
        ran=True,
        lines=tuple(f"local copy repaired: {line}" for line in undone),
        seconds=_elapsed(started),
        undone=len(undone),
    )


def _instant(started_at: datetime) -> str:
    """`started_at` in UTC as `YYYYMMDDTHHMMSSZ`, the form of `dumps.COPY_PATTERN`."""
    return started_at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def copy_database(dsn: str, data: Path, *, started_at: datetime,
                  tools: dumps.Tools) -> BackupCopy:
    """Dumps the whole database of `dsn`, privileges included, into the backups directory, reads
    it back and rotates the backups. It never rotates out the one just written.

    Subprocesses: `pg_dump` and `pg_restore -f /dev/null`."""
    started = time.monotonic()
    copies = data / BACKUP_DIRECTORY
    destination = copies / f"boe-5433-{_instant(started_at)}.dump"
    try:
        copies.mkdir(exist_ok=True)
        # Safe: the run holds the lock, so no other one is writing a backup.
        dumps.delete_partials(copies)
        dump = dumps.dump_to(dsn, destination, tools=tools)
        dumps.rotate(copies, newest=destination)
    except Exception as exc:
        return BackupCopy(None, type(exc).__name__, _elapsed(started), None)
    return BackupCopy(destination.name, None, _elapsed(started), dump.byte_count)


def _rebuild_copy(conn: psycopg.Connection, copy_dsn: str, dump: Path, *,
                  base: str, tools: dumps.Tools) -> bool:
    """Restores `dump` beside the local copy, compares it with 5433 and swaps it in. A failure
    leaves the copy serving what it had. Returns `False` if the old database stayed for
    `repair` to delete.

    Subprocesses: `pg_restore`. Transaction: `check_copy` rolls back its reads on `conn`."""
    dumps.restore_alongside(copy_dsn, dump, roles=DEMO_ROLES, base=base,
                            tools=tools)
    with connect_db(dumps.dsn_of_new(copy_dsn, base=base)) as new:
        dumps.check_copy(conn, new, migrations.DEFAULT_DIRECTORY)
    return dumps.swap(copy_dsn, base=base)


def publish(conn: psycopg.Connection, *, run_id: int, dsn: str, copy_dsn: str,
            data: Path, base: str, tools: dumps.Tools) -> Publication:
    """Publishes run `run_id`, whose gate passed: dumps `dsn` without `chunk` or privileges,
    rebuilds the local copy if 5434 answers, then renames the dump over `boe_demo.dump`. Each
    destination gets its `publications` row, and each failure comes back as a key.

    Subprocesses: `pg_dump` and `pg_restore`. Transaction: `record_publication` commits."""
    started = time.monotonic()
    new_dump = data / NEW_DUMP_FILE
    byte_count: int | None = None
    local_copy = published = False
    lines: list[str] = []
    failures: list[str] = []

    def result() -> Publication:
        return Publication(published, local_copy, tuple(failures), tuple(lines),
                           _elapsed(started), byte_count)

    try:
        try:  # stage 1: the dump
            dump = dumps.dump_to(dsn, new_dump, exclude=EXCLUDED_FROM_DUMP,
                                 unprivileged=True, tools=tools)
        except Exception as exc:
            failures.append(run_alerts.publication(runs.DUMP_DESTINATION, type(exc).__name__))
            return result()
        byte_count = dump.byte_count

        try:  # stage 2: the local copy, up to its switch
            stopped = _copy_stopped(copy_dsn)
            old_deleted = stopped or _rebuild_copy(
                conn, copy_dsn, new_dump, base=base, tools=tools)
        except Exception as exc:
            failures.append(
                run_alerts.publication(runs.LOCAL_COPY_DESTINATION, type(exc).__name__))
            return result()
        if stopped:
            lines.append(NO_LOCAL_COPY_LINE)
        else:
            local_copy = True  # the copy is the new one now: the dump must follow it
            if not old_deleted:
                lines.append(OLD_NOT_DELETED_LINE)
            try:
                runs.record_publication(
                    conn, run_id=run_id, destination=runs.LOCAL_COPY_DESTINATION,
                    sha256=dump.sha256, byte_count=dump.byte_count)
            except Exception as exc:
                failures.append(run_alerts.publication(
                    runs.LOCAL_COPY_DESTINATION, type(exc).__name__))

        try:  # stage 3: the published dump
            os.replace(new_dump, data / DUMP_FILE)
        except Exception as exc:
            failures.append(run_alerts.publication(runs.DUMP_DESTINATION, type(exc).__name__))
            return result()
        published = True
        try:
            runs.record_publication(
                conn, run_id=run_id, destination=runs.DUMP_DESTINATION,
                sha256=dump.sha256, byte_count=dump.byte_count)
        except Exception as exc:
            failures.append(run_alerts.publication(runs.DUMP_DESTINATION, type(exc).__name__))
        return result()
    finally:
        new_dump.unlink(missing_ok=True)
