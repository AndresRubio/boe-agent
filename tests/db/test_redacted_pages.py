"""L0 for BDNS grants: content hash and the append-only page store."""

import hashlib
import json
from datetime import datetime

import httpx
import psycopg
import pytest

from tests.support import grants_server
from tests.sources.test_bdns import client_with
from tests.support.catalog import not_null_columns_of, constraints_and_indexes_of
from tests.support.connections import database_instant
from tests.support.sql_spy import SQLSpy

from boe_agent.commands.ingest_day import ingest_day
from boe_agent.db import redacted_pages
from boe_agent.db.redacted_pages import (
    PARSER_VERSION,
    IrreconcilableCoverage,
    NaturalPersonInL0,
    L0Record,
    coverage,
    current_declared_total,
    save_page,
    read_window,
    observations_of,
    serialize_canonical,
)
from boe_agent.domain.errors import IngestError
from boe_agent.sources import bdns
from boe_agent.sources.bdns import MissingBeneficiary, EmptyWindow
from boe_agent.network.client import WAFBlock

DAY_WINDOW = grants_server.DAY.isoformat()
SOURCE_URL = (
    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
    "?page=0&pageSize=200&fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026"
)

ONE_ORGANISATION = {"id": 1, "beneficiario": "A28000000 ORG ONE", "importe": 10.5}
OTHER_ORGANISATION = {"id": 2, "beneficiario": "B28000001 ORG TWO", "importe": 20.0}
ONE_NATURAL_PERSON = {"id": 3, "beneficiario": "****1234* NAME SURNAME"}


def day_of(count_rows: int) -> list[dict]:
    """The fixture day with `count_rows` records: cut from the end, or extended with synthetic organisations.

    No natural persons are added, so that the discards do not move together with the total."""
    records = grants_server.day_records()
    if count_rows <= len(records):
        return records[:count_rows]
    template = next(r for r in records if not r["beneficiario"].startswith("*"))
    return records + [
        {
            **template,
            "id": 999_000_000 + i,
            "codConcesion": f"LATESYNTHETIC{i}",
            "beneficiario": f"A990{i:05d} LATE ORG {i}",
        }
        for i in range(count_rows - len(records))
    ]


def expected_coverage(records: list[dict], *, pages: int, page_size: int) -> dict:
    """The coverage `coverage()` should declare, derived from the records."""
    organisations = [r for r in records if not r["beneficiario"].strip().startswith("*")]
    return {
        "pages": pages,
        "page_size": page_size,
        "total_elements": len(records),
        "records": len(organisations),
        "discarded": len(records) - len(organisations),
        "received": len(records),
    }


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


_COLUMNS = (
    "source",
    "endpoint",
    "day_window",
    "page_size",
    "page",
    "total_elements",
    "fetched_at",
    "content",
    "content_hash",
    "records",
    "discarded_records",
    "source_url",
    "parser_version",
)


