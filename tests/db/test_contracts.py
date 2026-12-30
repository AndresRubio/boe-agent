"""The contract store: append-only, and the unchanged path writes nothing."""

from __future__ import annotations

import glob
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from boe_agent.db import contracts
from boe_agent.db.connection import connect_db
from boe_agent.parsing import notices
from boe_agent.parsing.notices import Contract, QuarantinedContract
from tests.support.connections import database_dsn

pytestmark = pytest.mark.db


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _contract(**changes) -> Contract:
    base = Contract(
        document_id="BOE-B-2025-8960",
        lot=None,
        awardee_raw="Suministros Fabricados Uno, S.A.",
        awardee_nif="A08435356",
        award_amount=Decimal("4526.60"),
        buyer_nif="Q2826000H",
        buyer_raw="Agencia Estatal de Administración Tributaria",
        buyer_nuts="ES300",
        department_code="E05108",
        department_raw="MINISTERIO DE HACIENDA",
        procedure_code="1",
        procedure_raw="Abierto",
        contract_type_code="1",
        contract_type_raw="Suministros",
        cpv_codes=("33600000", "33100000"),
        cpv_raw=(
            "33600000 Productos farmacéuticos\n"
            "33100000 Equipamiento médico"
        ),
        is_sme=True,
        row_hash="c" * 64,
    )
    return base._replace(**changes)


def _fixture_notice(identifier: str) -> str:
    path = Path(__file__).parents[1] / "fixtures" / "boe" / "notices" / f"{identifier}.xml"
    return path.read_text(encoding="utf-8")


def _now(conn):
    """The database clock, which sets `fetched_at` and `valid_from`. The container can
    drift from the host."""
    return conn.execute("SELECT clock_timestamp()").fetchone()[0]


def _save(conn, *, fetched_at=None, **changes) -> str:
    """`fetched_at` defaults to now, bytes seen after every stored version, which is what
    "the contract changed" means in tests that are not about reparsing."""
    return contracts.save_contract(
        conn, _contract(**changes), source_url="https://www.boe.es/x",
        fetched_at=_now(conn) if fetched_at is None else fetched_at,
    )


#: The notice these tests quarantine. The grain of `contract_quarantine` holds both values.
QUARANTINE_DOCUMENT = "BOE-B-2025-9999"
QUARANTINE_WINDOW = "2025-03-12"


def _anchor(
    conn,
    *,
    document_id: str = QUARANTINE_DOCUMENT,
    day_window: str = QUARANTINE_WINDOW,
    source: str = "boe",
    endpoint: str = "notice",
) -> datetime:
    """Writes the L0 document a quarantine points at (`contract_quarantine_l0_documents_fk`)
    and returns its `fetched_at`."""
    fetched_at = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_documents (source, endpoint, day_window,"
            " document_id, fetched_at, content, content_hash, source_url,"
            " parser_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (source, endpoint, day_window, document_id, fetched_at,
             "<x/>", "a" * 64, "https://www.boe.es/x", "boe_l0/1"),
        )
    conn.commit()
    return fetched_at


def _quarantine(conn, fetched_at, *, detail: str = "has no value") -> str:
    """Quarantines the anchored notice on that observation and returns the outcome."""
    return contracts.put_in_quarantine(
        conn,
        QuarantinedContract(QUARANTINE_DOCUMENT, "no_amount", detail, None),
        source="boe", endpoint="notice", day_window=QUARANTINE_WINDOW,
        fetched_at=fetched_at,
    )


class _CursorWithAnIntruder:
    """A cursor that lets another connection run once, right after the shortcut `SELECT`
    of `put_in_quarantine`. With two real threads the race would depend on the scheduler."""

    def __init__(self, cur, intruder):
        self._cur = cur
        self._intruder = intruder

    def execute(self, query, parameters=None):
        result = self._cur.execute(query, parameters)
        if query.lstrip().startswith("SELECT 1 FROM contract_quarantine"):
            self._intruder()
        return result

    def __getattr__(self, name):
        return getattr(self._cur, name)

    def __enter__(self):
        self._cur.__enter__()
        return self

    def __exit__(self, *raised):
        return self._cur.__exit__(*raised)


