"""`--accept-shrinkage`, from its arguments to the projection that applies it."""

from datetime import date, datetime, timedelta, timezone

import pytest

from boe_agent.commands import project, run_projection
from boe_agent.commands.project import acceptance_covers_snapshot, project_window
from boe_agent.db import versioned_grants, counts, shrinkages, redacted_pages
from boe_agent.db.shrinkages import ProjectedSnapshot
from boe_agent.db.redacted_pages import DeclaredTotal
from boe_agent.sources import bdns
from boe_agent.sources.bdns import is_natural_person
from boe_agent.parsing.grants import EmptyInstrumentTaxonomy

from tests.support import grants_server
from tests.support.connections import open_without_lock
from tests.support.day_in_l0 import (
    L0_INSTANT,
    PAGE_SIZE,
    SOURCE_URL_BASE,
    SMALL_WINDOW,
    load_small_day_into_l0,
    load_instrument_taxonomy,
    sample_grant,
    unexpected_rejection,
    last_page_of,
)
from tests.support.sql_spy import SQLSpy


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


class TestAcceptanceCoversSnapshot:
    """Only an acceptance of the snapshot's total covers the whole shrinkage."""

    T0 = datetime(2026, 9, 4, 8, tzinfo=timezone.utc)

    def _declared(self, total: int) -> DeclaredTotal:
        return DeclaredTotal(total, self.T0, None)

    def _accepted(self, total: int) -> shrinkages.AcceptedShrinkage:
        return shrinkages.AcceptedShrinkage(total, self.T0 + timedelta(hours=1), "seen")

    def test_it_covers_when_the_total_is_the_snapshots(self):
        assert acceptance_covers_snapshot(self._accepted(4), self._declared(4), None)

    def test_it_does_not_cover_another_total_no_acceptance_or_no_snapshot(self):
        assert not acceptance_covers_snapshot(self._accepted(5), self._declared(4), None)
        assert not acceptance_covers_snapshot(None, self._declared(4), None)
        assert not acceptance_covers_snapshot(self._accepted(4), None, None)

    def test_an_acceptance_already_spent_does_not_cover(self):
        """The projection that applied it recorded its snapshot at the same instant."""
        accepted = self._accepted(4)
        assert not acceptance_covers_snapshot(
            accepted, self._declared(4), accepted.accepted_at
        )
        assert acceptance_covers_snapshot(
            accepted, self._declared(4), accepted.accepted_at - timedelta(seconds=1)
        )

    def test_an_acceptance_of_zero_does_not_cover_a_snapshot_with_records(self):
        """The empty day projects without reading the snapshot."""
        assert not acceptance_covers_snapshot(self._accepted(0), self._declared(4), None)


class TestAcceptShrinkageArguments:
    """Arguments are checked before connecting: the failing double of `open_for_writing` proves it."""

    @pytest.mark.parametrize(
        "arguments",
        [
            pytest.param(["--accept-shrinkage"], id="solo_el_flag"),
            pytest.param(["--accept-shrinkage", "2026-09-04", "4"], id="sin_motivo"),
            pytest.param(
                ["--accept-shrinkage", "2026-09-04", "4", "seen", "de_mas"], id="argumento_de_mas"
            ),
            pytest.param(["--accept-shrinkage", "2026-13-04", "4", "seen"], id="dia_imposible"),
            pytest.param(["--accept-shrinkage", "yesterday", "4", "seen"], id="dia_no_es_fecha"),
            pytest.param(
                ["--accept-shrinkage", "2026-09-04", "cuatro", "seen"], id="total_no_numerico"
            ),
            pytest.param(["--accept-shrinkage", "2026-09-04", "-3", "seen"], id="total_negativo"),
            pytest.param(["--accept-shrinkage", "2026-09-04", "4.5", "seen"], id="total_decimal"),
            pytest.param(["--accept-shrinkage", "2026-09-04", "4", "   "], id="motivo_en_blanco"),
        ],
    )
    def test_a_wrong_usage_exits_without_connecting(self, monkeypatch, arguments):
        def do_not_connect():
            raise AssertionError("should not have connected")

        monkeypatch.setattr(project, "open_for_writing", do_not_connect)
        monkeypatch.setattr("sys.argv", ["projection", *arguments])

        with pytest.raises(SystemExit) as excinfo:
            project._main()

        assert excinfo.value.code not in (0, None)

    def test_a_correct_usage_is_read_in_full(self):
        assert project._accept_shrinkage_arguments(
            ["--accept-shrinkage", "2026-09-04", "4", "  I saw it on the website  "]
        ) == ("2026-09-04", 4, "I saw it on the website")
        assert project._accept_shrinkage_arguments(
            ["--accept-shrinkage", "2026-09-04", "0", "empty"]
        ) == ("2026-09-04", 0, "empty")

    def test_another_command_is_not_its_own(self):
        assert project._accept_shrinkage_arguments(["2026-09-01", "2026-09-12"]) is None
        assert project._accept_shrinkage_arguments(["--reprocess-quarantine"]) is None
        assert project._accept_shrinkage_arguments([]) is None


