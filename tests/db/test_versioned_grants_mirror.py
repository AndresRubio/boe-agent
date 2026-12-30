"""The Python mirror of the schema of `grants` and `quarantine`: which row is set aside before touching
the database, how a refusal by the database is relabelled, and that both definitions agree with the
catalog."""

from decimal import Decimal

import psycopg
import pytest
from psycopg.types.json import Jsonb

from boe_agent.db import versioned_grants, quarantine
from boe_agent.db.versioned_grants import InconsistentRow, current_rows
from boe_agent.db.quarantine import QUARANTINE_INSERTED, quarantine_pending
from boe_agent.domain import mask
from boe_agent.domain.errors import IngestError
from boe_agent.parsing.grants import (
    INVARIANT_VALUE_OUT_OF_RANGE,
    Grant,
    NaturalPersonInL1,
)

from tests.support.l1_store import (
    FETCHED_AT,
    ORG_WITH_ASTERISK,
    MASKED_PERSON,
    DAY_WINDOW,
    Collector,
    quarantine_record,
    grant_rows,
    save,
    insert_l0_page,
    organisations,
    expected_breakdown,
    version_by_id,
)
from tests.support.catalog import constraints_and_indexes_of
from tests.support.grants import parse_all
from tests.support.sql_spy import SQLSpy


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


@pytest.mark.db
class TestIncoherentRow:
    """Classified constraint violations are wrapped with the row and the constraint. An unclassified one
    stays raw."""

    def test_an_empty_mandatory_string_is_relabelled(self, conn):
        (grant,) = parse_all(organisations(1))
        with pytest.raises(InconsistentRow) as excinfo:
            save(conn, [grant._replace(grant_code="")])
        conn.rollback()

        assert "grants_grant_code_not_empty" in str(excinfo.value)
        assert str(grant.id) in str(excinfo.value)
        assert isinstance(excinfo.value.__cause__, psycopg.errors.CheckViolation)

    def test_it_is_an_ingest_error_but_describes_our_own_bug(self, conn):
        (grant,) = parse_all(organisations(1))
        with pytest.raises(IngestError):
            save(conn, [grant._replace(call_title="")])
        conn.rollback()

    def test_if_the_mirror_stops_matching_the_message_does_not_blame_the_filter(
        self, conn, monkeypatch
    ):
        """Mirror and schema have to be made to disagree on purpose. `boe_agent.domain.mask.MASK_PATTERN` is
        patched because the two mask predicates read it there at call time.

        The message must not say the scope filter failed: nobody knows there where the asterisk was."""
        monkeypatch.setattr(mask, "MASK_PATTERN", "☢")  # the mirror no longer sees '*'
        (grant,) = parse_all(organisations(1))

        with pytest.raises(InconsistentRow) as excinfo:
            save(conn, [grant._replace(beneficiary_raw=ORG_WITH_ASTERISK)])
        conn.rollback()

        message = str(excinfo.value)
        assert not isinstance(excinfo.value, NaturalPersonInL1)
        assert "grants_beneficiary_not_masked" in message
        assert "mirror" in message
        assert "scope filter" not in message

    def test_the_mirrored_constraints_are_classified(self):
        """The only guard on a renamed CHECK: with the old name here `translate` would misdiagnose it."""
        assert (
            versioned_grants.CONSTRAINTS_MIRRORED_IN_PYTHON <= versioned_grants.CONSTRAINTS_OF_THIS_CODE
        )

    def test_a_not_null_violation_propagates_raw(self, conn):
        """It carries no `constraint_name` to classify it by."""
        (grant,) = parse_all(organisations(1))
        with pytest.raises(psycopg.errors.NotNullViolation) as excinfo:
            save(conn, [grant._replace(level1=None)])
        conn.rollback()

        assert not isinstance(excinfo.value, IngestError)
        assert excinfo.value.diag.constraint_name is None

    def test_an_unclassified_constraint_propagates_raw(self, conn):
        """The default direction must be the safe one."""
        conn.execute(
            "ALTER TABLE grants ADD CONSTRAINT grants_test_unclassified "
            "CHECK (face_amount < 1000000)"
        )
        conn.commit()

        (grant,) = parse_all(organisations(1))
        large = grant._replace(
            face_amount=Decimal("2000000"), aid_equivalent=Decimal("2000000")
        )
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            save(conn, [large])
        conn.rollback()

        assert not isinstance(excinfo.value, IngestError)
        assert excinfo.value.diag.constraint_name == "grants_test_unclassified"


