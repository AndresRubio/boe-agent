"""Runs the migrations: applies the .sql files of a directory that are not applied yet.

See docs/storage.md.
"""

import hashlib
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.domain.errors import IngestError

#: The `migrations/` directory, found through the repository layout, so it would not exist with the
#: package installed. `apply` takes the directory as an argument.
DEFAULT_DIRECTORY = Path(__file__).resolve().parents[3] / "migrations"


class AlteredMigration(IngestError):
    """An applied migration no longer matches its file, or the file is gone."""


class IncompleteSchema(IngestError):
    """The database lacks something the caller needs to read.

    The read-only counterpart of `apply`: say what is missing and stop, never create it."""


class SchemaState(NamedTuple):
    """What separates a database from a migration directory, as ordered tuples of versions
    (file names without `.sql`).

    - `pending`: files with no row in the record table. `apply` would apply them.
    - `extras`: rows with no file. The database is ahead of the code, or a file was deleted.
    - `altered`: rows whose file changed since it was applied."""

    pending: tuple[str, ...]
    extras: tuple[str, ...]
    altered: tuple[str, ...]


def require_tables(conn: psycopg.Connection, tables: Sequence[str]) -> None:
    """Raises `IncompleteSchema` if any of `tables` is missing; creates and writes nothing.

    Pass every table the path may need: a branch with no rows would otherwise pass without them.
    Only tables are checked, so a missing column fails later in the `SELECT`.
    Raises `ValueError` on an empty list. Transaction: the caller's."""
    if not tables:
        raise ValueError(
            "require_tables needs at least one table: an empty list would say nothing is "
            "missing without having looked at anything"
        )
    requested = list(tables)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT t FROM unnest(%s::text[]) AS t WHERE to_regclass(t) IS NULL",
            (requested,),
        )
        missing = [row[0] for row in cur.fetchall()]

    if missing:
        raise IncompleteSchema(
            f"the database is missing the table(s) {', '.join(sorted(missing))} "
            f"of the {len(requested)} needed to answer. This is a read-only query and creates "
            f"nothing: apply the migrations with a command that writes, and ask again"
        )


def _checksum(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()


def _record_table(conn: psycopg.Connection) -> sql.Identifier | None:
    """The table that records what is applied, or `None` on an empty database.

    `0001` creates it as `migracion` and `0049` renames it, so the name depends on how far the database is."""
    row = conn.execute("SELECT to_regclass('migrations') IS NOT NULL, to_regclass('migracion') IS NOT NULL").fetchone()
    assert row is not None
    renamed, original = row
    return sql.Identifier("migrations") if renamed else sql.Identifier("migracion") if original else None


def _applied_migrations(conn: psycopg.Connection) -> dict[str, str]:
    """The checksum of each applied version."""
    table = _record_table(conn)
    if table is None:
        return {}
    return dict(conn.execute(sql.SQL("SELECT version, checksum FROM {}").format(table)).fetchall())


def _files(directory: Path | str) -> dict[str, Path]:
    """version -> file of `directory`, in file name order.
    Raises `FileNotFoundError` if the directory does not exist."""
    directory = Path(directory)
    if not directory.is_dir():
        raise FileNotFoundError(f"the migrations directory does not exist: {directory}")
    files = sorted(directory.glob("*.sql"), key=lambda file: file.name)
    return {file.stem: file for file in files}


def state(conn: psycopg.Connection, directory: Path | str) -> SchemaState:
    """Compares `directory` with the record table of `conn`, without applying or writing anything.

    Raises `FileNotFoundError` if the directory does not exist.
    Transaction: rolls back the read if the connection was idle, else leaves the caller's open.
    """
    files = _files(directory)
    idle = conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    try:
        applied = _applied_migrations(conn)
    finally:
        # An idle-in-transaction connection would pin xmin and hold back vacuum.
        if idle:
            conn.rollback()
    pending = tuple(version for version in files if version not in applied)
    extras = tuple(sorted(version for version in applied if version not in files))
    altered = tuple(
        version
        for version, file in files.items()
        if version in applied and _checksum(file) != applied[version]
    )
    return SchemaState(pending, extras, altered)


def apply(conn: psycopg.Connection, directory: Path | str) -> list[str]:
    """Applies the pending migrations of `directory` and returns their versions, in order.

    Raises `ValueError` if `conn` is in autocommit, which would split a migration from its record
    row, and `AlteredMigration` if an applied file changed or is gone.
    Transaction: commits each file, with whatever the caller had open. Nothing pending leaves it as is.
    """
    if conn.autocommit:
        raise ValueError(
            "apply needs a connection with autocommit=False: each migration is all or nothing "
            "only if the transaction is controlled here"
        )
    directory = Path(directory)
    schema = state(conn, directory)

    # A missing or edited file is corruption: stop before touching the database.
    if schema.extras:
        raise AlteredMigration(
            f"migration {schema.extras[0]} is applied but its file is gone"
        )
    if schema.altered:
        raise AlteredMigration(
            f"migration {schema.altered[0]} was already applied and its file has changed since"
        )

    applied_now = []
    for version in schema.pending:
        file = directory / f"{version}.sql"
        checksum = _checksum(file)
        # The DDL and its record row commit together or not at all.
        try:
            with conn.cursor() as cur:
                cur.execute(file.read_text(encoding="utf-8"))
                table = _record_table(conn)
                assert table is not None  # `0001` creates it
                cur.execute(sql.SQL("INSERT INTO {} (version, checksum) VALUES (%s, %s)").format(table),
                            (version, checksum))
        except Exception:
            conn.rollback()
            raise
        conn.commit()
        applied_now.append(version)
    return applied_now