def _rows(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM l0_pages "
            f"ORDER BY day_window, page, fetched_at, id"
        )
        columns = [d.name for d in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


def _save(
    conn,
    records,
    *,
    page=0,
    discarded=0,
    source_url=SOURCE_URL,
    page_size=200,
    total_elements=None,
    day_window=DAY_WINDOW,
):
    """`total_elements` defaults to what this page brought, so one page holds the whole window."""
    return save_page(
        conn,
        source=redacted_pages.SOURCE_BDNS,
        endpoint=bdns.GRANTS_ENDPOINT,
        day_window=day_window,
        page_size=page_size,
        page=page,
        total_elements=(
            len(records) + discarded if total_elements is None else total_elements
        ),
        records=records,
        discarded=discarded,
        source_url=source_url,
    )


@pytest.mark.db
class TestSavePage:
    def test_a_record_with_a_lone_surrogate_does_not_prevent_saving_its_page(self, conn):
        """The projection quarantines that one record later."""
        broken = {**ONE_ORGANISATION, "convocatoria": "TITLE \ud800 BROKEN"}
        assert _save(conn, [broken, OTHER_ORGANISATION]) == "new"
        assert _save(conn, [broken, OTHER_ORGANISATION]) == "unchanged"
        stored = [r.record for r in read_window(conn, day_window=DAY_WINDOW)]
        assert stored == [broken, OTHER_ORGANISATION]

    def test_it_saves_a_page_with_its_lineage(self, conn):
        state = _save(conn, [ONE_ORGANISATION, OTHER_ORGANISATION], discarded=7)

        assert state == "new"
        (row,) = _rows(conn)
        assert row["source"] == "bdns"
        assert row["endpoint"] == "concesiones/busqueda"
        assert row["day_window"] == DAY_WINDOW
        assert row["page"] == 0
        assert row["records"] == 2
        assert row["discarded_records"] == 7
        assert row["source_url"] == SOURCE_URL
        assert row["parser_version"] == PARSER_VERSION
        assert row["fetched_at"] is not None

    def test_the_stored_text_is_exactly_the_hashed_bytes(self, conn):
        """The reason the column is `text`: `jsonb` would not give the same bytes back."""
        # Only organisations: the guard refuses natural persons.
        records = [
            r
            for r in grants_server.day_records()
            if not r["beneficiario"].startswith("*")
        ][:50]
        _save(conn, records, discarded=3)

        (row,) = _rows(conn)
        recalculated = hashlib.sha256(row["content"].encode("utf-8")).hexdigest()
        assert recalculated == row["content_hash"]
        assert row["content"] == serialize_canonical(records)
        assert json.loads(row["content"]) == records

    def test_a_jsonb_column_is_detected_on_write(
        self, conn, monkeypatch
    ):
        """Without the guard nothing fails on write, because "unchanged" compares against the stored hash."""
        with conn.cursor() as cur:
            cur.execute(
                "CREATE TABLE l0_jsonb (LIKE l0_pages INCLUDING ALL)"
            )
            cur.execute(
                "ALTER TABLE l0_jsonb ALTER COLUMN content "
                "TYPE jsonb USING content::jsonb"
            )
        conn.commit()
        monkeypatch.setattr(redacted_pages, "TABLE_NAME", "l0_jsonb")

        with pytest.raises(redacted_pages.AlteredContent, match="jsonb"):
            _save(conn, [ONE_ORGANISATION, OTHER_ORGANISATION], discarded=1)

        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM l0_jsonb")
            (rows,) = cur.fetchone()
        assert rows == 0

    def test_a_page_without_survivors_is_saved_with_its_discards(self, conn):
        """Or the day would seem to have fewer records than the source published."""
        state = _save(conn, [], discarded=200)

        assert state == "new"
        (row,) = _rows(conn)
        assert row["records"] == 0
        assert row["discarded_records"] == 200
        assert row["content"] == "[]"

    def test_a_page_with_neither_records_nor_discards_is_refused(self, conn):
        """`walk_day` never yields an empty page, so this is a caller's bug and propagates unwrapped."""
        with pytest.raises(psycopg.errors.CheckViolation):
            _save(conn, [], discarded=0)

        conn.rollback()
        assert _rows(conn) == []

    def test_a_natural_person_in_the_batch_raises_and_writes_nothing(self, conn):
        """The guard reads the serialised text, which is what would reach disk."""
        with pytest.raises(NaturalPersonInL0):
            _save(
                conn,
                [ONE_ORGANISATION, ONE_NATURAL_PERSON, OTHER_ORGANISATION],
                discarded=0,
            )

        assert _rows(conn) == []

    def test_the_message_says_where_the_person_is_and_not_who_it_is(self, conn):
        """The message ends up in `work_queue.last_error` and in traces."""
        person = {
            "id": 918273,
            "beneficiario": "****1234* INVENTED NAME",
            "importe": 4321.5,
            "codConcesion": "SB-INVENTED-77",
        }
        with pytest.raises(NaturalPersonInL0) as info:
            _save(conn, [ONE_ORGANISATION, OTHER_ORGANISATION, person], page=3)

        message = str(info.value)
        assert DAY_WINDOW in message
        assert "page 3" in message
        assert "position 2" in message
        assert "****1234*" not in message
        assert "INVENTED NAME" not in message
        for value in person.values():
            assert str(value) not in message, value
        assert _rows(conn) == []

    def test_a_record_without_beneficiary_raises_and_writes_nothing(self, conn):
        with pytest.raises(MissingBeneficiary):
            _save(conn, [{"id": 1, "importe": 3.0}], discarded=0)

        assert _rows(conn) == []

    def test_saving_the_same_content_again_emits_no_insert(self, conn, monkeypatch):
        """`total_elements=9` differs from the page's own count, so comparing the wrong one would show."""
        _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=9)
        before = _rows(conn)

        spy = SQLSpy(monkeypatch)
        state = _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=9)

        assert state == "unchanged"
        assert spy.of_type("INSERT") == []
        assert spy.of_type("UPDATE") == []
        assert _rows(conn) == before

    def test_the_spy_would_see_the_insert_of_a_new_page(self, conn, monkeypatch):
        """A spy that intercepted nothing would let the test above pass."""
        spy = SQLSpy(monkeypatch)
        _save(conn, [ONE_ORGANISATION], discarded=5)

        assert len(spy.of_type("INSERT")) == 1

    def test_a_different_content_adds_a_version_without_touching_the_previous_one(self, conn):
        # `total_elements` is fixed by hand so that only the content moves.
        _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=100)
        before = _rows(conn)

        state = _save(
            conn, [ONE_ORGANISATION, OTHER_ORGANISATION], discarded=5,
            total_elements=100,
        )

        assert state == "modified"
        rows = _rows(conn)
        assert len(rows) == 2
        assert rows[0] == before[0]
        assert rows[0]["content_hash"] != rows[1]["content_hash"]
        assert json.loads(rows[0]["content"]) == [ONE_ORGANISATION]

    def test_a_different_discard_with_the_same_content_adds_an_observation(self, conn):
        """`content_hash` covers only the survivors, and the coverage figure needs the discards."""
        # Fixed by hand, or raising the discards would also move the declared total.
        _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=100)

        state = _save(conn, [ONE_ORGANISATION], discarded=99, total_elements=100)

        assert state == "recounted"
        old, new = _rows(conn)
        assert old["content_hash"] == new["content_hash"]
        assert old["content"] == new["content"]
        assert old["total_elements"] == new["total_elements"] == 100
        assert (old["discarded_records"], new["discarded_records"]) == (
            5,
            99,
        )

    def test_recounted_and_modified_are_not_confused(self, conn):
        """When both change, `modificada` wins."""
        _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=100)

        # Only the discards.
        assert (
            _save(conn, [ONE_ORGANISATION], discarded=6, total_elements=100)
            == "recounted"
        )
        # Only the content.
        assert (
            _save(
                conn, [ONE_ORGANISATION, OTHER_ORGANISATION], discarded=6,
                total_elements=100,
            )
            == "modified"
        )
        # Both at once. Compared with the last observation, so both really move.
        assert (
            _save(conn, [ONE_ORGANISATION], discarded=9, total_elements=100)
            == "modified"
        )
        assert len(_rows(conn)) == 4

    def test_a_different_declared_total_adds_an_observation(self, conn):
        """`coverage` requires all current pages to declare one total."""
        _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=6)

        state = _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=9)

        assert state == "redeclared"
        old, new = _rows(conn)
        assert old["content_hash"] == new["content_hash"]
        assert old["discarded_records"] == new["discarded_records"] == 5
        assert (old["total_elements"], new["total_elements"]) == (6, 9)

    def test_redeclared_is_not_confused_with_recounted_or_modified(self, conn):
        """Precedence: content, discards, declared total."""
        _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=6)

        # Only the window total.
        assert (
            _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=9)
            == "redeclared"
        )
        # Discards and total: the discards moved in this page.
        assert (
            _save(conn, [ONE_ORGANISATION], discarded=6, total_elements=12)
            == "recounted"
        )
        # Content and the other two.
        assert (
            _save(
                conn,
                [ONE_ORGANISATION, OTHER_ORGANISATION],
                discarded=7,
                total_elements=15,
            )
            == "modified"
        )
        # All three equal: nothing is written.
        assert (
            _save(
                conn,
                [ONE_ORGANISATION, OTHER_ORGANISATION],
                discarded=7,
                total_elements=15,
            )
            == "unchanged"
        )
        assert len(_rows(conn)) == 4

    def test_every_state_that_save_page_returns_has_a_counter(self, conn):
        """A state without a counter would be a `KeyError` in the middle of a long download."""
        states = {
            _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=6),
            _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=6),
            _save(conn, [ONE_ORGANISATION], discarded=5, total_elements=9),
            _save(conn, [ONE_ORGANISATION], discarded=6, total_elements=9),
            _save(
                conn, [ONE_ORGANISATION, OTHER_ORGANISATION], discarded=6,
                total_elements=9,
            ),
        }

        assert states == set(redacted_pages.PAGE_STATES)

    def test_different_pages_of_the_same_day_are_different_rows(self, conn):
        _save(conn, [ONE_ORGANISATION], page=0, discarded=1)
        _save(conn, [OTHER_ORGANISATION], page=1, discarded=2)

        rows = _rows(conn)
        assert [f["page"] for f in rows] == [0, 1]

    def test_the_same_content_on_another_page_is_saved_too(self, conn):
        _save(conn, [ONE_ORGANISATION], page=0, discarded=1)
        state = _save(conn, [ONE_ORGANISATION], page=1, discarded=1)

        assert state == "new"
        assert len(_rows(conn)) == 2

    def test_a_connection_in_autocommit_raises(self, conn):
        conn.autocommit = True

        with pytest.raises(ValueError):
            _save(conn, [ONE_ORGANISATION], discarded=1)


