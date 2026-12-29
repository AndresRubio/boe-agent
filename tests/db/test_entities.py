"""The entity projection: current `grants` into `entities` and `entity_names`.

Two criteria have no natural instance in the old daily fixture (no record without a
NIF, no `U` NIF), so shares are asserted where they can be non-zero. No test fixes a
number of spellings: that moves with the source, so relations are asserted instead.

`grants` is seeded directly from records read by the real parser."""

import random
import socket
import re
import string
import warnings
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from tests.support.connections import open_without_lock
from tests.support.grants import COLUMNS, F_RED_CROSS, F_DAY_WITHOUT_NIF, F_UTE, load, grants_of, tombstone, seed

from boe_agent.db import dimension, entities
from boe_agent.commands import entities as entities_command
from boe_agent.commands import recomputation
from boe_agent.domain import entity_kind as entity_kind_domain
from boe_agent.domain.errors import IngestError
from boe_agent.parsing.grants import (
    PARSER_VERSION,
    Grant,
)

pytestmark = pytest.mark.db

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

SOURCE_URL = "https://fixture/entities"


def _ballast(conn, count: int = 6) -> None:
    """A few spellings of another entity, so that losing one does not trip the shrinkage
    guard where something else is under test. No test asserts a figure about them."""
    base = grants_of(F_UTE)[0]
    seed(
        conn,
        [
            base._replace(
                id=base.id + 90_000_000 + i,
                grant_code=f"{base.grant_code}-L{i}",
                beneficiary_nif="B12345678",
                beneficiary_raw=f"B12345678 BALLAST {i}",
                person_id=base.person_id + 90_000_000,
            )
            for i in range(count)
        ],
    )


def _pass_that_walks_the_four_paths(conn):
    """Seeds a state in which one `project_entities` takes all four write paths:
    promotion, release of a `person_id`, insert and zeroing."""
    base = grants_of(F_UTE)[0]
    p1 = base.person_id + 41_000_000
    p2 = base.person_id + 42_000_000
    p3 = base.person_id + 43_000_000
    _ballast(conn)
    with_nif = _row(
        base, 41, beneficiary_nif="B00000002",
        beneficiary_raw="B00000002 GIVES UP ITS PERSON ID", person_id=p1,
    )
    without_nif = _row(
        base, 42, beneficiary_nif=None,
        beneficiary_raw="000001045470 TO BE PROMOTED", person_id=p2,
    )
    ephemeral = _row(
        base, 43, beneficiary_nif="B00000003",
        beneficiary_raw="B00000003 ABOUT TO DISAPPEAR", person_id=p3,
    )
    seed(conn, [with_nif, without_nif, ephemeral])
    entities.project_entities(conn)

    seed(
        conn,
        [
            # A smaller NIF claims the same person_id: the holder has to release it.
            _row(
                base, 44, beneficiary_nif="B00000001",
                beneficiary_raw="B00000001 TAKES IT OVER", person_id=p1,
            ),
            # The row without a NIF acquires one: promotion.
            _row(
                base, 45, beneficiary_nif="B00000004",
                beneficiary_raw="B00000004 NOW PROMOTED", person_id=p2,
            ),
        ],
    )
    # A spelling left with no current row: zeroed.
    assert tombstone(conn, [ephemeral.id]) == 1

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return entities.project_entities(conn)


def _entities(conn) -> dict[str, dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT key, nif, person_id, legal_form, is_ute, "
            "       preferred_name, preferred_name_source FROM entities"
        )
        columns = [d.name for d in cur.description]
        return {f[0]: dict(zip(columns, f, strict=True)) for f in cur.fetchall()}


def _spellings(conn) -> dict[tuple[str, str, str], int]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT entity_key, name_raw, source, occurrences FROM entity_names"
        )
        return {(c, n, f): v for c, n, f, v in cur.fetchall()}


def _current_beneficiaries(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT beneficiary_raw FROM grants WHERE valid_to IS NULL"
        )
        return {f[0] for f in cur.fetchall()}


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


@pytest.fixture
def red_cross(conn):
    seed(conn, grants_of(F_RED_CROSS))
    return conn


@pytest.fixture
def day_without_nif(conn):
    seed(conn, grants_of(F_DAY_WITHOUT_NIF))
    return conn


# --- the unattributed share ---------------------------------------------------


class TestShareOfUnattributed:
    """On a population where the share can be non-zero: 144 of the day's 2,739
    organisations have no extractable Spanish NIF (5.257%). The BDD scenarios of the
    unattributed share assert the figures; these two cover what no scenario sees."""

    def test_the_money_numerator_reads_aid_equivalent_and_not_face_amount(self, conn):
        """In the fixtures no row without a NIF has `face_amount != aid_equivalent`, so the
        divergent row is synthetic. Guarantees overstate `face_amount` by up to 16.7x."""
        grants = grants_of(F_UTE)
        base = grants[0]
        divergent = _row(
            base,
            60,
            beneficiary_nif=None,
            beneficiary_raw="000001045470 NO NIF WITH GUARANTEE",
            person_id=base.person_id + 60_000_000,
            face_amount=Decimal("1670.00"),
            aid_equivalent=Decimal("100.00"),
            aid_exceeds_face_amount=False,
        )
        seed(conn, [*grants, divergent])
        share = entities.share_of_unattributed_money(conn)
        assert share.numerator == divergent.aid_equivalent
        assert share.numerator != divergent.face_amount
        assert share.denominator == sum(
            (c.aid_equivalent for c in grants), divergent.aid_equivalent
        )

    def test_the_projection_publishes_the_shares(self, day_without_nif):
        result = entities.project_entities(day_without_nif)
        assert result.not_attributed_share == entities.unattributed_share(
            day_without_nif
        )
        assert (
            result.unattributed_money_share
            == entities.share_of_unattributed_money(day_without_nif)
        )


class TestShareWithZeroDenominator:
    """An empty population gives no percentage, never 0%."""

    def test_without_current_grants_there_is_no_percentage(self, conn):
        share = entities.unattributed_share(conn)
        assert share.denominator == 0
        assert share.percentage is None


class TestThePopulationWithNifButNoLegalPerson:
    """`nif IS NOT NULL AND legal_form IS NULL` is counted and published, not refused.
    No such NIF was found in the measured organisations, so the row is synthetic and
    names no real person."""

    def _with_a_natural_person_nif(self, conn):
        grants = grants_of(F_UTE)
        template = grants[0]
        synthetic = template._replace(
            id=template.id + 10_000_000,
            grant_code=f"{template.grant_code}-SYNTHETIC",
            beneficiary_nif="K2866001G",
            beneficiary_raw="K2866001G TEST NATURAL PERSON (SYNTHETIC RECORD)",
            person_id=template.person_id + 10_000_000,
        )
        seed(conn, [*grants, synthetic])
        return conn

    def test_it_is_counted_and_does_not_abort(self, conn):
        conn = self._with_a_natural_person_nif(conn)
        result = entities.project_entities(conn)
        # The row is kept under its NIF with no legal form. The schema's two mask
        # CHECKs still forbid unmasking what the source hid.
        rows = _entities(conn)
        assert "nif:K2866001G" in rows
        assert rows["nif:K2866001G"]["legal_form"] is None
        share = result.nif_without_legal_form_share
        assert share.numerator == 1
        assert share.denominator == len(rows)
        assert share.population.strip()

    def test_without_it_the_numerator_is_zero(self, conn):
        """The negative control: the test above measures the synthetic row, not a constant."""
        seed(conn, grants_of(F_UTE))
        result = entities.project_entities(conn)
        assert result.nif_without_legal_form_share.numerator == 0


# --- the reference that replaces the FK ---------------------------------------


class TestTheReferenceThatReplacesTheFk:
    """There is no FK from `beneficiary_nif` to `entities`, since it would invert the
    write order; this test watches the reference instead."""

    def test_every_current_nif_has_its_entity(self, day_without_nif):
        entities.project_entities(day_without_nif)
        with day_without_nif.cursor() as cur:
            cur.execute(
                "SELECT c.beneficiary_nif FROM grants c "
                "LEFT JOIN entities e ON e.nif = c.beneficiary_nif "
                "WHERE c.valid_to IS NULL AND c.beneficiary_nif IS NOT NULL "
                "  AND e.nif IS NULL"
            )
            orphans = cur.fetchall()
            # Positive control: no orphans over zero rows would prove nothing.
            cur.execute(
                "SELECT count(*) FROM grants "
                "WHERE valid_to IS NULL AND beneficiary_nif IS NOT NULL"
            )
            (count_rows,) = cur.fetchone()
        assert orphans == []
        assert count_rows > 0


# --- `preferred_name` -------------------------------------------------------