@pytest.mark.db
class TestNonLeadingAsteriskIsNotANaturalPerson:
    """An organisation with an asterisk mid name is legitimate. Treated as a natural person it would abort
    its window on every retry."""

    def test_organisation_with_asterisk_midway_does_not_abort_the_window(self, conn):
        grants = parse_all(organisations(4))
        grants[1] = grants[1]._replace(
            beneficiary_raw=ORG_WITH_ASTERISK
        )

        breakdown = save(conn, grants)
        conn.commit()

        assert len(breakdown["rejections"]) == 1
        assert breakdown["new"] == 3
        assert breakdown["tombstones"] == 0
        assert len(current_rows(conn, day_window=DAY_WINDOW)) == 3

    def test_the_rejection_has_invariant_and_detail_without_raw_text(self, conn):
        """`detail` goes to `quarantine.detail`, and the offending text is copied to no layer."""
        (grant,) = parse_all(organisations(1))
        breakdown = save(
            conn, [grant._replace(beneficiary_raw=ORG_WITH_ASTERISK)]
        )
        conn.commit()

        (rejection,) = breakdown["rejections"]
        assert rejection.id == grant.id
        assert rejection.invariant == INVARIANT_VALUE_OUT_OF_RANGE
        assert "*" not in rejection.detail
        assert "STAR" not in rejection.detail
        assert "beneficiary_raw" in rejection.detail

    def test_a_rejection_can_be_quarantined_as_is(self, conn):
        """If `detail` did not fit that table, the record would end up nowhere."""
        insert_l0_page(conn)
        (grant,) = parse_all(organisations(1))
        breakdown = save(
            conn, [grant._replace(beneficiary_raw=ORG_WITH_ASTERISK)]
        )
        (rejection,) = breakdown["rejections"]

        assert quarantine_record(
            conn,
            origin_id=rejection.id,
            invariant=rejection.invariant,
            detail=rejection.detail,
        ) == QUARANTINE_INSERTED
        conn.commit()

        (row,) = quarantine_pending(conn, day_window=DAY_WINDOW)
        assert row.origin_id == grant.id
        assert row.invariant == INVARIANT_VALUE_OUT_OF_RANGE

    def test_a_rejection_does_not_bury_the_existing_version(self, conn):
        """Without leaving rejections out of the tombstone step the good version would be closed."""
        records = organisations(3)
        save(conn, parse_all(records))
        conn.commit()
        before = version_by_id(conn)

        renamed = parse_all(organisations(3))
        renamed[0] = renamed[0]._replace(beneficiary_raw=ORG_WITH_ASTERISK)
        breakdown = save(conn, renamed)
        conn.commit()

        assert len(breakdown["rejections"]) == 1
        assert breakdown["tombstones"] == 0
        assert version_by_id(conn) == before
        assert len(current_rows(conn, day_window=DAY_WINDOW)) == 3

    def test_a_wholly_rejected_batch_is_not_empty_and_tombstones_nothing(self, conn):
        """Nothing writable is not `EmptyBatch`: the source still publishes those ids."""
        records = organisations(2)
        save(conn, parse_all(records))
        conn.commit()
        before = version_by_id(conn)

        all_dirty = [
            c._replace(beneficiary_raw=ORG_WITH_ASTERISK)
            for c in parse_all(organisations(2))
        ]
        breakdown = save(conn, all_dirty)
        conn.commit()

        assert len(breakdown["rejections"]) == 2
        assert breakdown["tombstones"] == 0
        assert breakdown["new"] == 0
        assert version_by_id(conn) == before

    def test_a_beneficiary_masked_at_the_start_is_a_natural_person(self, conn):
        """It is raised and never quarantined."""
        (grant,) = parse_all(organisations(1))
        with pytest.raises(NaturalPersonInL1) as excinfo:
            save(conn, [grant._replace(beneficiary_raw=MASKED_PERSON)])
        conn.commit()  # no rollback: the guard raises before touching the database

        assert not isinstance(excinfo.value, InconsistentRow)
        assert excinfo.value.__cause__ is None
        assert grant_rows(conn) == []
        assert quarantine_pending(conn) == []

    @pytest.mark.parametrize(
        "changes",
        [
            # The mirror does `strip()` before looking at the first position, as `bdns.is_natural_person` does.
            pytest.param({"beneficiary_raw": " " + MASKED_PERSON}, id="after a space"),
            pytest.param({"beneficiary_nif": "***7919**"}, id="nif"),
        ],
    )
    def test_a_leading_mask_is_still_a_natural_person(self, conn, changes):
        (grant,) = parse_all(organisations(1))
        with pytest.raises(NaturalPersonInL1):
            save(conn, [grant._replace(**changes)])
        conn.commit()

    def test_an_asterisk_in_a_column_without_check_is_written(self, conn):
        """The mirror must not be stricter than the schema."""
        (grant,) = parse_all(organisations(1))
        breakdown = save(
            conn, [grant._replace(call_title="PLAN * STAR 2026")]
        )
        conn.commit()

        assert breakdown == expected_breakdown(new=1)
        assert current_rows(conn, day_window=DAY_WINDOW)[0]["call_title"] == (
            "PLAN * STAR 2026"
        )

    def test_a_nul_in_a_text_field_is_a_rejection_not_a_dataerror(self, conn):
        """`json.loads` accepts a NUL and L0 carries it, but Postgres would raise a `DataError` mid run."""
        grants = parse_all(organisations(3))
        grants[1] = grants[1]._replace(call_title="ABC\x00DEF")

        breakdown = save(conn, grants)
        conn.commit()

        assert len(breakdown["rejections"]) == 1
        assert breakdown["rejections"][0].invariant == INVARIANT_VALUE_OUT_OF_RANGE
        assert "NUL" in breakdown["rejections"][0].detail
        assert breakdown["new"] == 2


