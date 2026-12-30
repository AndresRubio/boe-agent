"""The schema of the buyer dimension: where the criterion is that a guard exists, the
test checks that it refuses, by the exact constraint name. Rows are inserted raw.

What each guard has to let in is written by `project_buyers` in `test_buyers.py`;
here is what the guards refuse.
"""

import psycopg
import pytest

from boe_agent.domain.grantor import ABSENT, SEPARATOR


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


# --- `buyers` ------------------------------------------------------------------

#: A complete valid buyer. Each test changes only what it means to break.
VALID_BUYER = {
    "buyer_nif": "S2817015G",
    "department_code": "9586",
    "policy_domain": 0,
    "current_contracts": 1,
    "current_award_amount": 1000.50,
    "spellings": 1,
}


def _insert(conn, **overrides) -> None:
    row = {**VALID_BUYER, **overrides}
    columns = list(row.keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    conn.execute(
        f"INSERT INTO buyers ({', '.join(columns)}) VALUES ({placeholders})",
        row,
    )


@pytest.mark.db
class TestBuyerNifNotEmpty:
    """The key is the NIF the source publishes; an empty string is not data."""

    def test_an_empty_nif_is_refused(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, buyer_nif="")
        assert excinfo.value.diag.constraint_name == "buyers_nif_not_empty"
        conn.rollback()

    def test_a_null_nif_is_refused(self, conn):
        # The PRIMARY KEY gives the NOT NULL. A UNIQUE would let NULL in, and only this
        # test would notice.
        with pytest.raises(psycopg.errors.NotNullViolation):
            _insert(conn, buyer_nif=None)
        conn.rollback()


@pytest.mark.db
class TestBuyerWithoutMarkers:
    """The NIF holds neither of the two markers of `spelling_key`."""

    @pytest.mark.parametrize("marker", [SEPARATOR, ABSENT])
    def test_a_marker_is_refused(self, conn, marker):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, buyer_nif=f"S281{marker}015G")
        assert excinfo.value.diag.constraint_name == "buyers_no_markers"
        conn.rollback()


@pytest.mark.db
class TestBuyerDepartmentCode:
    """Nullable, since a buyer may have no single department, but never empty."""

    def test_an_empty_department_code_is_refused(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, department_code="")
        assert (
            excinfo.value.diag.constraint_name
            == "buyers_department_code_not_empty"
        )
        conn.rollback()


@pytest.mark.db
class TestBuyerPolicyDomain:
    """`0` means "unmapped" and is valid; a negative is not."""

    def test_a_negative_policy_domain_is_refused_by_name(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, policy_domain=-1)
        assert excinfo.value.diag.constraint_name == "buyers_domain_not_negative"
        conn.rollback()

    def test_a_null_policy_domain_is_refused(self, conn):
        with pytest.raises(psycopg.errors.NotNullViolation):
            _insert(conn, policy_domain=None)
        conn.rollback()


@pytest.mark.db
class TestBuyerCountersNotNegative:
    def test_negative_current_contracts_are_refused(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, current_contracts=-1)
        assert (
            excinfo.value.diag.constraint_name == "buyers_contracts_not_negative"
        )
        conn.rollback()

    @pytest.mark.parametrize("spellings", [0, -1])
    def test_spellings_that_are_not_positive_are_refused(self, conn, spellings):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, spellings=spellings)
        assert excinfo.value.diag.constraint_name == "buyers_spellings_positive"
        conn.rollback()


@pytest.mark.db
class TestBuyerFiniteAmount:
    """`'NaN'::numeric >= 0` is true, so a bare `>= 0` would let it in and one row
    would turn the table's `sum()` into NaN."""

    @pytest.mark.parametrize("amount", ["NaN", "Infinity", -0.01])
    def test_an_amount_that_is_not_finite_or_is_negative_is_refused(self, conn, amount):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert(conn, current_award_amount=amount)
        assert excinfo.value.diag.constraint_name == "buyers_amount_finite"
        conn.rollback()


@pytest.mark.db
class TestBuyerClosedColumns:
    """No `name` or `nuts`: some NIFs publish more than one, and no scalar column can
    choose between equally real values."""

    def test_the_set_of_columns_is_closed(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'buyers' ORDER BY ordinal_position"
            )
            columns = [f[0] for f in cur.fetchall()]
        assert columns == [
            "buyer_nif",
            "department_code",
            "policy_domain",
            "current_contracts",
            "current_award_amount",
            "spellings",
        ]
        assert "name" not in columns
        assert "nuts" not in columns


