"""Dumps a database with `pg_dump`, checks the dump by reading it whole and rotates the backups;
restores a dump beside the served database, compares it with its source and swaps them.

Invariants:
- The password never reaches a command line, where `ps` would show it: the connection travels in
  the child's `PG*` environment variables.
- Data goes through pipes and not paths, because the tests run the tools inside a container.
- A dump takes its final name only after `pg_restore -f /dev/null` read all of it, so a file with
  that name always passed; `pg_restore --list` reads the index only and lets a cut dump through.
- A failed or interrupted swap leaves `<base>` answering with the rows it should, and
  `<base>_old` is dropped only when `<base>` answers.
"""

import contextlib
import hashlib
import os
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, LiteralString

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from boe_agent.db import lock, migrations
from boe_agent.db.connection import connect_db

#: The backups a run writes, `boe-5433-YYYYMMDDTHHMMSSZ.dump`. A shape and not `boe-5433-*.dump`, so
#: that `rotate` never deletes a copy named by hand.
COPY_PATTERN = "boe-5433-????????T??????Z.dump"

#: The database that serves the local demo copy (5434), the default of this module's functions.
SERVED_DATABASE = "boe"

#: The suffix of a half written file.
PARTIAL_SUFFIX = ".partial"

_CHUNK = 1 << 20

#: Seconds each `pg_dump` and `pg_restore` may run. The slowest measured backup of 5433 took 88.7 s
#: and the slowest whole publication 279.2 s. A hung tool would leave the run without its row.
TOOL_TIMEOUT = 1800

#: The child's environment variable for each part of the DSN.
_VARIABLES = {
    "host": "PGHOST",
    "port": "PGPORT",
    "user": "PGUSER",
    "password": "PGPASSWORD",
    "dbname": "PGDATABASE",
}


def _as_is(dsn: str) -> str:
    return dsn


@dataclass(frozen=True)
class Tools:
    """How `pg_dump` and `pg_restore` are reached: a seam for the tests.

    `prefix` goes before each command (empty in the image) and `translate_dsn` turns the code's DSN
    into the one the tools see. `time_limit` is how long each may run before it is killed."""

    prefix: tuple[str, ...] = ()
    translate_dsn: Callable[[str], str] = field(default=_as_is)
    time_limit: float = TOOL_TIMEOUT


#: The image's tools: run as they are, with the DSN received.
IN_IMAGE = Tools()


@dataclass(frozen=True)
class Dump:
    """A dump already checked: where it is, its size in bytes and its SHA-256."""

    path: Path
    byte_count: int
    sha256: str


class UnreadableDump(Exception):
    """A dump the full read rejects, or a tool that failed, did not start or ran over its time.

    The message names the program, and at most the last line of its stderr when that holds neither
    the DSN nor the password. That line can quote a row, so the message must never reach an event, a
    row, stdout or a warning file: the run stores the class only."""


class DifferentCopy(Exception):
    """The restored copy does not match its source. Names the first count or schema difference,
    never a row's value."""


def environment(dsn: str, tools: Tools = IN_IMAGE) -> dict[str, str]:
    """A child's environment: this process's, with the five `PG*` variables set from `dsn`.

    Those `dsn` lacks are removed, so an inherited `PGPASSWORD` cannot reach another server."""
    fragments = conninfo_to_dict(tools.translate_dsn(dsn))
    child = dict(os.environ)
    for key, variable in _VARIABLES.items():
        if key in fragments:
            child[variable] = str(fragments[key])
        else:
            child.pop(variable, None)
    return child


def _secrets(dsn: str) -> tuple[str, ...]:
    """What must not appear in a message: the DSN and its password."""
    key = conninfo_to_dict(dsn).get("password")
    return (dsn, str(key)) if key else (dsn,)


def _failure(program: str, code: int, error: IO[bytes], secrets_: Sequence[str]) -> UnreadableDump:
    """The `UnreadableDump` of a `program` that exited with `code`, with the last line of its stderr
    only if it holds none of `secrets_`."""
    error.seek(0)
    message = f"{program} exited with code {code}"
    lines = error.read().decode(errors="replace").strip().splitlines()
    if lines:
        last = lines[-1].strip()
        if not any(secret in last for secret in secrets_):
            message += f": {last}"
    return UnreadableDump(message)


