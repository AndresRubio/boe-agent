"""`python -m boe_agent.commands.coverage`: its read-only discipline, the shape of its lines and its period.

The base is migrated and seeded with direct rows, so only the command is measured. Every `_main` gets its
arguments: without them it would read pytest's.
"""

from decimal import Decimal

import pytest
from psycopg import sql

from boe_agent.commands import coverage
from boe_agent.db import migrations
from tests.support.stored_figures import remove, recompute
from tests.commands.test_metrics import RecordingConnection
from tests.db.test_metrics import _grant
from tests.db.test_period import _add_notice
from tests.db.test_views import (
    _seed_grants,
    _seed_contracts,
    _seed_boe_observation,
    _seed_swept_window,
)
from tests.support.connections import UnclosableConnection

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/commands-coverage"
PARSER_VERSION = "test-commands-coverage"


def _seed_grant(conn, *, beneficiary_nif="Q2866001G", aid="100.00") -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO grants (id, grant_code, grant_date,"
            " registration_date, beneficiary_nif, beneficiary_raw, person_id,"
            " face_amount, aid_equivalent, aid_exceeds_face_amount, instrument,"
            " instrument_raw, call_id, call_number,"
            " call_title, level1, level2, level3, has_project,"
            " content_hash, row_hash, source_url, parser_version) VALUES"
            " (900001, 'V900001', '2025-01-15', '2025-01-16', %s,"
            " 'ENTIDAD BENEFICIARIA', 5543201, %s, %s, false, 1,"
            " 'SUBVENCION', 1, 'NC1', 'CONVOCATORIA', 'ESTADO',"
            " 'MINISTERIO DE X', 'DIRECCION GENERAL DE Y', false,"
            " %s, %s, %s, %s)",
            (
                beneficiary_nif,
                Decimal(aid),
                Decimal(aid),
                f"{900001:064x}",
                f"{900001:064x}",
                SOURCE_URL,
                PARSER_VERSION,
            ),
        )


def _seed_l0_page(conn, day_window: str, records: int, discarded_records: int) -> None:
    page_size = max(100, records + discarded_records)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_pages (source, endpoint, day_window, page_size,"
            " total_elements, page, content, content_hash, records,"
            " discarded_records, source_url, parser_version) VALUES"
            " ('bdns', 'concesiones', %s, %s, %s, 0, '{}', %s, %s, %s, %s, %s)",
            (
                day_window,
                page_size,
                records + discarded_records,
                f"{abs(hash(day_window)):064x}",
                records,
                discarded_records,
                SOURCE_URL,
                PARSER_VERSION,
            ),
        )


def _count(conn, table_name: str) -> int:
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {table_name}")
        return cur.fetchone()[0]


@pytest.fixture
def conn(migrated_connection, monkeypatch):
    """Migrated connection that `coverage` reads."""
    monkeypatch.setattr(
        coverage, "connect_db", lambda: UnclosableConnection(migrated_connection)
    )
    return migrated_connection


class TestReadsOnly:
    def test_it_applies_no_migrations(self, conn, monkeypatch):
        def _broken(*args, **kwargs):
            raise AssertionError("coverage._main must not apply migrations")

        monkeypatch.setattr(migrations, "apply", _broken)
        # Also the name in `coverage`: a `from … import apply` would bind the original.
        monkeypatch.setattr(coverage, "apply", _broken, raising=False)

        coverage._main([])

    @pytest.mark.parametrize("relation", ["v_swept_windows", "work_queue"])
    def test_it_requires_what_its_rows_read(self, relation):
        # A schema without it has to fail by name in `require_tables`, not later.
        assert relation in coverage.REQUIRED_TABLES

    def test_with_half_a_schema_it_says_what_is_missing_and_exits_nonzero(
        self, db_connection, monkeypatch
    ):
        # No migration applied: not even `v_coverage` exists.
        monkeypatch.setattr(
            coverage, "connect_db", lambda: UnclosableConnection(db_connection)
        )

        with pytest.raises(SystemExit) as info:
            coverage._main([])

        assert info.value.code != 0

    def test_it_writes_not_one_row(self, conn):
        _seed_grant(conn)
        conn.commit()  # apart, so `_main`'s rollback cannot undo it
        migrations_before = _count(conn, "migrations")
        grants_before = _count(conn, "grants")

        coverage._main([])

        assert _count(conn, "migrations") == migrations_before
        assert _count(conn, "grants") == grants_before