class TestPreferredName:
    """Frequency over exact strings, never similarity, with a deterministic tie-break."""

    def test_the_most_frequent_spelling_wins(self, red_cross):
        entities.project_entities(red_cross)
        (entity,) = _entities(red_cross).values()
        spellings = _spellings(red_cross)
        preferred_times = spellings[
            (entity["key"], entity["preferred_name"], entity["preferred_name_source"])
        ]
        assert preferred_times == max(spellings.values())
        # Positive control: the winner wins outright, or this would not tell the
        # most frequent from any.
        ranked = sorted(spellings.values(), reverse=True)
        assert ranked[0] > ranked[1]

    def test_a_tie_goes_to_the_first_in_code_point_order(self, conn):
        base = grants_of(F_UTE)[0]
        tied = []
        for i, name in enumerate(
            ["U02560001 ZZZ LATE NAME", "U02560001 AAA EARLY NAME"]
        ):
            tied.append(
                base._replace(
                    id=base.id + 20_000_000 + i,
                    grant_code=f"{base.grant_code}-E{i}",
                    beneficiary_raw=name,
                )
            )
        seed(conn, tied)
        entities.project_entities(conn)
        (entity,) = _entities(conn).values()
        spellings = _spellings(conn)
        assert sorted(spellings.values()) == [1, 1]
        assert entity["preferred_name"] == "U02560001 AAA EARLY NAME"

    def test_the_tie_break_does_not_depend_on_arrival_order(self):
        """The test above can pass by the order `GROUP BY` happens to return, so both arrival
        orders are tried here."""
        first = entities._Entity("nif:U02560001", "U02560001")
        first.spellings = {"U02560001 ZZZ": 3, "U02560001 AAA": 3}
        second = entities._Entity("nif:U02560001", "U02560001")
        second.spellings = {"U02560001 AAA": 3, "U02560001 ZZZ": 3}
        assert first.preferred_name == second.preferred_name == "U02560001 AAA"

    def test_frequency_overrides_the_tie_break(self):
        entity = entities._Entity("nif:U02560001", "U02560001")
        entity.spellings = {"U02560001 AAA": 1, "U02560001 ZZZ": 9}
        assert entity.preferred_name == "U02560001 ZZZ"

    def test_two_similar_spellings_are_not_merged(self, conn):
        """Spellings that differ only in accents and case are two."""
        base = grants_of(F_UTE)[0]
        variants = [
            "U02560001 CONSTRUCCION SA",
            "U02560001 CONSTRUCCIÓN SA",
            "U02560001 Construccion SA",
        ]
        seed(
            conn,
            [
                base._replace(
                    id=base.id + 30_000_000 + i,
                    grant_code=f"{base.grant_code}-V{i}",
                    beneficiary_raw=name,
                )
                for i, name in enumerate(variants)
            ],
        )
        entities.project_entities(conn)
        assert {n for _, n, _ in _spellings(conn)} == set(variants)


# --- nothing is deleted -------------------------------------------------------


class TestNothingIsEverDeleted:
    """Rebuilt by upsert: what stops appearing keeps its row, at zero."""

    def test_a_spelling_without_current_rows_stays_with_times_zero(self, conn):
        # Red Cross, not the UTE: with two spellings, burying one is a 50% loss and
        # the shrinkage guard would fire instead.
        grants = grants_of(F_RED_CROSS)
        seed(conn, grants)
        entities.project_entities(conn)
        before = _spellings(conn)
        # A whole spelling is buried, as when the source corrects a name everywhere.
        by_name: dict[str, list[int]] = {}
        for c in grants:
            by_name.setdefault(c.beneficiary_raw, []).append(c.id)
        name_to_bury = min(by_name, key=lambda n: len(by_name[n]))
        buried = tombstone(conn, by_name[name_to_bury])
        assert buried > 0

        entities.project_entities(conn)
        after = _spellings(conn)
        assert set(after) == set(before), "an observed spelling disappeared"
        key = next(c for c, n, _ in after if n == name_to_bury)
        assert after[(key, name_to_bury, entities.SOURCE)] == 0

    def test_the_entity_keeps_its_row_even_if_it_stops_appearing(self, conn):
        """The whole UTE is buried and the other entity stays, so the guard says nothing."""
        ute = grants_of(F_UTE)
        seed(conn, ute)
        seed(conn, grants_of(F_RED_CROSS))
        entities.project_entities(conn)
        before = _entities(conn)
        ute_key = "nif:U02560001"
        assert ute_key in before

        assert tombstone(conn, [c.id for c in ute]) == len(ute)
        result = entities.project_entities(conn)

        assert ute_key in _entities(conn), "the entity disappeared"
        assert result.entities_retained == 1
        of_the_ute = {
            threesome: occurrences for threesome, occurrences in _spellings(conn).items() if threesome[0] == ute_key
        }
        assert of_the_ute and set(of_the_ute.values()) == {0}

    def test_the_projection_runs_no_delete_or_truncate(
        self, conn, monkeypatch
    ):
        """A first pass on an empty database returns early from three of the four write paths,
        so the scenario walks all four, each with a positive control."""
        statements: list[str] = []
        original = psycopg.Cursor.execute
        original_many = psycopg.Cursor.executemany

        def _text(cur, query) -> str:
            return query if isinstance(query, str) else query.as_string(cur)

        def spy(cur, query, params=None, **kwargs):
            statements.append(_text(cur, query))
            return original(cur, query, params, **kwargs)

        def spy_many(cur, query, params_seq, **kwargs):
            statements.append(_text(cur, query))
            return original_many(cur, query, params_seq, **kwargs)

        monkeypatch.setattr(psycopg.Cursor, "execute", spy)
        monkeypatch.setattr(psycopg.Cursor, "executemany", spy_many)

        result = _pass_that_walks_the_four_paths(conn)

        forbidden = [s for s in statements if _deletes(s)]
        assert forbidden == []
        # One positive control per path.
        assert any(_INSERT_VERB.search(_without_comments(s)) for s in statements)
        assert result.entities_promoted > 0, "_promote was not reached"
        assert result.entities_released > 0, "_release_person_id was not reached"
        assert result.spellings_retained_at_zero > 0, "_retain_at_zero was not reached"


class TestTimesCountsCurrentRows:
    """`occurrences` counts current rows, as any money total does: a grant corrected
    three times weighs once."""

    def test_a_buried_version_does_not_count(self, conn):
        grants = grants_of(F_UTE)
        seed(conn, grants)
        entities.project_entities(conn)
        before = sum(_spellings(conn).values())
        buried = tombstone(conn, [c.id for c in grants[:10]])
        assert buried == 10
        entities.project_entities(conn)
        assert sum(_spellings(conn).values()) == before - 10


# --- batch guards -------------------------------------------------------------


class TestEmptyDimension:
    """A projection with no entity over a dimension that holds counts is an error, not an
    order to empty it."""

    def test_on_a_freshly_migrated_database_it_does_not_raise(self, conn):
        """The control: the first run of all must not raise."""
        result = entities.project_entities(conn)
        assert result.current_grants == 0
        assert result.entities_new == 0
        assert _entities(conn) == {}

    def test_burying_everything_does_not_empty_the_dimension(self, conn):
        grants = grants_of(F_UTE)
        seed(conn, grants)
        entities.project_entities(conn)
        before = _spellings(conn)
        assert any(v > 0 for v in before.values())

        tombstone(conn, [c.id for c in grants])
        with pytest.raises(dimension.EmptyDimension) as excinfo:
            entities.project_entities(conn)
        # The message says how many counts would have been zeroed.
        assert str(len(before)) in str(excinfo.value)
        # No `rollback()`: the guard runs before writing, and rolling back would
        # hide a guard that writes and then regrets it.
        assert _spellings(conn) == before

    def test_an_empty_projection_over_an_l1_with_rows_is_a_bug(self):
        """No data can reach this branch, since every current row yields an entity, so it is
        tested as a unit."""
        with pytest.raises(dimension.EmptyDimension) as excinfo:
            entities._verify_not_empty(5, {}, 0)
        assert "5 current grants" in str(excinfo.value)

    def test_it_is_an_ingest_error(self):
        assert issubclass(dimension.EmptyDimension, IngestError)


class TestShrunkDimension:
    """The guard counts survivors, not arrivals: a batch of normal size whose keys are not
    the current ones would sink the dimension."""

    def test_losing_almost_all_spellings_is_refused(self, red_cross):
        entities.project_entities(red_cross)
        before = _spellings(red_cross)
        with red_cross.cursor() as cur:
            cur.execute(
                "SELECT id, beneficiary_raw FROM grants WHERE valid_to IS NULL"
            )
            rows = cur.fetchall()
        # One spelling stays alive, so the batch is not empty and only this guard
        # can stop it.
        survivor = rows[0][1]
        to_tombstone = [i for i, name in rows if name != survivor]
        assert tombstone(red_cross, to_tombstone) > 0

        with pytest.raises(dimension.ShrunkDimension) as excinfo:
            entities.project_entities(red_cross)
        message = str(excinfo.value)
        # The message speaks of current counts, not of distinct strings.
        assert "current counts" in message.lower()
        # No `rollback()`: the guard runs before writing.
        assert _spellings(red_cross) == before

    def test_a_small_loss_is_not_refused(self, red_cross):
        """Positive control: a guard that refuses everything would block the way back."""
        entities.project_entities(red_cross)
        spellings = sorted({n for _, n, _ in _spellings(red_cross)})
        with red_cross.cursor() as cur:
            cur.execute(
                "SELECT id FROM grants "
                "WHERE valid_to IS NULL AND beneficiary_raw = %s",
                (spellings[0],),
            )
            ids = [f[0] for f in cur.fetchall()]
        assert tombstone(red_cross, ids) > 0
        result = entities.project_entities(red_cross)
        assert result.spellings_retained_at_zero == 1

    def test_a_large_batch_of_new_keys_does_not_save_the_old_ones(self, red_cross):
        """As many spellings arrive as there were, all of another entity."""
        entities.project_entities(red_cross)
        before = _spellings(red_cross)
        with red_cross.cursor() as cur:
            cur.execute("SELECT id FROM grants WHERE valid_to IS NULL")
            ids = [f[0] for f in cur.fetchall()]
        assert tombstone(red_cross, ids) == len(ids)

        base = grants_of(F_UTE)[0]
        seed(
            red_cross,
            [
                base._replace(
                    id=base.id + 70_000_000 + i,
                    grant_code=f"{base.grant_code}-N{i}",
                    beneficiary_nif="B87654321",
                    beneficiary_raw=f"B87654321 NEW ENTITY {i}",
                    person_id=base.person_id + 70_000_000,
                )
                for i in range(len(before))
            ],
        )
        with pytest.raises(dimension.ShrunkDimension) as excinfo:
            entities.project_entities(red_cross)
        assert "keeps 0 of the" in str(excinfo.value)
        assert _spellings(red_cross) == before

    def test_the_threshold_is_the_same_as_that_of_its_siblings(self):
        assert entities.SHRINKAGE_THRESHOLD == 0.8

    def test_it_is_an_ingest_error(self):
        assert issubclass(dimension.ShrunkDimension, IngestError)


