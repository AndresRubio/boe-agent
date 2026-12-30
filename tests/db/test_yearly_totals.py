"""The totals of a fiscal year in L1 and what quarantine withholds (`boe_agent.db.yearly_totals`), on a
real Postgres."""

from datetime import date
from decimal import Decimal

import pytest

from boe_agent.db.yearly_totals import (
    withheld_population_name,
    quarantine_retention,
    l1_totals,
)

from tests.support.grants import F_UTE, grants_of, seed
from tests.support.retention import (
    Q_FETCHED_AT,
    Q_NEW_FETCHED_AT,
    Q_WINDOW,
    quarantine_position,
    quarantine_record,
    l0_record,
    seed_l0,
    seed_observation,
    current_of,
)


@pytest.fixture
def db(migrated_connection):
    return migrated_connection


@pytest.mark.db
class TestL1Totals:
    def test_it_adds_aid_equivalent_and_not_face_amount(self, db):
        """The source's `ayudaETotal` matches the sum of `ayudaEquivalente` in 19 of 19 measured cells, and
        that of the face amount in 17. The fixtures carry both equal, so they are split here by hand."""
        base = grants_of(F_UTE)[0]
        grant = base._replace(
            face_amount=Decimal("999.99"), aid_equivalent=Decimal("100.00")
        )
        seed(db, [grant])
        totals = l1_totals(db, fiscal_year=grant.grant_date.year)
        assert totals.by_nif[grant.beneficiary_nif].aid_equivalent == Decimal(
            "100.00"
        )

    def test_a_tombstone_does_not_add(self, db):
        """Summing closed versions would count one euro twice for each correction."""
        base = grants_of(F_UTE)[0]
        old = base._replace(aid_equivalent=Decimal("1000.00"))
        seed(db, [old])
        with db.cursor() as cur:
            cur.execute("UPDATE grants SET valid_to = now()")
        new = base._replace(aid_equivalent=Decimal("7.00"))
        seed(db, [new])
        totals = l1_totals(db, fiscal_year=base.grant_date.year)
        assert totals.by_nif[base.beneficiary_nif].aid_equivalent == Decimal(
            "7.00"
        )

    def test_the_year_is_that_of_the_grant_date_and_the_edges_go_in(self, db):
        """Both edges, since a wrong `>` or `<=` shows only on 1 January or 31 December."""
        base = grants_of(F_UTE)[0]
        rows = [
            base._replace(
                id=90001,
                grant_code="SYNTH90001",
                grant_date=date(2024, 12, 31),
                aid_equivalent=Decimal("1.00"),
            ),
            base._replace(
                id=90002,
                grant_code="SYNTH90002",
                grant_date=date(2025, 1, 1),
                aid_equivalent=Decimal("2.00"),
            ),
            base._replace(
                id=90003,
                grant_code="SYNTH90003",
                grant_date=date(2025, 12, 31),
                aid_equivalent=Decimal("4.00"),
            ),
            base._replace(
                id=90004,
                grant_code="SYNTH90004",
                grant_date=date(2026, 1, 1),
                aid_equivalent=Decimal("8.00"),
            ),
        ]
        seed(db, rows)
        totals = l1_totals(db, fiscal_year=2025)
        assert totals.by_nif[base.beneficiary_nif].aid_equivalent == Decimal(
            "6.00"
        )

    def test_it_carries_the_person_ids_of_each_nif(self, db):
        base = grants_of(F_UTE)[0]
        seed(db, [base])
        totals = l1_totals(db, fiscal_year=base.grant_date.year)
        assert totals.by_nif[base.beneficiary_nif].person_ids == (base.person_id,)
        assert base.person_id in totals.by_person_id