class _ConnectionWithAnIntruder:
    """The same connection with `cursor()` wrapped."""

    def __init__(self, conn, intruder):
        self._conn = conn
        self._pending = [intruder]

    def cursor(self):
        return _CursorWithAnIntruder(self._conn.cursor(), self._once)

    def _once(self):
        if self._pending:
            self._pending.pop()()

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _last_id(conn) -> int | None:
    """The last id of the `contract_quarantine` sequence, or `None`. A row inserted and
    rolled back leaves no trace in `count(*)` and does here."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pg_sequence_last_value("
            " pg_get_serial_sequence('contract_quarantine', 'id'))"
        )
        return cur.fetchone()[0]


class TestSave:
    def test_it_comes_back_with_what_was_saved(self, conn):
        _save(conn)
        assert contracts.current_rows(conn, "BOE-B-2025-8960") == [
            ("BOE-B-2025-8960", None, "Suministros Fabricados Uno, S.A.",
             "A08435356", Decimal("4526.60"))
        ]


class TestProvenance:
    def test_the_row_keeps_the_parser_version_that_produced_it(self, conn):
        _save(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT parser_version, source_url FROM contracts")
            assert cur.fetchone() == (notices.PARSER_VERSION, "https://www.boe.es/x")


class TestRerun:
    def test_the_same_contract_writes_nothing(self, conn):
        _save(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT ingested_at FROM contracts")
            before = cur.fetchone()[0]
        assert _save(conn) == "unchanged"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(ingested_at) FROM contracts")
            assert cur.fetchone() == (1, before)

    def test_a_changed_contract_closes_the_old_one_and_keeps_it(self, conn):
        _save(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM contracts")
            columns = [d.name for d in cur.description]
            before = dict(zip(columns, cur.fetchone(), strict=True))
        assert _save(conn, award_amount=Decimal("5000.00"),
                     row_hash="d" * 64) == "modified"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts")
            assert cur.fetchone()[0] == 2
            cur.execute("SELECT * FROM contracts WHERE valid_to IS NOT NULL")
            closed = dict(zip(columns, cur.fetchone(), strict=True))
            # Closing sets `valid_to` and nothing else, so the whole row is compared.
            assert before["valid_to"] is None and closed["valid_to"] is not None
            assert {**closed, "valid_to": None} == before
            cur.execute(
                "SELECT award_amount FROM contracts WHERE valid_to IS NULL"
            )
            assert cur.fetchone()[0] == Decimal("5000.00")

    def test_the_null_lot_does_not_collide_with_itself(self, conn):
        # Two NULLs never collide in a UNIQUE: without the index's `coalesce` notices with
        # no lot, 27 of 30, would duplicate silently.
        _save(conn)
        _save(conn, award_amount=Decimal("1.00"), row_hash="e" * 64)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 1


def _snapshot_rows(conn) -> list[tuple]:
    """What any write would move in each version. Two equal snapshots mean no writes."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT version_id, xmin::text, valid_to, ingested_at FROM contracts"
            " ORDER BY version_id"
        )
        return cur.fetchall()


#: Two awardees of one lot, as a framework agreement publishes them.
ONE_OF_THE_LOT = dict(
    lot="1", awardee_nif="A47329180",
    awardee_raw="Suministros Fabricados Uno, S.A.", row_hash="c" * 64,
)
ANOTHER_OF_THE_LOT = dict(
    lot="1", awardee_nif="B46066361",
    awardee_raw="Servicios Fabricados Dos, S.L.", row_hash="d" * 64,
)