# --- keys: promotion, not duplication -----------------------------------------


class TestAnEntityThatAcquiresANif:
    """An entity without a NIF can acquire one: the key goes from `idp:N` to `nif:X` and
    the spellings follow by `ON UPDATE CASCADE`, without duplicating the entity."""

    def _without_nif_then_with_nif(self, conn):
        base = grants_of(F_UTE)[0]
        without_nif = base._replace(
            id=base.id + 40_000_000,
            grant_code=f"{base.grant_code}-SN",
            beneficiary_nif=None,
            beneficiary_raw="000001045470 TEST FOREIGN ORGANISATION",
            person_id=base.person_id + 40_000_000,
        )
        return base, without_nif

    def test_the_entity_is_promoted_and_keeps_its_spellings(self, conn):
        base, without_nif = self._without_nif_then_with_nif(conn)
        seed(conn, [without_nif])
        entities.project_entities(conn)
        assert set(_entities(conn)) == {f"idp:{without_nif.person_id}"}
        spellings_before = {n for _, n, _ in _spellings(conn)}

        with_nif = without_nif._replace(
            id=without_nif.id + 1,
            grant_code=f"{without_nif.grant_code}-CN",
            beneficiary_nif="U02560001",
            beneficiary_raw="U02560001 TEST FOREIGN ORGANISATION",
        )
        seed(conn, [with_nif])
        result = entities.project_entities(conn)

        assert set(_entities(conn)) == {"nif:U02560001"}
        assert result.entities_promoted == 1
        spellings_after = {n for _, n, _ in _spellings(conn)}
        assert spellings_before < spellings_after, "the promotion lost a spelling"

    def test_a_published_nif_is_not_unlearned(self, conn):
        """A source that stops sending the NIF is more likely a gap than a correction."""
        _ballast(conn)
        base, without_nif = self._without_nif_then_with_nif(conn)
        with_nif = without_nif._replace(
            beneficiary_nif="U02560001",
            beneficiary_raw="U02560001 TEST FOREIGN ORGANISATION",
        )
        seed(conn, [with_nif])
        entities.project_entities(conn)
        person_no = f"idp:{without_nif.person_id}"
        assert "nif:U02560001" in _entities(conn)
        assert person_no not in _entities(conn)

        tombstone(conn, [with_nif.id])
        seed(conn, [without_nif._replace(id=without_nif.id + 2)])
        entities.project_entities(conn)
        keys = _entities(conn)
        assert "nif:U02560001" in keys
        assert person_no not in keys, "the entity went back to having no NIF"
        # The new spelling, which arrives without a NIF, hangs from the same entity.
        of_the_entity = {
            n for c, n, _ in _spellings(conn) if c == "nif:U02560001"
        }
        assert without_nif.beneficiary_raw in of_the_entity


class TestTheBreakdownCountsInsertsAndUpdates:
    """`prior` looks at keys after the promotions, so an entity that acquires a NIF is an
    update and not an insert."""

    def test_the_first_pass_is_all_inserts(self, conn):
        seed(conn, grants_of(F_UTE))
        result = entities.project_entities(conn)

        assert result.entities_new == len(_entities(conn)) > 0
        assert result.entities_updated == 0
        assert result.spellings_new == len(_spellings(conn)) > 0
        assert result.spellings_updated == 0

    def test_the_second_pass_is_all_updates(self, conn):
        seed(conn, grants_of(F_UTE))
        entities.project_entities(conn)
        result = entities.project_entities(conn)

        assert result.entities_new == 0
        assert result.entities_updated == len(_entities(conn)) > 0
        assert result.spellings_new == 0
        assert result.spellings_updated == len(_spellings(conn)) > 0

    def test_a_promotion_is_an_update_and_not_an_insert(self, conn):
        base, without_nif = TestAnEntityThatAcquiresANif()._without_nif_then_with_nif(conn)
        seed(conn, [without_nif])
        entities.project_entities(conn)

        with_nif = without_nif._replace(
            id=without_nif.id + 1,
            grant_code=f"{without_nif.grant_code}-CN",
            beneficiary_nif="U02560001",
            beneficiary_raw="U02560001 TEST FOREIGN ORGANISATION",
        )
        seed(conn, [with_nif])
        result = entities.project_entities(conn)

        assert result.entities_promoted == 1
        assert (result.entities_new, result.entities_updated) == (0, 1)
        assert result.entities_retained == 0
        # The old spelling followed the promotion; the one with the NIF is new.
        assert (result.spellings_new, result.spellings_updated) == (1, 1)
        assert result.spellings_retained_at_zero == 0


class TestTheAccountingOfTheShrinkage:
    """Pure functions over the stored counts, the batch and the promotions. A survivor is
    `min(before, after)` per entity over its spellings, so growth is not survival."""

    SPELLING = (1, "nif:A", "A COMPANY", entities.SOURCE, 5)

    def test_growth_is_not_survival(self):
        batch = {("nif:A", "A SOCIEDAD", entities.SOURCE): 9}
        shrinkage = entities._preserved_recounts([self.SPELLING], batch, {})
        assert (shrinkage.before, shrinkage.survivors) == (5, 5)
        assert shrinkage.before_by_entity == {"nif:A": 5}
        assert shrinkage.after_by_entity == {"nif:A": 5}

    def test_a_loss_is_counted_by_tallies(self):
        batch = {("nif:A", "A SOCIEDAD", entities.SOURCE): 2}
        shrinkage = entities._preserved_recounts([self.SPELLING], batch, {})
        assert (shrinkage.before, shrinkage.survivors) == (5, 2)

    def test_a_spelling_absent_from_the_batch_survives_zero_and_is_retained_at_zero(self):
        shrinkage = entities._preserved_recounts([self.SPELLING], {}, {})
        assert (shrinkage.before, shrinkage.survivors) == (5, 0)
        assert entities._spellings_to_zero([self.SPELLING], {}, {}) == [1]

    def test_a_promoted_key_is_looked_up_by_its_new_key(self):
        prior = (7, "idp:7", "X ORGANISATION", entities.SOURCE, 4)
        promotions = {"idp:7": "nif:B"}
        batch = {("nif:B", "X ORGANISATION", entities.SOURCE): 4}
        shrinkage = entities._preserved_recounts([prior], batch, promotions)
        assert shrinkage.survivors == 4
        assert shrinkage.before_by_entity == {"nif:B": 4}
        assert entities._spellings_to_zero([prior], batch, promotions) == []

    def test_a_respelling_is_not_a_loss(self):
        """The old spelling goes to zero; the entity keeps its count."""
        batch = {("nif:A", "A SOCIEDAD SL", entities.SOURCE): 5}
        shrinkage = entities._preserved_recounts([self.SPELLING], batch, {})
        assert (shrinkage.before, shrinkage.survivors) == (5, 5)
        assert shrinkage.after_by_entity == {"nif:A": 5}
        assert entities._slumped_entities(
            shrinkage.before_by_entity, shrinkage.after_by_entity
        ) == []
        # The old spelling is still zeroed: that is per string.
        assert entities._spellings_to_zero([self.SPELLING], batch, {}) == [1]

    def test_a_partial_respelling_keeps_what_remains_and_no_more(self):
        # 5 before; 2 in the old spelling and 1 in a new one after, so it keeps 3.
        batch = {
            ("nif:A", "A SOCIEDAD", entities.SOURCE): 2,
            ("nif:A", "A SOCIEDAD SL", entities.SOURCE): 1,
        }
        shrinkage = entities._preserved_recounts([self.SPELLING], batch, {})
        assert (shrinkage.before, shrinkage.survivors) == (5, 3)
        assert shrinkage.after_by_entity == {"nif:A": 3}

    def test_the_growth_of_one_entity_does_not_hide_the_loss_of_another(self):
        spellings = [
            (1, "nif:A", "A SOCIEDAD", entities.SOURCE, 5),
            (2, "nif:B", "B SOCIEDAD", entities.SOURCE, 5),
        ]
        batch = {
            ("nif:A", "A SOCIEDAD", entities.SOURCE): 50,
            ("nif:B", "B SOCIEDAD", entities.SOURCE): 1,
        }
        shrinkage = entities._preserved_recounts(spellings, batch, {})
        assert (shrinkage.before, shrinkage.survivors) == (10, 6)
        assert shrinkage.after_by_entity == {"nif:A": 5, "nif:B": 1}

    def test_an_entity_slumps_below_the_threshold_and_not_at_it(self):
        before = {"nif:A": 10, "nif:B": 10}
        after = {"nif:A": 7, "nif:B": 8}
        assert entities._slumped_entities(before, after) == ["nif:A"]


