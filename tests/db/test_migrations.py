"""The migration runner: it applies `migrations/*.sql` and records what it applied."""

import shutil
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from boe_agent.db.migrations import (
    DEFAULT_DIRECTORY,
    IncompleteSchema,
    SchemaState,
    AlteredMigration,
    apply,
    state,
    require_tables,
    _record_table,
)
from tests.support.catalog import tables_of
from tests.support.earlier_migrations import apply_those_before


def _versions_in(conn) -> list[str]:
    with conn.cursor() as cur:
        table = _record_table(conn)
        assert table is not None
        cur.execute(sql.SQL("SELECT version FROM {} ORDER BY version").format(table))
        return [row[0] for row in cur.fetchall()]


@pytest.fixture
def directory_with_0001(tmp_path) -> Path:
    """A new directory with a copy of the real `0001_migracion.sql`, the start of the tests that
    build their own migrations."""
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "0001_migracion.sql").write_text(
        (DEFAULT_DIRECTORY / "0001_migracion.sql").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return directory


@pytest.mark.db
class TestApply:
    def test_on_a_virgin_database_it_creates_the_table_and_records_0001(self, db_connection):
        # The content of `migrations/` is not frozen here: what matters is that exactly what is on
        # disk gets applied.
        expected = sorted(f.stem for f in DEFAULT_DIRECTORY.glob("*.sql"))

        applied = apply(db_connection, DEFAULT_DIRECTORY)

        assert applied == expected
        assert "0001_migracion" in applied
        assert _versions_in(db_connection) == expected

    def test_a_second_call_reapplies_nothing(self, db_connection):
        applied = apply(db_connection, DEFAULT_DIRECTORY)
        # Each migration ends in a commit, so the connection is left clean.
        assert db_connection.info.transaction_status == psycopg.pq.TransactionStatus.IDLE

        applied_again = apply(db_connection, DEFAULT_DIRECTORY)

        assert applied_again == []
        # The normal production path: nothing pending, so no commit or rollback is reached. Only
        # IDLE proves `apply` leaves no open transaction pinning `xmin` and blocking vacuum.
        assert db_connection.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
        assert _versions_in(db_connection) == applied

    def test_editing_an_already_applied_migration_raises_and_does_not_continue(
        self, db_connection, directory_with_0001
    ):
        directory = directory_with_0001
        apply(db_connection, directory)

        # The applied migration is tampered with.
        file_0001 = directory / "0001_migracion.sql"
        file_0001.write_text(
            file_0001.read_text(encoding="utf-8") + "\n-- tampered\n",
            encoding="utf-8",
        )

        # A new, legitimate migration must not be applied either.
        (directory / "0002_second.sql").write_text(
            "CREATE TABLE new_thing (id integer PRIMARY KEY);"
        )

        with pytest.raises(AlteredMigration, match="was already applied and its file has changed"):
            apply(db_connection, directory)

        # INTRANS would still accept queries, so only IDLE proves nothing was left half done.
        assert db_connection.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
        assert _versions_in(db_connection) == ["0001_migracion"]
        (exists,) = db_connection.execute(
            "SELECT to_regclass('new_thing') IS NOT NULL"
        ).fetchone()
        assert exists is False

    def test_editing_the_real_already_applied_buyers_migration_raises(self, db_connection, tmp_path):
        # The same over a copy of the real `migrations/`, editing `0013`: the checksum also holds
        # migrations no persistent database has run yet.
        directory = tmp_path / "migrations"
        shutil.copytree(DEFAULT_DIRECTORY, directory)
        applied = apply(db_connection, directory)
        assert "0013_organos" in applied

        file_0013 = directory / "0013_organos.sql"
        file_0013.write_text(
            file_0013.read_text(encoding="utf-8") + "\n-- tampered\n",
            encoding="utf-8",
        )

        with pytest.raises(AlteredMigration, match="0013_organos"):
            apply(db_connection, directory)
        assert db_connection.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
        assert _versions_in(db_connection) == applied

    def test_a_broken_migration_leaves_neither_schema_nor_row(
        self, db_connection, directory_with_0001
    ):
        directory = directory_with_0001
        (directory / "0002_broken.sql").write_text(
            "CREATE TABLE broken_thing (id integer PRIMARY KEY);\n"
            "SELECT 1/0;\n"  # the whole transaction must be rolled back
        )

        with pytest.raises(psycopg.Error):
            apply(db_connection, directory)

        # The connection is still usable: `apply` rolled back.
        assert _versions_in(db_connection) == ["0001_migracion"]
        (exists,) = db_connection.execute(
            "SELECT to_regclass('broken_thing') IS NOT NULL"
        ).fetchone()
        assert exists is False

    def test_they_apply_in_file_order_not_directory_order(
        self, db_connection, directory_with_0001
    ):
        directory = directory_with_0001
        # 0003 needs what 0002 creates. They are written in reverse order, so that the test does
        # not lean on the order the file system returns.
        (directory / "0003_uses_marker.sql").write_text(
            "INSERT INTO order_marker (n) VALUES (3);"
        )
        (directory / "0002_marker.sql").write_text(
            "CREATE TABLE order_marker (n integer);"
        )

        applied = apply(db_connection, directory)

        assert applied == ["0001_migracion", "0002_marker", "0003_uses_marker"]
        # `_versions_in` sorts, so it proves nothing about the order of application; the row
        # 0003 inserts does.
        rows = db_connection.execute("SELECT n FROM order_marker").fetchall()
        assert [n for (n,) in rows] == [3]

    def test_a_connection_in_autocommit_raises(self, db_connection):
        db_connection.autocommit = True

        with pytest.raises(ValueError):
            apply(db_connection, DEFAULT_DIRECTORY)

    def test_a_missing_directory_raises_instead_of_reporting_empty(self, db_connection, tmp_path):
        directory = tmp_path / "missing_directory"

        with pytest.raises(FileNotFoundError):
            apply(db_connection, directory)

    def test_a_disappearing_file_of_an_applied_migration_raises(
        self, db_connection, directory_with_0001
    ):
        """A file that disappears is as serious as an altered one."""
        directory = directory_with_0001
        apply(db_connection, directory)

        (directory / "0001_migracion.sql").unlink()

        with pytest.raises(AlteredMigration, match="is applied but its file is gone"):
            apply(db_connection, directory)


@pytest.mark.db
def test_the_record_table_is_found_before_and_after_it_is_renamed(db_connection, tmp_path):
    assert _record_table(db_connection) is None
    db_connection.rollback()
    apply_those_before(db_connection, tmp_path, "0049")
    assert _record_table(db_connection) == sql.Identifier("migracion")
    db_connection.rollback()

    applied = apply(db_connection, DEFAULT_DIRECTORY)

    assert applied[0] == "0049_english_names"
    assert _record_table(db_connection) == sql.Identifier("migrations")


INTRANS = psycopg.pq.TransactionStatus.INTRANS
IDLE = psycopg.pq.TransactionStatus.IDLE


@pytest.mark.db
class TestStatus:
    """`state` reads the difference between `migrations/` and the record table and applies
    nothing."""

    def test_it_names_the_file_without_a_row_and_writes_nothing(self, db_connection, directory_with_0001):
        apply(db_connection, directory_with_0001)
        (directory_with_0001 / "0002_second.sql").write_text(
            "CREATE TABLE new_thing (id integer PRIMARY KEY);", encoding="utf-8"
        )

        schema = state(db_connection, directory_with_0001)

        # IDLE: it undid the read it opened.
        assert db_connection.info.transaction_status == IDLE
        assert schema == SchemaState(pending=("0002_second",), extras=(), altered=())
        assert _versions_in(db_connection) == ["0001_migracion"]
        (exists,) = db_connection.execute(
            "SELECT to_regclass('new_thing') IS NOT NULL"
        ).fetchone()
        assert exists is False

    def test_a_row_without_file_is_extra_and_an_edited_file_is_altered(
        self, db_connection, directory_with_0001
    ):
        (directory_with_0001 / "0002_second.sql").write_text(
            "CREATE TABLE new_thing (id integer PRIMARY KEY);", encoding="utf-8"
        )
        apply(db_connection, directory_with_0001)
        (directory_with_0001 / "0002_second.sql").unlink()
        file_0001 = directory_with_0001 / "0001_migracion.sql"
        file_0001.write_text(
            file_0001.read_text(encoding="utf-8") + "\n-- edited\n", encoding="utf-8"
        )

        schema = state(db_connection, directory_with_0001)

        assert schema.pending == ()
        assert schema.extras == ("0002_second",)
        assert schema.altered == ("0001_migracion",)

    def test_on_a_virgin_database_everything_is_pending(self, db_connection):
        expected = tuple(sorted(f.stem for f in DEFAULT_DIRECTORY.glob("*.sql")))

        assert state(db_connection, DEFAULT_DIRECTORY) == SchemaState(expected, (), ())

    def test_it_does_not_roll_back_a_transaction_the_caller_already_had_open(
        self, db_connection, directory_with_0001
    ):
        apply(db_connection, directory_with_0001)
        db_connection.execute("CREATE TEMP TABLE caller_probe (x integer)")

        state(db_connection, directory_with_0001)

        assert db_connection.info.transaction_status == INTRANS
        db_connection.execute("SELECT 1 FROM caller_probe")  # still there: nobody rolled it back


@pytest.mark.db
class TestRequireTables:
    """The counterpart of `apply` for read-only paths: it checks that what is to be read is there
    without building it."""

    def test_it_names_those_missing_and_creates_none(self, db_connection):
        with pytest.raises(IncompleteSchema) as excinfo:
            require_tables(db_connection, ["daily_counts", "l0_pages"])

        assert "daily_counts" in str(excinfo.value)
        assert "l0_pages" in str(excinfo.value)
        db_connection.rollback()
        assert tables_of(db_connection) == set()

    def test_it_passes_when_they_are_all_there(self, db_connection):
        """Positive control: a function that always raised would pass the test above."""
        apply(db_connection, DEFAULT_DIRECTORY)

        require_tables(db_connection, ["daily_counts", "l0_pages"])

    def test_a_single_missing_one_is_enough_to_refuse(self, db_connection):
        """Most being there is not all being there."""
        apply(db_connection, DEFAULT_DIRECTORY)

        with pytest.raises(IncompleteSchema) as excinfo:
            require_tables(db_connection, ["daily_counts", "missing_table"])

        assert "missing_table" in str(excinfo.value)
        # And it names no more than what is missing.
        assert "daily_counts" not in str(excinfo.value)

    def test_an_empty_list_raises_instead_of_declaring_nothing_missing(
        self, db_connection
    ):
        """Looking at nothing and passing is the cheapest form of a false green."""
        with pytest.raises(ValueError):
            require_tables(db_connection, [])