# --- `buyer_spellings` ---------------------------------------------------------

#: A valid spelling. `buyer_nif` is the one just inserted into `buyers`.
VALID_SPELLING = {
    "buyer_raw": "Dirección General de Carreteras",
    "nuts_raw": "ES300",
    "department_code_raw": "9586",
    "department_raw": "Ministerio de Transportes y Movilidad Sostenible",
    "occurrences": 1,
}


def _insert_spelling(conn, **overrides) -> None:
    row = {**VALID_SPELLING, "buyer_nif": VALID_BUYER["buyer_nif"], **overrides}
    columns = list(row.keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    conn.execute(
        f"INSERT INTO buyer_spellings ({', '.join(columns)}) VALUES ({placeholders})",
        row,
    )


def _count_spellings(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM buyer_spellings")
        (n,) = cur.fetchone()
    return n


@pytest.fixture
def conn_with_buyer(conn):
    """`conn` with a committed buyer."""
    _insert(conn)
    conn.commit()
    return conn


@pytest.mark.db
class TestBuyerSpellingGeneratedKey:
    """A generated column over the four raw fields, not a UNIQUE: NULLs are distinct in
    Postgres, and NUTS and department are legitimately missing (4 of 47 notices)."""

    def test_the_spelling_key_cannot_be_written(self, conn_with_buyer):
        with pytest.raises(psycopg.errors.GeneratedAlways):
            _insert_spelling(conn_with_buyer, spelling_key="x\x1fy\x1fz\x1fw")
        conn_with_buyer.rollback()

    def test_two_spellings_of_a_nif_that_differ_only_in_nuts_null_vs_value(
        self, conn_with_buyer
    ):
        # A spelling without NUTS and one with `ES300` are two rows, and neither can repeat.
        _insert_spelling(conn_with_buyer, nuts_raw=None)
        _insert_spelling(conn_with_buyer, nuts_raw="ES300")
        conn_with_buyer.commit()
        assert _count_spellings(conn_with_buyer) == 2

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insert_spelling(conn_with_buyer, nuts_raw=None)
        assert excinfo.value.diag.constraint_name == "buyer_spellings_grain"
        conn_with_buyer.rollback()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insert_spelling(conn_with_buyer, nuts_raw="ES300")
        assert excinfo.value.diag.constraint_name == "buyer_spellings_grain"
        conn_with_buyer.rollback()
        assert _count_spellings(conn_with_buyer) == 2


@pytest.mark.db
class TestBuyerSpellingFk:
    def test_a_spelling_without_buyer_is_refused(self, conn):
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _insert_spelling(conn, buyer_nif="Q9999999Z")
        conn.rollback()


@pytest.mark.db
class TestBuyerSpellingColumnsNotEmpty:
    @pytest.mark.parametrize(
        "column_name", ["buyer_raw", "nuts_raw", "department_code_raw", "department_raw"]
    )
    def test_an_empty_raw_column_is_refused(self, conn_with_buyer, column_name):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_spelling(conn_with_buyer, **{column_name: ""})
        assert (
            excinfo.value.diag.constraint_name
            == f"buyer_spellings_{column_name}_not_empty"
        )
        conn_with_buyer.rollback()


@pytest.mark.db
class TestBuyerSpellingTimes:
    def test_negative_times_are_refused(self, conn_with_buyer):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_spelling(conn_with_buyer, occurrences=-1)
        assert (
            excinfo.value.diag.constraint_name
            == "buyer_spellings_times_not_negative"
        )
        conn_with_buyer.rollback()


@pytest.mark.db
class TestBuyerSpellingWithoutMarkers:
    """A marker inside a raw field could be taken for the ones `spelling_key` puts
    between fields, and two spellings could share a key."""

    @pytest.mark.parametrize(
        "column_name", ["buyer_raw", "nuts_raw", "department_code_raw", "department_raw"]
    )
    @pytest.mark.parametrize("marker", [SEPARATOR, ABSENT])
    def test_a_marker_in_any_column_is_refused(
        self, conn_with_buyer, column_name, marker
    ):
        # The other fields are NULL: without its `coalesce` the CHECK would give NULL.
        raw = dict.fromkeys(
            ["buyer_raw", "nuts_raw", "department_code_raw", "department_raw"]
        )
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_spelling(conn_with_buyer, **{**raw, column_name: f"X{marker}Y"})
        assert excinfo.value.diag.constraint_name == "buyer_spellings_no_markers"
        conn_with_buyer.rollback()