class TestDriftBetweenNifAndPersonId:
    """Measured 1:1 over 23,922 NIFs, both ways, with no violation. Drift warns and does
    not abort."""

    def _two_nifs_one_person_id(self, conn):
        base = grants_of(F_UTE)[0]
        twins = [
            base._replace(
                id=base.id + 50_000_000 + i,
                grant_code=f"{base.grant_code}-D{i}",
                beneficiary_nif=nif,
                beneficiary_raw=f"{nif} TEST ENTITY {i}",
                person_id=base.person_id + 50_000_000,
            )
            for i, nif in enumerate(["B00000001", "B00000002"])
        ]
        seed(conn, twins)

    def test_it_warns_and_does_not_abort(self, conn):
        self._two_nifs_one_person_id(conn)
        with pytest.warns(entities.NifPersonIdDrift) as alerts:
            result = entities.project_entities(conn)
        assert result.entities_new == 2
        assert set(_entities(conn)) == {"nif:B00000001", "nif:B00000002"}
        text = " ".join(str(a.message) for a in alerts)
        assert "person_id" in text

    def test_the_owner_of_a_person_id_can_change_without_breaking_uniqueness(
        self, conn
    ):
        """Without the release, the second pass would hit `entities_person_id_unique`."""
        base = grants_of(F_UTE)[0]
        person_id = base.person_id + 60_000_000

        def row(i, nif):
            return base._replace(
                id=base.id + 60_000_000 + i,
                grant_code=f"{base.grant_code}-M{i}",
                beneficiary_nif=nif,
                beneficiary_raw=f"{nif} TEST ENTITY {i}",
                person_id=person_id,
            )

        seed(conn, [row(0, "B00000002")])
        entities.project_entities(conn)
        assert _entities(conn)["nif:B00000002"]["person_id"] == person_id

        seed(conn, [row(1, "B00000001")])
        with pytest.warns(entities.NifPersonIdDrift):
            entities.project_entities(conn)
        rows = _entities(conn)
        assert rows["nif:B00000001"]["person_id"] == person_id
        assert rows["nif:B00000002"]["person_id"] is None

    def test_the_warning_is_a_userwarning(self):
        assert issubclass(entities.NifPersonIdDrift, UserWarning)

    def test_without_drift_there_is_no_warning(self, conn):
        seed(conn, grants_of(F_UTE))
        with warnings.catch_warnings():
            warnings.simplefilter("error", entities.NifPersonIdDrift)
            entities.project_entities(conn)


# --- propiedades estructurales ------------------------------------------------


class TestStructurallyNoNetwork:
    """No public function of the dimension takes an HTTP client. Imports are watched by the
    network scanner tests; calls by `TestNotASingleNetworkCall`."""

    def test_no_public_function_declares_a_client_parameter(self):
        """The exact parameter list of every public function, found by inspection."""
        import inspect

        public_functions = {
            name: function
            for name, function in inspect.getmembers(entities, inspect.isfunction)
            if function.__module__ == entities.__name__ and not name.startswith("_")
        }
        assert public_functions, entities.__name__
        for name, function in sorted(public_functions.items()):
            parameters = list(inspect.signature(function).parameters)
            # The list of `Q` bodies also takes its floor, a `Decimal`.
            expected = (
                ["conn", "minimum"] if name == "unclassified_q_bodies" else ["conn"]
            )
            assert parameters == expected, (name, parameters)
        assert list(inspect.signature(entities_command._main).parameters) == []


class TestTheTransactionIsTheCallers:
    def test_without_a_caller_transaction_it_does_not_project(self, conn):
        conn.autocommit = True
        with pytest.raises(ValueError) as excinfo:
            entities.project_entities(conn)
        assert "autocommit" in str(excinfo.value)

    def test_it_neither_commits_nor_rolls_back_inside(self, conn, monkeypatch):
        seed(conn, grants_of(F_UTE))
        calls: list[str] = []
        monkeypatch.setattr(
            psycopg.Connection,
            "commit",
            lambda self: calls.append("commit"),
        )
        monkeypatch.setattr(
            psycopg.Connection,
            "rollback",
            lambda self: calls.append("rollback"),
        )
        entities.project_entities(conn)
        assert calls == []


class TestIdempotence:
    def test_two_passes_leave_the_same_dimension(self, day_without_nif):
        first_pass = entities.project_entities(day_without_nif)
        entities_1, spellings_1 = _entities(day_without_nif), _spellings(day_without_nif)
        second = entities.project_entities(day_without_nif)
        assert _entities(day_without_nif) == entities_1
        assert _spellings(day_without_nif) == spellings_1
        assert first_pass.entities_new > 0
        assert second.entities_new == 0
        assert first_pass.not_attributed_share == second.not_attributed_share


class TestShareAlwaysCarriesItsDenominator:
    def test_without_denominator_or_population_it_is_not_built(self):
        # Neither has a default.
        with pytest.raises(TypeError):
            entities.Share(numerator=144, population="test_set")
        with pytest.raises(TypeError):
            entities.Share(numerator=144, denominator=2739)

    def test_the_percentage_is_computed_from_both(self):
        share = entities.Share(numerator=144, denominator=2739, population="test_set")
        assert round(share.percentage, 3) == 5.257

    def test_it_accepts_decimals_for_money(self):
        share = entities.Share(
            numerator=Decimal("1"), denominator=Decimal("4"), population="test_set"
        )
        assert share.percentage == 25.0


#: Destructive statements are found by the verb anywhere, comments stripped, so that
#: `-- x\nDELETE` and a `DELETE` inside a `WITH` are both seen.
_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_DESTRUCTIVE_VERB = re.compile(r"\b(DELETE|TRUNCATE|DROP)\b", re.I)
_INSERT_VERB = re.compile(r"\bINSERT\b", re.I)


def _without_comments(statement: str) -> str:
    return _LINE_COMMENT.sub(
        " ", _BLOCK_COMMENT.sub(" ", statement)
    )


def _deletes(statement: str) -> bool:
    return bool(_DESTRUCTIVE_VERB.search(_without_comments(statement)))


class TestCLI:
    """The happy path is a BDD scenario of the dimension without network."""

    def test_an_empty_projection_does_not_leave_the_database_half_done(
        self, conn, monkeypatch
    ):
        grants = grants_of(F_UTE)
        seed(conn, grants)
        conn.commit()
        monkeypatch.setattr(recomputation, "open_for_writing", open_without_lock(conn))
        entities_command._main()
        before = _spellings(conn)

        tombstone(conn, [c.id for c in grants])
        conn.commit()
        with pytest.raises(dimension.EmptyDimension):
            entities_command._main()
        assert _spellings(conn) == before


class TestTheDeferredConstraintIsForcedInPlace:
    """`entities_preferred_name_observed` is deferred because the two tables depend on each
    other, so the failure would arrive at `COMMIT`. The projection brings it forward."""

    def test_an_unobserved_preferred_one_fails_before_the_commit(self, conn):
        conn.execute(
            "INSERT INTO entities "
            "  (nif, person_id, preferred_name, preferred_name_source) "
            "VALUES ('U02560001', 1, 'A NAME NOBODY PUBLISHED', 'bdns')"
        )
        with pytest.raises(psycopg.errors.ForeignKeyViolation) as excinfo:
            entities._force_deferred_constraint(conn)
        assert "entities_preferred_name_observed" in str(excinfo.value)

    def test_afterwards_it_is_deferred_again(self, conn):
        """Left immediate, the caller could no longer write an entity before its spelling,
        which `entity_names_entity_fk` requires."""
        seed(conn, grants_of(F_UTE))
        entities.project_entities(conn)
        conn.execute(
            "INSERT INTO entities "
            "  (nif, person_id, preferred_name, preferred_name_source) "
            "VALUES ('B00000009', 999999, 'B00000009 ANOTHER', 'bdns')"
        )
        conn.execute(
            "INSERT INTO entity_names (entity_key, name_raw, source, occurrences) "
            "VALUES ('nif:B00000009', 'B00000009 ANOTHER', 'bdns', 1)"
        )
        conn.commit()
        assert "nif:B00000009" in _entities(conn)



def _noise(n: int, seed: int = 20260913) -> str:
    """`n` deterministic incompressible characters. PostgreSQL compresses before measuring
    the index tuple, so `'A' * 4000` fits and 4,000 characters of noise do not."""
    generator = random.Random(seed)
    alphabet = string.ascii_uppercase + string.digits
    return "".join(generator.choice(alphabet) for _ in range(n))


def _spelling_of(conn, key: str) -> dict[str, int]:
    return {n: v for (c, n, _f), v in _spellings(conn).items() if c == key}


def _sum_times(conn) -> int:
    return sum(_spellings(conn).values())


def _row(base: Grant, i: int, **fields) -> Grant:
    """A synthetic `Grant` derived from a real one, with a unique `id` and `grant_code`."""
    return base._replace(
        id=base.id + 100_000_000 + i,
        grant_code=f"{base.grant_code}-R{i}",
        **fields,
    )


class TestTheShrinkageWatchesTalliesAndNotStrings:
    """Keeping one live row per spelling keeps every string and destroys the counts: from
    1,925 to 133 for `Q2866001G`."""

    def _one_live_row_per_spelling(self, conn) -> int:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM grants c WHERE valid_to IS NULL AND id <> ("
                "  SELECT min(id) FROM grants o "
                "  WHERE o.valid_to IS NULL AND o.beneficiary_raw = c.beneficiary_raw)"
            )
            return tombstone(conn, [f[0] for f in cur.fetchall()])

    def test_destroying_the_tallies_without_losing_a_spelling_is_refused(self, red_cross):
        entities.project_entities(red_cross)
        before = _spellings(red_cross)
        sum_before = _sum_times(red_cross)
        tombstoned = self._one_live_row_per_spelling(red_cross)
        assert tombstoned > 0

        with pytest.raises(dimension.ShrunkDimension) as excinfo:
            entities.project_entities(red_cross)

        # The message speaks of counts, not of strings.
        message = str(excinfo.value)
        assert "current counts" in message.lower()
        assert str(sum_before) in message
        assert _spellings(red_cross) == before

    def test_the_set_of_spellings_survives_whole_and_is_still_refused(
        self, red_cross
    ):
        """The control that separates the two: no spelling is lost."""
        entities.project_entities(red_cross)
        names_before = {n for _, n, _ in _spellings(red_cross)}
        self._one_live_row_per_spelling(red_cross)
        alive = _current_beneficiaries(red_cross)
        assert alive == names_before
        with pytest.raises(dimension.ShrunkDimension):
            entities.project_entities(red_cross)

    def test_the_projection_publishes_the_preserved_tallies(self, red_cross):
        """A slow bleed below the threshold still shows in this figure."""
        entities.project_entities(red_cross)
        result = entities.project_entities(red_cross)
        share = result.preserved_recounts_share
        assert share.numerator == share.denominator == _sum_times(red_cross)
        assert share.percentage == 100.0
        assert share.population.strip()


