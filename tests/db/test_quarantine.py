"""The BDNS quarantine store (`boe_agent.db.quarantine`) on a real Postgres."""

from datetime import datetime, timedelta, timezone

import pytest

from boe_agent.db import quarantine
from boe_agent.db.versioned_grants import InconsistentRow
from boe_agent.db.quarantine import (
    QUARANTINE_INSERTED,
    QUARANTINE_REOPENED,
    QUARANTINE_REPLAY,
    OpenCause,
    open_causes,
    quarantine_pending,
    mark_resolved,
)
from boe_agent.domain import mask
from boe_agent.parsing.grants import PARSER_VERSION

from tests.support.l1_store import FETCHED_AT, OTHER_WINDOW, DAY_WINDOW, quarantine_record, insert_l0_page
from tests.support.sql_spy import SQLSpy


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


@pytest.mark.db
class TestQuarantineWithTextTheTableRejects:
    """The quarantine row is the last record of a rejected grant, so dirty text is redacted, not refused."""

    DIRTY_DETAIL = "instrumento='ODD * SUBSIDY THAT DOES NOT MATCH'"

    def test_a_detail_with_an_asterisk_is_redacted_and_the_row_is_written(self, conn):
        insert_l0_page(conn)

        assert quarantine_record(conn, detail=self.DIRTY_DETAIL) == QUARANTINE_INSERTED
        conn.commit()

        (row,) = quarantine_pending(conn)
        assert "*" not in row.detail
        assert "SUBSIDY" not in row.detail
        assert "redacted" in row.detail
        # It points to L0, where the original text still is.
        assert "L0" in row.detail
        assert DAY_WINDOW in row.detail

    @pytest.mark.parametrize(
        "partial",
        [
            pytest.param({"instrumento": "ODD * SUBSIDY"}, id="asterisk"),
            pytest.param({"instrumento": "A\x00B"}, id="nul"),
            pytest.param({"a": {"b": ["X\x00Y"]}}, id="nested nul"),
            pytest.param({"a": {"b": ["X * Y"]}}, id="nested asterisk"),
            pytest.param({"instru*mento": "clean"}, id="dirty key"),
        ],
    )
    def test_a_dirty_partial_is_redacted_to_null(self, conn, partial):
        """`dirty_text` walks the structure: `json.dumps` escapes a NUL and would hide it from the check."""
        insert_l0_page(conn)

        assert quarantine_record(conn, partial=partial) == QUARANTINE_INSERTED
        conn.commit()

        (row,) = quarantine_pending(conn)
        assert row.partial is None
        assert "redacted" in row.detail

    def test_a_nul_in_the_detail_is_also_redacted(self, conn):
        insert_l0_page(conn)

        assert quarantine_record(conn, detail="instrumento='A\x00B'") == QUARANTINE_INSERTED
        conn.commit()

        (row,) = quarantine_pending(conn)
        assert "\x00" not in row.detail
        assert "redacted" in row.detail

    def test_a_clean_detail_is_not_touched(self, conn):
        insert_l0_page(conn)
        clean = "instrumento='ODD SUBSIDY THAT DOES NOT MATCH'"

        quarantine_record(conn, detail=clean)
        conn.commit()

        (row,) = quarantine_pending(conn)
        assert row.detail == clean

    def test_a_clean_partial_is_not_touched(self, conn):
        insert_l0_page(conn)

        quarantine_record(conn, partial={"instrumento": "ODD SUBSIDY"})
        conn.commit()

        (row,) = quarantine_pending(conn)
        assert row.partial == {"instrumento": "ODD SUBSIDY"}