class TestSentenceTheOperatorReads:
    def _lines(self, capsys) -> list[str]:
        output = capsys.readouterr().out
        return [line for line in output.splitlines() if line.strip()]

    def test_every_figure_has_its_denominator_and_population(self, conn, capsys):
        _seed_grant(conn)

        coverage._main([])

        lines = self._lines(capsys)
        assert lines
        for line in lines:
            assert "/" in line.split("=")[0], line
            assert line.rstrip().endswith("]"), line
            assert "[" in line, line

    def test_empty_population_says_no_denominator_not_zero_percent(
        self, conn, capsys
    ):
        # `contracts` and `contract_quarantine` stay empty: that row has denominator 0.
        coverage._main([])

        output = capsys.readouterr().out
        quarantine_lines = [
            line for line in output.splitlines() if line.startswith("contracts/quarantine:")
        ]
        assert len(quarantine_lines) == 1, output
        assert "0/0 = no denominator" in quarantine_lines[0]
        assert "0.000%" not in quarantine_lines[0]
        assert "0%" not in quarantine_lines[0]
        # The population has to be this row's, not one of another row with the same pair.
        assert quarantine_lines[0].endswith(
            "[BOE notices attempted (with a current contract or an open quarantine,"
            " each counted once)]"
        ), quarantine_lines[0]
        # Its companion, with nothing in quarantine, is 0/0 too.
        companion = [
            line for line in output.splitlines()
            if line.startswith("contracts/quarantine with a current contract:")
        ]
        assert len(companion) == 1, output
        assert "0/0 = no denominator" in companion[0]

    def test_per_window_lines_are_labelled_with_their_window(self, conn, capsys):
        _seed_l0_page(conn, "2025-01-15", records=9, discarded_records=1)

        coverage._main([])

        output = capsys.readouterr().out
        window_lines = [
            line for line in output.splitlines()
            if line.startswith("grants/L0 discards/2025-01-15:")
        ]
        assert len(window_lines) == 1, output
        assert window_lines[0].endswith(
            "[records received from BDNS in the window]"
        ), window_lines[0]

    def test_it_exits_zero_even_if_coverage_is_bad(self, conn):
        # 100 % of grants without a `beneficiary_nif` is a published figure, not a failure.
        _seed_grant(conn, beneficiary_nif=None)

        coverage._main([])  # must not raise `SystemExit`


# --- the period ----------------------------------------------------------------

#: The dates line, written here and not read from the module.
DATES = (
    "dates: a grant counts in the month of its award day, and a contract in the month"
    " of the day the BOE published its notice (two different events)"
)
USAGE = "usage: python -m boe_agent.commands.coverage [YYYY-MM [YYYY-MM]]"


class TestArguments:
    """The arguments of `metrics`. A bad one exits 2 with the usage before connecting."""

    @pytest.mark.parametrize("arguments", [
        ["2025-13"], ["2025-1"], ["2025-03", "2025-01"], ["2025-01", "2025-02", "2025-03"],
    ])
    def test_it_exits_2_with_usage_without_connecting(self, monkeypatch, capsys, arguments):
        def _must_not_connect(*args, **kwargs):
            raise AssertionError("a misspelt period must not connect")

        monkeypatch.setattr(coverage, "connect_db", _must_not_connect)
        with pytest.raises(SystemExit) as info:
            coverage._main(arguments)
        assert info.value.code == 2
        capture = capsys.readouterr()
        assert capture.out == ""
        assert USAGE in capture.err


@pytest.fixture
def two_months(conn):
    """A grant without a NIF on January 10 and one with it on February 10, a contract published on
    January 15, and the BDNS windows of January 15 and February 3 swept."""
    _seed_grants(conn, [
        {"grant_date": "2025-01-10", "registration_date": "2025-03-05", "beneficiary_nif": None},
        {"grant_date": "2025-02-10", "registration_date": "2025-03-05"},
    ])
    _seed_contracts(conn, [{"document_id": "BOE-B-2025-9101"}])
    _add_notice(conn, "BOE-B-2025-9101", "2025-01-15")
    _seed_boe_observation(conn, "2025-01-15", declared=1, stored=1)
    _seed_swept_window(conn, "2025-01-15", "2025-02-20 06:00:00+00")
    _seed_swept_window(conn, "2025-02-03", "2025-02-20 06:00:00+00")
    conn.commit()
    return conn


def _output(capsys, arguments: list[str]) -> list[str]:
    coverage._main(arguments)
    return capsys.readouterr().out.splitlines()