class TestASingleEntitySlumpIsNotInvisible:
    """A collapse in one entity is small over the whole table. It warns instead of refusing,
    because 2,068 of the 2,238 entities of one day (92.4%) have a single grant."""

    def _small_entity_that_slumps(self, conn):
        base = grants_of(F_UTE)[0]
        rows = [
            _row(
                base,
                i,
                beneficiary_nif="B55555555",
                beneficiary_raw="B55555555 ENTITY THAT SLUMPS",
                person_id=base.person_id + 55_000_000,
            )
            for i in range(10)
        ]
        seed(conn, rows)
        return rows

    def test_it_is_warned_counted_and_published(self, red_cross):
        rows = self._small_entity_that_slumps(red_cross)
        entities.project_entities(red_cross)
        assert tombstone(red_cross, [f.id for f in rows[:9]]) == 9

        with pytest.warns(entities.SlumpedEntity) as alerts:
            result = entities.project_entities(red_cross)

        assert result.slumped_entities == 1
        worst = result.worst_slump
        assert (worst.numerator, worst.denominator) == (1, 10)
        assert "B55555555" in worst.population
        assert "B55555555" in " ".join(str(a.message) for a in alerts)
        # The warning points at the caller, not at `entities.py`.
        assert alerts[0].filename == __file__

    def test_the_global_guard_could_not_see_it(self, red_cross):
        rows = self._small_entity_that_slumps(red_cross)
        entities.project_entities(red_cross)
        sum_before = _sum_times(red_cross)
        tombstone(red_cross, [f.id for f in rows[:9]])
        result = entities.project_entities(red_cross)
        preserved = result.preserved_recounts_share
        assert preserved.percentage > 80.0
        assert _sum_times(red_cross) == sum_before - 9

    def test_a_healthy_pass_warns_of_no_slump(self, red_cross):
        entities.project_entities(red_cross)
        with warnings.catch_warnings():
            warnings.simplefilter("error", entities.SlumpedEntity)
            result = entities.project_entities(red_cross)
        assert result.slumped_entities == 0


class TestAPromotionAgainstAnOccupiedKey:
    """When `nif:X` already exists, promoting onto it would break the primary key after
    writing, on every later pass."""

    def _two_rows_that_converge(self, conn):
        base = grants_of(F_UTE)[0]
        with_nif = _row(
            base,
            1,
            beneficiary_nif="U02560001",
            beneficiary_raw="U02560001 THE SAME ENTITY",
            person_id=700_000_002,
        )
        without_nif = _row(
            base,
            2,
            beneficiary_nif=None,
            beneficiary_raw="000001045470 THE SAME ENTITY WITHOUT NIF",
            person_id=700_000_001,
        )
        return base, with_nif, without_nif

    def _republish_under_the_person_id_without_nif(
        self, conn, base, with_nif, without_nif
    ):
        """BDNS drops the old row and publishes the NIF under the other person_id."""
        tombstone(conn, [with_nif.id])
        seed(
            conn,
            [
                _row(
                    base,
                    3,
                    beneficiary_nif="U02560001",
                    beneficiary_raw="U02560001 THE SAME ENTITY",
                    person_id=without_nif.person_id,
                )
            ],
        )

    def test_it_does_not_abort_and_the_dimension_stays_recomputable(self, conn):
        _ballast(conn)
        base, with_nif, without_nif = self._two_rows_that_converge(conn)
        seed(conn, [with_nif, without_nif])
        entities.project_entities(conn)
        assert {"nif:U02560001", f"idp:{without_nif.person_id}"} <= set(_entities(conn))

        self._republish_under_the_person_id_without_nif(conn, base, with_nif, without_nif)

        with pytest.warns(entities.NifPersonIdDrift):
            entities.project_entities(conn)

        assert conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR
        assert "nif:U02560001" in _entities(conn)
        # Later passes do not abort either.
        entities.project_entities(conn)
        entities.project_entities(conn)

    def test_no_spelling_is_lost_in_the_collision(self, conn):
        _ballast(conn)
        base, with_nif, without_nif = self._two_rows_that_converge(conn)
        seed(conn, [with_nif, without_nif])
        entities.project_entities(conn)
        before = {n for _, n, _ in _spellings(conn)}
        self._republish_under_the_person_id_without_nif(conn, base, with_nif, without_nif)
        with pytest.warns(entities.NifPersonIdDrift):
            entities.project_entities(conn)
        assert before <= {n for _, n, _ in _spellings(conn)}


class TestNotASingleNetworkCall:
    """psycopg already imports `socket`, so only behaviour can show a call."""

    def test_the_projection_opens_no_connection(self, conn, monkeypatch):
        seed(conn, grants_of(F_UTE))
        attempts: list[str] = []

        def forbidden(name):
            def _(*args, **kwargs):
                attempts.append(f"{name}{args[1:]!r}")
                raise AssertionError(f"the projection tried {name}")

            return _

        monkeypatch.setattr(socket.socket, "connect", forbidden("socket.connect"))
        monkeypatch.setattr(socket.socket, "connect_ex", forbidden("socket.connect_ex"))
        monkeypatch.setattr(
            socket, "create_connection", forbidden("socket.create_connection")
        )
        entities.project_entities(conn)
        assert attempts == []


class TestTheOtherLedgerIsNotTouched:
    """The projection reads only its own `source`, or every BOE spelling would look lost."""

    def _with_a_boe_spelling(self, conn, count: int = 1, occurrences: int = 9) -> None:
        conn.execute(
            "INSERT INTO entity_names (entity_key, name_raw, source, occurrences) "
            "SELECT key, 'U02560001 NAME PUBLISHED IN BOE ' || g, 'boe', %s "
            "FROM entities, generate_series(1, %s) AS g WHERE nif = 'U02560001'",
            (occurrences, count),
        )

    def test_boe_spellings_are_not_zeroed(self, conn):
        seed(conn, grants_of(F_UTE))
        entities.project_entities(conn)
        self._with_a_boe_spelling(conn, count=5)
        before = {t: v for t, v in _spellings(conn).items() if t[2] == "boe"}
        assert len(before) == 5 and set(before.values()) == {9}

        result = entities.project_entities(conn)

        after = {t: v for t, v in _spellings(conn).items() if t[2] == "boe"}
        assert after == before, "the BDNS projection touched the BOE spellings"
        assert result.spellings_retained_at_zero == 0

    def test_a_boe_spelling_does_not_block_the_bdns_projection(self, conn):
        """The BOE counts have to outweigh the BDNS ones: with 9 against the UTE's 180 this
        passed even without the `source` filter."""
        seed(conn, grants_of(F_UTE))
        entities.project_entities(conn)
        own = _sum_times(conn)
        self._with_a_boe_spelling(conn, count=5, occurrences=own)
        entities.project_entities(conn)

    def test_every_spelling_this_projection_writes_is_of_its_ledger(self, conn):
        seed(conn, grants_of(F_UTE))
        entities.project_entities(conn)
        assert {f for _, _, f in _spellings(conn)} == {"bdns"}


class TestASpellingThatDoesNotFitInTheIndex:
    """`entity_names_grain` is a btree and `beneficiary_raw` has no length limit. A row that
    cannot be written is warned about and does not bring down the dimension."""

    def _with_a_long_name(self, conn, name: str):
        base = grants_of(F_UTE)[0]
        row = _row(
            base,
            7,
            beneficiary_nif="B77777777",
            beneficiary_raw=name,
            person_id=base.person_id + 77_000_000,
        )
        cut = _row(
            base,
            8,
            beneficiary_nif="B77777777",
            beneficiary_raw="B77777777 SHORT NAME",
            person_id=base.person_id + 77_000_000,
        )
        seed(conn, [row, cut])
        return row, cut

    def test_an_unretainable_spelling_does_not_bring_down_the_dimension(self, conn):
        seed(conn, grants_of(F_UTE))
        long_grant, cut = self._with_a_long_name(conn, "B77777777 " + _noise(6000))

        with pytest.warns(entities.UnretainableSpelling):
            result = entities.project_entities(conn)

        assert result.unretainable_spellings == 1
        assert conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR
        spellings = _spelling_of(conn, "nif:B77777777")
        assert cut.beneficiary_raw in spellings
        assert long_grant.beneficiary_raw not in spellings
        # The entity exists, so the money of its grants is not lost.
        assert "nif:B77777777" in _entities(conn)

    def test_a_long_but_compressible_spelling_is_retained(self, conn):
        """The database decides, not a byte limit: a static one would drop this spelling."""
        seed(conn, grants_of(F_UTE))
        long_grant, _cuts = self._with_a_long_name(conn, "B77777777 " + "A" * 4000)
        with warnings.catch_warnings():
            warnings.simplefilter("error", entities.UnretainableSpelling)
            result = entities.project_entities(conn)
        assert result.unretainable_spellings == 0
        assert long_grant.beneficiary_raw in _spelling_of(conn, "nif:B77777777")

    def test_an_entity_without_any_retainable_spelling_is_an_ingest_error(self, conn):
        seed(conn, grants_of(F_UTE))
        entities.project_entities(conn)
        before = _spellings(conn)
        base = grants_of(F_UTE)[0]
        seed(
            conn,
            [
                _row(
                    base,
                    9,
                    beneficiary_nif="B99999999",
                    beneficiary_raw="B99999999 " + _noise(6000),
                    person_id=base.person_id + 99_000_000,
                )
            ],
        )
        with pytest.warns(entities.UnretainableSpelling):
            with pytest.raises(entities.EntityWithoutRetainableSpelling) as excinfo:
                entities.project_entities(conn)
        assert "B99999999" in str(excinfo.value)
        # Raised before any write: the transaction stays usable.
        assert conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR
        assert _spellings(conn) == before

    def test_it_is_an_ingest_error(self):
        assert issubclass(entities.EntityWithoutRetainableSpelling, IngestError)

    def test_the_normal_path_sifts_nothing(self, conn):
        """The longest `beneficiary_raw` of the three fixtures is 136 bytes."""
        seed(conn, grants_of(F_DAY_WITHOUT_NIF))
        with warnings.catch_warnings():
            warnings.simplefilter("error", entities.UnretainableSpelling)
            result = entities.project_entities(conn)
        assert result.unretainable_spellings == 0


