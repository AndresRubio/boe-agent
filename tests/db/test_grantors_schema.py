"""The schema of the grantor dimension: where the criterion is that a guard exists,
the test checks that it refuses, by the exact constraint name. Rows are inserted raw.

What each guard has to let in is written by `project_grantors` in `test_grantors.py`;
here is what the guards refuse.
"""

import psycopg
import pytest

from boe_agent.domain.grantor import ABSENT, SEPARATOR


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


# --- `grantors` ----------------------------------------------------------------

#: A complete valid grantor. Each test changes only what it means to break. `key` is
#: generated, so it is absent.
VALID_GRANTOR = {
    "level1": "ESTADO",
    "level2": "MINISTERIO DE X",
    "level3": "DIRECCION GENERAL DE Y",
    "invente_code": "E00123456",
    "current_grants": 10,
    "current_aid_equivalent": 1000.50,
    "spellings": 1,
}


def _insert(conn, **overrides) -> None:
    row = {**VALID_GRANTOR, **overrides}
    columns = list(row.keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    conn.execute(
        f"INSERT INTO grantors ({', '.join(columns)}) VALUES ({placeholders})",
        row,
    )


def _count(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM grantors")
        (n,) = cur.fetchone()
    return n


@pytest.mark.db
class TestGrantorGeneratedKey:
    """The key is a generated column over the three levels: NULLs are distinct in
    Postgres, so a three-column `UNIQUE` would let a NULL `level3` repeat."""

    def test_the_key_cannot_be_written(self, conn):
        with pytest.raises(psycopg.errors.GeneratedAlways):
            _insert(conn, key="ESTADO\x1fX\x1fY")
        conn.rollback()

    def test_two_grantors_differ_only_by_the_absence_of_the_third_level(
        self, conn
    ):
        # 12 of the 421 measured grantors have a NULL `level3`.
        _insert(conn, level3=None)
        _insert(conn, level3="x")
        conn.commit()
        assert _count(conn) == 2
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _insert(conn, level3=None)
        assert "grantors_key_unique" in str(exc.value)
        conn.rollback()

    def test_the_same_key_twice_collides_with_grantors_unique_key(self, conn):
        _insert(conn)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insert(conn)
        assert excinfo.value.diag.constraint_name == "grantors_key_unique"
        conn.rollback()
        assert _count(conn) == 1


@pytest.mark.db
class TestGrantorLevelsNotEmpty:
    """An empty string is not an absent level: NULL says that."""

    @pytest.mark.parametrize("level", ["level1", "level2", "level3"])
    def test_an_empty_level_is_refused(self, conn, level):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, **{level: ""})
        assert excinfo.value.diag.constraint_name == f"grantors_{level}_not_empty"
        conn.rollback()

    def test_a_null_level1_is_refused(self, conn):
        with pytest.raises(psycopg.errors.NotNullViolation) as excinfo:
            _insert(conn, level1=None)
        assert excinfo.value.diag.column_name == "level1"
        conn.rollback()


@pytest.mark.db
class TestGrantorLevelsWithoutMarkers:
    """A level holding either marker could make two grantors share a `key`."""

    @pytest.mark.parametrize("level", ["level1", "level2", "level3"])
    @pytest.mark.parametrize("marker", [SEPARATOR, ABSENT])
    def test_a_marker_in_any_level_is_refused(self, conn, level, marker):
        # The other levels are NULL: without its `coalesce` the CHECK would give
        # NULL and let the row in.
        levels = {"level2": None, "level3": None, level: f"X{marker}Y"}
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, **levels)
        assert (
            excinfo.value.diag.constraint_name == "grantors_levels_no_markers"
        )
        conn.rollback()


@pytest.mark.db
class TestGrantorInventeCode:
    """Nullable (355 of 421 measured grantors), but never the empty string."""

    def test_an_empty_invente_code_is_refused(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, invente_code="")
        assert (
            excinfo.value.diag.constraint_name
            == "grantors_invente_code_not_empty"
        )
        conn.rollback()


@pytest.mark.db
class TestGrantorCountersNotNegative:
    """Every grantor comes from at least one spelling, so `spellings` is positive."""

    def test_negative_current_grants_are_refused(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, current_grants=-1)
        assert (
            excinfo.value.diag.constraint_name
            == "grantors_grants_not_negative"
        )
        conn.rollback()

    @pytest.mark.parametrize("spellings", [0, -1])
    def test_spellings_that_are_not_positive_are_refused(self, conn, spellings):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, spellings=spellings)
        assert excinfo.value.diag.constraint_name == "grantors_spellings_positive"
        conn.rollback()


