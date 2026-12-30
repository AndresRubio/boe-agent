"""The schema of `quarantine`: each constraint refuses its own case, by name. The INSERTs are raw,
since the column is what is under test."""

import re
from datetime import datetime, timezone

import psycopg
import pytest

from tests.support.catalog import not_null_columns_of


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


VALID_L0 = {
    "source": "bdns",
    "endpoint": "concesiones/busqueda",
    "day_window": "2026-09-03",
    "page": 0,
    "fetched_at": datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc),
    "content": "[]",
    "content_hash": "c" * 64,
    "records": 1,
    "discarded_records": 0,
    "source_url": "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda",
    "parser_version": "l0-v1",
    "page_size": 200,
    "total_elements": 1,
}


def _insert_l0_page(conn, **overrides) -> None:
    row = {**VALID_L0, **overrides}
    columns = list(row.keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    conn.execute(
        f"INSERT INTO l0_pages ({', '.join(columns)}) VALUES ({placeholders})",
        row,
    )


def _insert_l0_page_if_missing(conn, **coordinates) -> None:
    """Idempotent on the grain, for rows that share their L0 page."""
    row = {**VALID_L0, **coordinates}
    columns = list(row.keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    conn.execute(
        f"INSERT INTO l0_pages ({', '.join(columns)}) VALUES ({placeholders}) "
        "ON CONFLICT ON CONSTRAINT l0_pages_grain DO NOTHING",
        row,
    )


#: A valid row. Each test changes only what it wants to break.
VALID_QUARANTINE = {
    "source": "bdns",
    "endpoint": "concesiones/busqueda",
    "day_window": "2026-09-03",
    "page_size": 200,
    "page": 0,
    "fetched_at": datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc),
    "position": 0,
    "origin_id": 7,
    "invariant": "unknown_instrument",
    "detail": "the instrument matches no row of the taxonomy",
    "partial": None,
    "parser_version": "l1-grants-v1",
    "resolved_at": None,
}


def _insert_quarantine(conn, *, with_l0: bool = True, **overrides) -> None:
    """Insert a row, providing first the L0 page its foreign key needs. `with_l0=False` skips that, to test
    the key or a value that would also make the filler page invalid."""
    row = {**VALID_QUARANTINE, **overrides}
    if with_l0:
        _insert_l0_page_if_missing(
            conn,
            source=row["source"],
            endpoint=row["endpoint"],
            day_window=row["day_window"],
            page_size=row["page_size"],
            page=row["page"],
            fetched_at=row["fetched_at"],
        )
    columns = list(row.keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    conn.execute(
        f"INSERT INTO quarantine ({', '.join(columns)}) VALUES ({placeholders})",
        row,
    )


def _count_quarantine(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM quarantine")
        (n,) = cur.fetchone()
    return n


@pytest.mark.db
class TestQuarantinePointsAtASingleL0Page:
    """This is also the acceptance of `VALID_QUARANTINE` as it stands. The refusal without a page is covered
    in `test_quarantine.py`."""

    def test_a_quarantine_with_its_l0_page_is_accepted(self, conn):
        _insert_quarantine(conn)
        conn.commit()
        assert _count_quarantine(conn) == 1


@pytest.mark.db
class TestQuarantineWindowIsIso:
    """A window in another format would match no L0 page."""

    @pytest.mark.parametrize("day_window", ["not a date", "03/09/2026", "", "2026-9-3"])
    def test_a_malformed_window_is_refused(self, conn, day_window):
        # `l0_pages` also requires an ISO window, so the filler page would fail first.
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_quarantine(conn, day_window=day_window, with_l0=False)
        assert excinfo.value.diag.constraint_name == "quarantine_window_is_iso"
        conn.rollback()


@pytest.mark.db
class TestQuarantineNotNegative:
    @pytest.mark.parametrize(
        ("column_name", "with_l0"),
        [
            # No filler page: `l0_pages` also requires `page >= 0`.
            ("page", False),
            ("position", True),
        ],
    )
    def test_a_negative_coordinate_is_refused(self, conn, column_name, with_l0):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_quarantine(conn, **{column_name: -1}, with_l0=with_l0)
        assert excinfo.value.diag.constraint_name == f"quarantine_{column_name}_not_negative"
        conn.rollback()


@pytest.mark.db
class TestQuarantinePageSizePositive:
    @pytest.mark.parametrize("page_size", [0, -1])
    def test_a_non_positive_page_size_is_refused(self, conn, page_size):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_quarantine(conn, page_size=page_size, with_l0=False)
        assert excinfo.value.diag.constraint_name == "quarantine_page_size_positive"
        conn.rollback()

    def test_a_positive_page_size_is_accepted(self, conn):
        _insert_quarantine(conn, page_size=1)
        conn.commit()
        assert _count_quarantine(conn) == 1


@pytest.mark.db
class TestQuarantineValidInvariant:
    """A closed set of five values. A natural person is deliberately not among them: a quarantine row would
    store that person."""

    @pytest.mark.parametrize("invariant", ["invalid_type", "invalid_date"])
    def test_an_invariant_that_no_path_writes_is_accepted(self, conn, invariant):
        """No other test writes these two, and a CHECK refusing one could keep its list of literals intact."""
        _insert_quarantine(conn, invariant=invariant)
        conn.commit()
        assert _count_quarantine(conn) == 1

    def test_the_check_accepts_exactly_the_closed_set(
        self, conn
    ):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'quarantine_invariant_valid'"
            )
            (definition,) = cur.fetchone()
        assert set(re.findall(r"'([^']+)'", definition)) == {
            "unknown_instrument",
            "missing_required_field",
            "invalid_type",
            "invalid_date",
            "value_out_of_range",
        }


@pytest.mark.db
class TestQuarantineTextFieldsNotEmpty:
    @pytest.mark.parametrize(
        "column_name,constraint_name",
        [
            ("source", "quarantine_source_not_empty"),
            ("endpoint", "quarantine_endpoint_not_empty"),
            ("parser_version", "quarantine_parser_version_not_empty"),
            ("detail", "quarantine_detail_not_empty"),
        ],
    )
    def test_an_empty_string_is_refused(self, conn, column_name, constraint_name):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_quarantine(conn, **{column_name: ""})
        assert excinfo.value.diag.constraint_name == constraint_name
        conn.rollback()


@pytest.mark.db
class TestQuarantineResolvedAfterDetection:
    def test_resolved_at_before_detected_at_is_refused(self, conn):
        detected = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
        resolved = datetime(2026, 9, 3, 10, 0, tzinfo=timezone.utc)
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_quarantine(conn, detected_at=detected, resolved_at=resolved)
        assert excinfo.value.diag.constraint_name == "quarantine_resolved_after"
        conn.rollback()

    def test_resolved_at_equal_to_or_after_detected_at_is_accepted(self, conn):
        detected = datetime(2026, 9, 3, 10, 0, tzinfo=timezone.utc)
        resolved = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
        _insert_quarantine(conn, detected_at=detected, resolved_at=resolved)
        conn.commit()
        assert _count_quarantine(conn) == 1


@pytest.mark.db
class TestQuarantineGrain:
    """Projecting one observation again with the same parser must not add a row."""

    def test_the_same_observation_with_the_same_parser_breaks_the_grain(self, conn):
        _insert_quarantine(conn)
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insert_quarantine(conn, detail="another detail, the very same observation")
        assert excinfo.value.diag.constraint_name == "quarantine_grain"
        conn.rollback()
        assert _count_quarantine(conn) == 1

    def test_the_same_page_fetched_at_with_another_page_size_does_not_break_the_grain(self, conn):
        """L0 pages of different `page_size` are different observations."""
        _insert_l0_page(conn, page_size=200)
        _insert_l0_page(conn, page_size=10000, content_hash="d" * 64)
        conn.commit()

        _insert_quarantine(conn, page_size=200, with_l0=False)
        conn.commit()
        _insert_quarantine(conn, page_size=10000, with_l0=False)
        conn.commit()
        assert _count_quarantine(conn) == 2


@pytest.mark.db
class TestQuarantineNotNullColumns:
    def test_quarantine_has_exactly_the_expected_not_null_columns(self, conn):
        assert not_null_columns_of(conn, "quarantine") == {
            "id",
            "source",
            "endpoint",
            "day_window",
            "page_size",
            "page",
            "fetched_at",
            "position",
            "invariant",
            "detail",
            "parser_version",
            "detected_at",
        }