@pytest.mark.db
class TestIngestDay:
    def test_the_complete_day_stays_in_l0_without_any_natural_person(self, conn):
        with client_with(grants_server.server()) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        assert summary["received"] == grants_server.TOTAL
        assert summary["total_elements"] == grants_server.TOTAL
        assert summary["pages"] == 3
        assert summary["new"] == 3

        rows = _rows(conn)
        assert len(rows) == 3

        stored = [r for f in rows for r in json.loads(f["content"])]
        # Both halves matter: a filter dropping everything would leave no natural person either.
        assert len(stored) == grants_server.ORGANISATIONS
        assert not [
            r for r in stored if r["beneficiario"].strip().startswith("*")
        ]
        expected = [
            r
            for r in grants_server.day_records()
            if not r["beneficiario"].strip().startswith("*")
        ]
        assert stored == expected

    def test_the_discards_of_each_page_add_up_to_309(self, conn):
        """95 + 85 + 129 = 309."""
        with client_with(grants_server.server()) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        rows = _rows(conn)
        assert tuple(f["discarded_records"] for f in rows) == (
            grants_server.DISCARDS_PER_PAGE_200
        )
        assert sum(f["discarded_records"] for f in rows) == (
            grants_server.NATURAL_PERSONS
        )
        assert summary["discarded"] == grants_server.NATURAL_PERSONS
        # Through `coverage`: summing the table would count a reobserved page twice.
        assert coverage(conn, day_window=DAY_WINDOW) == {
            "pages": 3,
            "page_size": 200,
            "total_elements": grants_server.TOTAL,
            "records": grants_server.ORGANISATIONS,
            "discarded": grants_server.NATURAL_PERSONS,
            "received": grants_server.TOTAL,
        }

    def test_each_row_keeps_the_url_of_its_own_page(self, conn):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        urls = [f["source_url"] for f in _rows(conn)]
        assert len(set(urls)) == 3
        for page, url in enumerate(urls):
            assert f"page={page}" in url
            assert "pageSize=200" in url
            assert "03%2F09%2F2026" in url

    def test_a_waf_block_writes_nothing(self, conn):
        def alter(number, body):
            return httpx.Response(
                200,
                content=(
                    "<html><head><title>Página Rechazada</title></head></html>"
                ).encode("latin-1"),
            )

        with client_with(grants_server.server(alter=alter)) as client:
            with pytest.raises(WAFBlock):
                ingest_day(conn, client, grants_server.DAY, page_size=200)

        assert _rows(conn) == []

    def test_a_block_halfway_keeps_what_was_already_committed(self, conn):
        """One commit per page: a partial day stays, and running again completes it."""

        def alter(number, body):
            if number == 1:
                return httpx.Response(200, content=b"<html>Pagina Rechazada</html>")
            return body

        with client_with(grants_server.server(alter=alter)) as client:
            with pytest.raises(WAFBlock):
                ingest_day(conn, client, grants_server.DAY, page_size=200)

        rows = _rows(conn)
        assert [f["page"] for f in rows] == [0]
        assert rows[0]["records"] == (
            grants_server.SURVIVORS_PER_PAGE_200[0]
        )

    def test_the_second_execution_emits_no_insert(self, conn, monkeypatch):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)
        before = _rows(conn)

        spy = SQLSpy(monkeypatch)
        with client_with(grants_server.server()) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        assert spy.of_type("INSERT") == []
        assert spy.of_type("UPDATE") == []
        assert spy.of_type("DELETE") == []
        assert summary["unchanged"] == 3
        assert summary["new"] == 0
        assert _rows(conn) == before
        assert [f["fetched_at"] for f in _rows(conn)] == [
            f["fetched_at"] for f in before
        ]

    def test_a_correction_on_one_page_rewrites_only_that_page(self, conn):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        corrected_records = grants_server.day_records()
        # An organisation record of page 1 (indexes 200..399).
        index = next(
            i
            for i, r in enumerate(corrected_records)
            if i >= 200 and not r["beneficiario"].startswith("*")
        )
        corrected_records[index] = {**corrected_records[index], "importe": 999999.99}

        with client_with(grants_server.server(corrected_records)) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        assert summary == {**summary, "modified": 1, "unchanged": 2, "new": 0}
        rows = _rows(conn)
        assert len(rows) == 4
        assert [f["page"] for f in rows] == [0, 1, 1, 2]
        # Both versions of page 1 remain, and the old one keeps the old amount.
        old, new = rows[1], rows[2]
        assert old["fetched_at"] <= new["fetched_at"]
        assert json.loads(old["content"]) != json.loads(new["content"])
        assert 999999.99 not in [
            r["importe"] for r in json.loads(old["content"])
        ]
        assert 999999.99 in [r["importe"] for r in json.loads(new["content"])]

    def test_a_day_with_pages_of_10000_fits_in_one_row(self, conn):
        with client_with(grants_server.server()) as client:
            summary = ingest_day(conn, client, grants_server.DAY)

        assert summary["pages"] == 1
        (row,) = _rows(conn)
        assert row["records"] == grants_server.ORGANISATIONS
        assert row["discarded_records"] == grants_server.NATURAL_PERSONS

    def test_a_day_declared_empty_raises_and_writes_nothing(self, conn):
        """Otherwise the walk would report a complete window with a summary of zeros."""
        with client_with(grants_server.server([])) as client:
            with pytest.raises(EmptyWindow):
                ingest_day(conn, client, grants_server.DAY, page_size=200)

        assert _rows(conn) == []

    def test_the_empty_window_does_not_leave_coverage_lying(self, conn):
        """An accepted empty day would read as ingested with no rows."""
        with client_with(grants_server.server([])) as client:
            with pytest.raises(EmptyWindow):
                ingest_day(conn, client, grants_server.DAY, page_size=200)

        with pytest.raises(IrreconcilableCoverage, match="has not been ingested"):
            coverage(conn, day_window=DAY_WINDOW)

    def test_it_reports_each_page_as_it_is_committed_not_at_the_end(self, conn):
        completed: list = []

        def alter(number, body):
            if number == 2:
                return httpx.Response(200, content=b"<html>Rechazada</html>")
            return body

        with client_with(grants_server.server(alter=alter)) as client:
            with pytest.raises(WAFBlock):
                ingest_day(
                    conn,
                    client,
                    grants_server.DAY,
                    page_size=200,
                    on_complete=lambda page, state: completed.append(
                        (page, state)
                    ),
                )

        assert completed == [(0, "new"), (1, "new")]
        assert [f["page"] for f in _rows(conn)] == [0, 1]

    def _one_more_natural_person(self) -> list[dict]:
        """The day with one more natural person at the end."""
        records = grants_server.day_records()
        template = records[0]
        return records + [
            {
                **template,
                "id": 999_000_001,
                "codConcesion": "LATESYNTHETIC",
                "beneficiario": "****0000* LATE NATURAL PERSON",
            }
        ]

    def test_a_late_natural_person_updates_the_coverage(self, conn):
        """The survivors and their hash do not move, and the discards do."""
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY)

        with client_with(
            grants_server.server(self._one_more_natural_person())
        ) as client:
            summary = ingest_day(conn, client, grants_server.DAY)

        assert summary["recounted"] == 1
        assert summary["modified"] == 0
        assert summary["unchanged"] == 0
        assert summary["received"] == grants_server.TOTAL + 1

        old, new = _rows(conn)
        assert old["content_hash"] == new["content_hash"]
        assert old["discarded_records"] == grants_server.NATURAL_PERSONS
        assert new["discarded_records"] == (
            grants_server.NATURAL_PERSONS + 1
        )

    def test_the_summary_has_a_slot_for_every_page_state(self, conn):
        with client_with(grants_server.server()) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        assert set(redacted_pages.PAGE_STATES) <= set(summary)
        assert sum(summary[n] for n in redacted_pages.PAGE_STATES) == summary["pages"]

    def test_the_day_coverage_does_not_count_a_reobserved_page_twice(
        self, conn
    ):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY)
        with client_with(
            grants_server.server(self._one_more_natural_person())
        ) as client:
            ingest_day(conn, client, grants_server.DAY)

        assert len(_rows(conn)) == 2
        assert coverage(conn, day_window=DAY_WINDOW) == {
            "pages": 1,
            "page_size": redacted_pages.DEFAULT_PAGE_SIZE,
            "total_elements": grants_server.TOTAL + 1,
            "records": grants_server.ORGANISATIONS,
            "discarded": grants_server.NATURAL_PERSONS + 1,
            "received": grants_server.TOTAL + 1,
        }


