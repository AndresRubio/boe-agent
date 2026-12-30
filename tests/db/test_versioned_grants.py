"""Version semantics of the L1 grants store on a real Postgres: what closes a version, what opens one and
what writes nothing.

The `Grant` rows come from the real parser over the real fixture, so both hashes are the parser's own."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from boe_agent.db import versioned_grants, redacted_pages
from boe_agent.db.versioned_grants import (
    MIN_TO_JUDGE_SHRINKAGE,
    SHRINKAGE_THRESHOLD,
    UnreadableForeignDay,
    DuplicateId,
    EmptyBatch,
    L0Provenance,
    ForeignWindow,
    ShrunkWindow,
    save_grants,
    current_rows,
)
from boe_agent.domain.errors import IngestError
from boe_agent.sources import bdns
from boe_agent.parsing.grants import PARSER_VERSION, Grant, NaturalPersonInL1

from tests.support.l1_store import (
    L0_INSTANT,
    ORG_WITH_ASTERISK,
    OTHER_WINDOW,
    MASKED_PERSON,
    ZERO_BREAKDOWN,
    SOURCE_URL,
    DAY_WINDOW,
    Collector,
    grant_rows,
    save,
    organisations,
    rehash_row,
    expected_breakdown,
    version_by_id,
)
from tests.support.grants import parse_all
from tests.support.sql_spy import SQLSpy


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


@pytest.mark.db
class TestTheFiveStates:
    def test_new_inserts_one_current_version_per_record(self, conn):
        grants = parse_all(organisations(5))

        breakdown = save(conn, grants)
        conn.commit()

        assert breakdown == expected_breakdown(new=5)
        rows = grant_rows(conn)
        assert len(rows) == 5
        assert all(f["valid_to"] is None for f in rows)
        assert all(f["parser_version"] == PARSER_VERSION for f in rows)

    def test_a_different_raw_is_corrected(self, conn):
        records = organisations(5)
        save(conn, parse_all(records))
        conn.commit()

        corrected_records = organisations(5)
        corrected_records[2]["importe"] = 999999.99
        corrected_records[2]["ayudaEquivalente"] = 999999.99
        breakdown = save(conn, parse_all(corrected_records))
        conn.commit()

        assert breakdown == expected_breakdown(unchanged=4, corrected=1)

    def test_a_raw_field_the_parser_ignores_is_also_corrected(self, conn):
        """Only `content_hash` can see it: the source starts publishing a field the parser does not read."""
        records = organisations(3)
        save(conn, parse_all(records))
        conn.commit()

        with_new_field = organisations(3)
        with_new_field[1]["finalidad"] = 17
        grants = parse_all(with_new_field)
        before = parse_all(organisations(3))
        assert grants[1].row_hash == before[1].row_hash
        assert grants[1].content_hash != before[1].content_hash

        breakdown = save(conn, grants)
        conn.commit()

        assert breakdown == expected_breakdown(unchanged=2, corrected=1)

    def test_the_same_raw_with_another_row_hash_is_reparsed(self, conn):
        grants = parse_all(organisations(5))
        save(conn, grants)
        conn.commit()

        reparsed = list(parse_all(organisations(5)))
        reparsed[3] = rehash_row(
            reparsed[3]._replace(level1="MINISTRY RENAMED BY THE PARSER")
        )
        assert reparsed[3].content_hash == grants[3].content_hash
        assert reparsed[3].row_hash != grants[3].row_hash

        breakdown = save(conn, reparsed)
        conn.commit()

        assert breakdown == expected_breakdown(unchanged=4, reparsed=1)

    def test_a_record_that_no_longer_comes_gets_a_tombstone(self, conn):
        records = organisations(5)
        save(conn, parse_all(records))
        conn.commit()
        vanished = records[4]["id"]

        breakdown = save(conn, parse_all(organisations(4)))
        conn.commit()

        assert breakdown == expected_breakdown(unchanged=4, tombstones=1)
        (row,) = grant_rows(conn, vanished)
        assert row["valid_to"] is not None
        assert {c["id"] for c in current_rows(conn, day_window=DAY_WINDOW)} == {
            r["id"] for r in organisations(4)
        }


@pytest.mark.db
class TestReparsedIsNotConfusedWithCorrected:
    """The history must tell a correction by the administration from a fix of ours."""

    def test_both_paths_leave_two_versions_of_the_same_id(self, conn):
        grants = parse_all(organisations(1))
        save(conn, grants)
        conn.commit()

        save(conn, [rehash_row(grants[0]._replace(level2="X"))])
        conn.commit()

        rows = grant_rows(conn, grants[0].id)
        assert len(rows) == 2
        assert rows[0]["valid_to"] is not None
        assert rows[1]["valid_to"] is None

    def test_the_tests_rehashing_reproduces_the_parsers(self):
        """Otherwise the `reparsed` tests would not exercise the parser's hash."""
        for grant in parse_all(organisations(20)):
            assert rehash_row(grant).row_hash == grant.row_hash