@pytest.mark.db
class TestQuarantine:
    def test_the_first_time_inserts(self, conn):
        insert_l0_page(conn)

        assert quarantine_record(conn) == QUARANTINE_INSERTED
        conn.commit()

        pending = quarantine_pending(conn)
        assert len(pending) == 1
        assert pending[0].invariant == "unknown_instrument"
        assert pending[0].origin_id == 156987168
        assert pending[0].resolved_at is None

    def test_reprojecting_with_the_same_parser_does_not_duplicate(self, conn):
        insert_l0_page(conn)
        quarantine_record(conn)
        conn.commit()

        assert (
            quarantine_record(conn, detail="another detail, same observation")
            == QUARANTINE_REPLAY
        )
        conn.commit()

        assert len(quarantine_pending(conn)) == 1

    def test_with_another_parser_it_adds_a_row(self, conn):
        insert_l0_page(conn)
        quarantine_record(conn, parser_version="grants_l1/1")
        conn.commit()

        assert quarantine_record(conn, parser_version="grants_l1/2") == QUARANTINE_INSERTED
        conn.commit()

        assert len(quarantine_pending(conn)) == 2

    def test_it_filters_by_window(self, conn):
        insert_l0_page(conn)
        quarantine_record(conn)
        conn.commit()

        assert len(quarantine_pending(conn, day_window=DAY_WINDOW)) == 1
        assert quarantine_pending(conn, day_window=OTHER_WINDOW) == []

    def test_without_its_l0_page_it_is_an_incoherent_row(self, conn):
        with pytest.raises(InconsistentRow) as excinfo:
            quarantine_record(conn)
        conn.rollback()

        assert "quarantine_l0_pages_fk" in str(excinfo.value)

    def test_an_invariant_outside_the_closed_set_is_an_incoherent_row(
        self, conn
    ):
        insert_l0_page(conn)
        with pytest.raises(InconsistentRow) as excinfo:
            quarantine_record(conn, invariant="natural_person")
        conn.rollback()

        assert "quarantine_invariant_valid" in str(excinfo.value)


@pytest.mark.db
class TestAResolvedRowThatBreaksAgain:
    """`quarantine_grain` leaves `resolved_at` out, so a new break collides with the resolved row. The row
    is reopened."""

    def test_the_row_is_reopened_and_the_outcome_says_so(self, conn):
        insert_l0_page(conn)
        assert quarantine_record(conn) == QUARANTINE_INSERTED
        (row,) = quarantine_pending(conn)
        mark_resolved(conn, quarantine_id=row.id)
        conn.commit()
        assert quarantine_pending(conn) == []

        assert quarantine_record(conn, detail="broken again") == QUARANTINE_REOPENED
        conn.commit()

        pending = quarantine_pending(conn)
        assert len(pending) == 1
        assert pending[0].id == row.id, "the same row: the grain allows no other"
        assert pending[0].detail.startswith("broken again")

    def test_the_detail_keeps_when_it_was_resolved(self, conn):
        insert_l0_page(conn)
        quarantine_record(conn)
        (row,) = quarantine_pending(conn)
        mark_resolved(conn, quarantine_id=row.id)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT resolved_at FROM quarantine WHERE id = %s", (row.id,))
            (resolved_at,) = cur.fetchone()

        quarantine_record(conn, detail="broken again")
        conn.commit()

        (reopened,) = quarantine_pending(conn)
        assert "reopened" in reopened.detail
        assert str(resolved_at.year) in reopened.detail
        assert str(resolved_at.day) in reopened.detail
        # `detected_at` does not move: it is still one row.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT detected_at FROM quarantine WHERE id = %s", (row.id,)
            )
            (detected_at,) = cur.fetchone()
        assert detected_at <= resolved_at

    def test_reopening_twice_does_not_pile_up_notes_in_the_detail(self, conn):
        """The note hangs from today's detail, or the text would grow without end."""
        insert_l0_page(conn)
        quarantine_record(conn)
        (row,) = quarantine_pending(conn)
        for _ in range(2):
            mark_resolved(conn, quarantine_id=row.id)
            conn.commit()
            quarantine_record(conn, detail="broken again")
            conn.commit()

        (reopened,) = quarantine_pending(conn)
        assert reopened.detail.count("reopened") == 1

    def test_a_replay_over_a_pending_row_writes_nothing(self, conn, monkeypatch):
        """Not even a value of the sequence."""
        insert_l0_page(conn)
        quarantine_record(conn)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT last_value FROM quarantine_id_seq")
            (before,) = cur.fetchone()

        spy = SQLSpy(monkeypatch)
        quarantine_record(conn)
        conn.commit()

        assert spy.writes() == []
        with conn.cursor() as cur:
            cur.execute("SELECT last_value FROM quarantine_id_seq")
            (after,) = cur.fetchone()
        assert after == before