class TestSeveralAwardeesInOneLot:
    """The grain is `(document_id, lot, awardee key)`. Without the awardee, the second one
    of a lot would close the first."""

    def test_two_awardees_of_a_lot_are_two_new_ones(self, conn):
        assert [_save(conn, **ONE_OF_THE_LOT), _save(conn, **ANOTHER_OF_THE_LOT)] == [
            contracts.CONTRACT_NEW, contracts.CONTRACT_NEW,
        ]
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 2

    def test_saving_them_again_is_unchanged_and_writes_nothing(self, conn):
        _save(conn, **ONE_OF_THE_LOT)
        _save(conn, **ANOTHER_OF_THE_LOT)
        before = _snapshot_rows(conn)

        assert [_save(conn, **ONE_OF_THE_LOT), _save(conn, **ANOTHER_OF_THE_LOT)] == [
            contracts.CONTRACT_UNCHANGED, contracts.CONTRACT_UNCHANGED,
        ]
        assert _snapshot_rows(conn) == before

    def test_changing_one_does_not_close_the_other(self, conn):
        _save(conn, **ONE_OF_THE_LOT)
        _save(conn, **ANOTHER_OF_THE_LOT)

        assert _save(
            conn, **{**ONE_OF_THE_LOT, "award_amount": Decimal("5000.00"),
                     "row_hash": "e" * 64},
        ) == contracts.CONTRACT_MODIFIED

        with conn.cursor() as cur:
            cur.execute(
                "SELECT awardee_nif, award_amount FROM contracts"
                " WHERE valid_to IS NULL ORDER BY awardee_nif"
            )
            assert cur.fetchall() == [
                ("A47329180", Decimal("5000.00")), ("B46066361", Decimal("4526.60")),
            ]

    def test_the_same_nif_in_another_case_is_the_same_awardee(self, conn):
        # The key is `upper(nif)`: the source varies the case.
        _save(conn, **ONE_OF_THE_LOT)
        assert _save(
            conn, **{**ONE_OF_THE_LOT, "awardee_nif": "a47329180", "row_hash": "e" * 64},
        ) == contracts.CONTRACT_MODIFIED
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 1

    def test_current_ones_are_ordered_by_lot_and_key(self, conn):
        _save(conn, **ANOTHER_OF_THE_LOT)
        _save(conn, **ONE_OF_THE_LOT)
        assert [f[3] for f in contracts.current_rows(conn, "BOE-B-2025-8960")] == [
            "A47329180", "B46066361",
        ]


class TestDatabaseComputesTheKey:
    def test_keys_returns_lot_and_key_of_each_contract_in_order(self, conn):
        # The key is defined once, in SQL (`0029`); Python asks for it.
        assert contracts.keys(
            conn,
            [
                _contract(lot="1", awardee_nif="a08435356"),
                _contract(awardee_nif="****1234*", awardee_raw="Ana Pérez"),
                _contract(awardee_nif=None, awardee_raw="Luis Gómez"),
            ],
        ) == [("1", "A08435356"), (None, "Ana Pérez"), (None, "Luis Gómez")]


class TestCloseAbsent:
    """What a notice no longer carries is closed, lot by lot. `test_project_boe.py`
    drives it with real notices."""

    def test_with_nothing_to_close_it_writes_nothing(self, conn):
        _save(conn, **ONE_OF_THE_LOT)
        _save(conn, **ANOTHER_OF_THE_LOT)
        before = _snapshot_rows(conn)

        assert contracts.close_absent(
            conn, "BOE-B-2025-8960", [("1", "A47329180"), ("1", "B46066361")],
        ) == []
        assert _snapshot_rows(conn) == before

    def test_it_closes_the_absent_key_and_returns_it(self, conn):
        _save(conn, **ONE_OF_THE_LOT)
        _save(conn, **ANOTHER_OF_THE_LOT)

        assert contracts.close_absent(
            conn, "BOE-B-2025-8960", [("1", "A47329180")],
        ) == [("1", "B46066361")]
        with conn.cursor() as cur:
            # Closed, not deleted.
            cur.execute(
                "SELECT awardee_nif, valid_to IS NULL FROM contracts"
                " ORDER BY awardee_nif"
            )
            assert cur.fetchall() == [("A47329180", True), ("B46066361", False)]

    def test_a_rejected_lot_is_not_touched(self, conn):
        _save(conn, **ONE_OF_THE_LOT)
        _save(conn, **{**ANOTHER_OF_THE_LOT, "lot": "2"})

        assert contracts.close_absent(
            conn, "BOE-B-2025-8960", [], rejected_lots=["2"],
        ) == [("1", "A47329180")]
        with conn.cursor() as cur:
            cur.execute(
                "SELECT lot FROM contracts WHERE valid_to IS NULL ORDER BY lot"
            )
            assert cur.fetchall() == [("2",)]


#: Bytes observed long before any `valid_from` of these tests.
OBSERVED_BEFORE = datetime(2025, 1, 15, tzinfo=timezone.utc)

