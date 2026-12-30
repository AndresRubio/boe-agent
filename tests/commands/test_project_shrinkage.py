"""A window's shrinkage: when it is confirmed, what it is measured from and how many
tombstones `commands/project.py` lets through.
"""

from datetime import date, datetime, timedelta, timezone

import pytest

from boe_agent.commands import project
from boe_agent.commands.project import (
    CONFIRMATION_WAIT,
    shrinkage_anchor,
    consented_tombstones,
    confirmed_shrinkage,
    project_window,
)
from boe_agent.db import versioned_grants, counts, shrinkages, redacted_pages
from boe_agent.db.versioned_grants import L0Provenance
from boe_agent.db.counts import ObservedTotal
from boe_agent.db.shrinkages import ProjectedSnapshot
from boe_agent.db.redacted_pages import DeclaredTotal
from boe_agent.sources import bdns
from boe_agent.sources.bdns import is_natural_person

from tests.support import grants_server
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


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


class TestConfirmedShrinkage:
    """The pure rule of `confirmed_shrinkage`."""

    T0 = datetime(2026, 11, 14, 8, 0, tzinfo=timezone.utc)
    DECLARED = DeclaredTotal(total_elements=1, observed_at=T0, previous_total=10)

    def _row(self, after: timedelta, total: int | None, action: str = counts.ACTION_UNCHANGED):
        return ObservedTotal(self.T0 + after, total, action)

    def test_the_wait_is_twelve_hours(self):
        """24 h would miss a daily re-sweep that starts a few minutes early."""
        assert CONFIRMATION_WAIT == timedelta(hours=12)

    @pytest.mark.parametrize(
        ("delay", "confirms"),
        [
            (timedelta(hours=13), True),
            (CONFIRMATION_WAIT, True),
            (CONFIRMATION_WAIT - timedelta(seconds=1), False),
            (timedelta(minutes=1), False),
        ],
        ids=["13h", "exactly_the_wait", "one_second_short", "one_minute"],
    )
    def test_a_probe_with_the_same_total_confirms_from_the_wait_on(self, delay, confirms):
        assert confirmed_shrinkage(self.DECLARED, [self._row(delay, 1)]) is confirms

    def test_the_three_complete_actions_confirm_and_the_failure_does_not(self):
        """A `failure` with the same total is not enough: its walk did not finish."""
        for action in (counts.ACTION_UNCHANGED, counts.ACTION_REPAGINATED, counts.ACTION_INGESTED):
            assert confirmed_shrinkage(self.DECLARED, [self._row(timedelta(hours=13), 1, action)])
        failure = self._row(timedelta(hours=13), 1, counts.ACTION_FAILED)
        assert not confirmed_shrinkage(self.DECLARED, [failure])

    def test_the_set_of_confirming_actions_is_the_ledgers(self):
        """One definition, `counts.COMPLETE_ACTIONS`, also used to expire an accepted 0."""
        assert project.CONFIRMING_ACTIONS is counts.COMPLETE_ACTIONS
        assert counts.COMPLETE_ACTIONS == {
            counts.ACTION_UNCHANGED, counts.ACTION_REPAGINATED, counts.ACTION_INGESTED
        }

    def test_a_row_with_another_total_does_not_block(self):
        """A flicker to another total does not stop a later row from confirming."""
        rows = [
            self._row(timedelta(hours=1), 3, counts.ACTION_FAILED),
            self._row(timedelta(hours=13), 5),
            self._row(timedelta(hours=25), 1),
        ]
        assert confirmed_shrinkage(self.DECLARED, rows)
        assert not confirmed_shrinkage(self.DECLARED, rows[:2])

    def test_a_row_without_a_total_does_not_count(self):
        failed = self._row(timedelta(hours=13), None, counts.ACTION_FAILED)
        complete = self._row(timedelta(hours=14), 1)
        assert not confirmed_shrinkage(self.DECLARED, [failed])
        assert confirmed_shrinkage(self.DECLARED, [failed, complete])

    def test_without_a_declared_total_or_rows_it_does_not_confirm(self):
        assert not confirmed_shrinkage(None, [self._row(timedelta(hours=13), 1)])
        assert not confirmed_shrinkage(self.DECLARED, [])