@pytest.mark.db
class TestCoverageReconciles:
    def test_a_window_that_adds_up_to_too_much_declares_no_coverage_either(self, conn):
        """The CHECKs keep one page within the total, not the sum of several, so a row is inflated by hand."""
        with client_with(grants_server.server(day_of(500))) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)
        assert coverage(conn, day_window=DAY_WINDOW)["received"] == 500

        with conn.cursor() as cur:
            cur.execute(
                "UPDATE l0_pages SET records = records + 100 "
                "WHERE day_window = %s AND page = 2",
                (DAY_WINDOW,),
            )
        conn.commit()

        with pytest.raises(IrreconcilableCoverage) as excinfo:
            coverage(conn, day_window=DAY_WINDOW)

        message = str(excinfo.value)
        assert "600" in message and "500" in message


@pytest.mark.db
class TestReadWindow:
    """It shares the snapshot rule with `coverage`, but a window never ingested gives `[]`."""

    def test_three_pages_return_their_records_in_page_and_position_order(
        self, conn
    ):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        records = read_window(conn, day_window=DAY_WINDOW)

        # Pages never decrease, and positions count up from 0 within each.
        assert [r.page for r in records] == sorted(r.page for r in records)
        positions_per_page: dict[int, list[int]] = {}
        for r in records:
            positions_per_page.setdefault(r.page, []).append(r.position)
        for positions in positions_per_page.values():
            assert positions == list(range(len(positions)))

        expected = [
            r
            for r in grants_server.day_records()
            if not r["beneficiario"].strip().startswith("*")
        ]
        assert [r.record for r in records] == expected

    def test_two_different_page_sizes_returns_only_the_latest_snapshot(
        self, conn
    ):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY)

        records = read_window(conn, day_window=DAY_WINDOW)

        assert {r.page for r in records} == {0}
        assert len(records) == coverage(conn, day_window=DAY_WINDOW)["records"]

    def test_each_record_carries_the_page_size_of_the_current_snapshot(self, conn):
        """`page_size` is part of the key of `l0_pages`, which `quarantine` references."""
        _save(conn, [ONE_ORGANISATION, OTHER_ORGANISATION], discarded=0, page_size=200)

        records = read_window(conn, day_window=DAY_WINDOW)

        assert len(records) == 2
        assert all(r.page_size == 200 for r in records)

    def test_with_two_page_sizes_the_record_carries_that_of_the_latest_observation(
        self, conn
    ):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY)

        records = read_window(conn, day_window=DAY_WINDOW)

        assert records
        assert all(r.page_size == redacted_pages.DEFAULT_PAGE_SIZE for r in records)
        assert all(r.page_size != 200 for r in records)

    def test_a_window_with_an_old_page_beyond_the_end_is_read_whole(self, conn):
        """The day shrinks to 380, so page 2, still declaring 600, falls outside the snapshot."""
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        shrunk = grants_server.day_records()[:380]
        with client_with(grants_server.server(shrunk)) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        records = read_window(conn, day_window=DAY_WINDOW)

        assert {r.page for r in records} == {0, 1}
        organisations = [r for r in shrunk if not r["beneficiario"].startswith("*")]
        assert [r.record["id"] for r in records] == [r["id"] for r in organisations]

    def test_a_window_whose_sum_does_not_reach_the_total_raises(self, conn):
        """One page, so only the check of the sum can catch it."""
        _save(conn, [ONE_ORGANISATION], discarded=0, total_elements=5)

        with pytest.raises(IrreconcilableCoverage, match="do not match"):
            read_window(conn, day_window=DAY_WINDOW)

    def test_read_window_and_coverage_count_the_same(self, conn):
        """They run two different SELECTs, and one page has been observed twice."""
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        corrected_records = grants_server.day_records()
        index = next(
            i
            for i, r in enumerate(corrected_records)
            if i >= 200 and not r["beneficiario"].startswith("*")
        )
        corrected_records[index] = {**corrected_records[index], "importe": 999999.99}
        with client_with(grants_server.server(corrected_records)) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        assert len(read_window(conn, day_window=DAY_WINDOW)) == (
            coverage(conn, day_window=DAY_WINDOW)["records"]
        )

    def test_a_missing_window_returns_an_empty_list(self, conn):
        assert read_window(conn, day_window="2026-01-01") == []

    def test_the_coordinates_point_at_the_l0_row_of_each_record(self, conn):
        """Two pages with two observations each, so that a crossed coordinate has something to differ from.

        `page_size=2`: with 4 records, a page 1 of size 200 would fall past the end."""
        org_a = {"id": 9001, "beneficiario": "A90010000 ORG A"}
        org_b = {"id": 9002, "beneficiario": "A90020000 ORG B"}
        org_c = {"id": 9003, "beneficiario": "A90030000 ORG C"}
        org_d = {"id": 9004, "beneficiario": "A90040000 ORG D"}

        # Each page gets an old observation and the current one, walked in that order: otherwise the
        # current page 0 would predate the last change of total.
        _save(
            conn, [org_a], page=0, discarded=0, total_elements=10,
            source_url="https://x/page0-old", page_size=2,
        )
        _save(
            conn, [org_c], page=1, discarded=0, total_elements=10,
            source_url="https://x/page1-old", page_size=2,
        )
        _save(
            conn, [org_a, org_b], page=0, discarded=0, total_elements=4,
            source_url="https://x/page0-current", page_size=2,
        )
        _save(
            conn, [org_c, org_d], page=1, discarded=0, total_elements=4,
            source_url="https://x/page1-current", page_size=2,
        )

        # `_rows` orders by `fetched_at` within a page, so the last one wins.
        last_per_page: dict[int, dict] = {}
        for f in _rows(conn):
            last_per_page[f["page"]] = f
        assert {f["source_url"] for f in last_per_page.values()} == {
            "https://x/page0-current",
            "https://x/page1-current",
        }

        records = read_window(conn, day_window=DAY_WINDOW)

        assert len(records) == 4
        assert {r.page for r in records} == {0, 1}
        for r in records:
            expected_row = last_per_page[r.page]
            assert r.source_url == expected_row["source_url"]
            assert r.fetched_at == expected_row["fetched_at"]
            assert r.record == json.loads(expected_row["content"])[r.position]
            assert isinstance(r, L0Record)