class TestTheWritePlan:
    """The decision without the execution, so it needs no database."""

    VERSION_ID = 4242

    def _current(self, grant: Grant, **changes) -> dict:
        current = {"content_hash": grant.content_hash, "row_hash": grant.row_hash}
        current.update(changes)
        return {
            grant.id: versioned_grants._Current(
                self.VERSION_ID,
                current["content_hash"],
                current["row_hash"],
                grant.grant_date,
            )
        }

    def test_without_a_current_version_it_is_new_and_closes_nothing(self):
        (grant,) = parse_all(organisations(1))
        plan, unchanged = versioned_grants._plan_writes([grant], {})
        assert unchanged == 0
        (entry,) = plan
        assert entry.grant is grant
        assert entry.closes is None
        assert entry.state == versioned_grants.STATE_NEW

    def test_with_both_hashes_equal_it_does_not_enter_the_plan(self):
        (grant,) = parse_all(organisations(1))
        plan, unchanged = versioned_grants._plan_writes(
            [grant], self._current(grant)
        )
        assert plan == []
        assert unchanged == 1

    def test_a_different_raw_is_corrected_and_closes_the_current(self):
        (grant,) = parse_all(organisations(1))
        plan, unchanged = versioned_grants._plan_writes(
            [grant], self._current(grant, content_hash="another raw")
        )
        assert unchanged == 0
        (entry,) = plan
        assert entry.closes == self.VERSION_ID
        assert entry.state == versioned_grants.STATE_CORRECTED

    def test_the_same_raw_with_another_row_hash_is_reparsed(self):
        (grant,) = parse_all(organisations(1))
        plan, _ = versioned_grants._plan_writes(
            [grant], self._current(grant, row_hash="another parser")
        )
        (entry,) = plan
        assert entry.closes == self.VERSION_ID
        assert entry.state == versioned_grants.STATE_REPARSED

    def test_when_both_hashes_move_corrected_wins(self):
        """`reparsed` would hide the source's correction behind a fix of ours."""
        (grant,) = parse_all(organisations(1))
        plan, _ = versioned_grants._plan_writes(
            [grant],
            self._current(grant, content_hash="another raw", row_hash="another parser"),
        )
        (entry,) = plan
        assert entry.state == versioned_grants.STATE_CORRECTED

    def test_a_mixed_batch_keeps_the_order_of_the_writable_ones(self):
        added, same, corrected = parse_all(organisations(3))
        current_by_id = {
            **self._current(same),
            **self._current(corrected, content_hash="another raw"),
        }
        plan, unchanged = versioned_grants._plan_writes(
            [added, same, corrected], current_by_id
        )
        assert unchanged == 1
        assert [(e.grant.id, e.state) for e in plan] == [
            (added.id, versioned_grants.STATE_NEW),
            (corrected.id, versioned_grants.STATE_CORRECTED),
        ]


@pytest.mark.db
class TestZeroSqlOnTheUnchangedPath:
    def test_saving_the_same_again_emits_no_write(self, conn, monkeypatch):
        save(conn, parse_all(organisations(5)))
        conn.commit()
        before = grant_rows(conn)

        spy = SQLSpy(monkeypatch)
        breakdown = save(conn, parse_all(organisations(5)))
        conn.commit()

        assert spy.writes() == []
        assert breakdown == expected_breakdown(unchanged=5)
        assert grant_rows(conn) == before

    def test_the_spy_sees_the_insert_of_a_new_window(self, conn, monkeypatch):
        """The batch is inserted with `executemany`, which the spy has to see."""
        spy = SQLSpy(monkeypatch)
        save(conn, parse_all(organisations(5)))
        conn.commit()

        assert len(spy.of_type("INSERT")) >= 1
        assert len(grant_rows(conn)) == 5

    def test_in_a_mixed_batch_the_unchanged_are_not_touched_either(
        self, conn, monkeypatch
    ):
        """A daily replay is always mixed, and a pure unchanged batch would not show a touch of `ingested_at`."""
        records = organisations(5)
        save(conn, parse_all(records))
        conn.commit()
        before = {f["id"]: f for f in grant_rows(conn)}
        corrected_id = records[2]["id"]

        corrected_records = organisations(5)
        corrected_records[2]["importe"] = 4242.42
        corrected_records[2]["ayudaEquivalente"] = 4242.42
        spy = SQLSpy(monkeypatch)
        breakdown = save(conn, parse_all(corrected_records))
        conn.commit()

        assert breakdown == expected_breakdown(unchanged=4, corrected=1)
        # One closure and one insert, nothing else.
        assert len(spy.of_type("UPDATE")) == 1
        assert len(spy.of_type("INSERT")) == 1
        assert spy.of_type("DELETE") == []

        alive = {f["id"]: f for f in grant_rows(conn) if f["valid_to"] is None}
        for id_, row_before in before.items():
            if id_ == corrected_id:
                continue
            assert alive[id_]["ingested_at"] == row_before["ingested_at"], id_
            assert alive[id_]["version_id"] == row_before["version_id"], id_


@pytest.mark.db
class TestSimulatedCorrection:
    def test_a_correction_versions_only_that_record(self, conn):
        records = organisations(6)
        save(conn, parse_all(records))
        conn.commit()
        versions_before = version_by_id(conn)
        corrected_id = records[3]["id"]

        corrected_records = organisations(6)
        corrected_records[3]["importe"] = 12345.67
        corrected_records[3]["ayudaEquivalente"] = 12345.67
        breakdown = save(conn, parse_all(corrected_records))
        conn.commit()

        assert breakdown == expected_breakdown(unchanged=5, corrected=1)

        rows = grant_rows(conn, corrected_id)
        assert len(rows) == 2
        old, new = rows
        assert old["valid_to"] is not None
        assert new["valid_to"] is None
        assert old["version_id"] != new["version_id"]
        assert new["face_amount"] == Decimal("12345.67")
        assert old["face_amount"] != new["face_amount"]

        versions_after = version_by_id(conn)
        untouched = {i: v for i, v in versions_before.items() if i != corrected_id}
        assert {i: v for i, v in versions_after.items() if i != corrected_id} == untouched

    def test_the_old_version_stays_queryable_with_its_valid_to(self, conn):
        """BDNS shows only the present, so these rows are the only record of the change."""
        records = organisations(1)
        original_face_amount = records[0]["importe"]
        save(conn, parse_all(records))
        conn.commit()

        corrected_records = organisations(1)
        corrected_records[0]["importe"] = 1.0
        corrected_records[0]["ayudaEquivalente"] = 1.0
        save(conn, parse_all(corrected_records))
        conn.commit()

        old, new = grant_rows(conn, records[0]["id"])
        assert old["face_amount"] == Decimal(str(original_face_amount))
        assert old["valid_to"] >= old["valid_from"]
        assert new["valid_from"] >= old["valid_to"]