#: What parser `/3` produced, without the four fields of `<analysis>`.
NO_ANALYSIS = dict(
    procedure_code=None, procedure_raw=None,
    contract_type_code=None, contract_type_raw=None,
)


class TestParserChangeIsNotACorrection:
    """A new `PARSER_VERSION` must not read as "the BOE corrected this". `contracts` has
    no `content_hash`, so the L0 observation being projected tells the bytes apart."""

    def test_the_same_bytes_with_another_parser_are_reparsed(self, conn, monkeypatch):
        monkeypatch.setattr(notices, "PARSER_VERSION", "anuncios_l1/3")
        assert _save(conn, fetched_at=OBSERVED_BEFORE, **NO_ANALYSIS) == "new"
        monkeypatch.undo()

        outcome = _save(conn, fetched_at=OBSERVED_BEFORE, row_hash="d" * 64)

        assert outcome == contracts.CONTRACT_REPARSED
        # Append-only as `modified`: the old row is closed and kept.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT parser_version, valid_to IS NULL FROM contracts"
                " ORDER BY version_id"
            )
            assert cur.fetchall() == [
                ("anuncios_l1/3", False), (notices.PARSER_VERSION, True),
            ]

    def test_bytes_observed_later_are_modified_even_if_the_parser_changes(
        self, conn, monkeypatch
    ):
        # When both move, the correction wins, as in `versioned_grants`.
        monkeypatch.setattr(notices, "PARSER_VERSION", "anuncios_l1/3")
        _save(conn, fetched_at=OBSERVED_BEFORE, **NO_ANALYSIS)
        monkeypatch.undo()

        assert _save(conn, row_hash="d" * 64) == contracts.CONTRACT_MODIFIED

    def test_bytes_observed_at_the_current_rows_instant_are_the_same(
        self, conn, monkeypatch
    ):
        # The boundary: `fetched_at == valid_from` means those bytes were already there.
        monkeypatch.setattr(notices, "PARSER_VERSION", "anuncios_l1/3")
        _save(conn, fetched_at=OBSERVED_BEFORE, **NO_ANALYSIS)
        monkeypatch.undo()
        (valid_from,) = conn.execute("SELECT valid_from FROM contracts").fetchone()

        assert _save(conn, fetched_at=valid_from, row_hash="d" * 64) == (
            contracts.CONTRACT_REPARSED
        )

    @pytest.mark.parametrize(
        "fetched_at", [datetime(2025, 1, 15), None], ids=["naive", "none"]
    )
    def test_a_fetched_at_without_timezone_is_refused_before_writing(self, conn, fetched_at):
        # Comparing a naive `datetime` or `None` with `valid_from` raises `TypeError`,
        # which must not happen after the new version is committed.
        _save(conn)

        with pytest.raises(ValueError, match="fetched_at"):
            contracts.save_contract(
                conn, _contract(row_hash="d" * 64),
                source_url="https://www.boe.es/x", fetched_at=fetched_at,
            )

        with conn.cursor() as cur:
            cur.execute("SELECT row_hash, valid_to IS NULL FROM contracts")
            assert cur.fetchall() == [("c" * 64, True)]


class TestWhatTheSourceCanBreak:
    def test_a_negative_amount_is_IncoherentContract(self, conn):
        # The parser yields no negatives and `Contract` does not validate, so this exercises
        # `contracts_amount_not_negative`.
        with pytest.raises(contracts.InconsistentContract):
            _save(conn, award_amount=Decimal("-1"))

    def test_and_the_connection_stays_usable_afterwards(self, conn):
        # Without the rollback everything after would fail with `InFailedSqlTransaction`.
        with pytest.raises(contracts.InconsistentContract):
            _save(conn, award_amount=Decimal("-1"))
        assert _save(conn) == "new"

    def test_an_amount_of_zero_is_saved(self, conn):
        # The BOE publishes awards of 0.00 euros (framework agreements, concessions).
        assert _save(conn, award_amount=Decimal("0.00")) == "new"
        with conn.cursor() as cur:
            cur.execute("SELECT award_amount FROM contracts")
            assert cur.fetchall() == [(Decimal("0.00"),)]

    def test_a_broken_hash_is_NOT_IncoherentContract(self, conn):
        # Our fault, so it propagates raw past the driver's `except IngestError`.
        with pytest.raises(psycopg.errors.CheckViolation):
            _save(conn, row_hash="not-a-sha256")