class TestThePopulationNamesTellTheTruth:
    """The text of each population is pinned literally: a wrong denominator name is still a
    non-empty string."""

    def test_the_records_population_is_not_what_the_api_returned(self):
        assert entities.GRANTS_POPULATION == (
            "current grants of BDNS (grants WHERE valid_to IS NULL), "
            "not records received from the API"
        )

    def test_the_money_population_names_the_authoritative_column(self):
        assert entities.MONEY_POPULATION == (
            "aid_equivalent of the current grants of BDNS "
            "(grants WHERE valid_to IS NULL); aid_equivalent and not face_amount, "
            "which overstates GUARANTEE instruments by up to 16.7x"
        )

    def test_the_entities_population_says_it_is_all_of_them(self):
        assert entities.ENTITIES_POPULATION == (
            "rows of the entity dimension (all sources)"
        )

    def test_the_ute_population_names_its_denominator(self):
        assert entities.ENTITIES_WITH_NIF_POPULATION == (
            "entities of the dimension with a NIF (entities WHERE nif IS NOT NULL)"
        )

    def test_every_share_carries_the_population_of_its_denominator(self, day_without_nif):
        """Each denominator is checked against the population its name says."""
        with day_without_nif.cursor() as cur:
            cur.execute("SELECT count(*) FROM grants WHERE valid_to IS NULL")
            (grants,) = cur.fetchone()
        entities.project_entities(day_without_nif)
        with day_without_nif.cursor() as cur:
            cur.execute("SELECT count(*), count(*) FILTER (WHERE nif IS NOT NULL) FROM entities")
            everything, with_nif = cur.fetchone()

        assert entities.unattributed_share(day_without_nif).denominator == grants
        assert (
            entities.share_of_nif_without_legal_form(day_without_nif).denominator == everything
        )
        assert entities.ute_share(day_without_nif).denominator == with_nif


class TestTheUteShare:
    """`is_ute` reads the shape of the identifier, so it is published as a counted share."""

    def test_the_share_counts_utes_over_entities_with_nif(self, day_without_nif):
        entities.project_entities(day_without_nif)
        share = entities.ute_share(day_without_nif)
        assert share.numerator == load(F_DAY_WITHOUT_NIF)["utes"]
        assert share.numerator > 0
        assert share.denominator == sum(
            1 for e in _entities(day_without_nif).values() if e["nif"] is not None
        )

    def test_a_foreign_identifier_shaped_like_a_cif_enters_the_share(self, conn):
        base = grants_of(F_UTE)[0]
        seed(
            conn,
            [
                _row(
                    base,
                    11,
                    beneficiary_nif="U1234567A",
                    beneficiary_raw="U1234567A SOCIETE ETRANGERE SARL",
                    person_id=base.person_id + 11_000_000,
                )
            ],
        )
        entities.project_entities(conn)
        assert _entities(conn)["nif:U1234567A"]["is_ute"] is True
        assert entities.ute_share(conn).numerator == 1


class TestTheBucketSticksToTheLowestNif:
    """A row without a NIF, whose `person_id` has several, hangs from the first one in code
    point order."""

    def test_the_row_without_nif_hangs_from_the_lowest_nif(self, conn):
        base = grants_of(F_UTE)[0]
        person_id = base.person_id + 33_000_000
        rows = [
            _row(
                base,
                20 + i,
                beneficiary_nif=nif,
                beneficiary_raw=f"{nif} TEST ENTITY",
                person_id=person_id,
            )
            for i, nif in enumerate(["B00000009", "B00000001"])
        ]
        rows.append(
            _row(
                base,
                22,
                beneficiary_nif=None,
                beneficiary_raw="000001045470 THE SAME WITHOUT NIF",
                person_id=person_id,
            )
        )
        seed(conn, rows)
        with pytest.warns(entities.NifPersonIdDrift):
            entities.project_entities(conn)
        assert "000001045470 THE SAME WITHOUT NIF" in _spelling_of(conn, "nif:B00000001")
        assert "000001045470 THE SAME WITHOUT NIF" not in _spelling_of(conn, "nif:B00000009")


class TestWorstSlumpSieveAndPreservedCounts:
    def test_the_worst_slump_tie_is_broken_deterministically(self):
        before = {"nif:B00000002": 10, "nif:B00000001": 10}
        after = {"nif:B00000002": 1, "nif:B00000001": 1}
        first = entities._worst_slump(before, after)
        second = entities._worst_slump(
            {k: before[k] for k in reversed(list(before))},
            {k: after[k] for k in reversed(list(after))},
        )
        assert first == second
        assert "nif:B00000001" in first.population

    def test_without_prior_spellings_the_worst_slump_does_not_fake_a_figure(self):
        share = entities._worst_slump({}, {})
        assert (share.numerator, share.denominator) == (0, 0)
        assert share.percentage is None

    def test_the_normal_path_creates_no_temporary_table(
        self, conn, monkeypatch
    ):
        """A normal population must not pay for the sieve."""
        statements: list[str] = []
        original = psycopg.Cursor.execute

        def spy(cur, query, params=None, **kwargs):
            statements.append(query if isinstance(query, str) else query.as_string(cur))
            return original(cur, query, params, **kwargs)

        monkeypatch.setattr(psycopg.Cursor, "execute", spy)
        seed(conn, grants_of(F_UTE))
        entities.project_entities(conn)
        creations = [s for s in statements if s.lstrip().upper().startswith("CREATE")]
        assert creations == []
        assert statements, "the spy saw nothing, so the assertion above would be empty"

    def test_the_preserved_tallies_drop_when_something_is_lost(self, red_cross):
        entities.project_entities(red_cross)
        with_recount = _sum_times(red_cross)
        with red_cross.cursor() as cur:
            cur.execute(
                "SELECT id FROM grants WHERE valid_to IS NULL LIMIT 100"
            )
            ids = [f[0] for f in cur.fetchall()]
        assert tombstone(red_cross, ids) == 100

        result = entities.project_entities(red_cross)
        share = result.preserved_recounts_share
        assert share.denominator == with_recount
        assert share.numerator == with_recount - 100
        assert share.percentage < 100.0



def _another_connection(conn, container_dsn):
    """A second connection to the same database, to reproduce concurrent writes under
    `READ COMMITTED`."""
    fragments = urlsplit(container_dsn)
    return psycopg.connect(urlunsplit(fragments._replace(path=f"/{conn.info.dbname}")))


class TestANonPositivePersonId:
    """Refused in three places: the CHECK `grants_person_id_positive`, the writability check
    of `versioned_grants`, and here for rows stored before those existed."""

    def test_the_dimension_refuses_it_by_name_and_without_writing(self, conn):
        grants = grants_of(F_UTE)
        seed(conn, grants)
        entities.project_entities(conn)
        before = _entities(conn)
        # The constraint is dropped to fake a row older than it.
        conn.execute(
            "ALTER TABLE grants DROP CONSTRAINT grants_person_id_positive"
        )
        base = grants[0]
        seed(conn, [_row(base, 80, person_id=0)])

        with pytest.raises(entities.NonPositivePersonId) as excinfo:
            entities.project_entities(conn)

        assert "person_id" in str(excinfo.value)
        assert conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR
        assert _entities(conn) == before

    def test_it_is_an_ingest_error(self):
        assert issubclass(entities.NonPositivePersonId, IngestError)

    @pytest.mark.parametrize("value", [0, -1])
    def test_the_l1_schema_also_refuses_it(self, conn, value):
        base = grants_of(F_UTE)[0]
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            seed(conn, [_row(base, 81, person_id=value)])
        assert excinfo.value.diag.constraint_name == "grants_person_id_positive"
        conn.rollback()


