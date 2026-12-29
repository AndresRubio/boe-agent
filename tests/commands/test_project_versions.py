"""The versions written when a record changes day, page or parser."""

from datetime import date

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
    SOURCE_URL_BASE,
    DAY_WINDOW,
    load_small_day_into_l0,
    load_fixture_into_l0,
    load_instrument_taxonomy,
    require_replaced,
)
from tests.support.event_log import captured


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


class TestDisplacedInTheDriver:
    """The same `id` in L0 under two days, the old one observed first, and the whole range
    projected twice.
    """

    OLD_DAY = date(2026, 9, 4)
    NEW_DAY = date(2026, 9, 5)

    def _l0_with_the_same_grant_under_two_days(self, conn) -> int:
        (id_x,) = load_small_day_into_l0(conn, day_window=self.OLD_DAY.isoformat(), count_rows=1)
        load_small_day_into_l0(conn, day_window=self.NEW_DAY.isoformat(), count_rows=1)
        load_instrument_taxonomy(conn)
        return id_x

    def _versions(self, conn) -> int:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM grants")
            (versions,) = cur.fetchone()
        return versions

    def _quarantine_the_old_copy(self, conn, id_x: int, parser_version: str) -> None:
        (old_copy,) = redacted_pages.read_window(
            conn, day_window=self.OLD_DAY.isoformat()
        )
        quarantine.put_in_quarantine(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=self.OLD_DAY.isoformat(),
            page_size=old_copy.page_size,
            page=old_copy.page,
            fetched_at=old_copy.fetched_at,
            position=old_copy.position,
            origin_id=id_x,
            invariant="value_out_of_range",
            detail="synthetic",
            partial=None,
            parser_version=parser_version,
        )
        conn.commit()

    @pytest.mark.db
    def test_a_second_manual_projection_of_the_range_writes_nothing(self, conn):
        id_x = self._l0_with_the_same_grant_under_two_days(conn)

        first = project_range(conn, self.OLD_DAY, self.NEW_DAY)
        assert (first["new"], first["corrected"], first["displaced"]) == (1, 1, 0)
        versions = self._versions(conn)
        assert versions == 2

        by_window: list[WindowResult] = []
        second = project_range(
            conn, self.OLD_DAY, self.NEW_DAY, on_complete=by_window.append
        )

        assert second["corrected"] == 0
        assert second["displaced"] == 1
        assert second["unchanged"] == 1
        assert second["new"] == 0
        assert second["tombstones"] == 0
        assert self._versions(conn) == versions
        (current,) = versioned_grants.current_rows(conn, day_window=self.NEW_DAY.isoformat())
        assert current["id"] == id_x
        assert versioned_grants.current_rows(conn, day_window=self.OLD_DAY.isoformat()) == []
        for result in by_window:
            assert result.records_read == (
                result.new
                + result.unchanged
                + result.corrected
                + result.reparsed
                + result.displaced
                + result.quarantined
            )
        assert [(r.day_window, r.displaced) for r in by_window] == [
            (self.OLD_DAY.isoformat(), 1),
            (self.NEW_DAY.isoformat(), 0),
        ]

    @pytest.mark.db
    @pytest.mark.parametrize(
        "parser_version",
        ["concesiones/0", project.PARSER_VERSION],
        ids=["another_parser", "todays_parser"],
    )
    def test_a_displaced_copys_pending_quarantine_closes_as_replaced(
        self, conn, parser_version
    ):
        """A pending row on the old copy closes as replaced, not admitted: the pass that finds
        it displaced does not write it, so the record is not in `grants` from there.
        """
        id_x = self._l0_with_the_same_grant_under_two_days(conn)
        project_range(conn, self.OLD_DAY, self.NEW_DAY)
        self._quarantine_the_old_copy(conn, id_x, parser_version)
        (pending,) = quarantine.quarantine_pending(
            conn, day_window=self.OLD_DAY.isoformat()
        )

        result = project_window(conn, day_window=self.OLD_DAY.isoformat())

        assert result.displaced == 1
        assert result.replaced == 1
        require_replaced(conn, pending.id)

    @pytest.mark.db
    def test_reprocess_counts_a_displaced_copys_row_separately(self, conn):
        """It counts as `displaced` and `replaced`, not as still quarantined."""
        id_x = self._l0_with_the_same_grant_under_two_days(conn)
        project_range(conn, self.OLD_DAY, self.NEW_DAY)
        self._quarantine_the_old_copy(conn, id_x, project.PARSER_VERSION)

        summary = reprocess_quarantine(conn, day_window=self.OLD_DAY.isoformat())

        assert summary["displaced"] == 1
        assert summary["still_quarantined"] == 0
        assert summary["replaced"] == 1
        assert quarantine.quarantine_pending(
            conn, day_window=self.OLD_DAY.isoformat()
        ) == []

    @pytest.mark.db
    def test_the_driver_events_carry_the_displaced(self, conn):
        self._l0_with_the_same_grant_under_two_days(conn)
        project_range(conn, self.OLD_DAY, self.NEW_DAY)

        with captured() as events:
            project_range(conn, self.OLD_DAY, self.NEW_DAY)

        assert [(e["day_window"], e["displaced"]) for e in events.named("projection.window")] == [
            (self.OLD_DAY.isoformat(), 1),
            (self.NEW_DAY.isoformat(), 0),
        ]
        (date_range,) = events.named("projection.range")
        assert date_range["displaced"] == 1

    def _l0_page(self, conn, *, day_window, page_size, page, total, records) -> None:
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=day_window,
            page_size=page_size,
            page=page,
            total_elements=total,
            records=records,
            discarded=0,
            source_url=SOURCE_URL_BASE.format(page=page),
        )
        conn.commit()

    def _current_date(self, conn, id_: int) -> date | None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT grant_date FROM grants WHERE id = %s AND valid_to IS NULL", (id_,)
            )
            row = cur.fetchone()
        conn.rollback()
        return None if row is None else row[0]

    @pytest.mark.db
    def test_a_grant_changing_day_is_not_lost_if_the_old_day_is_read_late(
        self, conn
    ):
        """G moves from day A to day B while A's snapshot does not reconcile. Calling G
        displaced then would let A bury it and leave no current version, so B waits.
        """
        a, b = self.OLD_DAY.isoformat(), self.NEW_DAY.isoformat()
        organisations = [
            r for r in grants_server.day_records() if not is_natural_person(r)
        ]
        of_a = [{**r, "fechaConcesion": a} for r in organisations[:6]]
        of_b = [{**organisations[0], "fechaConcesion": b}] + [
            {**r, "fechaConcesion": b} for r in organisations[6:8]
        ]
        g = of_a[0]["id"]
        load_instrument_taxonomy(conn)

        self._l0_page(conn, day_window=a, page_size=3, page=0, total=6, records=of_a[:3])
        self._l0_page(conn, day_window=a, page_size=3, page=1, total=6, records=of_a[3:])
        assert project_window(conn, day_window=a).new == 6

        # G moves to B. A loses G (total 5) and its walk stops after page 0.
        self._l0_page(conn, day_window=a, page_size=3, page=0, total=5, records=of_a[1:4])
        self._l0_page(conn, day_window=b, page_size=3, page=0, total=3, records=of_b)

        summary = project_range(conn, self.OLD_DAY, self.NEW_DAY)

        assert summary["windows_with_failure"] == [a, b]
        assert summary["failure_reasons"][b].startswith("UnreadableForeignDay")
        assert self._current_date(conn, g) == self.OLD_DAY  # L1 is as it was

        # The source finishes the walk of A, without G.
        self._l0_page(conn, day_window=a, page_size=3, page=1, total=5, records=of_a[4:])
        summary = project_range(conn, self.OLD_DAY, self.NEW_DAY)

        assert summary["windows_with_failure"] == []
        assert self._current_date(conn, g) == self.NEW_DAY

    def test_the_range_summary_adds_up_the_displaced(self, monkeypatch):
        def fake_project_window(conn, *, day_window):
            return WindowResult(
                day_window=day_window, records_read=10, new=0, unchanged=0, corrected=0,
                reparsed=0, displaced=int(day_window[-1]), tombstones=0, quarantined=0,
                reopened=0, replaced=0,
            )

        monkeypatch.setattr(project, "project_window", fake_project_window)
        summary = project_range(object(), date(2025, 1, 2), date(2025, 1, 4))

        assert summary["displaced"] == 2 + 3 + 4

    def test_the_window_line_says_how_many_it_displaced(self, capsys):
        project._inform(
            WindowResult(
                day_window=DAY_WINDOW, records_read=11, new=0, unchanged=7, corrected=0,
                reparsed=0, displaced=4, tombstones=0, quarantined=0, reopened=0,
                replaced=0,
            )
        )
        line = capsys.readouterr().out.strip()
        assert "4 displaced" in line, line