class TestQuarantine:
    def test_what_was_not_understood_is_recorded(self, conn):
        fetched_at = _anchor(conn)
        contracts.put_in_quarantine(
            conn,
            QuarantinedContract("BOE-B-2025-9999", "no_amount", "has no value", None),
            source="boe", endpoint="notice", day_window="2025-03-12",
            fetched_at=fetched_at,
        )
        assert contracts.quarantine_pending(conn, "2025-03-12") == [
            ("BOE-B-2025-9999", "no_amount", "has no value")
        ]

    def test_it_keeps_what_could_be_read(self, conn):
        fetched_at = _anchor(conn)
        contracts.put_in_quarantine(
            conn,
            QuarantinedContract(
                "BOE-B-2025-9999", "no_amount", "x", {"awardees": 2}
            ),
            source="boe", endpoint="notice", day_window="2025-03-12",
            fetched_at=fetched_at,
        )
        with conn.cursor() as cur:
            cur.execute("SELECT partial FROM contract_quarantine")
            assert cur.fetchone()[0] == {"awardees": 2}

    def test_an_unknown_invariant_is_refused(self, conn):
        # A closed set: a new invariant has to go through a migration.
        with pytest.raises(psycopg.errors.CheckViolation):
            contracts.put_in_quarantine(
                conn,
                QuarantinedContract("BOE-B-2025-9999", "made_up", "x", None),
                source="boe", endpoint="notice", day_window="2025-03-12",
                fetched_at=datetime.now(timezone.utc),
            )

    def test_reprojecting_the_same_broken_notice_does_not_record_it_twice(self, conn):
        """`contract_quarantine_grain` decides it, not the shortcut `SELECT`."""
        fetched_at = _anchor(conn)

        first = _quarantine(conn, fetched_at)
        second = _quarantine(conn, fetched_at)

        assert (first, second) == (
            contracts.QUARANTINE_NEW, contracts.QUARANTINE_REPLAY
        )
        assert len(contracts.quarantine_pending(conn, QUARANTINE_WINDOW)) == 1

    def test_the_replay_spends_not_one_sequence_value(self, conn):
        """No row and no burnt `id`: a stable day with chronic quarantines is reprojected daily."""
        fetched_at = _anchor(conn)
        _quarantine(conn, fetched_at)
        before = _last_id(conn)

        _quarantine(conn, fetched_at)

        assert _last_id(conn) == before

    def test_another_parser_version_on_same_notice_leaves_its_own_record(
        self, conn, monkeypatch
    ):
        """A rejection by another parser version is a different fact, and this book keeps it."""
        fetched_at = _anchor(conn)
        _quarantine(conn, fetched_at)

        # Derived from the current one, so a version bump cannot make them equal.
        monkeypatch.setattr(notices, "PARSER_VERSION", f"{notices.PARSER_VERSION}-next")
        assert _quarantine(conn, fetched_at) == contracts.QUARANTINE_NEW

        # Two pending rows, both kept...
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM contract_quarantine WHERE resolved_at IS NULL"
            )
            assert cur.fetchone()[0] == 2
        # ...but the report names notices, and this is one.
        assert len(contracts.quarantine_pending(conn, QUARANTINE_WINDOW)) == 1