@pytest.mark.db
class TestIntegersThatDoNotFitTheirColumn:
    """Python integers have no size, so the parser lets through values Postgres refuses."""

    def test_an_id_that_does_not_fit_in_bigint_is_a_rejection(self, conn):
        (grant,) = parse_all(organisations(1))
        breakdown = save(conn, [grant._replace(id=2**63)])
        conn.commit()

        assert len(breakdown["rejections"]) == 1
        assert breakdown["rejections"][0].invariant == INVARIANT_VALUE_OUT_OF_RANGE
        assert "does not fit its column" in breakdown["rejections"][0].detail
        assert grant_rows(conn) == []

    @pytest.mark.parametrize(
        ("field_name", "value"),
        [("person_id", 2**63), ("call_id", 2**63), ("instrument", 2**31)],
    )
    def test_each_column_has_the_range_of_its_type(self, conn, field_name, value):
        """`instrument` is `integer`, not `bigint`."""
        (grant,) = parse_all(organisations(1))
        breakdown = save(conn, [grant._replace(**{field_name: value})])
        conn.commit()
        assert len(breakdown["rejections"]) == 1

    def test_the_exact_bigint_limit_is_accepted(self, conn):
        (grant,) = parse_all(organisations(1))
        breakdown = save(conn, [grant._replace(person_id=2**63 - 1)])
        conn.commit()

        assert breakdown == expected_breakdown(new=1)
        assert current_rows(conn, day_window=DAY_WINDOW)[0]["person_id"] == 2**63 - 1


@pytest.mark.db
class TestLeadingMaskWinsOverTheRest:
    """A leading mask wins over any other fault, or a natural person would get a row in `quarantine`."""

    @pytest.mark.parametrize(
        "changes",
        [
            pytest.param({"beneficiary_raw": MASKED_PERSON + "\x00"}, id="nul in the same field"),
            # `grant_code` comes earlier in `Grant._fields`, so a loop by field would meet the NUL first.
            pytest.param({"grant_code": "A\x00B", "beneficiary_raw": MASKED_PERSON}, id="nul in an earlier field"),
            pytest.param({"beneficiary_nif": "***7919**", "call_title": "A\x00B"}, id="mask in the nif"),
            pytest.param({"person_id": 2**63, "beneficiary_raw": MASKED_PERSON}, id="overflowed integer"),
        ],
    )
    def test_a_leading_mask_wins(self, conn, changes):
        (grant,) = parse_all(organisations(1))
        with pytest.raises(NaturalPersonInL1):
            save(conn, [grant._replace(**changes)])
        conn.commit()
        assert quarantine_pending(conn) == []