def _not_started(program: str, failure: OSError) -> UnreadableDump:
    """The `UnreadableDump` of a `program` that did not start, without the error text, which holds
    the file's path."""
    return UnreadableDump(
        f"{program} did not start: {type(failure).__name__}, errno {failure.errno}"
    )


def dump_to(
    dsn: str,
    destination: Path,
    *,
    exclude: Sequence[str] = (),
    unprivileged: bool = False,
    tools: Tools = IN_IMAGE,
) -> Dump:
    """Dumps the database of `dsn` with `pg_dump -Fc` into `destination`, already read whole.

    `exclude` leaves tables out; `unprivileged` adds `--no-privileges`, since a dump with grants does
    not restore where its role is missing. Any failure raises `UnreadableDump`, removes the partial
    file and leaves `destination` as it was."""
    partial = destination.with_name(destination.name + PARTIAL_SUFFIX)
    command = [*tools.prefix, "pg_dump", "-Fc"]
    command += [f"--exclude-table={table_name}" for table_name in exclude]
    if unprivileged:
        command.append("--no-privileges")
    try:
        byte_count, checksum = _dump_into(
            command, environment(dsn, tools), partial, _secrets(dsn), tools.time_limit
        )
        run_check(partial, tools=tools)
        os.replace(partial, destination)
    except OSError as failure:
        partial.unlink(missing_ok=True)
        raise UnreadableDump(
            f"could not write the dump: {type(failure).__name__}, errno {failure.errno}"
        ) from None
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return Dump(path=destination, byte_count=byte_count, sha256=checksum)


def _dump_into(
    command: list[str],
    child_environment: dict[str, str],
    partial: Path,
    secrets_: Sequence[str],
    time_limit: float,
) -> tuple[int, str]:
    """Runs `command`, saving its output to `partial`; returns the bytes and the SHA-256.

    A timer kills a child that outlives `time_limit`, because reading its output blocks while it is
    silent; `_pg_restore` can use `subprocess.run(timeout=)`. No thread outlives the call."""
    checksum = hashlib.sha256()
    byte_count = 0
    with tempfile.TemporaryFile() as error, partial.open("wb") as file:
        try:
            child = subprocess.Popen(
                command, env=child_environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=error
            )
        except OSError as failure:
            raise _not_started("pg_dump", failure) from None
        expired = threading.Event()

        def exceed_timeout() -> None:
            # Checked first: a dump ending right now did not run over its time.
            if child.poll() is None:
                expired.set()
                child.kill()

        timer = threading.Timer(time_limit, exceed_timeout)
        timer.daemon = True
        try:
            # Inside the `try`, so that the `finally` reaps the child if the thread does not start.
            timer.start()
            assert child.stdout is not None
            while chunk := child.stdout.read(_CHUNK):
                file.write(chunk)
                checksum.update(chunk)
                byte_count += len(chunk)
            code = child.wait()
        finally:
            timer.cancel()
            # `cancel` only signals, so without `join` the thread outlives the call for an instant.
            if timer.is_alive():
                timer.join()
            if child.poll() is None:
                child.kill()
                child.wait()
            if child.stdout is not None:
                child.stdout.close()
        if code != 0:
            if expired.is_set():
                raise UnreadableDump(f"pg_dump ran over its {time_limit:g} s limit")
            raise _failure("pg_dump", code, error, secrets_)
    return byte_count, checksum.hexdigest()


def run_check(file: Path, *, tools: Tools = IN_IMAGE) -> None:
    """Reads all of `file` with `pg_restore -f /dev/null`; raises `UnreadableDump` if it fails."""
    _pg_restore(["-f", os.devnull], file, dict(os.environ), (), tools)


def _pg_restore(
    arguments: Sequence[str],
    file: Path,
    child_environment: dict[str, str],
    secrets_: Sequence[str],
    tools: Tools,
) -> None:
    """Runs `pg_restore` with `file` on its input.

    Raises `UnreadableDump` on a nonzero exit, when it does not start or `file` cannot be opened,
    and when it runs over `tools.time_limit`."""
    command = [*tools.prefix, "pg_restore", *arguments]
    try:
        with tempfile.TemporaryFile() as error, file.open("rb") as entry:
            done = subprocess.run(
                command,
                stdin=entry,
                stdout=subprocess.DEVNULL,
                stderr=error,
                env=child_environment,
                timeout=tools.time_limit,
            )
            if done.returncode != 0:
                raise _failure("pg_restore", done.returncode, error, secrets_)
    except subprocess.TimeoutExpired:
        # Without the exception's text, which holds the whole command line.
        raise UnreadableDump(f"pg_restore ran over its {tools.time_limit:g} s limit") from None
    except OSError as failure:
        raise _not_started("pg_restore", failure) from None