class TestNoticeThatIsFixedAndBreaksAgain:
    """`contract_quarantine_grain` leaves out `resolved_at`, so a new break on a resolved
    grain hits the old row and reopens it. It happens because
    `mark_quarantine_resolved` closes by `(day_window, document_id)`, coarser than the grain."""

    def test_it_returns_to_pending_instead_of_vanishing_from_report(
        self, conn
    ):
        """An `ON CONFLICT DO NOTHING` would drop from the report a notice that is broken."""
        fetched_at = _anchor(conn)
        _quarantine(conn, fetched_at)
        contracts.mark_quarantine_resolved(
            conn, day_window=QUARANTINE_WINDOW, document_id=QUARANTINE_DOCUMENT
        )
        assert contracts.quarantine_pending(conn, QUARANTINE_WINDOW) == []

        outcome = _quarantine(conn, fetched_at, detail="still has no value")

        assert outcome == contracts.QUARANTINE_REOPENED
        pending = contracts.quarantine_pending(conn, QUARANTINE_WINDOW)
        assert [row[0] for row in pending] == [QUARANTINE_DOCUMENT]
        assert pending[0][2].startswith("still has no value")

    def test_the_report_says_since_when_it_was_thought_fixed(self, conn):
        """`detail` dates the earlier resolution. `detected_at` keeps the first detection."""
        fetched_at = _anchor(conn)
        _quarantine(conn, fetched_at)
        contracts.mark_quarantine_resolved(
            conn, day_window=QUARANTINE_WINDOW, document_id=QUARANTINE_DOCUMENT
        )
        with conn.cursor() as cur:
            cur.execute("SELECT resolved_at FROM contract_quarantine")
            (resolved_at,) = cur.fetchone()

        _quarantine(conn, fetched_at)

        (detail,) = [
            row[2] for row in contracts.quarantine_pending(conn, QUARANTINE_WINDOW)
        ]
        assert "had been resolved" in detail
        assert str(resolved_at.year) in detail
        assert f"{resolved_at.month:02d}-{resolved_at.day:02d}" in detail

    def test_the_return_does_not_invent_a_second_record(self, conn):
        """Reopening is the opposite of duplicating, and `detected_at` stays."""
        fetched_at = _anchor(conn)
        _quarantine(conn, fetched_at)
        with conn.cursor() as cur:
            cur.execute("SELECT detected_at FROM contract_quarantine")
            (detected_at,) = cur.fetchone()
        contracts.mark_quarantine_resolved(
            conn, day_window=QUARANTINE_WINDOW, document_id=QUARANTINE_DOCUMENT
        )

        _quarantine(conn, fetched_at)

        with conn.cursor() as cur:
            cur.execute("SELECT count(*), min(detected_at) FROM contract_quarantine")
            assert cur.fetchone() == (1, detected_at)

    def test_if_another_process_gets_ahead_its_record_is_not_overwritten(
        self, conn, container_dsn
    ):
        """The race the shortcut `SELECT` cannot close. Without `WHERE resolved_at IS NOT NULL`
        on the `DO UPDATE`, it would append a NULL `resolved_at` to a pending row and fail
        with `NotNullViolation`."""
        fetched_at = _anchor(conn)
        intruder = connect_db(database_dsn(container_dsn, conn.info.dbname))
        try:
            outcome = contracts.put_in_quarantine(
                _ConnectionWithAnIntruder(
                    conn, lambda: _quarantine(intruder, fetched_at, detail="the intruder")
                ),
                QuarantinedContract(QUARANTINE_DOCUMENT, "no_amount", "the late one", None),
                source="boe", endpoint="notice", day_window=QUARANTINE_WINDOW,
                fetched_at=fetched_at,
            )
        finally:
            intruder.close()

        assert outcome == contracts.QUARANTINE_REPLAY
        assert contracts.quarantine_pending(conn, QUARANTINE_WINDOW) == [
            (QUARANTINE_DOCUMENT, "no_amount", "the intruder")
        ]

    def test_ten_cycles_do_not_leave_ten_notes_stuck_together(self, conn):
        """`detail` is rebuilt from today's, so the note does not pile up."""
        fetched_at = _anchor(conn)
        for _ in range(10):
            _quarantine(conn, fetched_at)
            contracts.mark_quarantine_resolved(
                conn, day_window=QUARANTINE_WINDOW, document_id=QUARANTINE_DOCUMENT
            )
        _quarantine(conn, fetched_at)

        (detail,) = [
            row[2] for row in contracts.quarantine_pending(conn, QUARANTINE_WINDOW)
        ]
        assert detail.count("had been resolved") == 1