@pytest.mark.db
class TestTheFallback:
    """The mirror lists known bad values, so a fallback turns any other `DataError` into a rejection, row by
    row. The value here is real: the mirror does not look at `Decimal`."""

    HUGE = Decimal("1E+200000")

    def _with_huge_amount(self, grant: Grant) -> Grant:
        # Both columns get the same value, so that `grants_flag_coherent` does not fire first.
        return grant._replace(
            face_amount=self.HUGE,
            aid_equivalent=self.HUGE,
            aid_exceeds_face_amount=False,
        )

    def test_a_value_the_mirror_misses_is_quarantined_instead_of_crashing(
        self, conn
    ):
        """The first assert is the premise: the mirror takes the row as writable."""
        (grant,) = parse_all(organisations(1))
        # The premise: the mirror takes it as writable.
        assert versioned_grants._check_writable(self._with_huge_amount(grant)) is None

        collector = Collector()
        breakdown = save(
            conn, [self._with_huge_amount(grant)], quarantine_record=collector
        )
        conn.commit()

        assert len(breakdown["rejections"]) == 1
        assert len(collector.received) == 1
        assert breakdown["new"] == 0
        assert "NumericValueOutOfRange" in breakdown["rejections"][0].detail
        assert "No check in this module foresaw it" in breakdown["rejections"][0].detail
        assert grant_rows(conn) == []

    def test_the_rest_of_the_batch_is_written(self, conn):
        grants = parse_all(organisations(4))
        grants[2] = self._with_huge_amount(grants[2])

        breakdown = save(conn, grants)
        conn.commit()

        assert breakdown["new"] == 3
        assert len(breakdown["rejections"]) == 1
        assert len(current_rows(conn, day_window=DAY_WINDOW)) == 3

    def test_a_correction_set_aside_by_the_fallback_keeps_the_old_version(
        self, conn
    ):
        """The closure is inside the savepoint too, or the record would vanish from `current_rows`."""
        records = organisations(3)
        save(conn, parse_all(records))
        conn.commit()
        before = version_by_id(conn)

        # The raw record must differ too, or the row would be `unchanged` and nothing would be inserted.
        records = organisations(3)
        records[1]["importe"] = 99.0
        records[1]["ayudaEquivalente"] = 99.0
        second = parse_all(records)
        second[1] = self._with_huge_amount(second[1])
        breakdown = save(conn, second)
        conn.commit()

        assert len(breakdown["rejections"]) == 1
        assert breakdown["corrected"] == 0
        assert breakdown["unchanged"] == 2
        assert breakdown["tombstones"] == 0
        assert version_by_id(conn) == before
        assert len(grant_rows(conn)) == 3

    def test_each_survivor_of_the_fallback_counts_with_its_state(self, conn):
        """Two states among the survivors, so a fixed `STATE_NEW` in the slow path would show."""
        records = organisations(3)
        save(conn, parse_all(records))
        conn.commit()

        # Both touched rows need a different raw record, or they would come out `unchanged`.
        records = organisations(3)
        for i in (0, 2):
            records[i]["importe"] = 77.0
            records[i]["ayudaEquivalente"] = 77.0
        second = parse_all(records)
        second[2] = self._with_huge_amount(second[2])

        breakdown = save(conn, second)
        conn.commit()

        assert len(breakdown["rejections"]) == 1
        assert breakdown["corrected"] == 1
        assert breakdown["unchanged"] == 1
        assert breakdown["new"] == 0
        assert breakdown["tombstones"] == 0

    def test_the_fast_path_does_not_reinsert_row_by_row(self, conn, monkeypatch):
        """Always inserting row by row would pass every other test."""
        spy = SQLSpy(monkeypatch)
        save(conn, parse_all(organisations(5)))
        conn.commit()

        assert len(spy.of_type("INSERT")) == 1  # a single executemany
        assert spy.of_type("ROLLBACK") == []