@pytest.mark.db
class TestTombstones:
    def test_the_tombstone_does_not_delete_the_row(self, conn, monkeypatch):
        records = organisations(3)
        save(conn, parse_all(records))
        conn.commit()
        vanished = records[2]["id"]

        spy = SQLSpy(monkeypatch)
        breakdown = save(conn, parse_all(organisations(2)))
        conn.commit()

        assert breakdown["tombstones"] == 1
        assert spy.of_type("DELETE") == []
        assert len(grant_rows(conn)) == 3
        (row,) = grant_rows(conn, vanished)
        assert row["valid_to"] is not None
        assert row["valid_to"] >= row["valid_from"]

    def test_a_tombstone_does_not_reach_another_window(self, conn):
        records = organisations(3)
        save(conn, parse_all(records))
        conn.commit()

        from_another_day = organisations(1)
        from_another_day[0]["id"] = 999_000_001
        from_another_day[0]["fechaConcesion"] = OTHER_WINDOW
        save(conn, parse_all(from_another_day), day_window=OTHER_WINDOW)
        conn.commit()

        breakdown = save(conn, parse_all(organisations(3)))
        conn.commit()

        assert breakdown == expected_breakdown(unchanged=3)
        assert len(current_rows(conn, day_window=OTHER_WINDOW)) == 1

    def test_a_returning_record_opens_a_new_version(self, conn):
        """The closed one is not revived."""
        records = organisations(2)
        save(conn, parse_all(records))
        conn.commit()
        save(conn, parse_all(organisations(1)))
        conn.commit()

        breakdown = save(conn, parse_all(organisations(2)))
        conn.commit()

        assert breakdown == expected_breakdown(unchanged=1, new=1)
        rows = grant_rows(conn, records[1]["id"])
        assert len(rows) == 2
        assert rows[0]["valid_to"] is not None
        assert rows[1]["valid_to"] is None


@pytest.mark.db
class TestQuarantinedIdsGetNoTombstone:
    def test_a_set_aside_id_keeps_its_current_version(self, conn):
        """Five of six would stay above `SHRINKAGE_THRESHOLD`, so only naming the id saves it."""
        n = MIN_TO_JUDGE_SHRINKAGE + 1
        records = organisations(n)
        save(conn, parse_all(records))
        conn.commit()
        set_aside = records[-1]["id"]
        assert n - 1 >= SHRINKAGE_THRESHOLD * n, "the case must stay above the threshold"

        breakdown = save(conn, parse_all(organisations(n - 1)), quarantined_ids={set_aside})
        conn.commit()

        assert breakdown == expected_breakdown(unchanged=n - 1)
        (row,) = grant_rows(conn, set_aside)
        assert row["valid_to"] is None

    def test_a_window_almost_entirely_set_aside_is_not_a_shrunk_window(self, conn):
        n = MIN_TO_JUDGE_SHRINKAGE + 1
        records = organisations(n)
        save(conn, parse_all(records))
        conn.commit()

        breakdown = save(
            conn,
            parse_all(organisations(1)),
            quarantined_ids={r["id"] for r in records[1:]},
        )
        conn.commit()

        assert breakdown == expected_breakdown(unchanged=1)
        assert len(current_rows(conn, day_window=DAY_WINDOW)) == n

    def test_without_naming_them_the_window_is_shrunk(self, conn):
        """The control of the test above: the list lets it through, not the threshold."""
        n = MIN_TO_JUDGE_SHRINKAGE + 1
        records = organisations(n)
        save(conn, parse_all(records))
        conn.commit()

        with pytest.raises(ShrunkWindow, match=f"tombstone {n - 1} of the {n}"):
            save(conn, parse_all(organisations(1)))
        conn.rollback()

        assert len(current_rows(conn, day_window=DAY_WINDOW)) == n