class TestBuyerReachesL1:
    """The five buyer columns travel as they are, and their absence is legitimate."""

    def test_the_five_columns_keep_what_the_parser_extracted(self, conn):
        _save(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT buyer_nif, buyer_raw, buyer_nuts,"
                " department_code, department_raw FROM contracts"
            )
            assert cur.fetchone() == (
                "Q2826000H", "Agencia Estatal de Administración Tributaria",
                "ES300", "E05108", "MINISTERIO DE HACIENDA",
            )

    def test_a_contract_without_buyer_is_saved_anyway(self, conn):
        # `buyer_nif` is nullable: nothing is dropped silently.
        _save(
            conn, buyer_nif=None, buyer_raw=None, buyer_nuts=None,
            department_code=None, department_raw=None,
        )
        with conn.cursor() as cur:
            cur.execute(
                "SELECT buyer_nif, buyer_raw, buyer_nuts,"
                " department_code, department_raw FROM contracts"
            )
            assert cur.fetchone() == (None, None, None, None, None)


class TestProcedureReachesL1:
    """Procedure and contract type travel as they are; absent is `NULL`."""

    def _four(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT procedure_code, procedure_raw,"
                " contract_type_code, contract_type_raw FROM contracts"
            )
            return cur.fetchone()

    def test_the_four_columns_keep_what_the_parser_extracted(self, conn):
        _save(conn)
        assert self._four(conn) == ("1", "Abierto", "1", "Suministros")

    def test_a_notice_without_procedure_is_saved_with_nulls(self, conn):
        _save(conn, procedure_code=None, procedure_raw=None)
        assert self._four(conn) == (None, None, "1", "Suministros")


class TestCpvAndSmeReachL1:
    """CPV and `is_sme` travel as they are; absent is `NULL`, and rows of parser `/6`
    become `reparsed`, which is not a correction by the BOE."""

    def _three(self, conn):
        with conn.cursor() as cur:
            cur.execute("SELECT cpv_codes, cpv_raw, is_sme FROM contracts")
            return cur.fetchall()

    def test_the_three_columns_keep_what_the_parser_extracted(self, conn):
        _save(conn)
        assert self._three(conn) == [(
            ["33600000", "33100000"],
            "33600000 Productos farmacéuticos\n33100000 Equipamiento médico",
            True,
        )]

    def test_a_notice_that_says_nothing_is_saved_with_nulls(self, conn):
        _save(conn, cpv_codes=None, cpv_raw=None, is_sme=None)
        assert self._three(conn) == [(None, None, None)]

    def test_reprojecting_the_same_notice_writes_nothing(self, conn):
        # The real parser on the same bytes, as every pass of `project_boe` does.
        text = _fixture_notice("BOE-B-2025-8960")
        (first,) = notices.parse(text, "BOE-B-2025-8960")
        assert first.is_sme is True and first.cpv_codes == ("90000000",)
        assert contracts.save_contract(
            conn, first, source_url="https://www.boe.es/x", fetched_at=OBSERVED_BEFORE,
        ) == contracts.CONTRACT_NEW
        (ingested_at,) = conn.execute("SELECT ingested_at FROM contracts").fetchone()
        conn.rollback()

        (second,) = notices.parse(text, "BOE-B-2025-8960")
        assert contracts.save_contract(
            conn, second, source_url="https://www.boe.es/x", fetched_at=OBSERVED_BEFORE,
        ) == contracts.CONTRACT_UNCHANGED
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(ingested_at) FROM contracts")
            assert cur.fetchone() == (1, ingested_at)

    def test_a_row_from_l1_6_reprojected_by_l1_7_is_reparsed(self, conn, monkeypatch):
        # A `/6` row: the three columns `NULL` and a `row_hash` over the first 14 fields.
        text = _fixture_notice("BOE-B-2025-8960")
        (present,) = notices.parse(text, "BOE-B-2025-8960")
        from_l1_6 = present._replace(
            cpv_codes=None, cpv_raw=None, is_sme=None,
            row_hash=notices._row_hash(tuple(present)[:14]),
        )
        monkeypatch.setattr(notices, "PARSER_VERSION", "anuncios_l1/6")
        assert contracts.save_contract(
            conn, from_l1_6, source_url="https://www.boe.es/x", fetched_at=OBSERVED_BEFORE,
        ) == contracts.CONTRACT_NEW
        monkeypatch.undo()

        assert contracts.save_contract(
            conn, present, source_url="https://www.boe.es/x", fetched_at=OBSERVED_BEFORE,
        ) == contracts.CONTRACT_REPARSED
        with conn.cursor() as cur:
            cur.execute(
                "SELECT parser_version, valid_to IS NULL, cpv_codes, is_sme"
                " FROM contracts ORDER BY version_id"
            )
            assert cur.fetchall() == [
                ("anuncios_l1/6", False, None, None),
                (notices.PARSER_VERSION, True, ["90000000"], True),
            ]

    def test_an_empty_cpv_raw_is_a_source_anomaly(self, conn):
        # An empty text is what the notice published: noted and skipped.
        with pytest.raises(contracts.InconsistentContract) as exc:
            _save(conn, cpv_raw="")
        assert exc.value.constraint_name == "contracts_cpv_raw_not_empty"

    @pytest.mark.parametrize(
        "changes, constraint_name",
        [
            ({"cpv_codes": ()}, "contracts_cpv_codes_not_empty"),
            ({"is_sme": False}, "contracts_is_sme_only_if"),
        ],
    )
    def test_empty_codes_or_a_false_are_ours_and_propagate_raw(
        self, conn, changes, constraint_name
    ):
        # Neither is published: the parser derives both and never yields an empty tuple or
        # `False`, so one means the parser is broken and the pass must stop.
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _save(conn, **changes)
        assert not isinstance(exc.value, contracts.InconsistentContract)
        assert exc.value.diag.constraint_name == constraint_name