class TestPeriod:
    def test_without_a_period_the_usual_lines(self, two_months, capsys):
        with two_months.cursor() as cur:
            cur.execute("SELECT * FROM v_coverage ORDER BY ledger DESC, figure, day_window NULLS FIRST")
            rows = cur.fetchall()
        two_months.rollback()
        lines = _output(capsys, [])
        assert lines == coverage.lines(rows)
        assert "grants/unattributed grants: 1/2 = 50.000%  [current grants]" in lines

    def test_one_month_with_its_header_and_figures(self, two_months, capsys):
        lines = _output(capsys, ["2025-01"])
        assert lines[:2] == ["## period: 2025-01 (1 month requested)", DATES]
        assert "grants/unattributed grants: 1/1 = 100.000%  [current grants, in the period]" in lines
        assert "contracts/awardee without a key: 0/1 = 0.000%  [current contracts, in the period]" in lines
        # Of the two swept windows only January's, and of the months only January.
        assert [l.split(":")[0] for l in lines if "L0 discards/" in l] == [
            "grants/L0 discards/2025-01-15"]
        assert [l.split(":")[0] for l in lines if "windows of the month swept/" in l] == [
            "grants/windows of the month swept/2025-01"]

    def test_two_months_with_their_label(self, two_months, capsys):
        lines = _output(capsys, ["2025-01", "2025-02"])
        assert lines[:2] == ["## period: 2025-01..2025-02 (2 months requested)", DATES]
        assert "grants/unattributed grants: 1/2 = 50.000%  [current grants, in the period]" in lines

    def test_the_settings_go_in_the_read_transaction(self, two_months):
        noted = RecordingConnection(two_months)
        coverage.read_coverage(noted, coverage.read_period(["2025-02"]))
        (reading,) = [t for t in noted.transactions if t]
        assert reading[:3] == [
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
            "SET LOCAL \"boe\".\"period_since\" = '2025-02-01'",
            "SET LOCAL \"boe\".\"period_until\" = '2025-03-01'",
        ]
        assert reading[-1] == coverage.QUERY

    def test_a_requested_month_without_data_says_so(self, two_months, capsys):
        # Without this line an unswept month would print its `0/0` and nothing else.
        lines = _output(capsys, ["2025-04"])
        assert ("grants/windows of the month swept/2025-04:"
                " no swept window; these are not zeros, the data has not been looked at") in lines
        assert ("contracts/summary completeness/2025-04:"
                " no window with a summary; these are not zeros, the data has not been looked at") in lines

    def test_consecutive_months_without_data_are_one_line(self, two_months, capsys):
        lines = _output(capsys, ["2025-03", "2025-05"])
        assert ("grants/windows of the month swept/2025-03..2025-05 (3 months):"
                " no swept window; these are not zeros, the data has not been looked at") in lines

    def test_a_month_with_data_in_both_ledgers_has_no_gap_lines(self, two_months, capsys):
        # January has a swept window and a day with a summary.
        lines = _output(capsys, ["2025-01"])
        assert not [line for line in lines if coverage.NOT_CHECKED in line]


class TestStoredFigures:
    """`saved` without a period reads `mv_coverage`. The seed comes after migrating, so without `recompute`
    it holds the rows of an empty database."""

    @pytest.fixture
    def recomputed(self, two_months):
        recompute(two_months)
        return two_months

    @staticmethod
    def _add_january_grant_without_nif(conn) -> None:
        _seed_grants(conn, [_grant(
            2, grant_date="2025-01-20", registration_date="2025-03-05", beneficiary_nif=None)])
        conn.commit()

    @staticmethod
    def _unattributed(rows) -> tuple[int, int]:
        (pair,) = [(row[3], row[4]) for row in rows if row[1] == "unattributed grants"]
        return pair

    def test_read_stored_coverage_gives_the_same_as_live(self, recomputed):
        stored = coverage.read_coverage(recomputed, saved=True)
        live = coverage.read_coverage(recomputed)
        assert stored == live
        assert self._unattributed(live) == (1, 2)

    def test_without_saved_it_does_not_read_the_stored_view(self, recomputed):
        before = coverage.read_coverage(recomputed, saved=True)
        self._add_january_grant_without_nif(recomputed)
        assert self._unattributed(coverage.read_coverage(recomputed)) == (2, 3)
        assert coverage.read_coverage(recomputed, saved=True) == before

    def test_read_coverage_with_a_period_reads_live_even_if_stored_is_requested(self, recomputed):
        self._add_january_grant_without_nif(recomputed)
        january = coverage.read_period(["2025-01"])
        rows = coverage.read_coverage(recomputed, january, saved=True)
        assert rows == coverage.read_coverage(recomputed, january)
        assert self._unattributed(rows) == (2, 2)

    def test_the_stored_one_does_not_read_the_live_view(self, recomputed):
        before = coverage.read_coverage(recomputed)
        recomputed.execute(sql.SQL("ALTER VIEW v_coverage RENAME TO renamed_v_coverage"))
        recomputed.commit()
        assert coverage.read_coverage(recomputed, saved=True) == before

    def test_without_the_stored_view_it_names_it(self, recomputed):
        remove(recomputed)
        with pytest.raises(migrations.IncompleteSchema,
                           match="mv_coverage"):
            coverage.read_coverage(recomputed, saved=True)
        # Live reads do not need the stored view.
        assert self._unattributed(coverage.read_coverage(recomputed)) == (1, 2)
        january = coverage.read_period(["2025-01"])
        assert self._unattributed(
            coverage.read_coverage(recomputed, january, saved=True)) == (1, 1)
