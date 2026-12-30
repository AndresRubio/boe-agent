"""Quarantine seen from the projection: which row stays open per record, what
`v_coverage` and reprocessing count, and what happens when a record breaks again.
"""

from datetime import date
from decimal import Decimal

import pytest

from boe_agent.commands import project
from boe_agent.commands.project import (
    WindowResult,
    project_range,
    project_window,
    reprocess_quarantine,
)
from boe_agent.db import versioned_grants, quarantine, redacted_pages
from boe_agent.sources import bdns
from boe_agent.sources.bdns import is_natural_person

from tests.support import grants_server
from tests.support.day_in_l0 import (
    GRANT_INSTRUMENT_ID,
    PAGE_SIZE,
    SOURCE_URL_BASE,
    DAY_WINDOW,
    SMALL_WINDOW,
    load_small_day_into_l0,
    load_fixture_into_l0,
    load_l0_with_a_nul_in_one_call,
    load_instrument_taxonomy,
    require_accepted,
    require_replaced,
)
from tests.support.event_log import captured


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


@pytest.mark.db
class TestQuarantineAndReprocessing:
    """Reprocessing from L0 with no network call."""

    def test_incomplete_taxonomy_quarantines_and_reprocessing_admits_them(self, conn):
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))

        first = project_window(conn, day_window=DAY_WINDOW)

        assert first.records_read == 291
        assert first.new == 2  # both GARANTÍA ones
        assert first.quarantined == 289
        pending = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert len(pending) == 289
        assert {f.invariant for f in pending} == {"unknown_instrument"}
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 2

        load_instrument_taxonomy(conn)  # full taxonomy

        summary = reprocess_quarantine(conn)

        assert summary["admitted"] == 289
        assert summary["still_quarantined"] == 0
        assert quarantine.quarantine_pending(conn) == []
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 291

    def test_project_window_closes_the_quarantines_it_has_written(self, conn):
        """A daily sweep calls `project_window`, not the reprocess: it must close the rows of
        the records it writes.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(
            conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID})
        )
        project_window(conn, day_window=DAY_WINDOW)
        assert len(quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)) == 289

        load_instrument_taxonomy(conn)
        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.new == 289
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 291
        assert quarantine.quarantine_pending(conn, day_window=DAY_WINDOW) == []

    def test_a_still_broken_quarantine_is_not_closed_on_reprojection(self, conn):
        """The canary: closing what was written must not close everything pending."""
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(
            conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID})
        )
        project_window(conn, day_window=DAY_WINDOW)

        project_window(conn, day_window=DAY_WINDOW)

        assert len(quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)) == 289

    def test_resolved_markers_travel_with_the_projection_that_justifies_them(
        self, conn, monkeypatch
    ):
        """The marks commit with the write that justifies them. The failure is forced at the
        `commit`, the last thing that happens.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(
            conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID})
        )
        project_window(conn, day_window=DAY_WINDOW)
        load_instrument_taxonomy(conn)

        real_commit = type(conn).commit
        monkeypatch.setattr(
            type(conn),
            "commit",
            lambda self: (_ for _ in ()).throw(RuntimeError("the commit failed")),
        )
        with pytest.raises(RuntimeError):
            project_window(conn, day_window=DAY_WINDOW)
        monkeypatch.setattr(type(conn), "commit", real_commit)
        conn.rollback()

        # Neither the projection nor the marks.
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 2
        assert len(quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)) == 289

    def test_reprocess_without_pending_does_nothing(self, conn):
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=DAY_WINDOW)

        summary = reprocess_quarantine(conn)

        assert summary == {
            "day_windows": 0,
            "admitted": 0,
            "still_quarantined": 0,
            "without_origin_id": 0,
            "without_current_observation": 0,
            "displaced": 0,
            "reopened": 0,
            "replaced": 0,
            "failures": 0,
        }
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 291

    def test_a_store_rejection_on_a_current_id_is_not_marked_resolved(self, conn):
        """An `id` can stay current with its previous version after the store rejects the new
        one, so "is the id current" cannot mark a row resolved: the correction was lost.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=DAY_WINDOW)
        assert quarantine.quarantine_pending(conn) == []

        chunk = grants_server.day_records()[:PAGE_SIZE]
        survivors = [r for r in chunk if not is_natural_person(r)]
        discarded = len(chunk) - len(survivors)
        affected_id = survivors[0]["id"]
        old_face_amount = Decimal(str(survivors[0]["ayudaEquivalente"]))
        contaminated = [
            {**r, "convocatoria": r["convocatoria"] + "\x00", "importe": r["importe"] + 7}
            if r["id"] == affected_id
            else r
            for r in survivors
        ]
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=DAY_WINDOW,
            page_size=PAGE_SIZE,
            page=0,
            total_elements=grants_server.TOTAL,
            records=contaminated,
            discarded=discarded,
            source_url=SOURCE_URL_BASE.format(page=0),
        )

        project_window(conn, day_window=DAY_WINDOW)  # creates the quarantine row
        pending = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert len(pending) == 1
        assert pending[0].origin_id == affected_id
        current_before = next(f for f in versioned_grants.current_rows(conn, day_window=DAY_WINDOW) if f["id"] == affected_id)
        assert current_before["aid_equivalent"] == old_face_amount

        summary = reprocess_quarantine(conn)

        assert summary["admitted"] == 0
        pending_after = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert len(pending_after) == 1
        assert pending_after[0].origin_id == affected_id
        current_one_after = next(f for f in versioned_grants.current_rows(conn, day_window=DAY_WINDOW) if f["id"] == affected_id)
        assert current_one_after["aid_equivalent"] == old_face_amount
        assert current_one_after["version_id"] == current_before["version_id"]

    def test_reordering_within_the_page_does_not_wrongly_admit_the_old_row(self, conn):
        """Comparing only `(page, position)` would close the row because another record now
        sits there. `page_size` and `fetched_at` tell the observations apart.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=DAY_WINDOW)
        assert quarantine.quarantine_pending(conn) == []

        chunk = grants_server.day_records()[:PAGE_SIZE]
        survivors = [r for r in chunk if not is_natural_person(r)]
        discarded = len(chunk) - len(survivors)
        broken_id = survivors[0]["id"]
        contaminated = [
            {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == broken_id else r
            for r in survivors
        ]
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=DAY_WINDOW,
            page_size=PAGE_SIZE,
            page=0,
            total_elements=grants_server.TOTAL,
            records=contaminated,
            discarded=discarded,
            source_url=SOURCE_URL_BASE.format(page=0),
        )
        project_window(conn, day_window=DAY_WINDOW)  # creates the quarantine row, at position 0
        pending_before = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert len(pending_before) == 1
        assert pending_before[0].position == 0
        old_row_id = pending_before[0].id

        # A new observation of the page with the first two survivors swapped: the broken one
        # only moves.
        reordered = [contaminated[1], contaminated[0], *contaminated[2:]]
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=DAY_WINDOW,
            page_size=PAGE_SIZE,
            page=0,
            total_elements=grants_server.TOTAL,
            records=reordered,
            discarded=discarded,
            source_url=SOURCE_URL_BASE.format(page=0),
        )

        summary = reprocess_quarantine(conn)

        assert summary["admitted"] == 0
        assert summary["without_current_observation"] == 1
        # Counted without a current observation, and closed as replaced by its reprojection.
        assert summary["replaced"] == 1
        pending_after = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        # Closed as replaced, never as admitted, and the broken record keeps one open row.
        assert [(f.origin_id, f.position) for f in pending_after] == [(broken_id, 1)]
        require_replaced(conn, old_row_id)
        current = next(f for f in versioned_grants.current_rows(conn, day_window=DAY_WINDOW) if f["id"] == broken_id)
        assert current is not None  # still current with its previous version

    def test_repaginating_to_another_page_size_does_not_admit_the_old_row(self, conn):
        """The whole day observed again as one page: the broken record stays on `page=0`, with
        a `page_size` other than the row's.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=DAY_WINDOW)
        assert quarantine.quarantine_pending(conn) == []

        chunk = grants_server.day_records()[:PAGE_SIZE]
        survivors = [r for r in chunk if not is_natural_person(r)]
        discarded = len(chunk) - len(survivors)
        broken_id = survivors[0]["id"]
        contaminated = [
            {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == broken_id else r
            for r in survivors
        ]
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=DAY_WINDOW,
            page_size=PAGE_SIZE,
            page=0,
            total_elements=grants_server.TOTAL,
            records=contaminated,
            discarded=discarded,
            source_url=SOURCE_URL_BASE.format(page=0),
        )
        project_window(conn, day_window=DAY_WINDOW)  # creates the quarantine row
        pending_before = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert len(pending_before) == 1
        old_row_id = pending_before[0].id

        # The day re-paginated as one page, the broken record still broken.
        everything = grants_server.day_records()
        all_contaminated = [
            {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == broken_id else r
            for r in everything
        ]
        day_survivors = [r for r in all_contaminated if not is_natural_person(r)]
        discarded_of_day = len(all_contaminated) - len(day_survivors)
        new_page_size = grants_server.TOTAL
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=DAY_WINDOW,
            page_size=new_page_size,
            page=0,
            total_elements=grants_server.TOTAL,
            records=day_survivors,
            discarded=discarded_of_day,
            source_url=SOURCE_URL_BASE.format(page=0),
        )

        summary = reprocess_quarantine(conn)

        assert summary["admitted"] == 0
        assert summary["without_current_observation"] == 1
        # Counted without a current observation, and closed as replaced by its reprojection.
        assert summary["replaced"] == 1
        pending_after = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        # One open row, with the new `page_size`; the old one replaced, not admitted.
        assert [(f.origin_id, f.page_size) for f in pending_after] == [
            (broken_id, new_page_size)
        ]
        require_replaced(conn, old_row_id)

    def test_the_detail_tells_a_missing_id_from_an_overflowed_one(self, conn):
        """Two ways leave `origin_id` null and only `detail` tells them apart: no `id` in the
        record (the parser's detail is "id"), or an integer above `2**63-1`, which the
        store rejects and `put_in_quarantine` nulls, adding a note.
        """
        records = grants_server.day_records()
        organisation_ids = [r["id"] for r in records if not is_natural_person(r)]
        no_id_id, overflowed_id = organisation_ids[0], organisation_ids[1]

        def _mutate(r):
            if r["id"] == no_id_id:
                return {k: v for k, v in r.items() if k != "id"}
            if r["id"] == overflowed_id:
                return {**r, "id": 10**19}  # above 2**63-1
            return r

        modified = [_mutate(r) for r in records]
        total = len(modified)
        page = 0
        start = 0
        while start < total:
            chunk = modified[start : start + PAGE_SIZE]
            survivors = [r for r in chunk if not is_natural_person(r)]
            discarded = len(chunk) - len(survivors)
            redacted_pages.save_page(
                conn,
                source=redacted_pages.SOURCE_BDNS,
                endpoint=bdns.GRANTS_ENDPOINT,
                day_window=DAY_WINDOW,
                page_size=PAGE_SIZE,
                page=page,
                total_elements=total,
                records=survivors,
                discarded=discarded,
                source_url=SOURCE_URL_BASE.format(page=page),
            )
            start += PAGE_SIZE
            page += 1
        load_instrument_taxonomy(conn)

        project_window(conn, day_window=DAY_WINDOW)

        pending = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        no_id_pending = [f for f in pending if f.invariant == "missing_required_field"]
        overflowed_pending = [
            f for f in pending if f.invariant == "value_out_of_range" and f.origin_id is None
        ]
        assert len(no_id_pending) == 1
        assert len(overflowed_pending) == 1
        no_id_row, overflowed_row = no_id_pending[0], overflowed_pending[0]

        assert no_id_row.origin_id is None
        assert overflowed_row.origin_id is None
        assert no_id_row.detail == "id"
        assert "[origin_id left out:" in overflowed_row.detail
        assert no_id_row.detail != overflowed_row.detail

    def test_still_broken_null_origin_id_quarantine_counts_as_no_origin_id(self, conn):
        """A still broken row with no `origin_id` is counted apart, since there is no id to
        look it up with.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))
        project_window(conn, day_window=DAY_WINDOW)
        pending = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert len(pending) == 289
        falsified_row = pending[0]
        with conn.cursor() as cur:
            cur.execute("UPDATE quarantine SET origin_id = NULL WHERE id = %s", (falsified_row.id,))
        conn.commit()

        # Left incomplete on purpose: what is checked is the split when nothing resolves.
        summary = reprocess_quarantine(conn)

        assert summary["admitted"] == 0
        assert summary["without_origin_id"] == 1
        assert summary["still_quarantined"] == 288

    def test_a_null_origin_id_quarantine_that_resolves_counts_as_admitted(self, conn):
        """`without_origin_id` is a fact of this pass, not a promise: once written, the row is
        marked resolved like any other.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))
        project_window(conn, day_window=DAY_WINDOW)
        pending = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert len(pending) == 289
        falsified_row = pending[0]
        with conn.cursor() as cur:
            cur.execute("UPDATE quarantine SET origin_id = NULL WHERE id = %s", (falsified_row.id,))
        conn.commit()

        load_instrument_taxonomy(conn)  # full taxonomy: now it resolves

        summary = reprocess_quarantine(conn)

        assert summary["admitted"] == 289
        assert summary["without_origin_id"] == 0
        assert summary["still_quarantined"] == 0
        assert quarantine.quarantine_pending(conn) == []

    def test_failed_reprojection_is_recorded_and_leaves_its_pending_alone(
        self, conn
    ):
        """Two current observations declaring different totals make reprocessing raise
        `IrreconcilableCoverage`, which must count in `failures`.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))
        project_window(conn, day_window=DAY_WINDOW)
        pending_before = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert len(pending_before) == 289

        load_instrument_taxonomy(conn)  # it would resolve but for what follows

        # Page 0 declares a total other than pages 1 and 2.
        chunk = grants_server.day_records()[:PAGE_SIZE]
        survivors = [r for r in chunk if not is_natural_person(r)]
        discarded = len(chunk) - len(survivors)
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=DAY_WINDOW,
            page_size=PAGE_SIZE,
            page=0,
            total_elements=grants_server.TOTAL + 1,
            records=survivors,
            discarded=discarded,
            source_url=SOURCE_URL_BASE.format(page=0),
        )

        with captured() as events:
            summary = reprocess_quarantine(conn)

        assert summary["failures"] == 1
        # The class is logged, the message is not.
        [failed_window] = events.named("projection.window_failed")
        assert failed_window["day_window"] == DAY_WINDOW and failed_window["reprocessing"] is True
        assert failed_window["level"] == "ERROR" and failed_window["reason"]
        assert "error" not in failed_window
        assert summary["day_windows"] == 0
        assert summary["admitted"] == 0
        assert summary["still_quarantined"] == 0
        assert summary["without_origin_id"] == 0
        assert summary["without_current_observation"] == 0
        assert quarantine.quarantine_pending(conn, day_window=DAY_WINDOW) == pending_before