@pytest.mark.db
class TestEmptyBatch:
    """A believed empty batch would tombstone a whole day and the next run would reinsert it."""

    def test_an_empty_batch_on_a_populated_window_raises(self, conn, monkeypatch):
        save(conn, parse_all(organisations(5)))
        conn.commit()
        before = grant_rows(conn)

        spy = SQLSpy(monkeypatch)
        with pytest.raises(EmptyBatch):
            save_grants(
                conn,
                day_window=DAY_WINDOW,
                grants=[],
                provenance_by_id={},
                quarantine_record=Collector(),
                quarantined_ids=(),
                consented_tombstones=0,
            )
        # No `rollback()` on purpose: the guard raises before touching the database, so the commit would keep
        # any write it had made and the checks below would see it.
        conn.commit()

        # A write that leaves the same values does not show in the rows, only to the spy.
        assert spy.writes() == []
        assert grant_rows(conn) == before
        assert all(f["valid_to"] is None for f in grant_rows(conn))
        assert len(current_rows(conn, day_window=DAY_WINDOW)) == 5

    def test_an_empty_batch_on_an_empty_window_is_not_an_error(self, conn):
        breakdown = save_grants(
            conn,
            day_window=DAY_WINDOW,
            grants=[],
            provenance_by_id={},
            quarantine_record=Collector(),
            quarantined_ids=(),
            consented_tombstones=0,
        )
        conn.commit()

        assert breakdown == ZERO_BREAKDOWN
        assert grant_rows(conn) == []

    def test_an_empty_batch_on_a_window_whose_rows_are_already_closed(self, conn):
        """The guard looks at current versions, or that day could never be projected again."""
        save(conn, parse_all(organisations(2)))
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("UPDATE grants SET valid_to = now()")
        conn.commit()

        breakdown = save_grants(
            conn,
            day_window=DAY_WINDOW,
            grants=[],
            provenance_by_id={},
            quarantine_record=Collector(),
            quarantined_ids=(),
            consented_tombstones=0,
        )
        conn.commit()

        assert breakdown == ZERO_BREAKDOWN
        assert len(grant_rows(conn)) == 2

    def test_an_empty_window_does_not_bury_another_window(self, conn):
        """The guard must filter by the window's `grant_date`."""
        save(conn, parse_all(organisations(3)))
        conn.commit()

        breakdown = save_grants(
            conn,
            day_window=OTHER_WINDOW,
            grants=[],
            provenance_by_id={},
            quarantine_record=Collector(),
            quarantined_ids=(),
            consented_tombstones=0,
        )
        conn.commit()

        assert breakdown == ZERO_BREAKDOWN
        assert len(current_rows(conn, day_window=DAY_WINDOW)) == 3


@pytest.mark.db
class TestConfirmedShrinkage:
    """`consented_tombstones` lets a shrunk or empty day set as many tombstones as the source lost."""

    def test_confirmed_shrinkage_sets_the_tombstones_it_used_to_refuse(self, conn):
        save(conn, parse_all(organisations(10)))
        conn.commit()

        breakdown = save(
            conn, parse_all(organisations(1)), consented_tombstones=9
        )
        conn.commit()

        assert breakdown["tombstones"] == 9
        assert len(current_rows(conn, day_window=DAY_WINDOW)) == 1

    @pytest.mark.parametrize("bound", [pytest.param(0, id="unconfirmed"), 8])
    def test_a_bound_below_the_tombstones_raises_and_says_how_many_it_allows(self, conn, bound):
        save(conn, parse_all(organisations(10)))
        conn.commit()

        with pytest.raises(ShrunkWindow) as excinfo:
            save(conn, parse_all(organisations(1)), consented_tombstones=bound)
        conn.rollback()

        assert f"the shrinkage bound allows {bound} tombstone(s)" in str(excinfo.value)
        assert "docs/ingestion.md" in str(excinfo.value)
        assert len(current_rows(conn, day_window=DAY_WINDOW)) == 10

    def test_a_confirmed_empty_batch_tombstones_everything_current(self, conn):
        save(conn, parse_all(organisations(5)))
        conn.commit()

        breakdown = save(conn, [], consented_tombstones=5)
        conn.commit()

        assert breakdown["tombstones"] == 5
        assert current_rows(conn, day_window=DAY_WINDOW) == []
        assert len(grant_rows(conn)) == 5  # tombstones, never a DELETE

    @pytest.mark.parametrize("bound", [pytest.param(0, id="unconfirmed"), 4])
    def test_an_empty_batch_with_a_bound_below_the_current_raises(self, conn, bound):
        """The bound is compared with the 5 current versions."""
        save(conn, parse_all(organisations(5)))
        conn.commit()

        with pytest.raises(EmptyBatch) as excinfo:
            save(conn, [], consented_tombstones=bound)
        conn.commit()

        assert f"the shrinkage bound allows {bound} tombstone(s)" in str(excinfo.value)
        assert "docs/ingestion.md" in str(excinfo.value)
        assert len(current_rows(conn, day_window=DAY_WINDOW)) == 5

    def test_a_negative_bound_is_a_valueerror_and_leaves_the_table_alone(self, conn):
        save(conn, parse_all(organisations(3)))
        conn.commit()

        with pytest.raises(ValueError, match="consented_tombstones"):
            save(conn, [], consented_tombstones=-1)
        conn.commit()

        assert len(current_rows(conn, day_window=DAY_WINDOW)) == 3

    def test_a_confirmed_empty_batch_on_an_empty_window_writes_nothing(self, conn):
        breakdown = save(conn, [], consented_tombstones=5)
        conn.commit()

        assert breakdown == ZERO_BREAKDOWN
        assert grant_rows(conn) == []

    def test_quarantined_ids_stay_live_with_the_empty_batch_confirmed(self, conn):
        """An id the parser set aside is still published."""
        records = organisations(5)
        save(conn, parse_all(records))
        conn.commit()
        set_aside = records[0]["id"]

        breakdown = save(
            conn, [], quarantined_ids={set_aside}, consented_tombstones=5
        )
        conn.commit()

        assert breakdown["tombstones"] == 4
        (row,) = grant_rows(conn, set_aside)
        assert row["valid_to"] is None