def rotate(
    directory: Path, *, preserve: int = 7, newest: Path | None = None
) -> tuple[Path, ...]:
    """Deletes the oldest backups beyond `preserve` and returns them; only `COPY_PATTERN` names count.

    `newest`, the backup just written, is never deleted: its name comes from the database clock,
    and one running behind would sort it first."""
    if preserve < 1:
        raise ValueError(f"preserve must be at least 1, not {preserve}")
    copies = sorted(path for path in directory.glob(COPY_PATTERN) if path.is_file())
    others = [path for path in copies if newest is None or path.name != newest.name]
    room = preserve - (len(copies) - len(others))
    surplus = others[: max(len(others) - room, 0)]
    for path in surplus:
        path.unlink()
    return tuple(surplus)


def delete_partials(directory: Path) -> tuple[Path, ...]:
    """Deletes the partial backups in `directory` and returns them; hand-made files stay.

    Each name carries its run's instant, so nothing would overwrite a dead run's leftover.
    The caller holds the run lock, so no other run is writing one."""
    partials = sorted(
        path for path in directory.glob(COPY_PATTERN + PARTIAL_SUFFIX) if path.is_file()
    )
    for path in partials:
        path.unlink()
    return tuple(partials)


# ---------------------------------------------------------------------------
# Restore beside the served database, compare the copy and swap them.

#: What the copy must count like its source; `migrations.state` checks the schema first.
COPY_ACCOUNTS: tuple[tuple[str, LiteralString], ...] = (
    ("current grants", "SELECT count(*) FROM grants WHERE valid_to IS NULL"),
    ("current contracts", "SELECT count(*) FROM contracts WHERE valid_to IS NULL"),
    ("entities", "SELECT count(*) FROM entities"),
    ("buyers", "SELECT count(*) FROM buyers"),
    ("grantors", "SELECT count(*) FROM grantors"),
    ("work_queue", "SELECT count(*) FROM work_queue"),
    ("runs", "SELECT count(*) FROM runs"),
    ("migrations", "SELECT count(*) FROM migrations"),
)


#: libpq's port, for a DSN that names none.
DEFAULT_PORT = 5432


def tcp_address(dsn: str) -> tuple[str, int] | None:
    """The TCP host and port of `dsn`, or `None` with no host or a socket path. Opens nothing.

    Used to probe whether a server is stopped, since psycopg reports that, a wrong password and a
    missing database alike. Raises `psycopg.ProgrammingError` on an unreadable `dsn`."""
    fragments = conninfo_to_dict(dsn)
    host = fragments.get("host")
    if not host or str(host).startswith("/"):
        return None
    return str(host), int(fragments.get("port") or DEFAULT_PORT)


def _new_database(base: str) -> str:
    return f"{base}_new"


def _old_database(base: str) -> str:
    return f"{base}_old"


def _at(admin_dsn: str, base: str) -> str:
    """`admin_dsn` pointed at database `base` of the same server."""
    return make_conninfo(admin_dsn, dbname=base)


@contextlib.contextmanager
def _from_postgres(admin_dsn: str) -> Iterator[psycopg.Connection]:
    """An autocommit connection to the server's `postgres` database."""
    admin = connect_db(_at(admin_dsn, "postgres"))
    try:
        admin.autocommit = True
        yield admin
    finally:
        admin.close()


def _execute(admin: psycopg.Connection, statement: sql.Composed) -> None:
    """Runs `statement` on `admin`: the seam through which tests make a step fail."""
    admin.execute(statement)


def _answer(dsn: str) -> None:
    """Connects to `dsn` and runs `SELECT 1`, raising psycopg's error if it does not answer.

    Also the seam through which tests make a swapped database refuse."""
    with connect_db(dsn) as conn:
        conn.execute("SELECT 1")


