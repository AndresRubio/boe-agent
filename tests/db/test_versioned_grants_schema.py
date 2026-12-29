"""The schema of `grants`: each CHECK and index refuses what it is there to refuse, by name.

The INSERTs are raw so that the column enforces the guard and no Python `if` can stand in. Completeness
against the catalog lives in `test_versioned_grants_mirror.py`, except `NOT NULL`, which is here."""

import re
from datetime import date, datetime, timedelta, timezone

import psycopg
import pytest

from tests.support.catalog import not_null_columns_of


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


#: A valid row. Each test changes only what it wants to break, so the constraint under test is the one
#: that fires. Its amounts are whole: cents are covered through the real write path.
VALID_GRANT = {
    "id": 1,
    "grant_code": "COD-0001",
    "grant_date": date(2026, 9, 3),
    "registration_date": date(2026, 9, 3),
    "beneficiary_nif": "J44511038",
    "beneficiary_raw": "J44511038 AGROGANADERIA BELLES Y BELLES SCP",
    "person_id": 555,
    "face_amount": 1000,
    "aid_equivalent": 1000,
    "aid_exceeds_face_amount": False,
    "instrument": 1,
    "instrument_raw": "grant and cash handover without consideration",
    "call_id": 42,
    "call_number": "CONV-42",
    "call_title": "Test call",
    "co_official_description": None,
    "level1": "TEST MINISTRY",
    "level2": None,
    "level3": None,
    "invente_code": None,
    "url_br": None,
    "has_project": False,
    "content_hash": "a" * 64,
    "row_hash": "b" * 64,
    "valid_to": None,
    "source_url": "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda",
    "parser_version": "l1-grants-v1",
}