@pytest.mark.db
class TestMirrorMatchesTheSchema:
    """The Python predicate and the database agree value by value on the four mirrored columns.

    A refusal is a `CheckViolation` (mask) or a `DataError` (NUL). The violation must carry the mask CHECK
    of that column, since `translate` diagnoses by name."""

    #: The CHECK that has to refuse the asterisk in each mirrored column.
    MASK_CHECK = {
        ("grants", "beneficiary_raw"): "grants_beneficiary_not_masked",
        ("grants", "beneficiary_nif"): "grants_beneficiary_nif_not_masked",
        ("quarantine", "detail"): "quarantine_detail_not_masked",
        ("quarantine", "partial"): "quarantine_partial_not_masked",
    }

    VALUES = [
        "J44511038 SOME ORGANISATION SL",
        ORG_WITH_ASTERISK,
        MASKED_PERSON,
        " " + MASKED_PERSON,
        "7919***** ORGANISATION",
        "ENDS WITH AN ASTERISK *",
        "* STARTS WITH AN ASTERISK",
        # A mask shaped like a NIF, without spaces, and an asterisk inside a word.
        "***7919**",
        "ORG A*B SL",
        "A NUL IN THE MIDDLE \x00 AND MORE TEXT",
        "\x00STARTS WITH A NUL",
    ]

    def _rejects_grant(self, conn, column_name: str, value: str) -> bool:
        row = {
            "id": 1,
            "grant_code": "C",
            "grant_date": "2026-09-03",
            "registration_date": "2026-09-03",
            "beneficiary_raw": "B",
            "person_id": 1,
            "face_amount": 0,
            "aid_equivalent": 0,
            "aid_exceeds_face_amount": False,
            "instrument": 1,
            "instrument_raw": "i",
            "call_id": 1,
            "call_number": "n",
            "call_title": "c",
            "level1": "N1",
            "has_project": False,
            "content_hash": "a" * 64,
            "row_hash": "b" * 64,
            "source_url": "u",
            "parser_version": "p",
        }
        row[column_name] = value
        markers = ", ".join(f"%({c})s" for c in row)
        try:
            conn.execute(
                f"INSERT INTO grants ({', '.join(row)}) VALUES ({markers})", row
            )
        except psycopg.errors.CheckViolation as exc:
            conn.rollback()
            assert exc.diag.constraint_name == self.MASK_CHECK[("grants", column_name)]
            return True
        except psycopg.errors.DataError:
            conn.rollback()
            return True
        conn.rollback()
        return False

    def _rejects_quarantine(self, conn, column_name: str, value) -> bool:
        insert_l0_page(conn)
        row = {
            "source": "bdns",
            "endpoint": "concesiones/busqueda",
            "day_window": DAY_WINDOW,
            "page_size": 200,
            "page": 0,
            "fetched_at": FETCHED_AT,
            "position": 0,
            "origin_id": 1,
            "invariant": "unknown_instrument",
            "detail": "d",
            "partial": None,
            "parser_version": "p",
        }
        row[column_name] = value
        markers = ", ".join(f"%({c})s" for c in row)
        try:
            conn.execute(
                f"INSERT INTO quarantine ({', '.join(row)}) VALUES ({markers})", row
            )
        except psycopg.errors.CheckViolation as exc:
            conn.rollback()
            assert exc.diag.constraint_name == self.MASK_CHECK[("quarantine", column_name)]
            return True
        except psycopg.errors.DataError:
            conn.rollback()
            return True
        conn.rollback()
        return False

    @pytest.mark.parametrize("value", VALUES)
    @pytest.mark.parametrize("column_name", ["beneficiary_raw", "beneficiary_nif"])
    def test_grants_the_mirror_and_the_database_say_the_same(self, conn, column_name, value):
        assert versioned_grants.dirty_text(value) == self._rejects_grant(conn, column_name, value)

    @pytest.mark.parametrize("value", VALUES)
    def test_quarantine_detail_the_mirror_and_the_database_say_the_same(self, conn, value):
        assert versioned_grants.dirty_text(value) == self._rejects_quarantine(
            conn, "detail", value
        )

    @pytest.mark.parametrize("value", VALUES)
    def test_partial_quarantine_the_mirror_and_the_database_say_the_same(self, conn, value):
        """`json.dumps` escapes a NUL, so a predicate over the dumped string would call it clean."""
        partial = {"instrumento": value}
        assert versioned_grants.dirty_text(partial) == self._rejects_quarantine(
            conn, "partial", Jsonb(partial)
        )

    @pytest.mark.parametrize("value", VALUES)
    def test_the_mirror_separates_natural_person_from_rejection(self, conn, value):
        """Of the refused values, natural persons are those starting with an asterisk after `strip()`."""
        (grant,) = parse_all(organisations(1))
        row = grant._replace(beneficiary_raw=value)

        if value.strip().startswith("*"):
            with pytest.raises(NaturalPersonInL1):
                versioned_grants._check_writable(row)
            return

        rejection = versioned_grants._check_writable(row)
        if versioned_grants.dirty_text(value):
            assert rejection is not None
            assert rejection.invariant == INVARIANT_VALUE_OUT_OF_RANGE
        else:
            assert rejection is None