@pytest.mark.db
class TestOneOpenRowPerRecord:
    """The quarantine key carries the L0 observation and the parser, so each projection
    closes what it replaces: a record keeps one open judgement.
    """

    def test_a_repaginated_window_leaves_one_open_row_per_record(self, conn):
        load_instrument_taxonomy(conn)
        broken_id = load_l0_with_a_nul_in_one_call(conn)
        project_window(conn, day_window=DAY_WINDOW)
        (old,) = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)

        # The old row points at a `page_size` the current snapshot no longer has.
        load_l0_with_a_nul_in_one_call(conn, page_size=grants_server.TOTAL)
        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.replaced == 1
        open_rows = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert [(f.origin_id, f.page_size) for f in open_rows] == [
            (broken_id, grants_server.TOTAL)
        ]
        require_replaced(conn, old.id)
        # `v_coverage` counts it once in each term, read here from the projection to the
        # figure.
        assert _grant_coverage(conn, "quarantine") == _attempted_records(conn) == (
            1, 291,
        )
        # Projecting the same observation again replaces nothing.
        assert project_window(conn, day_window=DAY_WINDOW).replaced == 0
        assert quarantine.quarantine_pending(conn, day_window=DAY_WINDOW) == open_rows

    def test_a_new_parser_leaves_one_open_row_per_record(self, conn, monkeypatch):
        load_instrument_taxonomy(conn)
        broken_id = load_l0_with_a_nul_in_one_call(conn)
        project_window(conn, day_window=DAY_WINDOW)
        (old,) = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)

        # The same observation, another parser: the record still is not written.
        new_value = f"{old.parser_version}+b3"
        monkeypatch.setattr(project, "PARSER_VERSION", new_value)
        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.replaced == 1
        (open_item,) = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert (open_item.origin_id, open_item.parser_version) == (broken_id, new_value)
        assert (open_item.page_size, open_item.page, open_item.fetched_at, open_item.position) == (
            old.page_size, old.page, old.fetched_at, old.position,
        )
        require_replaced(conn, old.id)

    def test_what_was_written_closes_as_admitted_even_from_another_parser(
        self, conn, monkeypatch
    ):
        """What was admitted wins: checking the parser before `written` would close all 289 as
        replaced.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))
        project_window(conn, day_window=DAY_WINDOW)
        old = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert len(old) == 289

        load_instrument_taxonomy(conn)
        monkeypatch.setattr(project, "PARSER_VERSION", f"{old[0].parser_version}+b3")
        result = project_window(conn, day_window=DAY_WINDOW)

        assert (result.new, result.quarantined, result.replaced) == (289, 0, 0)
        assert quarantine.quarantine_pending(conn, day_window=DAY_WINDOW) == []
        for row in old:
            require_accepted(conn, row.id)

    def test_a_window_left_without_records_closes_the_replaced(self, conn):
        """A window left with no records was judged too, so the row of an earlier observation
        is replaced. The state is built through L0 and the store, not SQL.
        """
        (record_id,) = load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=1)
        (l0_record,) = redacted_pages.read_window(conn, day_window=SMALL_WINDOW)
        quarantine.put_in_quarantine(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=SMALL_WINDOW,
            page_size=l0_record.page_size,
            page=l0_record.page,
            fetched_at=l0_record.fetched_at,
            position=l0_record.position,
            origin_id=record_id,
            invariant="value_out_of_range",
            detail="synthetic",
            partial=None,
            parser_version=project.PARSER_VERSION,
        )
        conn.commit()
        (old,) = quarantine.quarantine_pending(conn, day_window=SMALL_WINDOW)
        # A new observation of the page with no organisation.
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=SMALL_WINDOW,
            page_size=PAGE_SIZE,
            page=0,
            total_elements=1,
            records=[],
            discarded=1,
            source_url=SOURCE_URL_BASE.format(page=0),
        )

        result = project_window(conn, day_window=SMALL_WINDOW)

        assert (result.records_read, result.replaced) == (0, 1)
        assert quarantine.quarantine_pending(conn, day_window=SMALL_WINDOW) == []
        require_replaced(conn, old.id)

    def test_a_row_from_another_endpoint_is_not_of_this_projection(self, conn):
        """This projection judges only what it reads, `bdns` and `GRANTS_ENDPOINT`: a row for
        another endpoint is nobody's to replace.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        other_endpoint = bdns.LARGE_BENEFICIARIES_ENDPOINT
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=other_endpoint,
            day_window=DAY_WINDOW,
            page_size=PAGE_SIZE,
            page=0,
            total_elements=1,
            records=[{"id": 1, "beneficiario": "G11111111 MADE UP ENTITY"}],
            discarded=0,
            source_url="https://fixture/other-endpoint",
        )
        with conn.cursor() as cur:
            cur.execute(
                "SELECT fetched_at FROM l0_pages WHERE endpoint = %s", (other_endpoint,)
            )
            (fetched_at,) = cur.fetchone()
        quarantine.put_in_quarantine(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=other_endpoint,
            day_window=DAY_WINDOW,
            page_size=PAGE_SIZE,
            page=0,
            fetched_at=fetched_at,
            position=0,
            origin_id=1,
            invariant="value_out_of_range",
            detail="synthetic",
            partial=None,
            parser_version="other/1",
        )
        conn.commit()
        (foreign,) = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)

        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.replaced == 0
        assert quarantine.quarantine_pending(conn, day_window=DAY_WINDOW) == [foreign]

    def test_the_window_line_says_how_many_it_replaced(self, capsys):
        project._inform(
            WindowResult(
                day_window=DAY_WINDOW, records_read=11, new=8, unchanged=0, corrected=0,
                reparsed=0, displaced=0, tombstones=0, quarantined=3, reopened=1,
                replaced=7,
            )
        )
        line = capsys.readouterr().out.strip()
        assert "3 quarantined" in line and "7 replaced" in line, line

    def test_the_range_summary_adds_up_the_replaced(self, conn, monkeypatch):
        def fake_project_window(conn, *, day_window):
            return WindowResult(
                day_window=day_window, records_read=10, new=10, unchanged=0, corrected=0,
                reparsed=0, displaced=0, tombstones=0, quarantined=0,
                reopened=0, replaced=int(day_window[-1]),
            )

        monkeypatch.setattr(project, "project_window", fake_project_window)
        summary = project_range(conn, date(2025, 1, 2), date(2025, 1, 4))

        assert summary["replaced"] == 2 + 3 + 4