def _load_ids_into_l0(conn, *, day_window: str, positions: list[int]) -> list[int]:
    """A new observation of the day's only page with the fixture records at `positions`,
    so a day can lose some ids and gain others.
    """
    organisations = [
        {**r, "fechaConcesion": day_window}
        for r in grants_server.day_records()
        if not is_natural_person(r)
    ]
    records = [organisations[i] for i in positions]
    redacted_pages.save_page(
        conn,
        source=redacted_pages.SOURCE_BDNS,
        endpoint=bdns.GRANTS_ENDPOINT,
        day_window=day_window,
        page_size=PAGE_SIZE,
        page=0,
        total_elements=len(records),
        records=records,
        discarded=0,
        source_url=SOURCE_URL_BASE.format(page=0),
    )
    conn.commit()
    return [r["id"] for r in records]


def _rows_of(conn, table_name: str, day_window: str = SMALL_WINDOW) -> int:
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {table_name} WHERE day_window = %s", (day_window,))
        (count,) = cur.fetchone()
    conn.rollback()
    return count


def _version_rows(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM grants")
        (count,) = cur.fetchone()
    conn.rollback()
    return count


@pytest.mark.db
class TestAcceptShrinkage:
    """What the automatic rule leaves unapplied, a person applies, in one transaction."""

    def _a_day_of_ten_that_loses_six_and_gains_two(self, conn) -> list[int]:
        """Ten records in L1, then the source publishes four, two old and two new. A
        shrinkage of six does not cover the eight tombstones the batch asks for.
        """
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        return _load_ids_into_l0(conn, day_window=SMALL_WINDOW, positions=[0, 1, 10, 11])

    def _confirm_the_shrinkage(self, conn, *, total: int) -> None:
        counts.record_observation(
            conn,
            day_window=SMALL_WINDOW,
            action=counts.ACTION_UNCHANGED,
            total_elements=total,
            error_action=None,
            observed_at=last_page_of(conn, SMALL_WINDOW) + timedelta(hours=13),
        )
        conn.commit()

    def _the_ledger_says(
        self,
        conn,
        *,
        action: str,
        total: int | None = None,
        error: str | None = None,
        error_action: str | None = None,
        after_the_page: timedelta = timedelta(minutes=1),
    ) -> None:
        """A `daily_counts` row observed `after_the_page` of L0's newest page."""
        counts.record_observation(
            conn,
            day_window=SMALL_WINDOW,
            action=action,
            total_elements=total,
            error=error,
            error_action=error_action,
            observed_at=last_page_of(conn, SMALL_WINDOW) + after_the_page,
        )
        conn.commit()

    def _source_answered_zero(self, conn) -> None:
        """What the sweep records when the probe declares 0 for a day L0 holds."""
        self._the_ledger_says(
            conn,
            action=counts.ACTION_FAILED,
            error=f"{bdns.EmptyWindow.__name__}: the source declares 0 records",
        )

    def _a_projected_day_of_ten(self, conn) -> None:
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)

    def test_a_shrinkage_above_its_bound_is_not_applied_without_acceptance(self, conn):
        """Even a confirmed bound of 6 leaves out eight tombstones: it mixes losses with new
        records.
        """
        self._a_day_of_ten_that_loses_six_and_gains_two(conn)
        self._confirm_the_shrinkage(conn, total=4)

        with pytest.raises(versioned_grants.ShrunkWindow) as excinfo:
            project_window(conn, day_window=SMALL_WINDOW)

        assert "allows 6 tombstone(s)" in str(excinfo.value)
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10
        assert _rows_of(conn, "accepted_shrinkages") == 0

    def test_accepted_at_the_snapshot_total_it_projects_with_tombstones(self, conn):
        ids = self._a_day_of_ten_that_loses_six_and_gains_two(conn)
        self._confirm_the_shrinkage(conn, total=4)
        with pytest.raises(versioned_grants.ShrunkWindow):
            project_window(conn, day_window=SMALL_WINDOW)

        result = project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=4, reason="I saw it on the website"
        )

        assert (result.tombstones, result.new, result.unchanged) == (8, 2, 2)
        assert {f["id"] for f in versioned_grants.current_rows(
            conn, day_window=SMALL_WINDOW
        )} == set(ids)
        accepted = shrinkages.last_accepted_shrinkage(conn, day_window=SMALL_WINDOW)
        assert (accepted.total_elements, accepted.reason) == (4, "I saw it on the website")
        # The anchor becomes the snapshot the projection read.
        assert shrinkages.last_projected_snapshot(
            conn, day_window=SMALL_WINDOW
        ) == ProjectedSnapshot(4, last_page_of(conn, SMALL_WINDOW))

    def test_the_acceptance_is_spent_and_a_later_burial_raises_again(self, conn):
        """Five current versions of other ids appear under the day. The acceptance is spent,
        so the bound is 0 again and `ShrunkWindow` stops the burial.
        """
        self._a_day_of_ten_that_loses_six_and_gains_two(conn)
        project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=4, reason="seen"
        )
        foreign = [
            sample_grant(
                id_=900_000_000 + i, grant_date=date.fromisoformat(SMALL_WINDOW)
            )
            for i in range(5)
        ]
        versioned_grants.save_grants(
            conn,
            day_window=SMALL_WINDOW,
            grants=foreign,
            provenance_by_id={
                c.id: versioned_grants.L0Provenance("https://fixture/manual", L0_INSTANT)
                for c in foreign
            },
            quarantine_record=unexpected_rejection,
            quarantined_ids=(),
            # The seed buries the four: L1 keeps five foreign ones, which the next projection
            # would have to bury.
            consented_tombstones=4,
        )
        conn.commit()

        with pytest.raises(versioned_grants.ShrunkWindow):
            project_window(conn, day_window=SMALL_WINDOW)

        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 5

    def test_a_snapshot_that_is_already_the_anchor_is_not_accepted(self, conn):
        """L1 already reflects the snapshot, so the acceptance would never be spent."""
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)

        with pytest.raises(project.InvalidAcceptance, match="there is no shrinkage to accept"):
            project.accept_shrinkage_and_project(
                conn, day_window=SMALL_WINDOW, total_elements=10, reason="seen"
            )

        assert _rows_of(conn, "accepted_shrinkages") == 0

    def test_the_pipeline_projects_again_a_zero_that_expired(self, conn):
        """The source says 0, a person accepts, then the same ten return. The probe matches
        L0's old snapshot and records `unchanged`, so only the ledger expires the 0. The
        pipeline must still pick the day and bring the ten back.
        """
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        counts.record_observation(
            conn, day_window=SMALL_WINDOW, action=counts.ACTION_FAILED,
            error="EmptyWindow: the source declares 0 records",
            observed_at=last_page_of(conn, SMALL_WINDOW) + timedelta(hours=1),
        )
        conn.commit()
        project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=0, reason="the website shows it empty"
        )
        assert versioned_grants.current_rows(conn, day_window=SMALL_WINDOW) == []
        accepted = shrinkages.last_accepted_shrinkage(conn, day_window=SMALL_WINDOW)
        counts.record_observation(
            conn, day_window=SMALL_WINDOW, action=counts.ACTION_UNCHANGED,
            total_elements=10, observed_at=accepted.accepted_at + timedelta(hours=24),
        )
        conn.commit()
        assert shrinkages.windows_with_expired_zero(conn) == [SMALL_WINDOW]
        conn.rollback()

        outcome = run_projection.project_source(
            conn, "bdns", started_at=accepted.accepted_at + timedelta(hours=25)
        )

        assert SMALL_WINDOW not in outcome.unprojected
        assert outcome.tallies.get("new") == 10
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10
        # And it leaves the list: the anchor is already the snapshot read.
        assert shrinkages.windows_with_expired_zero(conn) == []

    def test_a_zero_that_still_holds_is_not_projected_again(self, conn):
        """While the 0 holds, the pipeline does not pick it this way."""
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        counts.record_observation(
            conn, day_window=SMALL_WINDOW, action=counts.ACTION_EMPTY,
            error="EmptyWindow: the source declares 0 records",
            observed_at=last_page_of(conn, SMALL_WINDOW) + timedelta(hours=1),
        )
        conn.commit()
        project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=0, reason="the website shows it empty"
        )

        assert shrinkages.windows_with_expired_zero(conn) == []

    def test_project_reads_the_acceptance_and_never_writes_it(self, conn):
        """An ordinary projection afterwards writes nothing and adds no acceptance row."""
        self._a_day_of_ten_that_loses_six_and_gains_two(conn)
        project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=4, reason="seen"
        )

        project_window(conn, day_window=SMALL_WINDOW)

        assert _rows_of(conn, "accepted_shrinkages") == 1

    def test_an_acceptance_older_than_the_last_l0_page_is_not_applied(self, conn):
        """The person saw 4 and the source then served something else: what was not seen is
        not accepted.
        """
        self._a_day_of_ten_that_loses_six_and_gains_two(conn)
        shrinkages.accept_shrinkage(conn, day_window=SMALL_WINDOW, total_elements=4, reason="seen")
        conn.commit()
        _load_ids_into_l0(conn, day_window=SMALL_WINDOW, positions=[0, 1, 10, 12])

        with pytest.raises(versioned_grants.ShrunkWindow):
            project_window(conn, day_window=SMALL_WINDOW)

        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10

    def test_a_day_accepted_empty_buries_all_even_if_l0_holds_records(self, conn):
        self._a_projected_day_of_ten(conn)
        self._source_answered_zero(conn)

        result = project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=0, reason="the website shows it empty"
        )

        assert (result.tombstones, result.records_read) == (10, 0)
        assert versioned_grants.current_rows(conn, day_window=SMALL_WINDOW) == []
        assert redacted_pages.read_window(conn, day_window=SMALL_WINDOW), (
            "premise: L0 still holds the old day"
        )
        # The anchor is the empty day, at the acceptance's instant.
        anchor = shrinkages.last_projected_snapshot(conn, day_window=SMALL_WINDOW)
        assert anchor == ProjectedSnapshot(
            0, shrinkages.last_accepted_shrinkage(conn, day_window=SMALL_WINDOW).accepted_at
        )

    def test_a_day_accepted_empty_is_not_rewritten_on_reprojection(
        self, conn, monkeypatch
    ):
        self._a_projected_day_of_ten(conn)
        self._source_answered_zero(conn)
        project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=0, reason="empty"
        )
        versions = _version_rows(conn)
        spy = SQLSpy(monkeypatch)

        result = project_window(conn, day_window=SMALL_WINDOW)

        assert (result.tombstones, result.new, result.corrected) == (0, 0, 0)
        assert spy.writes() == []
        assert _version_rows(conn) == versions
        assert _rows_of(conn, "projected_snapshots") == 2  # the earlier 10 and the accepted 0

    def test_accepted_zero_expires_when_source_returns_the_same_records(
        self, conn
    ):
        """A person accepts 0 while BDNS wrongly declares it. BDNS recovers with the same ten,
        so only an `unchanged` row shows it: the acceptance must expire with it.
        """
        self._a_projected_day_of_ten(conn)
        self._source_answered_zero(conn)
        result = project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=0, reason="the website shows it empty"
        )
        assert result.tombstones == 10
        assert versioned_grants.current_rows(conn, day_window=SMALL_WINDOW) == []

        counts.record_observation(
            conn,
            day_window=SMALL_WINDOW,
            action=counts.ACTION_UNCHANGED,
            total_elements=10,
            observed_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        conn.commit()
        assert shrinkages.current_acceptance(conn, day_window=SMALL_WINDOW) is None
        conn.rollback()

        round_trip = project_window(conn, day_window=SMALL_WINDOW)

        assert (round_trip.records_read, round_trip.new) == (10, 10)
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10

    def test_no_zero_accepted_on_a_day_whose_source_never_said_zero(self, conn):
        """On a healthy day a mistyped `0` would bury everything."""
        self._a_projected_day_of_ten(conn)
        self._the_ledger_says(conn, action=counts.ACTION_UNCHANGED, total=10)

        with pytest.raises(project.InvalidAcceptance, match="did not declare 0"):
            project.accept_shrinkage_and_project(
                conn, day_window=SMALL_WINDOW, total_elements=0, reason="I picked the wrong day"
            )

        assert _rows_of(conn, "accepted_shrinkages") == 0
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10

    @pytest.mark.parametrize(
        "last_row",
        [
            pytest.param(None, id="el_libro_no_dice_nada_del_dia"),
            pytest.param(
                dict(action=counts.ACTION_FAILED, error="IncompletePagination: faltan"),
                id="un_fallo_que_no_es_un_cero",
            ),
            pytest.param(
                dict(action=counts.ACTION_FAILED, total=10, error_action="Timeout: x"),
                id="un_fallo_posterior_a_la_sonda_con_total",
            ),
            pytest.param(
                dict(
                    action=counts.ACTION_FAILED,
                    error=f"{bdns.EmptyWindow.__name__}: 0",
                    after_the_page=-timedelta(hours=1),
                ),
                id="un_cero_anterior_a_la_ultima_pagina",
            ),
        ],
    )
    def test_a_zero_is_refused_if_the_last_ledger_row_does_not_say_it(self, conn, last_row):
        self._a_projected_day_of_ten(conn)
        if last_row is not None:
            self._the_ledger_says(conn, **last_row)

        with pytest.raises(project.InvalidAcceptance):
            project.accept_shrinkage_and_project(
                conn, day_window=SMALL_WINDOW, total_elements=0, reason="seen"
            )

        assert _rows_of(conn, "accepted_shrinkages") == 0

    def test_the_newest_ledger_row_rules_not_an_old_zero(self, conn):
        """A zero followed by a complete observation with records: the source no longer says 0."""
        self._a_projected_day_of_ten(conn)
        self._source_answered_zero(conn)
        self._the_ledger_says(
            conn,
            action=counts.ACTION_UNCHANGED,
            total=10,
            after_the_page=timedelta(minutes=2),
        )

        with pytest.raises(project.InvalidAcceptance):
            project.accept_shrinkage_and_project(
                conn, day_window=SMALL_WINDOW, total_elements=0, reason="seen"
            )

    def test_a_zero_is_accepted_with_an_empty_probe_in_the_ledger(self, conn):
        self._a_projected_day_of_ten(conn)
        self._the_ledger_says(
            conn, action=counts.ACTION_EMPTY, error=f"{bdns.EmptyWindow.__name__}: 0"
        )

        result = project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=0, reason="empty"
        )

        assert result.tombstones == 10

    def test_a_zero_with_nothing_in_l0_is_accepted_as_before(self, conn):
        """With no page in L0 there is nothing to compare or bury."""
        result = project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=0, reason="empty"
        )

        assert (result.records_read, result.tombstones) == (0, 0)
        assert _rows_of(conn, "accepted_shrinkages") == 1

    def test_a_total_the_source_already_refuted_is_not_accepted(self, conn):
        """L1 holds ten and a walk leaves a snapshot of four. The next probe sees ten again
        and fails: accepting four would bury six grants still published.
        """
        self._a_projected_day_of_ten(conn)
        _load_ids_into_l0(conn, day_window=SMALL_WINDOW, positions=[0, 1, 2, 3])
        self._the_ledger_says(
            conn,
            action=counts.ACTION_FAILED,
            total=10,
            error_action="IncompletePagination: x",
            after_the_page=timedelta(hours=24),
        )

        with pytest.raises(project.InvalidAcceptance, match="declares 10"):
            project.accept_shrinkage_and_project(
                conn, day_window=SMALL_WINDOW, total_elements=4, reason="yesterday"
            )

        assert _rows_of(conn, "accepted_shrinkages") == 0
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10

    def test_a_total_confirmed_by_the_last_totalled_observation_is_accepted(self, conn):
        """The newest row with a total matches; a later one with no total does not count."""
        self._a_projected_day_of_ten(conn)
        _load_ids_into_l0(conn, day_window=SMALL_WINDOW, positions=[0, 1, 2, 3])
        self._the_ledger_says(
            conn,
            action=counts.ACTION_FAILED,
            total=10,
            error_action="Timeout: x",
            after_the_page=timedelta(hours=1),
        )
        self._the_ledger_says(
            conn,
            action=counts.ACTION_UNCHANGED,
            total=4,
            after_the_page=timedelta(hours=2),
        )
        self._the_ledger_says(
            conn,
            action=counts.ACTION_FAILED,
            error="ErrorDeRed: x",
            after_the_page=timedelta(hours=3),
        )

        result = project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=4, reason="seen"
        )

        assert result.tombstones == 6

    def test_row_with_other_total_before_snapshot_does_not_refute_acceptance(self, conn):
        """The probe that saw ten predates the walk that left four."""
        self._a_projected_day_of_ten(conn)
        self._the_ledger_says(
            conn,
            action=counts.ACTION_UNCHANGED,
            total=10,
            after_the_page=-timedelta(hours=1),
        )
        _load_ids_into_l0(conn, day_window=SMALL_WINDOW, positions=[0, 1, 2, 3])

        result = project.accept_shrinkage_and_project(
            conn, day_window=SMALL_WINDOW, total_elements=4, reason="seen"
        )

        assert result.tombstones == 6

    def test_total_neither_the_snapshots_nor_zero_is_refused_unwritten(self, conn):
        self._a_day_of_ten_that_loses_six_and_gains_two(conn)

        with pytest.raises(project.InvalidAcceptance) as excinfo:
            project.accept_shrinkage_and_project(
                conn, day_window=SMALL_WINDOW, total_elements=5, reason="seen"
            )

        assert "declares 4" in str(excinfo.value)
        assert _rows_of(conn, "accepted_shrinkages") == 0
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10

    def test_a_total_on_a_window_without_l0_is_refused(self, conn):
        with pytest.raises(project.InvalidAcceptance):
            project.accept_shrinkage_and_project(
                conn, day_window=SMALL_WINDOW, total_elements=3, reason="seen"
            )

        assert _rows_of(conn, "accepted_shrinkages") == 0

    def test_if_projection_fails_the_acceptance_does_not_stay_either(self, conn):
        """Accepting the total but failing to project also rolls the row back."""
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)

        with pytest.raises(EmptyInstrumentTaxonomy):
            project.accept_shrinkage_and_project(
                conn, day_window=SMALL_WINDOW, total_elements=10, reason="seen"
            )

        assert _rows_of(conn, "accepted_shrinkages") == 0

    def test_the_command_projects_and_prints_the_window_line(
        self, conn, monkeypatch, capsys
    ):
        self._a_day_of_ten_that_loses_six_and_gains_two(conn)
        monkeypatch.setattr(project, "open_for_writing", open_without_lock(conn))
        monkeypatch.setattr(
            "sys.argv",
            ["projection", "--accept-shrinkage", SMALL_WINDOW, "4", "I saw it on the website"],
        )

        project._main()  # no SystemExit: the exit code is 0

        output = capsys.readouterr().out
        assert output.startswith(f"{SMALL_WINDOW}: 4 read, 2 new, 2 unchanged")
        assert "8 tombstones" in output
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 4

    def test_the_refused_command_exits_non_zero_and_writes_nothing(
        self, conn, monkeypatch
    ):
        self._a_day_of_ten_that_loses_six_and_gains_two(conn)
        monkeypatch.setattr(project, "open_for_writing", open_without_lock(conn))
        monkeypatch.setattr(
            "sys.argv", ["projection", "--accept-shrinkage", SMALL_WINDOW, "5", "seen"]
        )

        with pytest.raises(SystemExit) as excinfo:
            project._main()

        assert excinfo.value.code not in (0, None)
        assert "nothing was written" in str(excinfo.value)
        assert _rows_of(conn, "accepted_shrinkages") == 0
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10