@pytest.mark.db
class TestRetentionIsReadFromL0ByQuarantineCoordinates:
    """`quarantine` keeps neither NIF nor money, only the coordinates of the L0 record, so the withheld euros
    are a query. The name never leaves it."""

    def test_it_reads_the_nif_and_the_money_of_the_raw_record(self, db):
        seed_l0(
            db,
            [
                l0_record("G11111111 MADE UP ENTITY * ONE", 195.64, 700001),
                l0_record("A22222222 MADE UP ENTITY TWO", 10.0, 700002),
            ],
        )
        quarantine_position(db, position=0)
        retention = quarantine_retention(db, fiscal_year=2025)
        assert retention.rows == 1
        (cell,) = retention.cells
        assert cell.nif == "G11111111"
        assert cell.person_id == 700001
        assert cell.aid_equivalent == Decimal("195.64")
        assert cell.day_window == Q_WINDOW
        assert retention.by_nif == {"G11111111": Decimal("195.64")}

    def test_the_name_does_not_leave_the_query(self, db):
        """The name is read only to take its first token."""
        seed_l0(db, [l0_record("G11111111 NAME THAT MUST NOT COME OUT *", 1.0, 700001)])
        quarantine_position(db, position=0)
        retention = quarantine_retention(db, fiscal_year=2025)
        assert "NAME THAT MUST NOT COME OUT" not in repr(retention)
        assert not any(
            "NAME" in str(v) for cell in retention.cells for v in cell
        )

    def test_an_already_resolved_row_withholds_nothing(self, db):
        """Its record is in L1, so counting it would take the same euro twice."""
        seed_l0(db, [l0_record("G11111111 MADE UP ENTITY", 50.0, 700001)])
        quarantine_position(db, position=0, resolved="2027-01-01T00:00:00+00:00")
        assert quarantine_retention(db, fiscal_year=2025).rows == 0

    def test_the_window_of_another_year_does_not_go_in(self, db):
        """`day_window` is the record's grant date, so it filters even when the record has no readable date."""
        for day_window in ("2024-11-03", "2026-11-03"):
            seed_l0(
                db,
                [l0_record("G11111111 MADE UP ENTITY", 50.0, 700001)],
                day_window=day_window,
            )
            quarantine_position(db, position=0, day_window=day_window)
        # Both edges, or an upper bound that bounds nothing would pass.
        assert quarantine_retention(db, fiscal_year=2025).rows == 0
        assert quarantine_retention(db, fiscal_year=2024).rows == 1
        assert quarantine_retention(db, fiscal_year=2026).rows == 1

    def test_a_record_without_readable_amount_counts_in_the_denominator(self, db):
        """An unreadable amount is not zero euros, so the share publishes it."""
        seed_l0(
            db,
            [
                l0_record("G11111111 MADE UP ENTITY", None, 700001),
                l0_record("A22222222 MADE UP ENTITY", 20.0, 700002),
            ],
        )
        quarantine_position(db, position=0)
        quarantine_position(db, position=1)
        retention = quarantine_retention(db, fiscal_year=2025)
        assert retention.rows == 2
        assert retention.money == Decimal("20.0")
        assert retention.with_readable_amount_share.numerator == 1
        assert retention.with_readable_amount_share.denominator == 2

    @pytest.mark.parametrize("field_name, value", [
        ("convocatoria", "A TITLE WITH A NUL \x00 INSIDE"),
        ("convocatoria", "A TITLE WITH A SURROGATE \ud800 INSIDE"),
        ("importe", float("nan")),
        ("importe", float("-inf")),
    ])
    def test_a_page_that_jsonb_does_not_admit_is_read(self, db, field_name, value):
        """`content` is `text`, so L0 holds pages `::jsonb` refuses. The bad value sits in another record of the
        page, since the cast reads it whole."""
        neighbour = {**l0_record("A22222222 MADE UP ENTITY", 20.0, 700002), field_name: value}
        seed_l0(db, [neighbour, l0_record("G11111111 MADE UP ENTITY", 195.64, 700001)])
        quarantine_position(db, position=0)
        quarantine_position(db, position=1)
        assert quarantine_retention(db, fiscal_year=2025).by_nif == {
            "A22222222": Decimal("20.0"), "G11111111": Decimal("195.64"),
        }

    @pytest.mark.parametrize("aid", [float("nan"), "NaN", "-Infinity", True, "a lot", [1.0]])
    def test_an_aid_that_is_not_a_figure_is_unreadable(self, db, aid):
        """One `NaN` added would turn the whole year into `NaN`."""
        seed_l0(db, [l0_record("G11111111 MADE UP ENTITY", aid, 700001),
                     l0_record("A22222222 MADE UP ENTITY", 20.0, 700002)])
        quarantine_position(db, position=0)
        quarantine_position(db, position=1)
        retention = quarantine_retention(db, fiscal_year=2025)
        assert retention.money == Decimal("20.0")
        assert retention.with_readable_amount_share.numerator == 1
        assert retention.rows == 2

    @pytest.mark.parametrize("person_id", [None, True, 7.5, [700001], "seven"])
    def test_a_person_id_that_is_not_an_integer_is_none(self, db, person_id):
        record = {**l0_record("ENTITY WITHOUT NIF", 20.0, 700001), "idPersona": person_id}
        seed_l0(db, [record])
        quarantine_position(db, position=0)
        (cell,) = quarantine_retention(db, fiscal_year=2025).cells
        assert cell.person_id is None and cell.aid_equivalent == Decimal("20.0")

    def test_two_pages_give_each_its_own(self, db):
        """The same position on two pages is two records."""
        for day_window, nif, aid in (("2025-11-03", "G11111111", 1.0), ("2025-11-04", "A22222222", 2.0)):
            seed_l0(db, [l0_record(f"{nif} MADE UP ENTITY", aid, 700001)], day_window=day_window)
            quarantine_position(db, position=0, day_window=day_window)
        assert quarantine_retention(db, fiscal_year=2025).by_nif == {
            "G11111111": Decimal("1.0"), "A22222222": Decimal("2.0"),
        }

    def test_a_position_outside_its_page_counts_and_is_not_attributed(self, db):
        seed_l0(db, [l0_record("G11111111 MADE UP ENTITY", 1.0, 700001)])
        quarantine_position(db, position=1)
        retention = quarantine_retention(db, fiscal_year=2025)
        (cell,) = retention.cells
        assert (cell.nif, cell.person_id, cell.aid_equivalent) == (None, None, None)

    def test_the_transaction_is_the_callers(self, db):
        with pytest.raises(RuntimeError):
            db.autocommit = True
            try:
                quarantine_retention(db, fiscal_year=2025)
            finally:
                db.autocommit = False