def _allow_connections(base: str, allow: bool) -> sql.Composed:
    template: LiteralString = (
        "ALTER DATABASE {} ALLOW_CONNECTIONS true"
        if allow
        else "ALTER DATABASE {} ALLOW_CONNECTIONS false"
    )
    return sql.SQL(template).format(sql.Identifier(base))


def _rename(old_name: str, a: str) -> sql.Composed:
    return sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(old_name), sql.Identifier(a))


def _delete(base: str) -> sql.Composed:
    return sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(base))


def _terminate_sessions(*databases: str) -> sql.Composed:
    """Ends every session on `databases` but its own."""
    return sql.SQL(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
        " WHERE datname IN ({}) AND pid <> pg_backend_pid()"
    ).format(sql.SQL(", ").join(sql.Literal(base) for base in databases))


def _databases(admin: psycopg.Connection, base: str) -> dict[str, bool]:
    """Which of `<base>` and `<base>_old` exist, each with its `datallowconn`."""
    rows = admin.execute(
        "SELECT datname, datallowconn FROM pg_database WHERE datname IN (%s, %s)",
        (base, _old_database(base)),
    ).fetchall()
    return {name: accepts for name, accepts in rows}


def _revert_to_old(admin: psycopg.Connection, base: str) -> None:
    """Serves `<base>_old` as `<base>` again; the one serving becomes `<base>_new`, which the next
    restore drops."""
    _execute(admin, _allow_connections(base, False))
    _execute(admin, _terminate_sessions(base))
    _execute(admin, _rename(base, _new_database(base)))
    _execute(admin, _rename(_old_database(base), base))
    _execute(admin, _allow_connections(base, True))


def repair(admin_dsn: str, *, base: str = SERVED_DATABASE) -> tuple[str, ...]:
    """Undoes what a half finished swap left and returns one line per thing undone, or `()`.

    With both `<base>` and `<base>_old`, drops the old one only if `<base>` answers, else reverts,
    because the drop cannot be undone. With only `<base>_old`, renames it back. Then opens `<base>`
    if it refuses connections."""
    old = _old_database(base)
    done: list[str] = []
    with _from_postgres(admin_dsn) as admin:
        databases = _databases(admin, base)
        if base in databases and old in databases:
            try:
                _answer(_at(admin_dsn, base))
            except psycopg.Error:
                _revert_to_old(admin, base)
                done.append(
                    f"{base} did not answer: {old} is served as {base} again"
                    f" and the other one is now {_new_database(base)}"
                )
            else:
                _execute(admin, _delete(old))
                done.append(f"{base} answers: {old} dropped")
        elif old in databases:
            _execute(admin, _rename(old, base))
            done.append(f"{old} is called {base} again")
        if _databases(admin, base).get(base) is False:
            _execute(admin, _allow_connections(base, True))
            done.append(f"{base} accepts connections again")
    return tuple(done)


def restore_alongside(
    admin_dsn: str,
    dump: Path,
    *,
    roles: Path,
    base: str = SERVED_DATABASE,
    tools: Tools = IN_IMAGE,
) -> None:
    """Restores `dump` into `<base>_new`, beside `<base>`, which keeps serving.

    Runs `repair` first, then restores, vacuums and runs the text of `roles` inside the new database,
    since it inherits nothing. A failure drops `<base>_new` if it can and re-raises; a tool that
    fails raises `UnreadableDump`."""
    new = _new_database(base)
    new_dsn = _at(admin_dsn, new)
    repair(admin_dsn, base=base)
    with _from_postgres(admin_dsn) as admin:
        _execute(admin, _delete(new))
        _execute(admin, sql.SQL("CREATE DATABASE {}").format(sql.Identifier(new)))
        try:
            _pg_restore(
                ["--exit-on-error", "-d", new],
                dump,
                environment(new_dsn, tools),
                _secrets(new_dsn),
                tools,
            )
            _vacuum(new_dsn)
            with connect_db(new_dsn) as conn:  # the `with` commits on a clean exit
                conn.execute(roles.read_text(encoding="utf-8"))
        except BaseException:
            # A failed drop is silenced: the error re-raised is the one that matters.
            with contextlib.suppress(psycopg.Error):
                _execute(admin, _delete(new))
            raise