class TestWholeFixtureGetsIn:
    def test_the_70_contracts_of_the_fixture_are_saved(self, conn):
        """The real corpus against the real schema: a badly calibrated CHECK fails here.

        Each awardee of a lot is its own contract, so lots with several (35 in
        `BOE-B-2025-2696`, 3 in `-1075`, 2 in `-385`) all come in as new."""
        saved = 0
        for path in sorted(glob.glob("tests/fixtures/boe/notices/*.xml")):
            identifier = path.split("/")[-1][:-4]
            text = open(path, encoding="utf-8").read()
            try:
                output = notices.parse(text, identifier)
            except notices.NotAFormalization:
                continue
            assert not isinstance(output, QuarantinedContract), identifier
            for contract in output:
                assert contracts.save_contract(
                    conn, contract, source_url="https://www.boe.es/x",
                    fetched_at=datetime(2025, 3, 12, tzinfo=timezone.utc),
                ) == "new"
                saved += 1
        # 30 of the first capture + 35 + 3 + 2, all current.
        assert saved == 70
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 70
            # The `code=""` of three notices arrives as NULL; the 35 of 2696 carry
            # no procedure.
            cur.execute(
                "SELECT procedure_code, count(*) FROM contracts"
                " GROUP BY 1 ORDER BY 1"
            )
            assert cur.fetchall() == [("1", 29), ("3", 3), (None, 38)]


class TestOpenCauses:
    def test_open_causes_group_by_invariant_and_not_by_detail(self, conn):
        t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
        since = datetime(2026, 6, 1, tzinfo=timezone.utc)
        t1 = datetime(2026, 7, 1, tzinfo=timezone.utc)
        day = timedelta(days=1)
        rows = [
            # One cause with two details (one with a made-up NIF) counts once, and is new.
            ("no_amount", "has no value", t1, None),
            ("no_amount", "awardee A00000000 without an amount", t1 + day, None),
            # Seen, resolved and back: not new.
            ("no_awardees", "no awardees", t0, t0 + day),
            ("no_awardees", "no awardees", t1, None),
            # No open rows: not listed.
            ("unreadable_xml", "cannot be read", t0, t0 + day),
        ]
        for n, (invariant, detail, detected, resolved) in enumerate(rows):
            document_id = f"BOE-B-2025-{9001 + n}"
            fetched_at = _anchor(conn, document_id=document_id)
            conn.execute(
                "INSERT INTO contract_quarantine (source, endpoint, day_window, "
                "document_id, fetched_at, invariant, detail, parser_version, "
                "detected_at, resolved_at) "
                "VALUES ('boe', 'notice', %s, %s, %s, %s, %s, 'test/1', %s, %s)",
                (QUARANTINE_WINDOW, document_id, fetched_at, invariant, detail,
                 detected, resolved),
            )
        conn.commit()

        assert contracts.open_causes(conn, since=since) == [
            contracts.OpenCause("no_amount", 2, t1, True),
            contracts.OpenCause("no_awardees", 1, t0, False),
        ]