@pytest.mark.db
class TestGrantorAidIsFinite:
    """`numeric` orders NaN above every finite value, so a bare `>= 0` would let it
    in and one row would turn the table's `sum()` into NaN."""

    @pytest.mark.parametrize("amount", ["NaN", "Infinity", -0.01])
    def test_an_amount_that_is_not_finite_or_is_negative_is_refused(self, conn, amount):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, current_aid_equivalent=amount)
        assert excinfo.value.diag.constraint_name == "grantors_aid_finite"
        conn.rollback()


# --- `grantor_spellings` -------------------------------------------------------

#: A valid spelling. `grantor_id` is filled in by each test.
VALID_SPELLING = {
    "level1_raw": "ESTADO",
    "level2_raw": "MINISTERIO DE X",
    "level3_raw": "DIRECCION GENERAL DE Y",
    "occurrences": 1,
}


def _id_of(conn, level3: str | None = "DIRECCION GENERAL DE Y") -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM grantors WHERE level3 IS NOT DISTINCT FROM %s",
            (level3,),
        )
        (id_,) = cur.fetchone()
    return id_


def _insert_spelling(conn, **overrides) -> None:
    row = {**VALID_SPELLING, **overrides}
    columns = list(row.keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    conn.execute(
        f"INSERT INTO grantor_spellings ({', '.join(columns)}) VALUES ({placeholders})",
        row,
    )


def _count_spellings(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM grantor_spellings")
        (n,) = cur.fetchone()
    return n


@pytest.fixture
def conn_with_grantor(conn):
    """`conn` with a committed grantor, and its id."""
    _insert(conn)
    conn.commit()
    return conn, _id_of(conn)


@pytest.mark.db
class TestGrantorSpellingWithoutMarkers:
    """The same guard on the raw columns, which `spelling_key` is generated from."""

    @pytest.mark.parametrize("level", ["level1_raw", "level2_raw", "level3_raw"])
    @pytest.mark.parametrize("marker", [SEPARATOR, ABSENT])
    def test_a_marker_in_any_raw_level_is_refused(
        self, conn_with_grantor, level, marker
    ):
        conn, id_ = conn_with_grantor
        levels = {"level2_raw": None, "level3_raw": None, level: f"X{marker}Y"}
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_spelling(conn, grantor_id=id_, **levels)
        assert (
            excinfo.value.diag.constraint_name == "grantor_spellings_no_markers"
        )
        conn.rollback()


@pytest.mark.db
class TestGrantorSpellingFk:
    def test_a_spelling_without_grantor_is_refused(self, conn):
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _insert_spelling(conn, grantor_id=999999)
        conn.rollback()


@pytest.mark.db
class TestGrantorSpellingPerTriple:
    """UNIQUE over the whole table, so no raw triple hangs from two grantors."""

    def test_the_same_triple_under_two_grantors_is_refused(self, conn):
        _insert(conn, level3="A")
        _insert(conn, level3="B")
        conn.commit()
        id_a = _id_of(conn, level3="A")
        id_b = _id_of(conn, level3="B")

        _insert_spelling(conn, grantor_id=id_a, level3_raw="SAME TRIPLE")
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insert_spelling(conn, grantor_id=id_b, level3_raw="SAME TRIPLE")
        assert excinfo.value.diag.constraint_name == "grantor_spellings_by_triple"
        conn.rollback()
        assert _count_spellings(conn) == 1

    def test_the_same_grantor_cannot_repeat_a_spelling(self, conn_with_grantor):
        conn, id_ = conn_with_grantor
        _insert_spelling(conn, grantor_id=id_)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insert_spelling(conn, grantor_id=id_, occurrences=99)
        assert excinfo.value.diag.constraint_name in (
            "grantor_spellings_grain",
            "grantor_spellings_by_triple",
        )
        conn.rollback()
        assert _count_spellings(conn) == 1


@pytest.mark.db
class TestGrantorSpellingLevelsNotEmpty:
    @pytest.mark.parametrize("level", ["level1", "level2", "level3"])
    def test_an_empty_raw_level_is_refused(self, conn_with_grantor, level):
        conn, id_ = conn_with_grantor
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_spelling(conn, grantor_id=id_, **{f"{level}_raw": ""})
        assert (
            excinfo.value.diag.constraint_name
            == f"grantor_spellings_{level}_not_empty"
        )
        conn.rollback()


@pytest.mark.db
class TestGrantorSpellingTimes:
    def test_negative_times_are_refused(self, conn_with_grantor):
        conn, id_ = conn_with_grantor
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_spelling(conn, grantor_id=id_, occurrences=-1)
        assert (
            excinfo.value.diag.constraint_name
            == "grantor_spellings_times_not_negative"
        )
        conn.rollback()