def _pages_with_their_ids(conn) -> list[tuple[int, datetime, list[int]]]:
    """`(page, fetched_at, ids)` of each observation at `page_size=200`, in write order."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT page, fetched_at, content FROM l0_pages "
            "WHERE day_window = %s AND page_size = 200 ORDER BY id",
            (DAY_WINDOW,),
        )
        return [
            (page, fetched_at, [r["id"] for r in json.loads(content)])
            for page, fetched_at, content in cur.fetchall()
        ]


@pytest.mark.db
class TestLastSeenPage:
    def _newest_fetched_at(self, conn, day_window: str):
        with conn.cursor() as cur:
            cur.execute("SELECT max(fetched_at) FROM l0_pages WHERE day_window = %s", (day_window,))
            (seen,) = cur.fetchone()
        conn.rollback()
        return seen

    def test_a_window_without_pages_gives_none(self, conn):
        assert redacted_pages.last_seen_page(conn, day_window=DAY_WINDOW) is None

    def test_it_is_the_newest_fetched_at_of_any_page_size(self, conn):
        """Unlike the current snapshot, which only takes the latest page size."""
        _save(conn, [ONE_ORGANISATION], page_size=200)
        _save(conn, [ONE_ORGANISATION], page_size=100, discarded=1)

        seen = redacted_pages.last_seen_page(conn, day_window=DAY_WINDOW)

        assert seen == self._newest_fetched_at(conn, DAY_WINDOW)
        assert seen is not None

    def test_a_window_that_does_not_add_up_also_has_a_last_page(self, conn):
        _save(conn, [ONE_ORGANISATION], total_elements=5)

        assert redacted_pages.last_seen_page(conn, day_window=DAY_WINDOW) is not None

    def test_a_page_of_another_window_does_not_count(self, conn):
        _save(conn, [ONE_ORGANISATION], day_window="2026-09-05")

        assert redacted_pages.last_seen_page(conn, day_window=DAY_WINDOW) is None


@pytest.mark.db
class TestCurrentDeclaredTotal:
    def test_a_window_without_observations_gives_none(self, conn):
        """`None`, unlike `{}`, says that L0 cannot tell anything about that day."""
        assert current_declared_total(conn, day_window=DAY_WINDOW) is None

    def test_it_declares_the_total_and_the_newest_page_of_the_snapshot(self, conn):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        declared_total = current_declared_total(conn, day_window=DAY_WINDOW)

        assert declared_total is not None
        assert declared_total.total_elements == grants_server.TOTAL
        observations = _pages_with_their_ids(conn)
        assert len({f for _, f, _ in observations}) == 3
        assert declared_total.observed_at == max(f for _, f, _ in observations)
        assert declared_total.observed_at != min(f for _, f, _ in observations)

    def test_a_window_that_does_not_add_up_raises(self, conn):
        _save(conn, [ONE_ORGANISATION], total_elements=5)

        with pytest.raises(IrreconcilableCoverage):
            current_declared_total(conn, day_window=DAY_WINDOW)

    def _walk(self, conn, count_rows: int, *, page_size: int = 200) -> None:
        with client_with(grants_server.server(day_of(count_rows))) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=page_size)

    @pytest.mark.parametrize(
        "walks, total, previous_total",
        [
            # The newest observation before the snapshot, not the first one.
            pytest.param([(300, 200), (350, 200), (250, 200)], 250, 350, id="walked again smaller"),
            pytest.param([(grants_server.TOTAL, 200)], grants_server.TOTAL, None, id="walked once"),
            pytest.param([(380, 200), (grants_server.TOTAL, 200)], grants_server.TOTAL, 380, id="grew"),
            pytest.param([(300, 100), (250, 200)], 250, 300, id="any page size"),
        ],
    )
    def test_it_declares_the_total_before_the_snapshot(self, conn, walks, total, previous_total):
        for count_rows, page_size in walks:
            self._walk(conn, count_rows, page_size=page_size)

        declared_total = current_declared_total(conn, day_window=DAY_WINDOW)

        assert declared_total is not None
        assert declared_total.total_elements == total
        assert declared_total.previous_total == previous_total


@pytest.mark.db
class TestObservationsOf:
    def test_each_id_carries_the_fetched_at_of_its_page(self, conn):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)
        pages = _pages_with_their_ids(conn)
        first_part, last = pages[0], pages[2]
        first_id, last_id = first_part[2][0], last[2][0]

        seen = observations_of(
            conn, day_window=DAY_WINDOW, ids={first_id, last_id, -7}
        )

        assert seen == {first_id: first_part[1], last_id: last[1]}
        assert first_part[1] != last[1]

    def test_an_id_that_is_not_in_the_window_does_not_appear(self, conn):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        assert observations_of(conn, day_window=DAY_WINDOW, ids={-7}) == {}

    def test_a_window_without_observations_gives_none(self, conn):
        """`None`, unlike `{}`, says that L0 cannot tell anything about that day."""
        assert observations_of(conn, day_window=DAY_WINDOW, ids={1, 2}) is None

    def test_a_window_that_does_not_add_up_gives_none(self, conn):
        _save(conn, [ONE_ORGANISATION], total_elements=5)

        assert observations_of(conn, day_window=DAY_WINDOW, ids={1}) is None

    def test_a_record_without_id_does_not_appear_and_does_not_break_the_read(self, conn):
        """L0 keeps such a record for the projection to quarantine it."""
        without_id = {k: v for k, v in OTHER_ORGANISATION.items() if k != "id"}
        with_null = {**OTHER_ORGANISATION, "id": None, "importe": 30.0}
        _save(conn, [ONE_ORGANISATION, without_id, with_null])

        seen = observations_of(conn, day_window=DAY_WINDOW, ids={1, 2})

        assert seen is not None and set(seen) == {1}

    def test_an_id_that_is_not_an_integer_does_not_pass_as_that_of_a_grant(self, conn):
        """In Python `True == 1` and `2.0 == 2`, and a list is not hashable."""
        with_true = {**ONE_ORGANISATION, "id": True}
        with_real = {**OTHER_ORGANISATION, "id": 2.0}
        with_list = {**OTHER_ORGANISATION, "id": [2], "importe": 30.0}
        _save(conn, [with_true, with_real, with_list])

        assert observations_of(conn, day_window=DAY_WINDOW, ids={1, 2}) == {}

    def test_an_old_page_beyond_the_end_is_not_read(self, conn):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)
        pages = _pages_with_their_ids(conn)
        old_id, live_id = pages[2][2][0], pages[0][2][0]

        with client_with(grants_server.server(day_of(380))) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        seen = observations_of(conn, day_window=DAY_WINDOW, ids={old_id, live_id})

        assert set(seen) == {live_id}


@pytest.mark.db
class TestAMultipageDayThatChangesSize:
    """A one page day cannot lag behind its declared total. Checked against `coverage()`, not the summary."""

    def _without_writes(self, conn, monkeypatch, records: list[dict]) -> dict:
        """Paginate the day again, require that nothing is written and return the summary."""
        before = _rows(conn)
        spy = SQLSpy(monkeypatch)
        with client_with(grants_server.server(records)) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )
        assert spy.of_type("INSERT") == []
        assert spy.of_type("UPDATE") == []
        assert spy.of_type("DELETE") == []
        assert _rows(conn) == before
        return summary

    def test_a_day_that_grows_gaining_a_page_adds_up_again(
        self, conn, monkeypatch
    ):
        """No old page changes content: only the declared total moves."""
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)
        assert coverage(conn, day_window=DAY_WINDOW)["total_elements"] == (
            grants_server.TOTAL
        )

        grown = day_of(630)
        with client_with(grants_server.server(grown)) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        # No old page changed: the three are rewritten only for the total.
        assert summary["redeclared"] == 3
        assert summary["new"] == 1
        assert summary["modified"] == 0
        assert summary["recounted"] == 0
        assert summary["unchanged"] == 0

        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            grown, pages=4, page_size=200
        )

        # Paginating again writes nothing.
        second = self._without_writes(conn, monkeypatch, grown)
        assert second["unchanged"] == 4
        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            grown, pages=4, page_size=200
        )

    def test_a_day_that_grows_within_its_pages_also_adds_up_again(
        self, conn, monkeypatch
    ):
        """`modificada` and `redeclarada` in one window."""
        initial = day_of(500)
        with client_with(grants_server.server(initial)) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        grown = day_of(530)
        with client_with(grants_server.server(grown)) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        assert summary["redeclared"] == 2
        assert summary["modified"] == 1
        assert summary["new"] == 0
        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            grown, pages=3, page_size=200
        )

        second = self._without_writes(conn, monkeypatch, grown)
        assert second["unchanged"] == 3

    def test_a_day_that_shrinks_losing_a_page_adds_up_again(
        self, conn, monkeypatch
    ):
        """The old page 2 stays in L0 and starts past the new total, so the snapshot leaves it out."""
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        shrunk = day_of(380)
        with client_with(grants_server.server(shrunk)) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        # Page 0 keeps its content; only the total differs.
        assert summary["redeclared"] == 1
        assert summary["modified"] == 1
        assert summary["pages"] == 2

        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            shrunk, pages=2, page_size=200
        )

        # Nothing is deleted: the old page 2 still declares 600.
        old = [f for f in _rows(conn) if f["page"] == 2]
        assert len(old) == 1
        assert old[0]["total_elements"] == grants_server.TOTAL

        second = self._without_writes(conn, monkeypatch, shrunk)
        assert second["unchanged"] == 2
        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            shrunk, pages=2, page_size=200
        )

    def test_a_walk_interrupted_inside_the_new_range_still_does_not_add_up(
        self, conn
    ):
        """Page 1 is inside the new range and still declares 600."""
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        first_part = day_of(380)[:200]
        organisations = [r for r in first_part if not r["beneficiario"].startswith("*")]
        _save(
            conn,
            organisations,
            page=0,
            discarded=len(first_part) - len(organisations),
            total_elements=380,
        )

        with pytest.raises(IrreconcilableCoverage, match="different totalElements"):
            coverage(conn, day_window=DAY_WINDOW)

    def test_the_newest_page_beyond_its_own_end_does_not_add_up(self, conn):
        """A page of 200 starting at record 200 does not fit a day of 2: the source contradicts itself."""
        three = [
            ONE_ORGANISATION,
            OTHER_ORGANISATION,
            {"id": 4, "beneficiario": "C28000002 ORG THREE", "importe": 1.0},
        ]
        _save(conn, three, page=0)
        _save(
            conn,
            [{"id": 5, "beneficiario": "D28000003 ORG FOUR", "importe": 2.0}],
            page=1,
            total_elements=2,
        )

        with pytest.raises(
            IrreconcilableCoverage, match="past its own end"
        ):
            coverage(conn, day_window=DAY_WINDOW)

    def test_a_single_page_beyond_its_own_end_declares_no_coverage(
        self, conn
    ):
        """The case where the snapshot would be empty."""
        _save(
            conn,
            [ONE_ORGANISATION],
            page=1,
            total_elements=2,
        )

        with pytest.raises(
            IrreconcilableCoverage, match="past its own end"
        ):
            coverage(conn, day_window=DAY_WINDOW)
        assert observations_of(conn, day_window=DAY_WINDOW, ids={1}) is None

    def test_a_newer_page_outside_its_end_does_not_add_up_by_coincidence(
        self, conn
    ):
        """Page 0 alone would add up to 2 of 2 and ignore the newer observation that contradicts it."""
        _save(conn, [ONE_ORGANISATION, OTHER_ORGANISATION], page=0)
        _save(
            conn,
            [{"id": 5, "beneficiario": "D28000003 ORG FOUR", "importe": 2.0}],
            page=1,
            total_elements=2,
        )

        with pytest.raises(
            IrreconcilableCoverage, match="past its own end"
        ):
            coverage(conn, day_window=DAY_WINDOW)

    def test_a_day_that_shrinks_without_losing_any_page_does_add_up_again(
        self, conn, monkeypatch
    ):
        with client_with(grants_server.server()) as client:
            ingest_day(conn, client, grants_server.DAY, page_size=200)

        shrunk = day_of(500)
        with client_with(grants_server.server(shrunk)) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        assert summary["redeclared"] == 2
        assert summary["modified"] == 1
        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            shrunk, pages=3, page_size=200
        )

        second = self._without_writes(conn, monkeypatch, shrunk)
        assert second["unchanged"] == 3


def _organisations(*ids: int) -> list[dict]:
    return [
        {"id": i, "beneficiario": f"A2810{i:04d} ORG {i}", "importe": float(i)}
        for i in ids
    ]


@pytest.mark.db
class TestDayReturningToTheOldTotal:
    """An old page declares the recovered total again, so a walk cut after page 0 would add up with stale
    records. A page seen before the last change of total makes the snapshot refuse."""

    def _shrunken_day(self, conn) -> None:
        _save(conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=6)
        _save(conn, _organisations(4, 5, 6), page=1, page_size=3, total_elements=6)
        _save(conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=3)
        assert coverage(conn, day_window=DAY_WINDOW)["total_elements"] == 3

    def _partial_return(self, conn) -> None:
        self._shrunken_day(conn)
        state = _save(
            conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=6
        )
        assert state == "redeclared"

    def test_a_partial_return_with_the_old_page_does_not_add_up(self, conn):
        self._partial_return(conn)

        with pytest.raises(IrreconcilableCoverage, match="last change of total"):
            coverage(conn, day_window=DAY_WINDOW)
        with pytest.raises(IrreconcilableCoverage, match="last change of total"):
            read_window(conn, day_window=DAY_WINDOW)
        with pytest.raises(IrreconcilableCoverage, match="last change of total"):
            current_declared_total(conn, day_window=DAY_WINDOW)
        assert observations_of(conn, day_window=DAY_WINDOW, ids={4}) is None

    def test_the_message_names_the_page_and_the_instant_of_the_last_change(self, conn):
        self._partial_return(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT fetched_at FROM l0_pages WHERE day_window = %s "
                "AND page = 0 AND total_elements = 3",
                (DAY_WINDOW,),
            )
            (change,) = cur.fetchone()
        conn.rollback()

        with pytest.raises(IrreconcilableCoverage) as excinfo:
            coverage(conn, day_window=DAY_WINDOW)

        assert "page 1" in str(excinfo.value)
        assert str(change) in str(excinfo.value)

    def test_the_full_walk_with_new_records_adds_up_and_reads_only_the_new(
        self, conn
    ):
        self._partial_return(conn)

        state = _save(
            conn, _organisations(7, 8, 9), page=1, page_size=3, total_elements=6
        )

        assert state == "modified"
        assert coverage(conn, day_window=DAY_WINDOW)["records"] == 6
        assert [r.record["id"] for r in read_window(conn, day_window=DAY_WINDOW)] == [
            1, 2, 3, 7, 8, 9
        ]

    def test_the_full_walk_with_the_same_records_also_adds_up(self, conn):
        """Page 1 is identical, and is written anyway or it would stay older than the change."""
        self._partial_return(conn)

        state = _save(
            conn, _organisations(4, 5, 6), page=1, page_size=3, total_elements=6
        )

        assert state == "redeclared"
        assert coverage(conn, day_window=DAY_WINDOW)["records"] == 6
        assert [r.record["id"] for r in read_window(conn, day_window=DAY_WINDOW)] == [
            1, 2, 3, 4, 5, 6
        ]
        # Another pass writes nothing.
        assert (
            _save(conn, _organisations(4, 5, 6), page=1, page_size=3, total_elements=6)
            == "unchanged"
        )

    def test_a_day_that_shrinks_and_grows_again_repaginated_whole_adds_up(self, conn):
        for count_rows in (grants_server.TOTAL, 380, grants_server.TOTAL):
            with client_with(grants_server.server(day_of(count_rows))) as client:
                summary = ingest_day(
                    conn, client, grants_server.DAY, page_size=200
                )

        # Pages 0 and 2 only change total; page 1 returns to its earlier content.
        assert summary["redeclared"] == 2
        assert summary["modified"] == 1
        assert summary["unchanged"] == 0
        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            day_of(grants_server.TOTAL), pages=3, page_size=200
        )

    def test_shrinking_and_walking_again_without_changing_the_total_still_adds_up(self, conn):
        self._shrunken_day(conn)

        state = _save(
            conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=3
        )

        assert state == "unchanged"
        assert coverage(conn, day_window=DAY_WINDOW) == {
            "pages": 1, "page_size": 3, "total_elements": 3,
            "records": 3, "discarded": 0, "received": 3,
        }

    def test_a_page_size_change_still_adds_up(self, conn):
        _save(conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=6)
        _save(conn, _organisations(4, 5, 6), page=1, page_size=3, total_elements=6)
        for page, ids in enumerate(((1, 2), (3, 4), (5, 6))):
            _save(conn, _organisations(*ids), page=page, page_size=2, total_elements=6)
        assert coverage(conn, day_window=DAY_WINDOW)["page_size"] == 2

        # Back to size 3: nothing changes, so the newest snapshot is still the one of size 2.
        assert (
            _save(conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=6)
            == "unchanged"
        )
        assert (
            _save(conn, _organisations(4, 5, 6), page=1, page_size=3, total_elements=6)
            == "unchanged"
        )
        assert coverage(conn, day_window=DAY_WINDOW)["page_size"] == 2
        assert coverage(conn, day_window=DAY_WINDOW)["received"] == 6

    def test_a_page_size_change_with_another_total_in_between_also_adds_up(self, conn):
        """Both pages of size 3 predate the total of five, so they are observed again."""
        _save(conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=6)
        _save(conn, _organisations(4, 5, 6), page=1, page_size=3, total_elements=6)
        for page, ids in enumerate(((1, 2), (3, 4), (5,))):
            _save(conn, _organisations(*ids), page=page, page_size=2, total_elements=5)
        assert coverage(conn, day_window=DAY_WINDOW)["total_elements"] == 5

        assert (
            _save(conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=6)
            == "redeclared"
        )
        assert (
            _save(conn, _organisations(4, 5, 6), page=1, page_size=3, total_elements=6)
            == "redeclared"
        )
        assert coverage(conn, day_window=DAY_WINDOW)["received"] == 6

    def test_another_window_with_another_total_does_not_count(self, conn):
        _save(conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=3)
        _save(
            conn, _organisations(4, 5), page=0, page_size=3, total_elements=2,
            day_window="2026-09-04",
        )
        assert (
            _save(conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=3)
            == "unchanged"
        )
        assert coverage(conn, day_window=DAY_WINDOW)["records"] == 3

    def test_resumption_does_not_change_with_a_total_change_in_history(self, conn):
        _save(conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=3)
        _save(conn, _organisations(1, 2, 3), page=0, page_size=3, total_elements=9)
        _save(conn, _organisations(4, 5, 6), page=1, page_size=3, total_elements=9)

        resumption = redacted_pages.stored_resumption(
            conn,
            day_window=DAY_WINDOW,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            page_size=3,
        )

        assert resumption is not None
        assert resumption.control_page == 1
        assert resumption.total_elements == 9
        assert resumption.received_before == 3


@pytest.mark.db
class TestWhatIsWrappedAndWhatIsNot:
    """CHECKs the source can break become `IngestError`; those only this module can break stay raw."""

    def test_a_negative_page_is_not_wrapped(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _save(conn, [ONE_ORGANISATION], discarded=1, page=-1)

        assert not isinstance(excinfo.value, IngestError)
        conn.rollback()

    def test_the_database_refuses_two_rows_of_one_grain(
        self, conn
    ):
        """A direct INSERT, since `save_page` never attempts it."""
        columns = (
            "source, endpoint, day_window, page, fetched_at, content, "
            "content_hash, records, discarded_records, source_url, "
            "parser_version, page_size, total_elements"
        )
        field_values = (
            redacted_pages.SOURCE_BDNS,
            bdns.GRANTS_ENDPOINT,
            DAY_WINDOW,
            0,
            "2026-09-03T12:00:00+00:00",
            "[]",
            hashlib.sha256(b"test-grain").hexdigest(),
            1,
            0,
            SOURCE_URL,
            redacted_pages.PARSER_VERSION,
            200,
            1,
        )
        placeholders = ", ".join(["%s"] * len(field_values))
        statement = f"INSERT INTO l0_pages ({columns}) VALUES ({placeholders})"

        conn.execute(statement, field_values)
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            conn.execute(statement, field_values)

        assert not isinstance(excinfo.value, IngestError)
        conn.rollback()

    def test_every_check_constraint_of_the_table_is_classified(self, conn):
        """A new CHECK must be put in one of the two lists."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = to_regclass('l0_pages') AND contype = 'c'"
            )
            in_the_table = {row[0] for row in cur.fetchall()}

        classified = redacted_pages._SOURCE_CHECKS | redacted_pages._CHECKS_OF_THIS_CODE

        assert in_the_table, "the table should have CHECK constraints"
        assert in_the_table == classified, (
            "CHECK constraints unclassified (or classified and gone): "
            f"{in_the_table ^ classified}"
        )
        assert not (redacted_pages._SOURCE_CHECKS & redacted_pages._CHECKS_OF_THIS_CODE)