@pytest.mark.db
class TestDisplaced:
    """A grant L0 holds under two days lives in L1 under the day observed last.

    `X` is one `id` with each day's raw record. `A` is the older day and `B` the other. What counts is
    which copy was observed later, not which day is later."""

    A = DAY_WINDOW
    B = OTHER_WINDOW
    C = "2026-09-05"

    def _x(self, day_window: str) -> dict:
        return {**organisations(1)[0], "fechaConcesion": day_window}

    def _other(self, day_window: str, id_: int) -> dict:
        return {**organisations(2)[1], "fechaConcesion": day_window, "id": id_}

    def _l0(self, conn, day_window: str, records: list[dict], *, total: int | None = None) -> None:
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=day_window,
            page_size=200,
            page=0,
            total_elements=len(records) if total is None else total,
            records=records,
            discarded=0,
            source_url=SOURCE_URL,
        )
        conn.commit()

    def _project(self, conn, day_window: str, *, observed_at: dict | None = None) -> dict:
        """Read the window from L0, parse it and save it with each record's instant, as the caller does."""
        records = redacted_pages.read_window(conn, day_window=day_window)
        grants = parse_all([r.record for r in records])
        breakdown = save(
            conn,
            grants,
            day_window=day_window,
            provenance_by_id={
                c.id: L0Provenance(
                    SOURCE_URL, r.fetched_at if observed_at is None else observed_at[c.id]
                )
                for c, r in zip(grants, records, strict=True)
            },
        )
        conn.commit()
        return breakdown

    def _instant(self, conn, day_window: str) -> datetime:
        with conn.cursor() as cur:
            cur.execute("SELECT max(fetched_at) FROM l0_pages WHERE day_window = %s", (day_window,))
            (instant,) = cur.fetchone()
        return instant

    def _current_date(self, conn, id_: int) -> date:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT grant_date FROM grants WHERE id = %s AND valid_to IS NULL",
                (id_,),
            )
            (date_value,) = cur.fetchone()
        return date_value

    def _with_x_under_two_days(self, conn, *, newer: str) -> int:
        """L0 holds X in A and in B, the copy of `newer` written last. Returns X's `id`."""
        order = [self.B, self.A] if newer == self.A else [self.A, self.B]
        for day_window in order:
            self._l0(conn, day_window, [self._x(day_window)])
        return self._x(self.A)["id"]

    def test_the_old_copy_of_a_moved_day_does_not_bring_it_back(self, conn, monkeypatch):
        id_x = self._with_x_under_two_days(conn, newer=self.B)
        self._project(conn, self.B)
        before = grant_rows(conn, id_x)

        spy = SQLSpy(monkeypatch)
        breakdown = self._project(conn, self.A)

        assert breakdown["displaced"] == 1
        assert breakdown["corrected"] == 0
        assert breakdown["new"] == 0
        assert breakdown["tombstones"] == 0
        assert spy.of_type("INSERT") + spy.of_type("UPDATE") == []
        assert grant_rows(conn, id_x) == before
        assert self._current_date(conn, id_x) == date.fromisoformat(self.B)

    def test_the_newer_copy_of_an_old_day_does_move_the_grant(self, conn):
        id_x = self._with_x_under_two_days(conn, newer=self.A)
        self._project(conn, self.B)

        breakdown = self._project(conn, self.A)

        assert breakdown["corrected"] == 1
        assert breakdown["displaced"] == 0
        assert self._current_date(conn, id_x) == date.fromisoformat(self.A)

    def test_at_the_same_instant_what_L1_already_has_wins(self, conn):
        id_x = self._with_x_under_two_days(conn, newer=self.B)
        self._project(conn, self.B)
        instant_of_b = self._instant(conn, self.B)

        breakdown = self._project(conn, self.A, observed_at={id_x: instant_of_b})

        assert breakdown["displaced"] == 1
        assert breakdown["corrected"] == 0
        assert self._current_date(conn, id_x) == date.fromisoformat(self.B)

    def test_foreign_day_with_mismatched_snapshot_blocks_window_projection(
        self, conn, monkeypatch
    ):
        """Counting the copy as displaced would lose the grant if B were later buried."""
        id_x = self._with_x_under_two_days(conn, newer=self.B)
        self._project(conn, self.B)
        self._l0(conn, self.B, [self._x(self.B)], total=5)
        before = grant_rows(conn, id_x)

        spy = SQLSpy(monkeypatch)
        with pytest.raises(UnreadableForeignDay) as excinfo:
            self._project(conn, self.A)
        conn.rollback()

        assert spy.of_type("INSERT") + spy.of_type("UPDATE") == []
        assert grant_rows(conn, id_x) == before
        assert self._current_date(conn, id_x) == date.fromisoformat(self.B)
        message = str(excinfo.value)
        assert self.A in message and self.B in message and "1 id(s)" in message

    def test_a_foreign_day_without_observations_also_blocks_projection(self, conn):
        (x,) = parse_all([self._x(self.B)])
        save(conn, [x], day_window=self.B)
        conn.commit()
        self._l0(conn, self.A, [self._x(self.A)])

        with pytest.raises(UnreadableForeignDay):
            self._project(conn, self.A)
        conn.rollback()

        assert self._current_date(conn, x.id) == date.fromisoformat(self.B)

    def test_the_error_is_transient_and_the_rest_of_batch_is_unwritten(self, conn):
        """An `IngestError`, so the caller notes a failed window and goes on."""
        assert issubclass(UnreadableForeignDay, IngestError)
        (x,) = parse_all([self._x(self.B)])
        save(conn, [x], day_window=self.B)
        conn.commit()
        self._l0(conn, self.A, [self._x(self.A), self._other(self.A, 7_000_001)])

        with pytest.raises(UnreadableForeignDay):
            self._project(conn, self.A)
        conn.rollback()

        assert versioned_grants.current_rows(conn, day_window=self.A) == []

    def test_the_message_names_each_foreign_day_readably_with_its_ids(self, conn):
        records_b = [self._x(self.B), self._other(self.B, 7_000_001)]
        save(conn, parse_all(records_b), day_window=self.B)
        save(conn, parse_all([self._other(self.C, 7_000_002)]), day_window=self.C)
        conn.commit()
        self._l0(
            conn,
            self.A,
            [self._x(self.A), self._other(self.A, 7_000_001), self._other(self.A, 7_000_002)],
        )

        with pytest.raises(UnreadableForeignDay) as excinfo:
            self._project(conn, self.A)
        conn.rollback()

        message = str(excinfo.value)
        assert f"{self.B} (2 id(s))" in message and f"{self.C} (1 id(s))" in message

    def test_a_readable_foreign_day_is_not_affected(self, conn):
        id_x = self._with_x_under_two_days(conn, newer=self.B)
        self._project(conn, self.B)

        breakdown = self._project(conn, self.A)

        assert breakdown["displaced"] == 1
        assert self._current_date(conn, id_x) == date.fromisoformat(self.B)

    def test_projecting_both_days_repeatedly_stops_writing_on_second_pass(
        self, conn
    ):
        id_x = self._with_x_under_two_days(conn, newer=self.B)

        breakdowns = [self._project(conn, v) for v in (self.A, self.B, self.A, self.B)]

        assert [
            (r["new"], r["corrected"], r["displaced"], r["unchanged"]) for r in breakdowns
        ] == [
            (1, 0, 0, 0),
            (0, 1, 0, 0),
            (0, 0, 1, 0),
            (0, 0, 0, 1),
        ]
        assert len(grant_rows(conn, id_x)) == 2
        assert self._current_date(conn, id_x) == date.fromisoformat(self.B)

    def test_the_rest_of_the_batch_is_written_normally(self, conn):
        id_x = self._x(self.A)["id"]
        self._l0(conn, self.A, [self._x(self.A), self._other(self.A, 7_000_001)])
        self._l0(conn, self.B, [self._x(self.B)])
        self._project(conn, self.B)

        breakdown = self._project(conn, self.A)

        assert (breakdown["new"], breakdown["displaced"], breakdown["corrected"]) == (1, 1, 0)
        assert self._current_date(conn, id_x) == date.fromisoformat(self.B)
        assert self._current_date(conn, 7_000_001) == date.fromisoformat(self.A)

    def test_a_displaced_grant_counts_as_seen_in_the_shrinkage_diagnosis(self, conn):
        """The `ShrunkWindow` message counts the ids the window brought."""
        id_x = self._with_x_under_two_days(conn, newer=self.B)
        self._project(conn, self.B)
        others = parse_all(organisations(11)[1:])
        save(conn, others)
        conn.commit()
        assert id_x not in {c.id for c in others}

        with pytest.raises(ShrunkWindow) as excinfo:
            self._project(conn, self.A)
        conn.rollback()

        assert "the window brought 1 id(s)" in str(excinfo.value)

    def _spy_on_observations(self, monkeypatch) -> list[str]:
        calls: list[str] = []
        original = redacted_pages.observations_of

        def spied(conn, *, day_window, **kwargs):
            calls.append(day_window)
            return original(conn, day_window=day_window, **kwargs)

        monkeypatch.setattr(redacted_pages, "observations_of", spied)
        return calls

    def test_without_a_current_version_from_another_day_L0_is_not_asked(self, conn, monkeypatch):
        self._l0(conn, self.A, [self._x(self.A)])
        self._project(conn, self.A)
        calls = self._spy_on_observations(monkeypatch)

        breakdown = self._project(conn, self.A)

        assert breakdown["unchanged"] == 1
        assert calls == []

    def test_it_asks_once_for_each_foreign_day(self, conn, monkeypatch):
        self._l0(conn, self.B, [self._x(self.B), self._other(self.B, 7_000_001)])
        self._l0(conn, self.C, [self._other(self.C, 7_000_002)])
        self._project(conn, self.B)
        self._project(conn, self.C)
        self._l0(
            conn,
            self.A,
            [self._x(self.A), self._other(self.A, 7_000_001), self._other(self.A, 7_000_002)],
        )
        calls = self._spy_on_observations(monkeypatch)

        breakdown = self._project(conn, self.A)

        assert sorted(calls) == [self.B, self.C]
        assert breakdown["displaced"] == 0  # A is the newest copy of the three
        assert breakdown["corrected"] == 3

    def test_a_writable_row_missing_its_instant_is_a_valueerror(self, conn):
        grants = parse_all(organisations(3))
        with pytest.raises(ValueError) as excinfo:
            save(
                conn,
                grants,
                provenance_by_id={grants[0].id: L0Provenance(SOURCE_URL, L0_INSTANT)},
            )
        conn.rollback()
        assert "provenance_by_id" in str(excinfo.value)
        assert str(grants[1].id) in str(excinfo.value)
        assert grant_rows(conn) == []