class TestShrinkageAnchor:
    """The last projected snapshot and, without it, L0's previous total."""

    T0 = TestConfirmedShrinkage.T0

    def test_the_last_projected_snapshot_rules(self):
        declared_total = DeclaredTotal(total_elements=1, observed_at=self.T0, previous_total=10)
        assert shrinkage_anchor(ProjectedSnapshot(200, self.T0), declared_total) == 200

    def test_without_a_projected_snapshot_it_is_the_previous_total(self):
        declared_total = DeclaredTotal(total_elements=1, observed_at=self.T0, previous_total=10)
        assert shrinkage_anchor(None, declared_total) == 10
        without_previous = declared_total._replace(previous_total=None)
        assert shrinkage_anchor(None, without_previous) is None
        assert shrinkage_anchor(None, None) is None


class TestConsentedTombstones:
    """The anchor minus the snapshot's total when confirmed and the anchor is larger, else 0."""

    T0 = TestConfirmedShrinkage.T0

    def _probe(self, total: int) -> list[ObservedTotal]:
        return [ObservedTotal(self.T0 + timedelta(hours=13), total, counts.ACTION_UNCHANGED)]

    def _declared(self, total: int) -> DeclaredTotal:
        return DeclaredTotal(total_elements=total, observed_at=self.T0, previous_total=None)

    def test_the_anchor_is_the_last_projected_total(self):
        assert consented_tombstones(self._declared(5), 10, self._probe(5)) == 5
        assert consented_tombstones(self._declared(8), 100, self._probe(8)) == 92
        assert consented_tombstones(self._declared(190), 200, self._probe(190)) == 10

    def test_unconfirmed_is_zero(self):
        declared_total = self._declared(1)
        assert consented_tombstones(declared_total, 10, []) == 0
        soon = [ObservedTotal(self.T0 + timedelta(minutes=1), 1, counts.ACTION_UNCHANGED)]
        assert consented_tombstones(declared_total, 10, soon) == 0
        assert consented_tombstones(declared_total, 10, self._probe(5)) == 0

    def test_without_anchor_or_drop_it_is_zero(self):
        """A window whose total did not drop keeps both guards, however many probes agree."""
        assert consented_tombstones(None, 10, self._probe(1)) == 0
        for anchor in (None, 1, 0):
            assert consented_tombstones(self._declared(1), anchor, self._probe(1)) == 0, anchor
        assert consented_tombstones(self._declared(1), 2, self._probe(1)) == 1


