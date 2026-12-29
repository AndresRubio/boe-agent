"""`db.reading`, the read-only driver shared by the reports.

It checks the schema before querying, leaves no transaction open and never closes the connection,
which is the caller's. `read_several` reads several queries in one snapshot.
"""

import psycopg
import pytest
from psycopg.pq import TransactionStatus

from boe_agent.db.reading import read, read_several, require_functions
from boe_agent.db.migrations import IncompleteSchema

pytestmark = pytest.mark.db


def test_it_returns_the_rows_and_leaves_the_connection_open_without_transaction(db_connection):
    rows = read(
        db_connection,
        tables=("pg_class",),
        query="SELECT n FROM generate_series(1, 3) AS n ORDER BY n",
    )
    assert rows == [(1,), (2,), (3,)]
    assert not db_connection.closed
    assert db_connection.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_it_passes_parameters_to_the_query_without_interpolating_them(db_connection):
    # The search passes the user's text; a single quote would break an interpolated query.
    rows = read(
        db_connection,
        tables=("pg_class",),
        query="SELECT %s::text, %s::int + 1",
        parameters=("D'ONOFRIO", 41),
    )
    assert rows == [("D'ONOFRIO", 42)]
    assert db_connection.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_a_half_built_schema_raises_before_querying(db_connection):
    with pytest.raises(IncompleteSchema, match="v_missing"):
        read(
            db_connection,
            tables=("v_missing",),
            # Querying would raise `UndefinedTable` instead: the order is what is checked.
            query="SELECT * FROM v_missing",
        )
    assert not db_connection.closed


def test_it_does_not_import_commands():
    from pathlib import Path

    import boe_agent.db.reading as reading

    code = Path(reading.__file__).read_text(encoding="utf-8")
    assert "commands" not in "".join(
        line for line in code.splitlines() if line.startswith(("import", "from"))
    )


def test_missing_functions_are_named_in_the_order_asked(db_connection):
    with pytest.raises(IncompleteSchema, match=r": zz_missing\(\), aa_missing\(text\)$"):
        require_functions(
            db_connection, tables=("pg_class",),
            signatures=("zz_missing()", "upper(text)", "aa_missing(text)"),
        )
    assert db_connection.info.transaction_status == TransactionStatus.IDLE


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


class TestASingleInstant:
    def test_it_reads_in_repeatable_read_and_read_only(self, conn):
        rows = read_several(
            conn,
            tables=("grants",),
            queries={
                "isolation": ("SHOW transaction_isolation", None),
                "read_only": ("SHOW transaction_read_only", None),
            },
        )
        assert rows == {"isolation": [("repeatable read",)], "read_only": [("on",)]}

    def test_it_leaves_the_connection_without_a_transaction(self, conn):
        read_several(conn, tables=("grants",), queries={"one": ("SELECT 1", None)})
        assert conn.info.transaction_status == TransactionStatus.IDLE

    def test_it_also_rolls_back_when_it_raises(self, conn):
        with pytest.raises(psycopg.errors.UndefinedColumn):
            read_several(
                conn, tables=("grants",), queries={"bad": ("SELECT missing FROM grants", None)}
            )
        assert conn.info.transaction_status == TransactionStatus.IDLE

    def test_a_committed_write_between_two_queries_is_not_seen(self, conn, db_connection):
        conn.execute("CREATE TABLE snapshot_probe (x int)")
        conn.commit()
        another = psycopg.connect(
            db_connection.info.dsn, password=db_connection.info.password, autocommit=True
        )

        class QueriesThatWriteInBetween(dict):
            """Another connection has committed a row when the second query is asked for."""

            def items(self):
                first, second = list(super().items())
                yield first
                another.execute("INSERT INTO snapshot_probe VALUES (1)")
                yield second

        try:
            result = read_several(
                conn,
                tables=("snapshot_probe",),
                queries=QueriesThatWriteInBetween(
                    before=("SELECT count(*) FROM snapshot_probe", None),
                    after=("SELECT count(*) FROM snapshot_probe", None),
                ),
            )
            assert result == {"before": [(0,)], "after": [(0,)]}
            # Outside the read the row is there: the write happened.
            assert conn.execute("SELECT count(*) FROM snapshot_probe").fetchone() == (1,)
            conn.rollback()
        finally:
            another.close()


class TestWhatItRejects:
    def test_it_rejects_autocommit(self, conn):
        conn.autocommit = True
        try:
            with pytest.raises(ValueError, match="autocommit"):
                read_several(conn, tables=("grants",), queries={"one": ("SELECT 1", None)})
        finally:
            conn.autocommit = False

    def test_it_rejects_an_open_transaction(self, conn):
        conn.execute("SELECT 1")
        with pytest.raises(ValueError, match="no open transaction"):
            read_several(conn, tables=("grants",), queries={"one": ("SELECT 1", None)})
        conn.rollback()

    def test_incomplete_schema_unwrapped_and_without_transaction(self, conn):
        with pytest.raises(IncompleteSchema):
            read_several(conn, tables=("missing",), queries={"one": ("SELECT 1", None)})
        assert conn.info.transaction_status == TransactionStatus.IDLE