def _insert_grant(conn, **overrides) -> None:
    row = {**VALID_GRANT, **overrides}
    columns = list(row.keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    conn.execute(
        f"INSERT INTO grants ({', '.join(columns)}) VALUES ({placeholders})",
        row,
    )


def _count_grants(conn, id_: int) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM grants WHERE id = %s", (id_,))
        (n,) = cur.fetchone()
    return n


@pytest.mark.db
class TestGrantHashes:
    """Each of the two hash columns needs its own guard."""

    @pytest.mark.parametrize(
        ("column_name", "value", "constraint_name"),
        [
            pytest.param("content_hash", "not-a-sha256-hash", "grants_hash_is_sha256_hex",
                         id="content_hash not hexadecimal"),
            pytest.param("content_hash", "a" * 63, "grants_hash_is_sha256_hex",
                         id="content_hash too short"),
            pytest.param("row_hash", "nor-is-this-hex", "grants_row_hash_is_sha256_hex",
                         id="row_hash not hexadecimal"),
        ],
    )
    def test_a_hash_that_is_not_sha256_hex_is_refused(self, conn, column_name, value, constraint_name):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_grant(conn, **{column_name: value})
        assert excinfo.value.diag.constraint_name == constraint_name
        conn.rollback()

    def test_two_valid_sha256_hex_hashes_are_accepted(self, conn):
        _insert_grant(conn)
        conn.commit()
        assert _count_grants(conn, 1) == 1


@pytest.mark.db
class TestGrantCoherentValidity:
    """A version cannot end before it starts."""

    def test_valid_to_before_valid_from_is_refused(self, conn):
        start = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
        end_at = datetime(2026, 9, 3, 10, 0, tzinfo=timezone.utc)
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_grant(conn, valid_from=start, valid_to=end_at)
        assert excinfo.value.diag.constraint_name == "grants_validity_coherent"
        conn.rollback()

    def test_valid_to_equal_to_valid_from_is_accepted(self, conn):
        instant = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
        _insert_grant(conn, valid_from=instant, valid_to=instant)
        conn.commit()
        assert _count_grants(conn, 1) == 1


@pytest.mark.db
class TestGrantNonNegativeAmounts:
    """Zero is legitimate."""

    @pytest.mark.parametrize(
        "amounts",
        [
            # Only the face amount is bad, and the flag is true so that `grants_flag_coherent`, which PostgreSQL
            # checks first by name, passes.
            pytest.param(
                {"face_amount": -1, "aid_equivalent": 1000, "aid_exceeds_face_amount": True},
                id="face_amount",
            ),
            pytest.param({"aid_equivalent": -1}, id="aid_equivalent"),
        ],
    )
    def test_a_negative_amount_is_refused(self, conn, amounts):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_grant(conn, **amounts)
        assert excinfo.value.diag.constraint_name == "grants_amounts_not_negative"
        conn.rollback()

    def test_zero_amounts_are_accepted(self, conn):
        _insert_grant(conn, face_amount=0, aid_equivalent=0)
        conn.commit()
        assert _count_grants(conn, 1) == 1


@pytest.mark.db
class TestGrantFiniteAmounts:
    """`numeric` accepts `NaN` and `Infinity`, which compare above any number, so a bare `>= 0` lets them
    poison every `sum(aid_equivalent)`."""

    @pytest.mark.parametrize(
        ("face_amount", "aid_equivalent", "flag"),
        [
            # One bad column per case, or removing half of the CHECK would leave the test green.
            pytest.param("NaN", 1000, False, id="face amount NaN"),
            pytest.param("Infinity", 1000, False, id="face amount infinite"),
            pytest.param(1000, "Infinity", True, id="aid infinite"),
            pytest.param(1000, "NaN", True, id="aid NaN"),
            pytest.param("-Infinity", "-Infinity", False, id="both minus infinity"),
        ],
    )
    def test_a_non_finite_amount_is_refused(self, conn, face_amount, aid_equivalent, flag):
        """The flag matches what `numeric` gives for aid > face amount, or `grants_flag_coherent`, which
        PostgreSQL checks first by name, would fire instead."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_grant(
                conn,
                face_amount=face_amount,
                aid_equivalent=aid_equivalent,
                aid_exceeds_face_amount=flag,
            )
        assert excinfo.value.diag.constraint_name == "grants_amounts_not_negative"
        conn.rollback()


@pytest.mark.db
class TestGrantCoherentFlag:
    """The flag is a function of the two amount columns, or a published rate could contradict its own rows."""

    @pytest.mark.parametrize(
        ("aid_equivalent", "flag"),
        [
            pytest.param(200, False, id="false and the aid exceeds"),
            pytest.param(100, True, id="true and the aid does not exceed"),
        ],
    )
    def test_a_flag_that_contradicts_the_amounts_is_refused(
        self, conn, aid_equivalent, flag
    ):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_grant(
                conn,
                face_amount=100,
                aid_equivalent=aid_equivalent,
                aid_exceeds_face_amount=flag,
            )
        assert excinfo.value.diag.constraint_name == "grants_flag_coherent"
        conn.rollback()

    def test_true_flag_when_aid_exceeds_face_amount_is_accepted(self, conn):
        _insert_grant(
            conn, face_amount=100, aid_equivalent=200, aid_exceeds_face_amount=True
        )
        conn.commit()
        assert _count_grants(conn, 1) == 1


@pytest.mark.db
class TestGrantNonEmptyStrings:
    """An empty string is not a value: a missing field goes to quarantine. `''` in a nullable column
    would also be a second spelling of absent.

    `grant_code` is covered through the write path by the mirror tests.
    """

    @pytest.mark.parametrize(
        "column_name, constraint_name",
        [
            ("beneficiary_raw", "grants_beneficiary_not_empty"),
            ("beneficiary_nif", "grants_beneficiary_nif_not_empty"),
            ("instrument_raw", "grants_instrument_raw_not_empty"),
            ("call_number", "grants_call_number_not_empty"),
            ("call_title", "grants_call_not_empty"),
            ("level1", "grants_level1_not_empty"),
            ("level2", "grants_level2_not_empty"),
            ("level3", "grants_level3_not_empty"),
            ("source_url", "grants_source_url_not_empty"),
            ("parser_version", "grants_parser_version_not_empty"),
        ],
    )
    def test_an_empty_string_is_refused(self, conn, column_name, constraint_name):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_grant(conn, **{column_name: ""})
        assert excinfo.value.diag.constraint_name == constraint_name
        conn.rollback()

    def test_a_null_nif_is_accepted(self, conn):
        _insert_grant(conn, beneficiary_nif=None)
        conn.commit()
        assert _count_grants(conn, 1) == 1

    @pytest.mark.parametrize("column_name", ["level2", "level3"])
    def test_a_filled_level_is_accepted(self, conn, column_name):
        _insert_grant(conn, **{column_name: "TEST DIRECTORATE GENERAL"})
        conn.commit()
        assert _count_grants(conn, 1) == 1


@pytest.mark.db
class TestGrantPartialUniqueIndex:
    """`grants_id_current_idx`: one current version per `id`."""

    def test_two_current_versions_of_the_same_id_are_refused(self, conn):
        _insert_grant(conn, id=10)
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insert_grant(conn, id=10, grant_code="COD-ANOTHER-VERSION")
        assert excinfo.value.diag.constraint_name == "grants_id_current_idx"
        conn.rollback()
        assert _count_grants(conn, 10) == 1

    def test_a_current_and_a_closed_one_of_the_same_id_are_accepted(self, conn):
        opening = datetime(2026, 9, 3, 8, 0, tzinfo=timezone.utc)
        closure = datetime(2026, 9, 3, 10, 0, tzinfo=timezone.utc)
        _insert_grant(conn, id=11, valid_from=opening, valid_to=closure)
        conn.commit()
        _insert_grant(conn, id=11, grant_code="COD-CURRENT")
        conn.commit()

        assert _count_grants(conn, 11) == 2
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM grants WHERE id = 11 AND valid_to IS NULL"
            )
            (current_rows,) = cur.fetchone()
        assert current_rows == 1

    def test_two_closed_versions_of_the_same_id_are_accepted(self, conn):
        """The index is partial."""
        opening = datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc)
        closing_1 = datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc)
        closing_2 = datetime(2026, 9, 2, 0, 0, tzinfo=timezone.utc)
        _insert_grant(conn, id=12, valid_from=opening, valid_to=closing_1)
        conn.commit()
        _insert_grant(
            conn,
            id=12,
            grant_code="COD-CLOSED-2",
            valid_from=opening,
            valid_to=closing_2,
        )
        conn.commit()
        assert _count_grants(conn, 12) == 2


@pytest.mark.db
class TestPublicationDelayIsGenerated:
    """`publication_delay` is generated, so no code path can write it wrong. The dates give 41 days, so that
    sign and size cannot come out right by accident."""

    def test_the_value_is_registration_minus_grant_date(self, conn):
        _insert_grant(
            conn, grant_date=date(2025, 1, 3), registration_date=date(2025, 2, 13)
        )
        with conn.cursor() as cur:
            cur.execute(
                "SELECT publication_delay, registration_date - grant_date"
                " FROM grants WHERE id = 1"
            )
            delay, difference = cur.fetchone()
        assert delay == difference == 41

    def test_naming_the_column_in_an_insert_blows_up(self, conn):
        with pytest.raises(psycopg.errors.GeneratedAlways):
            _insert_grant(conn, publication_delay=41)
        conn.rollback()

    def test_a_negative_delay_is_accepted_and_read_as_negative(self, conn):
        # No CHECK on the sign: a registration before the grant date is a fact of the source.
        _insert_grant(
            conn, grant_date=date(2025, 1, 10), registration_date=date(2025, 1, 7)
        )
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT publication_delay FROM grants WHERE id = 1")
            (delay,) = cur.fetchone()
        assert delay == -3


@pytest.mark.db
class TestNotNullColumns:
    """`NOT NULL` is neither a constraint nor an index, so the catalog check of constraints does not see it.

    Without it on `aid_exceeds_face_amount`, `grants_flag_coherent` would evaluate to NULL and accept
    a contradictory row."""

    def test_grants_has_exactly_the_expected_not_null_columns(self, conn):
        assert not_null_columns_of(conn, "grants") == {
            "version_id",
            "id",
            "grant_code",
            "grant_date",
            "registration_date",
            "beneficiary_raw",
            "person_id",
            "face_amount",
            "aid_equivalent",
            "aid_exceeds_face_amount",
            "instrument",
            "instrument_raw",
            "call_id",
            "call_number",
            "call_title",
            "level1",
            "has_project",
            "content_hash",
            "row_hash",
            "valid_from",
            "ingested_at",
            "source_url",
            "parser_version",
            "publication_delay",
        }


#: The query of the tombstone step in `db/versioned_grants.py`, copied: it runs once per window. If the
#: filter changes there, update it here and measure the index again.
TOMBSTONE_QUERY = (
    "SELECT version_id FROM grants "
    "WHERE grant_date = %s AND valid_to IS NULL AND id <> ALL(%s)"
)

#: A real window is about 0.085% of the table. Here it is 140 rows of 51,100, or 0.27%, which favours
#: the index less than reality does.
FABRICATED_DAYS = 365
ROWS_PER_FABRICATED_DAY = 140


def _populate_a_fabricated_year(conn) -> date:
    """Write a year of current rows and return its middle day. All of it is made up, and the texts are of
    real length so that the table is not unrealistically small for the planner."""
    total = FABRICATED_DAYS * ROWS_PER_FABRICATED_DAY
    conn.execute(
        """
        INSERT INTO grants (
          id, grant_code, grant_date, registration_date, beneficiary_nif,
          beneficiary_raw, person_id, face_amount, aid_equivalent,
          aid_exceeds_face_amount, instrument, instrument_raw,
          call_id, call_number, call_title, level1,
          has_project, content_hash, row_hash, source_url, parser_version)
        SELECT
          g.n,
          'COD-MADE-UP-' || g.n,
          DATE '2025-01-01' + (g.n / %(by_day)s)::int,
          DATE '2025-01-01' + (g.n / %(by_day)s)::int,
          'B' || lpad(((g.n %% 90000000) + 1)::text, 8, '0'),
          'MADE UP ENTITY NUMBER ' || g.n || ' LIMITED COMPANY',
          g.n + 1,
          100.00, 100.00, false,
          1, 'GRANT MADE UP FOR THIS TEST', 1,
          'CALL-MADE-UP-' || g.n,
          'CALL MADE UP FOR THIS TEST, NUMBER ' || g.n,
          'ADMINISTRATION MADE UP FOR THIS TEST',
          false,
          md5(g.n::text) || md5((g.n + 1)::text),
          md5((g.n + 2)::text) || md5((g.n + 3)::text),
          'https://example.invalid/made-up/' || g.n,
          'l1-schema-test'
        FROM generate_series(0, %(total)s - 1) AS g(n)
        """,
        {"by_day": ROWS_PER_FABRICATED_DAY, "total": total},
    )
    # Without `ANALYZE` the planner has no statistics and the plan would say nothing about production.
    conn.execute("ANALYZE grants")
    return date(2025, 1, 1) + timedelta(days=FABRICATED_DAYS // 2)


def _first_key_column(conn, index: str) -> str:
    """The first key column of `index`.

    A condition on a later column of a composite index still shows as `Index Cond`, but the whole index
    is scanned. `INCLUDE` columns come after the key, so `indkey[0]` is not masked by them."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT a.attname FROM pg_index i "
            "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0] "
            "WHERE i.indexrelid = to_regclass(%s)",
            (index,),
        )
        row = cur.fetchone()
    assert row is not None, (
        f"the plan goes through index {index!r}, but `pg_index` does not "
        f"know it, or its first key column is an expression"
    )
    return row[0]