def _vacuum(dsn: str) -> None:
    """`VACUUM (ANALYZE)`, which also leaves the visibility map that `ANALYZE` alone does not.

    No parallel workers: they do not fit in a container's 64 MB of `/dev/shm`."""
    with contextlib.closing(connect_db(dsn)) as conn:
        conn.autocommit = True
        conn.execute("SET max_parallel_maintenance_workers = 0")
        conn.execute("VACUUM (ANALYZE)")


def _read(conn: psycopg.Connection, query: LiteralString) -> list[tuple[Any, ...]]:
    """The rows of `query`; an idle `conn` is left idle."""
    idle = conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    try:
        return conn.execute(query).fetchall()
    finally:
        if idle:
            conn.rollback()


def _count(conn: psycopg.Connection, query: LiteralString) -> int:
    """The `count(*)` of `query`; an idle `conn` is left idle."""
    ((tally,),) = _read(conn, query)
    return int(tally)


def dsn_of_new(admin_dsn: str, *, base: str = SERVED_DATABASE) -> str:
    """`admin_dsn` pointed at `<base>_new`, the copy `restore_alongside` leaves."""
    return _at(admin_dsn, _new_database(base))


def check_copy(
    source_conn: psycopg.Connection, new_conn: psycopg.Connection, migrations_directory: Path
) -> None:
    """Raises `DifferentCopy` at the first difference between the copy and its source; writes nothing.

    Checks that the schema matches `migrations_directory`, that no materialized view is unfilled
    and that each of `COPY_ACCOUNTS` counts the same in both."""
    state = migrations.state(new_conn, migrations_directory)
    for fragment, versions in state._asdict().items():
        if versions:
            raise DifferentCopy(f"the copy has {fragment} migrations: {', '.join(versions)}")
    # A dump of unfilled views restores without error, and the web would answer 503.
    unfilled = _read(
        new_conn,
        "SELECT matviewname FROM pg_matviews WHERE schemaname = 'public' AND NOT ispopulated",
    )
    if unfilled:
        names = ", ".join(sorted(name for (name,) in unfilled))
        raise DifferentCopy(f"unfilled materialized views in the copy: {names}")
    for name, query in COPY_ACCOUNTS:
        at_source = _count(source_conn, query)
        in_copy = _count(new_conn, query)
        if at_source != in_copy:
            raise DifferentCopy(f"{name}: {at_source} in the source and {in_copy} in the copy")


def _undo_before_renames(admin: psycopg.Connection, base: str) -> None:
    """Undoes a swap that failed before its renames: opens `<base>` and drops `<base>_new`.

    Its own failures are silenced; `repair` and the next restore finish the job."""
    with contextlib.suppress(psycopg.Error):
        _execute(admin, _allow_connections(base, True))
    with contextlib.suppress(psycopg.Error):
        _execute(admin, _delete(_new_database(base)))


def swap(admin_dsn: str, *, base: str = SERVED_DATABASE) -> bool:
    """Puts `<base>_new` in place of `<base>` with two renames and drops the old one.

    Holds the run lock while closing `<base>` (`RunInProgress` propagates), then ends the sessions of
    both databases, since one open on `<base>_new` would fail the second rename. A failure is undone
    at once and re-raised. Returns `False` if only the final drop failed, which `repair` finishes."""
    old, new = _old_database(base), _new_database(base)
    with _from_postgres(admin_dsn) as admin:
        with connect_db(_at(admin_dsn, base)) as lock_session:
            lock.take(lock_session)
            try:
                _execute(admin, _allow_connections(base, False))
            except BaseException:
                _undo_before_renames(admin, base)
                raise
        # Leaving the `with` releases the lock; `<base>` takes no new session by then.

        try:
            _execute(admin, _terminate_sessions(base, new))
            _execute(admin, _rename(base, old))
        except BaseException:
            _undo_before_renames(admin, base)
            raise

        try:
            _execute(admin, _rename(new, base))
        except BaseException:
            with contextlib.suppress(psycopg.Error):
                _execute(admin, _rename(old, base))
                _execute(admin, _allow_connections(base, True))
            raise

        try:
            _execute(admin, _allow_connections(base, True))
            _answer(_at(admin_dsn, base))
        except BaseException:
            with contextlib.suppress(psycopg.Error):
                _revert_to_old(admin, base)
            raise

        # The swap is done: a failed drop does not undo it, and `repair` drops it next time.
        with contextlib.suppress(psycopg.Error):
            _execute(admin, _delete(old))
            return True
        return False