def _grant_coverage(conn, figure: str) -> tuple:
    """`(numerator, denominator)` of a `v_coverage` row with no window."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = %s AND day_window IS NULL",
            (figure,),
        )
        return cur.fetchone()


def _attempted_records(conn) -> tuple[int, int]:
    """The `grants / quarantine` pair counted in Python: open records, and their union
    with the current grants. A record is its `id` in its window.
    """
    open_entries = {
        (f.day_window, f.origin_id) for f in quarantine.quarantine_pending(conn)
    }
    with conn.cursor() as cur:
        cur.execute("SELECT grant_date, id FROM grants WHERE valid_to IS NULL")
        current_rows = {(date_value.isoformat(), id_) for date_value, id_ in cur.fetchall()}
    return len(open_entries), len(open_entries | current_rows)


@pytest.mark.db
class TestCoverageCountsEachRecordOnce:
    """From the projection to the figure: a record with a current previous version and a
    quarantined new observation is one attempted record.
    """

    def test_a_record_with_its_previous_version_current_counts_once(self, conn):
        """Written clean, then broken in the next observation: one record, in quarantine and
        current.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=DAY_WINDOW)
        broken_id = load_l0_with_a_nul_in_one_call(conn)
        project_window(conn, day_window=DAY_WINDOW)

        assert broken_id in {f["id"] for f in versioned_grants.current_rows(conn, day_window=DAY_WINDOW)}
        assert _grant_coverage(conn, "quarantine") == _attempted_records(conn) == (1, 291)
        assert _grant_coverage(conn, "quarantine with a current grant") == (1, 1)