@pytest.mark.db
class TestForeignWindow:
    """A stray day would make the tombstone step bury every real record, and `EmptyBatch` would not see it."""

    def test_a_record_from_another_day_raises_and_leaves_no_tombstone(
        self, conn, monkeypatch
    ):
        save(conn, parse_all(organisations(5)))
        conn.commit()

        foreign_records = organisations(1)
        foreign_records[0]["id"] = 999_000_002
        foreign_records[0]["fechaConcesion"] = OTHER_WINDOW

        spy = SQLSpy(monkeypatch)
        with pytest.raises(ForeignWindow):
            save(conn, parse_all(foreign_records))
        # No `rollback()`, so that a tombstone already set would show.
        conn.commit()

        assert spy.writes() == []
        rows = grant_rows(conn)
        assert len(rows) == 5
        assert [f["valid_to"] for f in rows] == [None] * 5
        assert len(current_rows(conn, day_window=DAY_WINDOW)) == 5

    def test_one_foreign_record_among_many_of_its_own_is_enough(self, conn):
        """The guard has to look at every record."""
        records = organisations(5)
        records[4]["fechaConcesion"] = OTHER_WINDOW

        with pytest.raises(ForeignWindow) as excinfo:
            save(conn, parse_all(records))
        conn.commit()  # no rollback, as above

        assert str(records[4]["id"]) in str(excinfo.value)
        assert grant_rows(conn) == []

    def test_a_non_iso_window_is_a_usage_error(self, conn):
        """Our own code builds the window, so it is a bug and not an ingestion failure."""
        with pytest.raises(ValueError):
            save(conn, parse_all(organisations(1)), day_window="03/09/2026")