@pytest.mark.db
class TestShrunkWindow:
    """`quarantined_ids` closes the mechanism that was measured; this caps the size of the
    damage wherever it comes from.
    """

    def test_a_day_that_loses_almost_everything_is_not_buried(self, conn):
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10

        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=1)

        with pytest.raises(versioned_grants.ShrunkWindow) as excinfo:
            project_window(conn, day_window=SMALL_WINDOW)

        assert "9 of the 10" in str(excinfo.value)
        # Nothing is written: the window keeps its ten current rows.
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10

    def _send_probe(
        self,
        conn,
        *,
        seen: datetime,
        after: timedelta,
        total: int,
        action: str = counts.ACTION_UNCHANGED,
        error_action: str | None = None,
    ) -> None:
        counts.record_observation(
            conn,
            day_window=SMALL_WINDOW,
            action=action,
            total_elements=total,
            error_action=error_action,
            observed_at=seen + after,
        )
        conn.commit()

    def test_a_confirmed_shrinkage_sets_its_tombstones(self, conn):
        """The walk is the first observation and a probe 13 h later the second."""
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=1)
        seen = last_page_of(conn, SMALL_WINDOW)
        self._send_probe(conn, seen=seen, after=timedelta(minutes=1), total=1)
        self._send_probe(conn, seen=seen, after=timedelta(hours=13), total=1)

        result = project_window(conn, day_window=SMALL_WINDOW)

        assert result.tombstones == 9
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 1

    @pytest.mark.parametrize(
        ("count_rows", "hours", "tombstones"),
        [
            pytest.param(1, 13, 9, id="encoge_otra_vez"),
            pytest.param(5, 25, 5, id="se_recupera_en_parte"),
        ],
    )
    def test_a_day_that_changes_before_confirming_is_measured_from_the_projection(
        self, conn, count_rows, hours, tombstones
    ):
        """10, then an unconfirmed 3, then a new total before the 3 was confirmed. The anchor
        is still 10, so the tombstones L1 needs go in and the day is not stuck.
        """
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=3)
        with pytest.raises(versioned_grants.ShrunkWindow):
            project_window(conn, day_window=SMALL_WINDOW)
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=count_rows)
        self._send_probe(
            conn,
            seen=last_page_of(conn, SMALL_WINDOW),
            after=timedelta(hours=hours),
            total=count_rows,
        )

        result = project_window(conn, day_window=SMALL_WINDOW)

        assert result.tombstones == tombstones
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == count_rows

    def test_a_failed_row_with_another_total_does_not_block_confirmation(self, conn):
        """10 to 1. The source flickers to 3 and that walk fails, leaving a `failure` with 3.
        It neither confirms nor blocks, and the 25 h probe confirms.
        """
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=1)
        seen = last_page_of(conn, SMALL_WINDOW)
        self._send_probe(
            conn, seen=seen, after=timedelta(minutes=1), total=1,
            action=counts.ACTION_REPAGINATED,
        )
        self._send_probe(
            conn, seen=seen, after=timedelta(hours=1), total=3,
            action=counts.ACTION_FAILED, error_action="StoppedClient: tope",
        )
        self._send_probe(conn, seen=seen, after=timedelta(hours=25), total=1)

        result = project_window(conn, day_window=SMALL_WINDOW)

        assert result.tombstones == 9
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 1

    def test_a_later_probe_with_another_total_holds_back_confirmation(self, conn):
        """10 to 4, confirmed at 13 h, but at 20 h the source says 10 and the walk fails. Its
        last word is 10, so nothing applies until a newer complete observation says 4.
        """
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=4)
        seen = last_page_of(conn, SMALL_WINDOW)
        self._send_probe(conn, seen=seen, after=timedelta(hours=13), total=4)
        self._send_probe(
            conn, seen=seen, after=timedelta(hours=20), total=10,
            action=counts.ACTION_FAILED, error_action="StoppedClient: tope",
        )

        with pytest.raises(versioned_grants.ShrunkWindow):
            project_window(conn, day_window=SMALL_WINDOW)
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10

        self._send_probe(conn, seen=seen, after=timedelta(hours=37), total=4)
        assert project_window(conn, day_window=SMALL_WINDOW).tombstones == 6

    def test_after_an_applied_shrinkage_a_burial_on_our_side_raises_again(
        self, conn
    ):
        """10 to 1, applied. A month later, L0 unchanged, L1 holds five versions of other ids
        under the day. The anchor is 1, so the bound is 0 and `ShrunkWindow` fires.
        """
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=1)
        seen = last_page_of(conn, SMALL_WINDOW)
        self._send_probe(conn, seen=seen, after=timedelta(hours=13), total=1)
        assert project_window(conn, day_window=SMALL_WINDOW).tombstones == 9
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
                c.id: L0Provenance("https://fixture/manual", L0_INSTANT) for c in foreign
            },
            quarantine_record=unexpected_rejection,
            quarantined_ids=(),
            consented_tombstones=0,
        )
        conn.commit()
        self._send_probe(conn, seen=seen, after=timedelta(days=30), total=1)

        with pytest.raises(versioned_grants.ShrunkWindow):
            project_window(conn, day_window=SMALL_WINDOW)

        assert {f["id"] for f in versioned_grants.current_rows(
            conn, day_window=SMALL_WINDOW
        )} == {c.id for c in foreign}

    def test_the_bound_starts_from_the_last_projected_not_the_largest_day(self, conn):
        """10, then 2 applied, then 9, then only a natural person. The anchor is 9, so the
        bound is 8 and the empty batch over nine current rows is refused. The largest day
        ever, 10, would have buried everything.
        """
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=2)
        self._send_probe(
            conn, seen=last_page_of(conn, SMALL_WINDOW), after=timedelta(hours=13), total=2
        )
        assert project_window(conn, day_window=SMALL_WINDOW).tombstones == 8
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=9)
        assert project_window(conn, day_window=SMALL_WINDOW).new == 7
        self._save_page_without_organisations(conn, discarded=1)
        self._send_probe(
            conn, seen=last_page_of(conn, SMALL_WINDOW), after=timedelta(hours=13), total=1
        )

        with pytest.raises(versioned_grants.EmptyBatch) as excinfo:
            project_window(conn, day_window=SMALL_WINDOW)

        assert "allows 8 tombstone(s)" in str(excinfo.value)
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 9

    def _recorded_snapshots(self, conn) -> list[tuple[int, datetime]]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT total_elements, observed_at FROM projected_snapshots "
                "WHERE day_window = %s ORDER BY id",
                (SMALL_WINDOW,),
            )
            rows = cur.fetchall()
        conn.rollback()
        return rows

    def test_each_committed_projection_records_its_snapshot_once(self, conn):
        """Projecting the same L0 again writes no second row."""
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        first = last_page_of(conn, SMALL_WINDOW)
        project_window(conn, day_window=SMALL_WINDOW)
        project_window(conn, day_window=SMALL_WINDOW)
        assert self._recorded_snapshots(conn) == [(10, first)]

        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=9)
        project_window(conn, day_window=SMALL_WINDOW)

        second = last_page_of(conn, SMALL_WINDOW)
        assert self._recorded_snapshots(conn) == [(10, first), (9, second)]
        assert shrinkages.last_projected_snapshot(
            conn, day_window=SMALL_WINDOW
        ) == ProjectedSnapshot(9, second)

    def test_an_uncommitted_projection_does_not_record_its_snapshot(self, conn):
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=1)

        with pytest.raises(versioned_grants.ShrunkWindow):
            project_window(conn, day_window=SMALL_WINDOW)

        assert [total for total, _ in self._recorded_snapshots(conn)] == [10]

    def test_a_snapshot_without_organisations_is_also_recorded(self, conn):
        """The empty-batch path records its snapshot too."""
        self._save_page_without_organisations(conn, discarded=3)

        project_window(conn, day_window=SMALL_WINDOW)

        assert [total for total, _ in self._recorded_snapshots(conn)] == [3]

    def test_confirmed_shrinkage_of_one_keeps_guard_against_larger_burial(
        self, conn
    ):
        """The day shrank by one (11 to 10), confirmed, but L1 holds twelve versions of other
        ids. The bound is one tombstone, so burying them is still `ShrunkWindow`.
        """
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=11)
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        foreign = [
            sample_grant(
                id_=900_000_000 + i, grant_date=date.fromisoformat(SMALL_WINDOW)
            )
            for i in range(12)
        ]
        versioned_grants.save_grants(
            conn,
            day_window=SMALL_WINDOW,
            grants=foreign,
            provenance_by_id={
                c.id: L0Provenance("https://fixture/manual", L0_INSTANT) for c in foreign
            },
            quarantine_record=unexpected_rejection,
            quarantined_ids=(),
            consented_tombstones=0,
        )
        conn.commit()
        self._send_probe(
            conn,
            seen=last_page_of(conn, SMALL_WINDOW),
            after=timedelta(hours=13),
            total=10,
        )

        with pytest.raises(versioned_grants.ShrunkWindow) as excinfo:
            project_window(conn, day_window=SMALL_WINDOW)

        assert "allows 1 tombstone(s)" in str(excinfo.value)
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 12

    def test_a_shrinkage_seen_once_buries_nothing(self, conn):
        """Only a probe one minute later: there is no second observation."""
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=1)
        seen = last_page_of(conn, SMALL_WINDOW)
        self._send_probe(conn, seen=seen, after=timedelta(minutes=1), total=1)

        with pytest.raises(versioned_grants.ShrunkWindow):
            project_window(conn, day_window=SMALL_WINDOW)

        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10

    def test_a_stable_window_with_a_late_probe_still_is_not_buried(self, conn):
        """One observation in L0 and no projected snapshot: a matching probe confirms nothing,
        so a burial coming from our side stays stopped.
        """
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        foreign = [
            sample_grant(
                id_=900_000_000 + i, grant_date=date.fromisoformat(SMALL_WINDOW)
            )
            for i in range(12)
        ]
        versioned_grants.save_grants(
            conn,
            day_window=SMALL_WINDOW,
            grants=foreign,
            provenance_by_id={
                c.id: L0Provenance("https://fixture/manual", L0_INSTANT) for c in foreign
            },
            quarantine_record=unexpected_rejection,
            quarantined_ids=(),
            consented_tombstones=0,
        )
        conn.commit()
        self._send_probe(
            conn,
            seen=last_page_of(conn, SMALL_WINDOW),
            after=timedelta(hours=13),
            total=10,
        )

        with pytest.raises(versioned_grants.ShrunkWindow):
            project_window(conn, day_window=SMALL_WINDOW)

        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 12

    def _leave_window_with_only_natural_persons(
        self, conn, *, discarded: int, before: int = 0
    ) -> None:
        """Ten current rows in L1, then a newer L0 observation with no organisation. `before`
        is how many natural persons the earlier observation declared besides the ten.
        """
        load_small_day_into_l0(
            conn, day_window=SMALL_WINDOW, count_rows=10, discarded=before
        )
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)
        self._save_page_without_organisations(conn, discarded=discarded)

    def _save_page_without_organisations(self, conn, *, discarded: int) -> None:
        """A new observation of the only page with `discarded` natural persons: the snapshot
        reconciles and reads as empty.
        """
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=SMALL_WINDOW,
            page_size=PAGE_SIZE,
            page=0,
            total_elements=discarded,
            records=[],
            discarded=discarded,
            source_url=SOURCE_URL_BASE.format(page=0),
        )
        conn.commit()

    def test_confirmed_day_left_without_organisations_tombstones_all(
        self, conn
    ):
        # From 13 declared records to 3: ten fewer, as many as the empty batch asks to bury.
        self._leave_window_with_only_natural_persons(
            conn, discarded=3, before=3
        )
        self._send_probe(
            conn,
            seen=last_page_of(conn, SMALL_WINDOW),
            after=timedelta(hours=13),
            total=3,
        )

        result = project_window(conn, day_window=SMALL_WINDOW)

        assert result.tombstones == 10
        assert versioned_grants.current_rows(conn, day_window=SMALL_WINDOW) == []

    def test_day_losing_all_organisations_while_gaining_new_still_raises(
        self, conn
    ):
        """The confirmed shrinkage is 7 and the empty batch would bury ten: mixed with new
        records, it does not fit the bound and waits for a person.
        """
        self._leave_window_with_only_natural_persons(conn, discarded=3)
        self._send_probe(
            conn,
            seen=last_page_of(conn, SMALL_WINDOW),
            after=timedelta(hours=13),
            total=3,
        )

        with pytest.raises(versioned_grants.EmptyBatch) as excinfo:
            project_window(conn, day_window=SMALL_WINDOW)

        assert "allows 7 tombstone(s)" in str(excinfo.value)
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10

    def test_unconfirmed_day_left_without_organisations_raises_empty_batch(
        self, conn
    ):
        self._leave_window_with_only_natural_persons(conn, discarded=3)

        with pytest.raises(versioned_grants.EmptyBatch):
            project_window(conn, day_window=SMALL_WINDOW)

        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 10

    def test_an_ordinary_disappearance_still_gets_its_tombstone(self, conn):
        """A record the source stops publishing is the ordinary case and must still be buried."""
        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=10)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=SMALL_WINDOW)

        load_small_day_into_l0(conn, day_window=SMALL_WINDOW, count_rows=9)
        result = project_window(conn, day_window=SMALL_WINDOW)

        assert result.tombstones == 1
        assert len(versioned_grants.current_rows(conn, day_window=SMALL_WINDOW)) == 9

    def test_the_floor_is_derived_from_the_threshold_not_chosen(self):
        """Below `MIN_TO_JUDGE_SHRINKAGE` a single tombstone would already break the threshold.
        Moving `SHRINKAGE_THRESHOLD` without the floor turns this red.
        """
        floor = versioned_grants.MIN_TO_JUDGE_SHRINKAGE
        # The guard's own arithmetic: rewritten with `1 - 0.8` it gives 0.9999... and fails
        # the exact case.
        assert (floor - 1) >= versioned_grants.SHRINKAGE_THRESHOLD * floor, (
            "at the floor, a single tombstone must pass the guard"
        )
        assert not ((floor - 1) - 1 >= versioned_grants.SHRINKAGE_THRESHOLD * (floor - 1)), (
            "one step below the floor, a single tombstone already breaks "
            "it: that is why the floor is where it is"
        )