def _reflection(conn) -> tuple:
    return _grant_coverage(conn, "L0 windows not reflected in L1")


def _counted_reflection(conn) -> tuple[int, int]:
    """The same figure counted in Python: what each window's snapshot holds against what
    L1 holds of it.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT day_window FROM l0_pages")
        day_windows = [v for (v,) in cur.fetchall()]
        cur.execute("SELECT grant_date, id FROM grants WHERE valid_to IS NULL")
        in_l1 = {(date_value.isoformat(), id_) for date_value, id_ in cur.fetchall()}
    in_l1 |= {(f.day_window, f.origin_id) for f in quarantine.quarantine_pending(conn)}
    without_reflection = [
        v
        for v in day_windows
        if redacted_pages.coverage(conn, day_window=v)["records"]
        != sum(1 for day_window, _ in in_l1 if day_window == v)
    ]
    return len(without_reflection), len(day_windows)


@pytest.mark.db
class TestL0ReflectionInL1:
    """`L0 windows not reflected in L1` shows a fetched window until it is projected, and
    again when a new observation changes the count.
    """

    def test_fetch_projected_and_re_observed(self, conn):
        load_instrument_taxonomy(conn)
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        assert _reflection(conn) == _counted_reflection(conn) == (1, 1)

        project_window(conn, day_window=SMALL_WINDOW)
        assert _reflection(conn) == _counted_reflection(conn) == (0, 1)

        # The source publishes one less: L0 knows and L1 does not yet.
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=9)
        assert _reflection(conn) == _counted_reflection(conn) == (1, 1)

        project_window(conn, day_window=SMALL_WINDOW)
        assert _reflection(conn) == _counted_reflection(conn) == (0, 1)

    def test_what_stays_in_quarantine_is_also_reflection(self, conn):
        """A record held in quarantine is reflected in L1."""
        load_instrument_taxonomy(conn)
        load_l0_with_a_nul_in_one_call(conn)
        project_window(conn, day_window=DAY_WINDOW)

        assert len(quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)) == 1
        assert _reflection(conn) == _counted_reflection(conn) == (0, 1)


@pytest.mark.db
class TestBreakageOnAResolvedRow:
    """A new breakage on a resolved row collides with its key, which has no
    `resolved_at`: unless it is reopened, the record is in neither table. Reaching that
    takes breaking, fixing, reprocessing and breaking again.
    """

    def _break_fix_and_reprocess(self, conn) -> None:
        """The fixture's window with 291 current rows and 289 quarantine rows resolved."""
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(
            conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID})
        )
        project_window(conn, day_window=DAY_WINDOW)
        load_instrument_taxonomy(conn)
        summary = reprocess_quarantine(conn)
        assert summary["admitted"] == 289
        assert quarantine.quarantine_pending(conn) == []
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 291

    def test_the_next_breakage_is_recorded_and_counted_as_reopened(self, conn):
        self._break_fix_and_reprocess(conn)

        # The same 289 break again, on the same observation and parser.
        load_instrument_taxonomy(
            conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID})
        )

        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.quarantined == 289
        assert result.reopened == 289
        # Counted against the database, not another counter.
        assert result.quarantined == len(
            quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        )
        # And they stay current with their previous values, not buried.
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 291

    def test_and_reprocessing_recovers_them_again(self, conn):
        """Without the reopening, reprocessing would report nothing to do while 289 records
        live only in L0.
        """
        self._break_fix_and_reprocess(conn)
        load_instrument_taxonomy(
            conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID})
        )
        project_window(conn, day_window=DAY_WINDOW)

        load_instrument_taxonomy(conn)
        summary = reprocess_quarantine(conn)

        assert summary["day_windows"] == 1
        assert summary["admitted"] == 289
        assert quarantine.quarantine_pending(conn) == []
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 291

    def test_reopening_does_not_silently_erase_that_it_was_resolved(self, conn):
        """Reopening overwrites `resolved_at`, which is a fact, so it is kept in `detail`."""
        self._break_fix_and_reprocess(conn)
        # As Postgres formats it in this session, which is what the reopening note appends.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, resolved_at::text FROM quarantine WHERE day_window = %s",
                (DAY_WINDOW,),
            )
            previous_resolved_at = dict(cur.fetchall())
        assert len(previous_resolved_at) == 289
        assert None not in previous_resolved_at.values()
        load_instrument_taxonomy(
            conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID})
        )

        project_window(conn, day_window=DAY_WINDOW)

        pending = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert len(pending) == 289
        assert all("reopened" in f.detail for f in pending)
        assert all(f.invariant == "unknown_instrument" for f in pending)
        # The whole mark of that row's earlier resolution, compared with what was read: the
        # only timestamp in `detail` is a `now()`.
        for row in pending:
            assert row.detail.endswith(
                f"previous resolved_at: {previous_resolved_at[row.id]}]"
            ), row.detail

    def test_an_ordinary_replay_does_not_count_as_reopened(self, conn):
        """The canary: `reopened` must not count every key collision of a normal replay."""
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(
            conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID})
        )
        first = project_window(conn, day_window=DAY_WINDOW)
        assert first.quarantined == 289
        assert first.reopened == 0

        second = project_window(conn, day_window=DAY_WINDOW)

        assert second.quarantined == 289
        assert second.reopened == 0
        assert len(quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)) == 289

    def test_the_driver_does_not_swallow_an_unknown_outcome(self, monkeypatch):
        """An unknown outcome is not counted as zero."""
        with pytest.raises(AssertionError) as excinfo:
            project._count_reopened("an_outcome_that_does_not_exist")

        assert "does not know how to handle" in str(excinfo.value)
        assert project._count_reopened(quarantine.QUARANTINE_INSERTED) == 0
        assert project._count_reopened(quarantine.QUARANTINE_REPLAY) == 0
        assert project._count_reopened(quarantine.QUARANTINE_REOPENED) == 1