class TestNoPersonIdIsClaimedTwice:
    """The invariant itself: no `person_id` is claimed twice in a batch, whatever path
    assigned it."""

    def _resolve(self, aggregate, stored):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return entities._resolve(aggregate, stored)

    @staticmethod
    def _duplicates(resolved) -> list[int]:
        seen: dict[int, list[str]] = {}
        for key, entity in resolved.items():
            if entity.person_id is not None:
                seen.setdefault(entity.person_id, []).append(key)
        return [person_no for person_no, keys in seen.items() if len(keys) > 1]

    @pytest.mark.parametrize(
        "aggregate, stored",
        [
            # (a) crossed drift: B00000001 is republished under P2 while P1 shows
            # up under B00000009.
            (
                [
                    ("B00000001", 2, "B00000001 ONE", 1, Decimal(1)),
                    ("B00000009", 1, "B00000009 NINE", 1, Decimal(1)),
                ],
                {
                    "nif:B00000001": ("B00000001", 1),
                    "idp:2": (None, 2),
                },
            ),
            # (b) one person_id with two NIFs in one batch.
            (
                [
                    ("B00000001", 7, "B00000001 ONE", 1, Decimal(1)),
                    ("B00000002", 7, "B00000002 TWO", 1, Decimal(1)),
                ],
                {},
            ),
            # (c) one NIF with two person_ids in one batch.
            (
                [
                    ("B00000001", 8, "B00000001 ONE", 1, Decimal(1)),
                    ("B00000001", 9, "B00000001 ONE BIS", 1, Decimal(1)),
                ],
                {},
            ),
            # (d) a blocked promotion.
            (
                [
                    ("B00000001", 5, "B00000001 ONE", 1, Decimal(1)),
                    (None, 4, "000001045470 NO NIF", 1, Decimal(1)),
                ],
                {"nif:B00000001": ("B00000001", 4), "idp:4": (None, 4)},
            ),
        ],
    )
    def test_the_invariant_holds(self, aggregate, stored):
        resolved, _promotions = self._resolve(aggregate, stored)
        assert self._duplicates(resolved) == []

    def test_an_idp_entity_never_loses_its_person_id(self):
        """The `person_id` is part of its generated key. No data reaches this today, so it is
        tested as a unit."""
        with_nif = entities._Entity("nif:B00000001", "B00000001")
        with_nif.person_id = 4
        bucket = entities._Entity("idp:4", None)
        bucket.person_id = 4
        resolved = {"idp:4": bucket, "nif:B00000001": with_nif}
        with pytest.warns(entities.NifPersonIdDrift):
            entities._single_owner_per_person_id(resolved)
        assert resolved["idp:4"].person_id == 4
        assert resolved["nif:B00000001"].person_id is None

    def test_cross_drift_does_not_abort_and_stays_recomputable(self, conn):
        _ballast(conn)
        base = grants_of(F_UTE)[0]
        p1, p2 = base.person_id + 81_000_000, base.person_id + 82_000_000
        first = _row(
            base, 90, beneficiary_nif="B00000001",
            beneficiary_raw="B00000001 FIRST", person_id=p1,
        )
        bucket = _row(
            base, 91, beneficiary_nif=None,
            beneficiary_raw="000001045470 THE BUCKET", person_id=p2,
        )
        seed(conn, [first, bucket])
        entities.project_entities(conn)

        tombstone(conn, [first.id, bucket.id])
        seed(
            conn,
            [
                _row(base, 92, beneficiary_nif="B00000001",
                     beneficiary_raw="B00000001 FIRST", person_id=p2),
                _row(base, 93, beneficiary_nif="B00000009",
                     beneficiary_raw="B00000009 NINE", person_id=p1),
            ],
        )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            entities.project_entities(conn)
            assert conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR
            # Nor does the next one.
            entities.project_entities(conn)


class TestTheBreakdownDescribesASingleInstant:
    """The figures over `grants` come from one statement: split across reads under
    `READ COMMITTED`, they could publish a state that never existed."""

    def test_a_concurrent_write_does_not_split_the_breakdown(
        self, conn, container_dsn, monkeypatch
    ):
        seed(conn, grants_of(F_UTE))
        conn.commit()
        another = _another_connection(conn, container_dsn)
        original = entities._l1_aggregate

        def aggregate_and_then_a_write(c):
            rows = original(c)
            # Another connection commits after the projection read its aggregate.
            base = grants_of(F_UTE)[0]
            placeholders = ", ".join(f"%({col})s" for col in COLUMNS)
            with another.cursor() as cur:
                cur.executemany(
                    f"INSERT INTO grants ({', '.join(COLUMNS)}) "
                    f"VALUES ({placeholders})",
                    [
                        {
                            **_row(
                                base, 700 + i, beneficiary_nif=None,
                                beneficiary_raw=f"000001045470 INTRUDER {i}",
                                person_id=base.person_id + 700_000 + i,
                            )._asdict(),
                            "source_url": SOURCE_URL,
                            "parser_version": PARSER_VERSION,
                        }
                        for i in range(40)
                    ],
                )
            another.commit()
            return rows

        monkeypatch.setattr(
            entities, "_l1_aggregate", aggregate_and_then_a_write
        )
        try:
            result = entities.project_entities(conn)
        finally:
            another.close()

        # One state, and a dimension that agrees with its own denominator.
        assert result.current_grants == result.not_attributed_share.denominator
        assert result.not_attributed_share.numerator == 0
        assert sum(_spellings(conn).values()) == result.current_grants

    def test_without_a_race_the_figures_still_add_up(self, day_without_nif):
        """Positive control, on a population with records without a NIF."""
        result = entities.project_entities(day_without_nif)
        assert result.current_grants == result.not_attributed_share.denominator
        assert result.not_attributed_share.numerator > 0
        assert sum(_spellings(day_without_nif).values()) == result.current_grants


class TestTwoProjectionsDoNotOverwriteEachOther:
    """Without a lock two concurrent projections both write, and the last one wins with a
    stale read."""

    def test_the_projection_takes_a_transaction_lock(
        self, conn, container_dsn
    ):
        seed(conn, grants_of(F_UTE))
        entities.project_entities(conn)
        another = _another_connection(conn, container_dsn)
        try:
            with another.cursor() as cur:
                cur.execute(
                    "SELECT pg_try_advisory_xact_lock(%s)",
                    (entities.LOCK_KEY,),
                )
                (is_free,) = cur.fetchone()
            assert is_free is False, "another projection could run at the same time"
        finally:
            another.rollback()
            another.close()

    def test_the_lock_is_released_on_rollback(self, conn, container_dsn):
        seed(conn, grants_of(F_UTE))
        entities.project_entities(conn)
        conn.rollback()
        another = _another_connection(conn, container_dsn)
        try:
            with another.cursor() as cur:
                cur.execute(
                    "SELECT pg_try_advisory_xact_lock(%s)",
                    (entities.LOCK_KEY,),
                )
                (is_free,) = cur.fetchone()
            assert is_free is True
        finally:
            another.rollback()
            another.close()


class TestTheErrorBoundary:
    """A database error while writing arrives as an `IngestError`."""

    def test_a_failure_while_writing_arrives_as_an_ingest_error(
        self, conn, monkeypatch
    ):
        seed(conn, grants_of(F_UTE))
        # The entity is written and its spellings are not.
        monkeypatch.setattr(entities, "_upsert_spellings", lambda conn, ents: None)
        with pytest.raises(entities.InconsistentDimension) as excinfo:
            entities.project_entities(conn)
        assert "entities_preferred_name_observed" in str(excinfo.value)
        assert isinstance(excinfo.value.__cause__, psycopg.errors.ForeignKeyViolation)

    def test_it_is_an_ingest_error(self):
        assert issubclass(entities.InconsistentDimension, IngestError)


class TestTheDimensionCanBeDated:
    """`projected_at` says how old the summary is."""

    def _markers(self, conn) -> set:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT projected_at FROM entities")
            return {f[0] for f in cur.fetchall()}

    def test_all_rows_of_a_pass_share_the_mark(self, day_without_nif):
        entities.project_entities(day_without_nif)
        assert len(self._markers(day_without_nif)) == 1

    def test_the_mark_moves_on_every_recomputation(self, conn):
        seed(conn, grants_of(F_UTE))
        entities.project_entities(conn)
        conn.commit()
        (first,) = self._markers(conn)
        entities.project_entities(conn)
        (second,) = self._markers(conn)
        assert second > first, "the mark has to move even when no value changes"


class TestTheTwoLedgers:
    def test_entities_of_the_other_ledger_do_not_count_as_retained(self, conn):
        """"Retained" looks only at the entities this ledger knew."""
        seed(conn, grants_of(F_UTE))
        entities.project_entities(conn)
        conn.execute(
            "INSERT INTO entities (nif, person_id, preferred_name, "
            "                     preferred_name_source) "
            "VALUES ('B44444444', 444444, 'B44444444 ONLY IN BOE', 'boe')"
        )
        conn.execute(
            "INSERT INTO entity_names (entity_key, name_raw, source, occurrences) "
            "VALUES ('nif:B44444444', 'B44444444 ONLY IN BOE', 'boe', 3)"
        )
        result = entities.project_entities(conn)
        assert result.entities_retained == 0
        assert "nif:B44444444" in _entities(conn)

    def test_both_bdns_ledger_literals_are_the_same(self):
        """Tied here, since importing one from the other would pull ingestion into the
        projection."""
        from boe_agent.db import redacted_pages

        assert entities.SOURCE == redacted_pages.SOURCE_BDNS


class TestLockKeyAndUnrelatedErrors:
    def test_the_lock_key_is_fixed(self):
        """Deployments with different keys would project at once."""
        assert entities.LOCK_KEY == 50_008_0001

    def test_an_error_not_from_the_database_is_not_disguised_as_incoherence(
        self, conn, monkeypatch
    ):
        """A programming bug must not come out naming a constraint that does not exist."""

        def fail(*_args, **_kwargs):
            raise RuntimeError("a bug in the writing stretch")

        seed(conn, grants_of(F_UTE))
        monkeypatch.setattr(entities, "_upsert_spellings", fail)
        with pytest.raises(RuntimeError, match="bug in the writing"):
            entities.project_entities(conn)


# --- entity_kind --------------------------------------------------------------
#
# The two seeded NIFs are synthetic: `B00000077` types as `company` by its prefix,
# `N0085425G` (a foreign entity, no prefix row) as `unclassified`.

_NIF_B = "B00000077"
_NIF_N = "N0085425G"
_ORPHAN_NIF = "B00000099"


def _with_one_b_and_one_n(conn):
    base = grants_of(F_UTE)[0]
    seed(
        conn,
        [
            _row(
                base, 77, beneficiary_nif=_NIF_B,
                beneficiary_raw=f"{_NIF_B} TEST COMPANY SL (SYNTHETIC)",
                person_id=base.person_id + 77_000_000,
                aid_equivalent=Decimal("1000.00"),
            ),
            _row(
                base, 78, beneficiary_nif=_NIF_N,
                beneficiary_raw=f"{_NIF_N} TEST FOREIGN ENTITY (SYNTHETIC)",
                person_id=base.person_id + 78_000_000,
                aid_equivalent=Decimal("250.50"),
            ),
        ],
    )
    return conn