@pytest.mark.db
class TestRepaginationFabricatesNoCorrections:
    """`source_url` is in neither `content_hash` nor `row_hash`. Otherwise a re-pagination
    with no change at the source would version every record of the day. The accepted
    price: the row's `source_url` stays at the page that no longer holds it.
    """

    @staticmethod
    def _load_with_url_by_page_size(conn, *, page_size: int) -> None:
        everything = grants_server.day_records()
        for page, start in enumerate(range(0, len(everything), page_size)):
            chunk = everything[start : start + page_size]
            survivors = [r for r in chunk if not is_natural_person(r)]
            redacted_pages.save_page(
                conn,
                source=redacted_pages.SOURCE_BDNS,
                endpoint=bdns.GRANTS_ENDPOINT,
                day_window=DAY_WINDOW,
                page_size=page_size,
                page=page,
                total_elements=len(everything),
                records=survivors,
                discarded=len(chunk) - len(survivors),
                source_url=(
                    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/"
                    f"busqueda?page={page}&pageSize={page_size}"
                    "&fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026"
                ),
            )
        conn.commit()

    def test_repaginating_leaves_291_unchanged_with_the_old_source_url(self, conn):
        self._load_with_url_by_page_size(conn, page_size=200)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=DAY_WINDOW)
        urls_before = {f["id"]: f["source_url"] for f in versioned_grants.current_rows(conn, day_window=DAY_WINDOW)}
        assert {u.split("pageSize=")[1][:3] for u in urls_before.values()} == {"200"}

        self._load_with_url_by_page_size(conn, page_size=100)
        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.unchanged == 291
        assert result.corrected == 0
        assert result.reparsed == 0
        # The stated price: the lineage stays on the old pagination.
        urls_after = {f["id"]: f["source_url"] for f in versioned_grants.current_rows(conn, day_window=DAY_WINDOW)}
        assert urls_after == urls_before

    def test_real_repagination_changes_the_url_of_the_records(self, conn):
        """Without this, the test above would prove nothing."""
        self._load_with_url_by_page_size(conn, page_size=200)
        urls_200 = {r.record["id"]: r.source_url for r in redacted_pages.read_window(conn, day_window=DAY_WINDOW)}

        self._load_with_url_by_page_size(conn, page_size=100)
        urls_100 = {r.record["id"]: r.source_url for r in redacted_pages.read_window(conn, day_window=DAY_WINDOW)}

        assert urls_200.keys() == urls_100.keys()
        assert all(urls_200[id_] != urls_100[id_] for id_ in urls_200)