@pytest.mark.db
class TestIntegerRangeCompleteness:
    """`_INTEGER_RANGES` covers exactly the integer columns of the catalog, each with its type's width.
    Identity and generated columns are left out: Postgres writes them."""

    #: The width of each integer type of PostgreSQL. No column is `int2` today.
    _WIDTHS = {
        "int2": (-(2**15), 2**15 - 1),
        "int4": (-(2**31), 2**31 - 1),
        "int8": (-(2**63), 2**63 - 1),
    }

    #: The ranges both stores declare, by `(table_name, column_name)`.
    DECLARED = {
        (table_name, column_name): date_range
        for table_name, ranges in (
            (versioned_grants.TABLE_NAME, versioned_grants._INTEGER_RANGES),
            (quarantine.QUARANTINE, quarantine._INTEGER_RANGES),
        )
        for column_name, date_range in ranges.items()
    }

    def _integer_columns(self, conn) -> dict[tuple[str, str], str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT cl.relname, a.attname, t.typname "
                "FROM pg_attribute a "
                "JOIN pg_class cl ON cl.oid = a.attrelid "
                "JOIN pg_type t ON t.oid = a.atttypid "
                "WHERE cl.relname = ANY(%s) "
                "AND a.attnum > 0 AND NOT a.attisdropped "
                "AND t.typname = ANY(%s) "
                # Postgres writes identity and generated columns, never this module.
                "AND a.attidentity = '' AND a.attgenerated = ''",
                (["grants", "quarantine"], list(self._WIDTHS)),
            )
            return {(table_name, column_name): kind for table_name, column_name, kind in cur.fetchall()}

    def test_integer_ranges_cover_exactly_the_integer_columns(self, conn):
        catalog = self._integer_columns(conn)

        assert set(self.DECLARED) == set(catalog), (
            "integer columns without a declared range: "
            f"{sorted(set(catalog) - set(self.DECLARED))}; "
            "declared ranges that are no longer integer columns: "
            f"{sorted(set(self.DECLARED) - set(catalog))}"
        )

    def test_each_range_matches_the_width_of_its_type(self, conn):
        for key, kind in self._integer_columns(conn).items():
            assert self.DECLARED[key] == self._WIDTHS[kind], (key, kind)


@pytest.mark.db
class TestClassificationCompleteness:
    """Every constraint and unique index of both tables is classified. `NOT NULL` has no constraint name,
    so it is left to the schema tests."""

    def test_every_constraint_of_both_tables_is_classified(self, conn):
        catalog = constraints_and_indexes_of(
            conn, "grants"
        ) | constraints_and_indexes_of(conn, "quarantine")

        classified = (
            versioned_grants.SOURCE_CONSTRAINTS
            | versioned_grants.CONSTRAINTS_OF_THIS_CODE
            | versioned_grants.NON_CONSTRAINING_INDEXES
        )

        assert catalog - classified == set()
        assert classified - catalog == set()

    def test_the_three_sets_are_disjoint(self):
        # A non unique index cannot be violated, hence its own set.
        assert (
            versioned_grants.SOURCE_CONSTRAINTS & versioned_grants.CONSTRAINTS_OF_THIS_CODE == frozenset()
        )
        assert (
            versioned_grants.SOURCE_CONSTRAINTS & versioned_grants.NON_CONSTRAINING_INDEXES == frozenset()
        )
        assert (
            versioned_grants.CONSTRAINTS_OF_THIS_CODE & versioned_grants.NON_CONSTRAINING_INDEXES == frozenset()
        )


@pytest.mark.db
class TestNonPositivePersonIdIsQuarantined:
    """The mirror of `grants_person_id_positive`: without it one row would abort its whole window."""

    @pytest.mark.parametrize("value", [0, -1])
    def test_it_is_not_written_and_comes_back_as_a_rejection(self, conn, value):
        (grant,) = parse_all(organisations(1))
        collector = Collector()
        breakdown = save(
            conn, [grant._replace(person_id=value)], quarantine_record=collector
        )

        assert breakdown["new"] == 0
        assert grant_rows(conn) == []
        (rejection,) = collector.received
        assert rejection.id == grant.id
        assert "person_id" in rejection.detail
        assert str(value) in rejection.detail

    def test_a_window_with_one_bad_row_writes_the_others(self, conn):
        """The fault belongs to the row, not to the window."""
        grants = parse_all(organisations(5))
        bad = [grants[0]._replace(person_id=0), *grants[1:]]
        collector = Collector()
        breakdown = save(conn, bad, quarantine_record=collector)

        assert breakdown["new"] == 4
        assert len(collector.received) == 1
        assert len(grant_rows(conn)) == 4