@pytest.mark.db
class TestConstraintCompleteness:
    def test_l0_pages_has_exactly_the_expected_constraints_and_indexes(
        self, conn
    ):
        assert constraints_and_indexes_of(conn, "l0_pages") == {
            "l0_pages_pkey",
            "l0_pages_grain",
            "l0_pages_page_not_negative",
            "l0_pages_records_not_negative",
            "l0_pages_discarded_not_negative",
            "l0_pages_page_not_empty",
            "l0_pages_hash_is_sha256_hex",
            "l0_pages_page_size_positive",
            "l0_pages_total_elements_not_negative",
            "l0_pages_fit_in_their_page",
            "l0_pages_not_beyond_window",
            "l0_pages_window_is_iso_date",
        }


@pytest.mark.db
class TestNotNullColumns:
    def test_l0_pages_has_exactly_the_expected_not_null_columns(self, conn):
        assert not_null_columns_of(conn, "l0_pages") == {
            "id",
            "source",
            "endpoint",
            "day_window",
            "page",
            "fetched_at",
            "content",
            "content_hash",
            "records",
            "discarded_records",
            "source_url",
            "parser_version",
            "page_size",
            "total_elements",
        }


@pytest.mark.db
class TestResumeAnInterruptedDay:
    """A resumption must not mix two passes into a window that adds up. Each refusal isolates one check."""

    @staticmethod
    def _interrupt_at(broken_number: int):
        """A server that answers with the WAF block page from request `broken_number` on."""

        def alter(number, body):
            if number >= broken_number:
                return httpx.Response(200, content=b"<html>Pagina Rechazada</html>")
            return body

        return alter

    @staticmethod
    def _organisations(records: list[dict]) -> list[dict]:
        return [
            r for r in records if not r["beneficiario"].strip().startswith("*")
        ]

    @classmethod
    def _reordered(cls, records: list[dict]) -> list[dict]:
        """The same total, organisations and persons, with other records in other positions."""
        i = next(
            i
            for i, r in enumerate(records)
            if not r["beneficiario"].strip().startswith("*")
        )
        return [
            *records[:i],
            *records[i + 1 :],
            {
                **records[i],
                "id": 999_000_001,
                "codConcesion": "LATESYNTHETIC",
                "beneficiario": "A99000001 LATE ORG",
            },
        ]

    def _interrupted_at_page_2(self, conn, records: list[dict]) -> None:
        with client_with(
            grants_server.server(records, alter=self._interrupt_at(2))
        ) as client:
            with pytest.raises(WAFBlock):
                ingest_day(conn, client, grants_server.DAY, page_size=200)
        assert [f["page"] for f in _rows(conn)] == [0, 1]

    def test_resuming_does_not_request_the_already_stored_pages_again(self, conn):
        records = grants_server.day_records()
        self._interrupted_at_page_2(conn, records)

        requested: list = []
        with client_with(
            grants_server.server(records, requested=requested)
        ) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        assert requested == [(1, 200), (2, 200)]
        assert summary["from_page"] == 1
        # The control page comes back identical.
        assert summary["unchanged"] == 1
        assert summary["new"] == 1
        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            records, pages=3, page_size=200
        )

    def test_it_does_not_resume_if_the_declared_total_has_moved(self, conn):
        records = grants_server.day_records()
        self._interrupted_at_page_2(conn, records)

        grown = day_of(630)
        assert grown[200:400] == records[200:400]

        requested: list = []
        with client_with(
            grants_server.server(grown, requested=requested)
        ) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        assert sorted({p for p, _ in requested}) == [0, 1, 2, 3]
        assert summary["from_page"] == 0
        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            grown, pages=4, page_size=200
        )

    def test_it_does_not_resume_if_the_day_was_reordered_keeping_the_total(
        self, conn
    ):
        records = grants_server.day_records()
        self._interrupted_at_page_2(conn, records)

        shuffled = self._reordered(records)
        assert len(shuffled) == len(records)
        assert len(self._organisations(shuffled)) == len(
            self._organisations(records)
        )
        assert shuffled != records

        requested: list = []
        with client_with(
            grants_server.server(shuffled, requested=requested)
        ) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        assert sorted({p for p, _ in requested}) == [0, 1, 2]
        assert summary["from_page"] == 0
        # The figures add up either way, so the content is what is checked.
        assert [
            r.record["id"] for r in read_window(conn, day_window=DAY_WINDOW)
        ] == [r["id"] for r in self._organisations(shuffled)]
        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            shuffled, pages=3, page_size=200
        )

    def test_a_prefix_with_a_gap_is_not_resumed(self, conn):
        records = grants_server.day_records()
        for number in (0, 2):
            content = grants_server.envelope(
                records, page=number, page_size=200
            )["content"]
            survivors, discarded = bdns.filter_natural_persons(content)
            _save(
                conn,
                survivors,
                page=number,
                discarded=discarded,
                page_size=200,
                total_elements=grants_server.TOTAL,
            )

        requested: list = []
        with client_with(
            grants_server.server(records, requested=requested)
        ) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        assert sorted({p for p, _ in requested}) == [0, 1, 2]
        assert summary["from_page"] == 0
        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            records, pages=3, page_size=200
        )

    def test_a_page_saved_twice_counts_by_its_last_observation(
        self, conn
    ):
        """The older copy of page 0 declares another total. Rows are written by hand because their times matter."""
        # (page, fetched_at, total_elements, records, discarded). The function does not read `content`.
        for page, fetched_at, total, records, discarded in (
            (0, "2026-09-03T10:00:00+00:00", 700, 190, 10),
            (0, "2026-09-03T14:00:00+00:00", 800, 190, 10),
            (1, "2026-09-03T14:00:05+00:00", 800, 185, 15),
        ):
            conn.execute(
                "INSERT INTO l0_pages (source, endpoint, day_window, page_size,"
                " page, fetched_at, total_elements, content, content_hash,"
                " records, discarded_records, source_url, parser_version)"
                " VALUES (%s, %s, %s, 200, %s, %s, %s, '[]', %s, %s, %s, %s, %s)",
                (
                    redacted_pages.SOURCE_BDNS,
                    bdns.GRANTS_ENDPOINT,
                    DAY_WINDOW,
                    page,
                    fetched_at,
                    total,
                    hashlib.sha256(f"page {page}".encode()).hexdigest(),
                    records,
                    discarded,
                    SOURCE_URL,
                    PARSER_VERSION,
                ),
            )
        conn.commit()

        resumption = redacted_pages.stored_resumption(
            conn,
            day_window=DAY_WINDOW,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            page_size=200,
        )

        assert resumption == bdns.Resumption(
            control_page=1,
            received_before=200,
            total_elements=800,
            content_hash=hashlib.sha256(b"page 1").hexdigest(),
            discarded=15,
        )

    def test_a_lagging_page_in_the_middle_of_the_prefix_is_not_resumed(self, conn):
        """Contiguous and short of the total, but only asking for page 1 again can fix it."""
        day = day_of(800)
        for number, declared in ((0, 800), (1, 700), (2, 800)):
            content = grants_server.envelope(
                day, page=number, page_size=200
            )["content"]
            survivors, discarded = bdns.filter_natural_persons(content)
            _save(
                conn,
                survivors,
                page=number,
                discarded=discarded,
                page_size=200,
                total_elements=declared,
            )

        requested: list = []
        with client_with(
            grants_server.server(day, requested=requested)
        ) as client:
            summary = ingest_day(
                conn, client, grants_server.DAY, page_size=200
            )

        assert sorted({p for p, _ in requested}) == [0, 1, 2, 3]
        assert summary["from_page"] == 0
        # The lagging page was asked for again.
        assert coverage(conn, day_window=DAY_WINDOW) == expected_coverage(
            day, pages=4, page_size=200
        )