@pytest.mark.db
class TestTheRejectionDestination:
    """A rejection that is only counted is a record lost, so the destination is a required argument."""


    def test_each_rejection_reaches_the_destination_exactly_once(self, conn):
        grants = parse_all(organisations(4))
        grants[1] = grants[1]._replace(
            beneficiary_raw=ORG_WITH_ASTERISK
        )
        grants[3] = grants[3]._replace(call_title="A\x00B")
        collector = Collector()

        breakdown = save(conn, grants, quarantine_record=collector)
        conn.commit()

        assert len(collector.received) == 2
        assert collector.received == breakdown["rejections"]
        assert {r.id for r in collector.received} == {
            grants[1].id,
            grants[3].id,
        }

    def test_without_rejections_it_is_not_called(self, conn):
        collector = Collector()
        save(conn, parse_all(organisations(3)), quarantine_record=collector)
        conn.commit()
        assert collector.received == []

    def test_the_destination_is_called_with_the_batch_already_written(self, conn):
        """A failure earlier would leave the transaction aborted and hide what happened."""
        seen_counts = []
        grants = parse_all(organisations(3))
        grants[0] = grants[0]._replace(
            beneficiary_raw=ORG_WITH_ASTERISK
        )

        save(
            conn,
            grants,
            quarantine_record=lambda r: seen_counts.append(len(current_rows(conn, day_window=DAY_WINDOW))),
        )
        conn.commit()

        assert seen_counts == [2]

    def test_what_the_destination_raises_propagates_as_is(self, conn):
        """Swallowing it would lose a record that is neither in `grants` nor in quarantine."""

        def fail(rejection):
            raise RuntimeError("quarantine could not be written either")

        grants = parse_all(organisations(2))
        grants[0] = grants[0]._replace(
            beneficiary_raw=ORG_WITH_ASTERISK
        )

        with pytest.raises(RuntimeError):
            save(conn, grants, quarantine_record=fail)
        conn.rollback()


@pytest.mark.db
class TestRequiredArguments:
    """What has no default nobody chose: where rejections go, what else was published, how much may be
    buried and which copy is newer."""

    @pytest.mark.parametrize(
        "missing", ["quarantine_record", "quarantined_ids", "consented_tombstones", "provenance_by_id"]
    )
    def test_forgetting_a_required_argument_is_a_typeerror(self, conn, missing):
        grants = parse_all(organisations(1))
        arguments = {
            "provenance_by_id": {c.id: L0Provenance(SOURCE_URL, L0_INSTANT) for c in grants},
            "quarantine_record": Collector(),
            "quarantined_ids": (),
            "consented_tombstones": 0,
        }
        del arguments[missing]

        with pytest.raises(TypeError, match=missing):
            save_grants(conn, day_window=DAY_WINDOW, grants=grants, **arguments)

        assert grant_rows(conn) == []


@pytest.mark.db
class TestRepeatedIdInTheBatch:
    """A diagnostic guard: `grants_id_current_idx` would refuse the row anyway, but blame the parser."""

    def test_the_same_id_twice_raises_naming_the_repeated_id(self, conn):
        (grant,) = parse_all(organisations(1))
        another = grant._replace(call_title="ANOTHER TITLE")

        with pytest.raises(DuplicateId) as excinfo:
            save(conn, [grant, another])
        conn.commit()  # no rollback, as above

        assert "repeated" in str(excinfo.value)
        assert str(grant.id) in str(excinfo.value)
        assert grant_rows(conn) == []

    def test_a_repeated_id_over_a_current_version_does_not_pass_either(
        self, conn
    ):
        """The `id` is already in L1 and the batch brings it twice."""
        (grant,) = parse_all(organisations(1))
        save(conn, [grant])
        conn.commit()

        moved = rehash_row(grant._replace(level2="Y"))
        with pytest.raises(DuplicateId) as excinfo:
            save(conn, [moved, moved])
        conn.commit()  # no rollback, as above

        assert "repeated" in str(excinfo.value)
        assert len(grant_rows(conn)) == 1
        assert grant_rows(conn)[0]["valid_to"] is None