@pytest.mark.db
class TestDayThatShrinksAndReturnsToOldTotal:
    """Six records at `page_size=3` shrink to three, then return as six and the walk stops
    after page 0. New page 0 and the old page 1 also add up to six, so the snapshot is
    refused until a complete walk writes page 1.
    """

    def _organisations(self) -> list[dict]:
        return [
            {**r, "fechaConcesion": SMALL_WINDOW}
            for r in grants_server.day_records()
            if not is_natural_person(r)
        ]

    def _page(self, conn, *, page: int, total: int, records: list[dict]) -> str:
        state = redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=SMALL_WINDOW,
            page_size=3,
            page=page,
            total_elements=total,
            records=records,
            discarded=0,
            source_url=SOURCE_URL_BASE.format(page=page),
        )
        conn.commit()
        return state

    def _current(self, conn, id_: int) -> bool:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM grants WHERE id = %s AND valid_to IS NULL", (id_,)
            )
            (count,) = cur.fetchone()
        conn.rollback()
        return count == 1

    def _shrunk_and_confirmed_day(self, conn):
        """Six projected, the day shrinks to three, a probe confirms it and d, e and f are
        buried. Returns `(abc, def, xyz)`.
        """
        orgs = self._organisations()
        abc, def_, xyz = orgs[0:3], orgs[3:6], orgs[6:9]
        load_instrument_taxonomy(conn)
        self._page(conn, page=0, total=6, records=abc)
        self._page(conn, page=1, total=6, records=def_)
        project_window(conn, day_window=SMALL_WINDOW)
        self._page(conn, page=0, total=3, records=abc)
        counts.record_observation(
            conn,
            day_window=SMALL_WINDOW,
            action=counts.ACTION_UNCHANGED,
            total_elements=3,
            error_action=None,
            observed_at=last_page_of(conn, SMALL_WINDOW) + timedelta(hours=13),
        )
        conn.commit()
        assert project_window(conn, day_window=SMALL_WINDOW).tombstones == 3
        assert not any(self._current(conn, r["id"]) for r in def_)
        return abc, def_, xyz

    def test_a_partial_return_does_not_revive_the_withdrawn(self, conn):
        abc, def_, xyz = self._shrunk_and_confirmed_day(conn)

        self._page(conn, page=0, total=6, records=abc)

        with pytest.raises(redacted_pages.IrreconcilableCoverage):
            project_window(conn, day_window=SMALL_WINDOW)
        assert not any(self._current(conn, r["id"]) for r in def_)
        assert not any(self._current(conn, r["id"]) for r in xyz)
        assert all(self._current(conn, r["id"]) for r in abc)

    def test_the_full_walk_reads_x_y_z_and_tombstones_d_e_f(self, conn):
        abc, def_, xyz = self._shrunk_and_confirmed_day(conn)
        self._page(conn, page=0, total=6, records=abc)
        self._page(conn, page=1, total=6, records=xyz)

        result = project_window(conn, day_window=SMALL_WINDOW)

        assert result.new == 3
        assert result.tombstones == 0
        assert all(self._current(conn, r["id"]) for r in abc + xyz)
        assert not any(self._current(conn, r["id"]) for r in def_)

    def test_if_the_same_records_return_the_full_walk_brings_them_back(self, conn):
        """The complete walk observes page 1 again and the projection brings d, e and f back."""
        abc, def_, _ = self._shrunk_and_confirmed_day(conn)
        self._page(conn, page=0, total=6, records=abc)
        assert self._page(conn, page=1, total=6, records=def_) == "redeclared"

        result = project_window(conn, day_window=SMALL_WINDOW)

        assert result.new == 3
        assert all(self._current(conn, r["id"]) for r in abc + def_)