def _plan_index(plan: str) -> str:
    """The index the plan goes through, whatever the node."""
    match = re.search(
        r"(?:Index Scan|Index Only Scan|Bitmap Index Scan) using (\w+)", plan
    )
    assert match is not None, (
        f"the plan goes through no index. Plan:\n{plan}"
    )
    return match.group(1)


def _tombstone_plan(conn, day: date) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "EXPLAIN (ANALYZE, BUFFERS) " + TOMBSTONE_QUERY,
            # Ids as large as BDNS's: with small integers psycopg infers `smallint[]` and the plan gets a cast.
            (day, [1_200_000_001, 1_200_000_002, 1_200_000_003]),
        )
        return "\n".join(row[0] for row in cur.fetchall())


@pytest.mark.db
class TestIndexServingTheTombstoneStep:
    """On a database built only from `migrations/`, the plan of the tombstone query uses `grant_date` as an
    index condition, led by that column, and does not scan the whole table.

    All three asserts are needed: an index on `(id, grant_date)` passes the first two and reads 207 pages
    against 12. The index name is checked by the mirror tests."""

    def test_a_window_plan_goes_through_the_date_without_table_scan(
        self, conn
    ):
        day = _populate_a_fabricated_year(conn)
        plan = _tombstone_plan(conn, day)
        assert "Seq Scan on grants" not in plan, (
            f"the tombstone query scans the whole of `grants` "
            f"({FABRICATED_DAYS * ROWS_PER_FABRICATED_DAY} rows here) "
            f"to close a window of {ROWS_PER_FABRICATED_DAY} rows, "
            f"once per window. The index on `grant_date` is missing, "
            f"or the one there does not serve "
            f"this filter. Plan:\n{plan}"
        )
        assert "Index Cond: (grant_date = " in plan, (
            f"no node of the plan filters on `grant_date` from an "
            f"index. The assert above "
            f"would pass any plan that is not a `Seq Scan`, "
            f"such as one through `grants_id_current_idx` filtering "
            f"the date row by row. "
            f"Plan:\n{plan}"
        )
        index = _plan_index(plan)
        first_column = _first_key_column(conn, index)
        assert first_column == "grant_date", (
            f"the plan goes through index {index!r}, whose first key "
            f"column is {first_column!r} and not `grant_date`. An `Index Cond` "
            f"on a later column looks the same in the plan but "
            f"bounds nothing: the whole index is scanned "
            f"(207 pages against 12 with the date first). "
            f"Plan:\n{plan}"
        )