@pytest.mark.db
class TestReparsedEndToEnd:
    """The parser changes and the raw record does not: every row must be rewritten, or a
    parser fix would deploy without fixing anything while every guard stays green.
    """

    @staticmethod
    def _parser_without_nif(monkeypatch) -> None:
        """The same parser, except that it extracts no NIF. `content_hash`, over the raw
        record, is unchanged.
        """
        monkeypatch.setattr(
            "boe_agent.parsing.grants._extract_nif", lambda beneficiary: None
        )

    def _project_with_the_old_parser(self, conn, monkeypatch) -> WindowResult:
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        with monkeypatch.context() as old_parser:
            self._parser_without_nif(old_parser)
            return project_window(conn, day_window=DAY_WINDOW)

    def test_a_parser_fix_rewrites_the_291_as_reparsed(
        self, conn, monkeypatch
    ):
        first = self._project_with_the_old_parser(conn, monkeypatch)
        assert first.new == 291
        current_before = {f["id"]: f for f in versioned_grants.current_rows(conn, day_window=DAY_WINDOW)}
        assert all(f["beneficiary_nif"] is None for f in current_before.values())

        # No write to L0 between the passes: only the parser changed.
        second = project_window(conn, day_window=DAY_WINDOW)

        assert second.reparsed == 291
        assert second.corrected == 0
        assert second.unchanged == 0
        assert second.new == 0
        assert second.tombstones == 0

        current_after = {f["id"]: f for f in versioned_grants.current_rows(conn, day_window=DAY_WINDOW)}
        assert len(current_after) == 291
        assert all(f["beneficiary_nif"] is not None for f in current_after.values())
        # The raw record has not moved and the values have.
        for id_, row in current_after.items():
            assert row["content_hash"] == current_before[id_]["content_hash"]
            assert row["row_hash"] != current_before[id_]["row_hash"]

    def test_and_leaves_two_versions_of_each_id_without_losing_the_old(
        self, conn, monkeypatch
    ):
        """The badly parsed version is closed, not overwritten."""
        self._project_with_the_old_parser(conn, monkeypatch)

        project_window(conn, day_window=DAY_WINDOW)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*), count(*) FILTER (WHERE valid_to IS NULL) "
                "FROM grants WHERE grant_date = %s",
                (DAY_WINDOW,),
            )
            versions, current_now = cur.fetchone()
        assert versions == 582
        assert current_now == 291

    def test_the_third_replay_rewrites_nothing(self, conn, monkeypatch):
        self._project_with_the_old_parser(conn, monkeypatch)
        project_window(conn, day_window=DAY_WINDOW)

        third = project_window(conn, day_window=DAY_WINDOW)

        assert third.unchanged == 291
        assert third.reparsed == 0