@pytest.mark.db
class TestMarkResolved:
    def test_it_marks_the_row_and_it_stops_being_pending(self, conn):
        insert_l0_page(conn)
        quarantine_record(conn)
        conn.commit()
        (row,) = quarantine_pending(conn)

        mark_resolved(conn, quarantine_id=row.id)
        conn.commit()

        assert quarantine_pending(conn) == []
        with conn.cursor() as cur:
            cur.execute(
                "SELECT resolved_at, detected_at FROM quarantine WHERE id = %s",
                (row.id,),
            )
            resolved_at, detected_at = cur.fetchone()
        assert resolved_at is not None
        assert resolved_at >= detected_at

    def test_marking_it_again_does_not_move_the_mark(self, conn):
        """When it was resolved is not rewritten."""
        insert_l0_page(conn)
        quarantine_record(conn)
        conn.commit()
        (row,) = quarantine_pending(conn)
        mark_resolved(conn, quarantine_id=row.id)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT resolved_at FROM quarantine WHERE id = %s", (row.id,))
            (before,) = cur.fetchone()

        mark_resolved(conn, quarantine_id=row.id)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT resolved_at FROM quarantine WHERE id = %s", (row.id,))
            (after,) = cur.fetchone()
        assert after == before

    def test_an_id_that_does_not_exist_is_a_usage_error(self, conn):
        with pytest.raises(ValueError):
            mark_resolved(conn, quarantine_id=424242)
        conn.rollback()


@pytest.mark.db
class TestMarkReplaced:
    """A row that a later projection judged again is closed, but not as admitted: the note on `detail`
    tells them apart."""

    def _one_pending(self, conn):
        insert_l0_page(conn)
        quarantine_record(conn)
        conn.commit()
        (row,) = quarantine_pending(conn)
        return row

    def _read(self, conn, quarantine_id: int):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT resolved_at, detected_at, detail FROM quarantine WHERE id = %s",
                (quarantine_id,),
            )
            return cur.fetchone()

    def test_it_closes_the_row_and_attaches_the_note(self, conn):
        row = self._one_pending(conn)

        quarantine.mark_replaced(conn, quarantine_id=row.id)
        conn.commit()

        assert quarantine_pending(conn) == []
        resolved_at, detected_at, detail = self._read(conn, row.id)
        assert resolved_at is not None and resolved_at >= detected_at
        # The old detail stays whole, with the note after it.
        assert detail == row.detail + quarantine.REPLACED_NOTE

    def test_the_note_says_it_was_not_admitted_and_the_table_accepts_it(self):
        # `quarantine_detail_not_masked` refuses a `*` and `text` holds no NUL: with either one, closing the
        # row would bring down the whole window.
        note = quarantine.REPLACED_NOTE
        assert mask.MASK_PATTERN not in note
        assert "\x00" not in note
        assert "replaced" in note and "not admitted" in note

    def test_an_already_resolved_row_is_not_touched(self, conn, monkeypatch):
        """An admitted row does not become replaced."""
        row = self._one_pending(conn)
        mark_resolved(conn, quarantine_id=row.id)
        conn.commit()
        before = self._read(conn, row.id)

        spy = SQLSpy(monkeypatch)
        quarantine.mark_replaced(conn, quarantine_id=row.id)
        conn.commit()

        assert spy.writes() == []
        assert self._read(conn, row.id) == before

    def test_an_id_that_does_not_exist_is_a_usage_error(self, conn):
        with pytest.raises(ValueError):
            quarantine.mark_replaced(conn, quarantine_id=424242)
        conn.rollback()

    def test_without_a_transaction_it_does_not_write(self, conn):
        row = self._one_pending(conn)
        conn.rollback()  # the read above left a transaction open
        conn.autocommit = True
        try:
            with pytest.raises(ValueError):
                quarantine.mark_replaced(conn, quarantine_id=row.id)
        finally:
            conn.autocommit = False
        assert [f.id for f in quarantine_pending(conn)] == [row.id]