@pytest.mark.db
class TestOrderOfTheBatchGuards:
    """The guards run in order: `ForeignWindow`, `DuplicateId`, row mirror, provenance. Each test trips two
    adjacent ones."""

    def test_a_foreign_one_is_diagnosed_before_a_repeated_id(self, conn):
        (own, another) = parse_all(organisations(2))
        foreign_records = organisations(1)
        foreign_records[0]["id"] = 999_000_004
        foreign_records[0]["fechaConcesion"] = OTHER_WINDOW
        (foreign,) = parse_all(foreign_records)

        with pytest.raises(ForeignWindow):
            save(conn, [own, foreign, another, another])
        conn.commit()  # no rollback, as above

        assert grant_rows(conn) == []

    def test_a_repeated_id_is_diagnosed_before_the_mirror(self, conn):
        """A leading mask is the only value on which the mirror raises, so it tells which guard ran first."""
        (grant,) = parse_all(organisations(1))
        masked = grant._replace(beneficiary_raw=MASKED_PERSON)
        collector = Collector()

        with pytest.raises(DuplicateId):
            save(conn, [masked, masked], quarantine_record=collector)
        conn.commit()  # no rollback, as above

        assert collector.received == []
        assert grant_rows(conn) == []

    def test_the_mirror_is_diagnosed_before_a_missing_source_url(self, conn):
        """Swapped, a natural person would come back as a mere `ValueError`."""
        (grant,) = parse_all(organisations(1))
        masked = grant._replace(beneficiary_raw=MASKED_PERSON)

        with pytest.raises(NaturalPersonInL1):
            save_grants(
                conn,
                day_window=DAY_WINDOW,
                grants=[masked],
                provenance_by_id={},  # the other fault of the same batch
                quarantine_record=Collector(),
                quarantined_ids=(),
                consented_tombstones=0,
            )
        conn.commit()  # no rollback, as above

        assert grant_rows(conn) == []


@pytest.mark.db
class TestApiUsage:
    def test_autocommit_true_is_refused(self, conn):
        conn.commit()
        conn.autocommit = True
        try:
            with pytest.raises(ValueError):
                save(conn, parse_all(organisations(1)))
        finally:
            conn.autocommit = False

    def test_a_missing_source_url_is_refused_before_writing(self, conn):
        grants = parse_all(organisations(3))
        with pytest.raises(ValueError) as excinfo:
            save_grants(
                conn,
                day_window=DAY_WINDOW,
                grants=grants,
                provenance_by_id={
                    grants[0].id: L0Provenance(SOURCE_URL, L0_INSTANT),
                    grants[1].id: L0Provenance("", L0_INSTANT),
                },
                quarantine_record=Collector(),
                quarantined_ids=(),
                consented_tombstones=0,
            )
        conn.rollback()

        assert str(grants[1].id) in str(excinfo.value)
        assert grant_rows(conn) == []


@pytest.mark.db
class TestCurrentRows:
    def test_it_returns_one_row_per_record_with_all_its_columns(self, conn):
        records = organisations(3)
        save(conn, parse_all(records))
        conn.commit()

        rows = current_rows(conn, day_window=DAY_WINDOW)

        assert len(rows) == 3
        assert set(rows[0]) == set(versioned_grants.VERSION_COLUMNS)
        assert all(f["valid_to"] is None for f in rows)
        assert all(f["source_url"] == SOURCE_URL for f in rows)
        assert all(f["parser_version"] == PARSER_VERSION for f in rows)

    def test_version_columns_are_exactly_the_table(self, conn):
        """Tied to the database catalog, not to the migration text."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT attname FROM pg_attribute "
                "WHERE attrelid = to_regclass('grants') AND attnum > 0 "
                "AND NOT attisdropped"
            )
            columns = {row[0] for row in cur.fetchall()}

        assert set(versioned_grants.VERSION_COLUMNS) == columns

    def test_an_empty_window_returns_the_empty_list(self, conn):
        assert current_rows(conn, day_window=DAY_WINDOW) == []

    def test_after_a_correction_only_the_new_version_is_seen(self, conn):
        records = organisations(2)
        save(conn, parse_all(records))
        conn.commit()
        corrected_records = organisations(2)
        corrected_records[0]["importe"] = 3.0
        corrected_records[0]["ayudaEquivalente"] = 3.0
        save(conn, parse_all(corrected_records))
        conn.commit()

        rows = {f["id"]: f for f in current_rows(conn, day_window=DAY_WINDOW)}

        assert len(rows) == 2
        assert rows[records[0]["id"]]["face_amount"] == Decimal("3.0")


@pytest.mark.db
class TestCountCurrent:
    """The bound a person's acceptance uses."""

    def test_an_empty_window_counts_zero(self, conn):
        assert versioned_grants.count_current(conn, day_window=DAY_WINDOW) == 0

    def test_it_counts_the_current_of_its_window_and_not_another(self, conn):
        save(conn, parse_all(organisations(3)))
        from_another_day = organisations(2)
        for position, r in enumerate(from_another_day):
            r["id"] = 999_000_001 + position
            r["fechaConcesion"] = OTHER_WINDOW
        save(conn, parse_all(from_another_day), day_window=OTHER_WINDOW)
        conn.commit()

        assert versioned_grants.count_current(conn, day_window=DAY_WINDOW) == 3
        assert versioned_grants.count_current(conn, day_window=OTHER_WINDOW) == 2

    def test_a_closed_version_does_not_count_and_the_new_one_adds_once(self, conn):
        records = organisations(2)
        save(conn, parse_all(records))
        conn.commit()
        corrected_records = organisations(2)
        corrected_records[0]["importe"] = 3.0
        corrected_records[0]["ayudaEquivalente"] = 3.0
        save(conn, parse_all(corrected_records))
        conn.commit()

        assert versioned_grants.count_current(conn, day_window=DAY_WINDOW) == 2
        assert versioned_grants.count_current(conn, day_window=DAY_WINDOW) == len(
            current_rows(conn, day_window=DAY_WINDOW)
        )