class TestCurrentSnapshotRowKinds:
    """Two row types, so reading `content` without asking for it raises instead of returning `None`."""

    def test_without_with_content_reading_the_field_raises_attributeerror(self, conn):
        _save(conn, [ONE_ORGANISATION], discarded=5)

        snapshot = redacted_pages._current_snapshot(
            conn,
            day_window=DAY_WINDOW,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
        )

        assert isinstance(snapshot.rows[0], redacted_pages._CurrentRowWithoutContent)
        with pytest.raises(AttributeError):
            _ = snapshot.rows[0].content


class TestTouchedWindows:
    def test_touched_windows_sees_the_repaginated_day_and_not_the_identical_one(self, conn):
        day_a, day_b = "2025-03-12", "2025-03-13"
        before = database_instant(conn)
        _save(conn, [ONE_ORGANISATION], day_window=day_a)
        _save(conn, [ONE_ORGANISATION], day_window=day_b)
        since = database_instant(conn)

        changed = {**ONE_ORGANISATION, "importe": 99.0}
        assert _save(conn, [changed], day_window=day_a) == "modified"
        assert _save(conn, [ONE_ORGANISATION], day_window=day_b) == "unchanged"

        assert redacted_pages.touched_windows(conn, since=since) == [day_a]
        assert redacted_pages.touched_windows(conn, since=before) == [day_a, day_b]