@pytest.mark.db
class TestQuarantineIntegersThatDoNotFit:
    """The integer columns of `quarantine`, coordinates and `origin_id` being treated differently."""

    @pytest.mark.parametrize("field_name", ["page_size", "page", "position"])
    def test_a_coordinate_that_does_not_fit_is_our_bug(self, conn, field_name):
        """They come from an L0 page, where they are already `integer`."""
        insert_l0_page(conn)
        with pytest.raises(InconsistentRow) as excinfo:
            quarantine_record(conn, **{field_name: 2**31})
        conn.rollback()

        assert field_name in str(excinfo.value)
        assert "a bug of ours" in str(excinfo.value)

    def test_a_source_id_that_does_not_fit_does_not_drop_the_row(self, conn):
        """Nothing lies behind a quarantine row, so it is written with `origin_id` NULL and the reason."""
        insert_l0_page(conn)

        assert quarantine_record(conn, origin_id=2**63) == QUARANTINE_INSERTED
        conn.commit()

        (row,) = quarantine_pending(conn)
        assert row.origin_id is None
        assert "origin_id left out" in row.detail
        assert "can still be read from L0" in row.detail

    def test_a_source_id_at_the_limit_is_written(self, conn):
        insert_l0_page(conn)

        assert quarantine_record(conn, origin_id=2**63 - 1) == QUARANTINE_INSERTED
        conn.commit()

        (row,) = quarantine_pending(conn)
        assert row.origin_id == 2**63 - 1

    def test_a_null_source_id_is_still_legitimate(self, conn):
        """`None` is what the parser gives when it could not read the `id`: no note."""
        insert_l0_page(conn)

        assert quarantine_record(conn, origin_id=None) == QUARANTINE_INSERTED
        conn.commit()

        (row,) = quarantine_pending(conn)
        assert row.origin_id is None
        assert "left out" not in row.detail


@pytest.mark.db
class TestOpenCauses:
    def test_a_cause_that_returns_is_not_new(self, conn):
        insert_l0_page(conn)
        t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
        since = datetime(2026, 6, 1, tzinfo=timezone.utc)
        t1 = datetime(2026, 7, 1, tzinfo=timezone.utc)
        day = timedelta(days=1)
        rows = [
            ("invalid_type", "beneficiario", t0, t0 + day),
            ("invalid_type", "beneficiario", t1, None),
            ("invalid_date", "importe", t1, None),
            ("invalid_date", "importe", t1 + timedelta(hours=1), None),
            ("invalid_type", "other", t0, t0 + day),
        ]
        for position, (invariant, detail, detected, resolved) in enumerate(rows):
            conn.execute(
                "INSERT INTO quarantine (source, endpoint, day_window, page_size, "
                "page, fetched_at, position, invariant, detail, parser_version, "
                "detected_at, resolved_at) "
                "VALUES ('bdns', 'concesiones/busqueda', %s, 200, 0, %s, %s, %s, %s, "
                "%s, %s, %s)",
                (DAY_WINDOW, FETCHED_AT, position, invariant, detail,
                 PARSER_VERSION, detected, resolved),
            )
        conn.commit()

        assert open_causes(conn, since=since) == [
            OpenCause("invalid_date", "importe", 2, t1, True),
            OpenCause("invalid_type", "beneficiario", 1, t0, False),
        ]