@pytest.mark.db
class TestRetentionCountsEachRecordOnce:
    """Retention is per record, not per row: several open rows withhold once, from the most recent, and a
    record with a current grant withholds nothing, as its euros are already in L1."""

    def test_a_record_with_two_open_rows_withholds_once_the_most_recent(self, db):
        old = l0_record("G11111111 MADE UP ENTITY", 100.0, 700001)
        new = {**old, "ayudaEquivalente": 150.0}
        seed_observation(db, [old], fetched_at=Q_FETCHED_AT)
        seed_observation(db, [new], fetched_at=Q_NEW_FETCHED_AT)
        quarantine_record(db, 0, origin_id=old["id"], fetched_at=Q_FETCHED_AT)
        quarantine_record(db, 0, origin_id=old["id"], fetched_at=Q_NEW_FETCHED_AT)

        retention = quarantine_retention(db, fiscal_year=2025)

        assert retention.rows == 1
        assert retention.money == Decimal("150.0")
        assert retention.by_nif == {"G11111111": Decimal("150.0")}

    def test_a_record_with_a_current_grant_in_its_cell_withholds_nothing(self, db):
        """Same NIF and year. The other record, without a current version, is the control."""
        with_current = l0_record("G11111111 MADE UP ENTITY", 100.0, 700001)
        without_current = l0_record("A22222222 MADE UP ENTITY", 20.0, 700002)
        seed_observation(db, [with_current, without_current], fetched_at=Q_FETCHED_AT)
        quarantine_record(db, 0, origin_id=with_current["id"])
        quarantine_record(db, 1, origin_id=without_current["id"])
        seed(db, [current_of(with_current)])

        retention = quarantine_retention(db, fiscal_year=2025)

        assert retention.rows == 1
        assert retention.by_nif == {"A22222222": Decimal("20.0")}

    def test_a_current_one_with_another_nif_does_not_take_the_record_out(self, db):
        """The source corrected the beneficiary: the record's euros are in no cell of L1."""
        record = l0_record("G11111111 MADE UP ENTITY", 100.0, 700001)
        seed_observation(db, [record], fetched_at=Q_FETCHED_AT)
        quarantine_record(db, 0, origin_id=record["id"])
        seed(db, [current_of(record, beneficiary_nif="B33333333",
                             beneficiary_raw="B33333333 MADE UP ENTITY")])

        assert quarantine_retention(db, fiscal_year=2025).by_nif == {
            "G11111111": Decimal("100.0")
        }

    def test_a_current_one_of_another_year_does_not_take_the_record_out(self, db):
        """Its euros are in that other year's total."""
        record = l0_record("G11111111 MADE UP ENTITY", 100.0, 700001)
        seed_observation(db, [record], fetched_at=Q_FETCHED_AT)
        quarantine_record(db, 0, origin_id=record["id"])
        seed(db, [current_of(record, grant_date=date(2024, 12, 31),
                             registration_date=date(2024, 12, 31))])

        assert quarantine_retention(db, fiscal_year=2025).by_nif == {
            "G11111111": Decimal("100.0")
        }

    def test_without_nif_the_cell_is_the_person_id(self, db):
        """A record without NIF goes by `idPersona`."""
        same = l0_record("MADE UP ENTITY WITHOUT NIF", 30.0, 700003)
        other = l0_record("ANOTHER MADE UP ENTITY WITHOUT NIF", 40.0, 700004)
        seed_observation(db, [same, other], fetched_at=Q_FETCHED_AT)
        quarantine_record(db, 0, origin_id=same["id"])
        quarantine_record(db, 1, origin_id=other["id"])
        seed(db, [
            current_of(same, grant_code="SYNTHETIC-3"),
            current_of(other, grant_code="SYNTHETIC-4", person_id=799999),
        ])

        retention = quarantine_retention(db, fiscal_year=2025)

        assert retention.rows == 1
        assert retention.by_person_id == {700004: Decimal("40.0")}

    def test_a_closed_version_does_not_take_the_record_out(self, db):
        """A tombstone puts no euros in L1."""
        record = l0_record("G11111111 MADE UP ENTITY", 100.0, 700001)
        seed_observation(db, [record], fetched_at=Q_FETCHED_AT)
        quarantine_record(db, 0, origin_id=record["id"])
        seed(db, [grants_of(F_UTE)[0]._replace(id=record["id"])])
        db.execute("UPDATE grants SET valid_to = valid_from WHERE id = %s", (record["id"],))

        assert quarantine_retention(db, fiscal_year=2025).rows == 1

    def test_the_population_says_it_counts_records(self, db):
        population = quarantine_retention(db, fiscal_year=2025).population
        assert population == withheld_population_name(2025)
        assert "the latest of each record" in population
        assert "without those with a current grant in their same cell" in population