def _kind(conn, nif: str) -> str | None:
    with conn.cursor() as cur:
        cur.execute("SELECT entity_kind FROM entities WHERE nif = %s", (nif,))
        row = cur.fetchone()
    return None if row is None else row[0]


def _independent_money_pair(conn) -> tuple[Decimal, Decimal]:
    """The definition written out by hand: an INNER JOIN."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT coalesce(sum(c.aid_equivalent) FILTER "
            "         (WHERE e.entity_kind = 'unclassified'), 0), "
            "       coalesce(sum(c.aid_equivalent), 0) "
            "  FROM grants c JOIN entities e ON e.nif = c.beneficiary_nif "
            " WHERE c.valid_to IS NULL"
        )
        return cur.fetchone()


class TestEntityKindIsWritten:
    """That the curated list beats the prefix is a BDD scenario."""

    def test_the_b_prefix_is_a_company_and_n_is_unclassified(self, conn):
        _with_one_b_and_one_n(conn)
        entities.project_entities(conn)
        assert _kind(conn, _NIF_B) == "company"
        assert _kind(conn, _NIF_N) == "unclassified"


class TestAMapChangeIsAPassAndNotAReingest:
    """Changing the CSV and projecting again moves the row, without touching `grants`."""

    def test_the_second_pass_moves_the_row(self, red_cross, monkeypatch, tmp_path):
        entities.project_entities(red_cross)
        assert _kind(red_cross, "Q2866001G") == "nonprofit"
        with red_cross.cursor() as cur:
            cur.execute(
                "SELECT count(*), max(version_id), max(ingested_at) "
                "FROM grants WHERE valid_to IS NULL"
            )
            grant_before = cur.fetchone()

        other = tmp_path / "exceptions.csv"
        other.write_text(
            "nif,observed_name,kind,note\n"
            "Q2866001G,CRUZ ROJA ESPAÑOLA,other,test\n",
            encoding="utf-8",
        )
        real = entity_kind_domain.kind_of
        monkeypatch.setattr(
            entities,
            "kind_of",
            lambda nif: entity_kind_domain.load_exceptions(path=other).get(
                nif, real(nif)
            ),
        )
        entities.project_entities(red_cross)

        assert _kind(red_cross, "Q2866001G") == "other"
        with red_cross.cursor() as cur:
            cur.execute(
                "SELECT count(*), max(version_id), max(ingested_at) "
                "FROM grants WHERE valid_to IS NULL"
            )
            assert cur.fetchone() == grant_before


class TestShareOfUnclassified:
    """Both shares carry their population, and the money pair is the one `v_coverage`
    serves."""

    def test_the_entity_share_equals_an_independent_select(self, day_without_nif):
        _with_one_b_and_one_n(day_without_nif)
        result = entities.project_entities(day_without_nif)
        with day_without_nif.cursor() as cur:
            cur.execute(
                "SELECT count(*) FILTER (WHERE entity_kind = 'unclassified'), "
                "       count(*) FROM entities WHERE nif IS NOT NULL"
            )
            expected = cur.fetchone()
            cur.execute("SELECT count(*) FROM entities")
            (everything,) = cur.fetchone()
        share = result.not_classified_share
        assert (share.numerator, share.denominator) == expected
        assert share.numerator >= 1
        # The day has entities without a NIF, so the two populations differ.
        assert share.denominator != everything
        assert share.population == entities.ENTITIES_WITH_NIF_POPULATION
        assert "with a NIF" in share.population
        assert share.population != entities.ENTITIES_POPULATION
        assert entities.unclassified_share(day_without_nif) == share

    def test_the_money_share_equals_an_independent_select(self, day_without_nif):
        _with_one_b_and_one_n(day_without_nif)
        result = entities.project_entities(day_without_nif)
        share = result.unclassified_money_share
        assert (share.numerator, share.denominator) == _independent_money_pair(
            day_without_nif
        )
        assert share.numerator >= Decimal("250.50")
        assert isinstance(share.numerator, Decimal)
        assert share.population == (
            "current aid_equivalent euros with a row in entities"
        )
        assert entities.MONEY_WITH_ENTITY_POPULATION == share.population
        assert "aid_equivalent" in share.population
        assert "face_amount" not in share.population
        assert entities.share_of_unclassified_money(day_without_nif) == share

    def test_both_definitions_agree_with_one_orphan(self, conn):
        """The orphan is seeded after the projection, which types every NIF it sees. Without it
        a `LEFT JOIN` would give the same pair."""
        _with_one_b_and_one_n(conn)
        entities.project_entities(conn)
        base = grants_of(F_UTE)[0]
        seed(
            conn,
            [
                _row(
                    base, 99, beneficiary_nif=_ORPHAN_NIF,
                    beneficiary_raw=f"{_ORPHAN_NIF} TEST ORPHAN (SYNTHETIC)",
                    person_id=base.person_id + 99_000_000,
                    aid_equivalent=Decimal("777.00"),
                )
            ],
        )
        assert _kind(conn, _ORPHAN_NIF) is None
        share = entities.share_of_unclassified_money(conn)
        independent = _independent_money_pair(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT numerator, denominator, population FROM v_coverage "
                "WHERE figure = 'money of beneficiaries without a kind'"
            )
            view_row = cur.fetchone()
        assert (share.numerator, share.denominator) == independent
        assert (view_row[0], view_row[1]) == (share.numerator, share.denominator)
        assert view_row[2] == share.population


class TestTheNoKindSentence:
    """The printed lines carry the population of entities with a NIF."""

    def test_inform_prints_both_lines(self, day_without_nif, capsys):
        _with_one_b_and_one_n(day_without_nif)
        result = entities.project_entities(day_without_nif)
        capsys.readouterr()
        entities_command._inform(result)
        output = capsys.readouterr().out
        share = result.not_classified_share
        prefix = f"  without an entity kind: {share.numerator}/{share.denominator} = "
        lines = [line for line in output.splitlines() if line.startswith(prefix)]
        assert len(lines) == 1, output
        assert lines[0].endswith(f"[{entities.ENTITIES_WITH_NIF_POPULATION}]"), lines
        assert f"[{entities.ENTITIES_POPULATION}]" not in lines[0]
        assert "  money without an entity kind: " in output
        money = result.unclassified_money_share
        assert (
            f"  money without an entity kind: {money.numerator}/{money.denominator} = "
            in output
        )
        # The figure over the wrong population is on no line.
        with day_without_nif.cursor() as cur:
            cur.execute("SELECT count(*) FROM entities")
            (everything,) = cur.fetchone()
        assert f"without an entity kind: {share.numerator}/{everything} = " not in output


# --- untyped Q bodies ---------------------------------------------------------
#
# Three synthetic `Q` NIFs. The first two are on no curated CSV, so they come out
# `unclassified`; `Q2866001G` (Red Cross) is curated and comes out `nonprofit`.

_Q_MILLION = "Q2826004J"
_Q_BELOW = "Q2826005B"
_Q_TYPED = "Q2866001G"


def _with_three_q(conn):
    base = grants_of(F_UTE)[0]

    def q(i, nif, name, face_amount, date_value, person_no):
        return _row(
            base, i, beneficiary_nif=nif,
            beneficiary_raw=f"{nif} {name}",
            person_id=base.person_id + person_no * 1_000_000,
            # Equal to the aid, so `aid_exceeds_face_amount` stays coherent.
            face_amount=Decimal(face_amount),
            aid_equivalent=Decimal(face_amount),
            aid_exceeds_face_amount=False,
            grant_date=date_value,
        )

    seed(
        conn,
        [
            # The exact million in two rows: the sum is what is compared.
            q(201, _Q_MILLION, "TEST TOWN COUNCIL (SYNTHETIC)", "600000.00", date(2025, 3, 20), 201),
            q(202, _Q_MILLION, "TEST TOWN COUNCIL (SYNTHETIC)", "400000.00", date(2025, 2, 5), 201),
            q(203, _Q_BELOW, "TEST CONSORTIUM (SYNTHETIC)", "999999.99", date(2025, 4, 1), 203),
            q(204, _Q_TYPED, "TEST TYPED FOUNDATION (SYNTHETIC)", "2000000.00", date(2025, 5, 1), 204),
        ],
    )
    entities.project_entities(conn)
    assert _kind(conn, _Q_MILLION) == "unclassified"
    assert _kind(conn, _Q_BELOW) == "unclassified"
    assert _kind(conn, _Q_TYPED) != "unclassified"


class TestUnclassifiedQBodies:
    def test_it_lists_the_untyped_q_from_a_million_and_not_the_one_below_nor_the_typed(self, conn):
        _with_three_q(conn)
        assert [body.nif for body in entities.unclassified_q_bodies(conn)] == [_Q_MILLION]
        [body] = entities.unclassified_q_bodies(conn)
        assert body.aid_equivalent == Decimal("1000000.00")
        assert body.since == "2025-02"
        assert body.observed_name == "TEST TOWN COUNCIL (SYNTHETIC)"
        assert not body.observed_name.startswith(_Q_MILLION)
        assert entities.MIN_AID_Q == Decimal("1000000")

    def test_with_a_lower_minimum_both_untyped_come_out_most_money_first(self, conn):
        _with_three_q(conn)
        listing = entities.unclassified_q_bodies(conn, minimum=Decimal("999999.99"))
        assert [body.nif for body in listing] == [_Q_MILLION, _Q_BELOW]
        assert listing[0].aid_equivalent > listing[1].aid_equivalent
