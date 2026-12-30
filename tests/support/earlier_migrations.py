"""A database stopped just before one migration, to compare what applying it changes."""

import shutil
from pathlib import Path

from boe_agent.db.migrations import DEFAULT_DIRECTORY, apply


def apply_those_before(conn, tmp_path: Path, number: str) -> Path:
    """Applies to the empty `conn` the migrations before `number` (`"0041"`) and commits.

    Returns the folder holding them, to which `apply_one` adds the next one.
    """
    folder = tmp_path / "migrations"
    folder.mkdir()
    for file in sorted(DEFAULT_DIRECTORY.glob("*.sql")):
        if file.name < number:
            shutil.copy(file, folder / file.name)
    apply(conn, folder)
    conn.commit()
    return folder


def apply_one(conn, folder: Path, migration: str) -> None:
    """Adds the file `migration` to `folder`, applies it as the only new one and
    commits."""
    shutil.copy(DEFAULT_DIRECTORY / migration, folder)
    assert apply(conn, folder) == [migration.removesuffix(".sql")]
    conn.commit()
