"""Closed column sets of the serving views: where the rule is "the column is not there", the whole
set is compared. The rule each set holds goes in the assertion message.
"""

from decimal import Decimal

import pytest

from boe_agent.db.grantors import project_grantors


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


def _columns(conn, view_name: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = %s",
            (view_name,),
        )
        return {row[0] for row in cur.fetchall()}


#: Every domain column of `grants` except `face_amount`, plus `grantor_id`.
ROLLUP_COLUMNS = {
    "id",
    "grant_code",
    "grant_date",
    "registration_date",
    "beneficiary_nif",
    "beneficiary_raw",
    "person_id",
    "aid_equivalent",
    "aid_exceeds_face_amount",
    "instrument",
    "instrument_raw",
    "call_id",
    "call_number",
    "call_title",
    "co_official_description",
    "level1",
    "level2",
    "level3",
    "invente_code",
    "grantor_id",
    "has_project",
    "url_br",
}

AWARD_COLUMNS = {
    "document_id",
    "lot",
    "awardee_raw",
    "awardee_nif",
    "awardee_without_key",
    "award_amount",
    "buyer_nif",
    "buyer_raw",
    "buyer_nuts",
    "department_code",
    "department_raw",
    "policy_domain",
    "procedure_code",
    "procedure_raw",
    "contract_type_code",
    "contract_type_raw",
    "lot_awardees",
    "lot_amount",
    "represents_lot",
    "unkeyed_lot",
    "own_amount",
}

#: In the view's order.
DELAY_COLUMNS = [
    "month",
    "grants",
    "min_delay",
    "delay_p50",
    "delay_p90",
    "max_delay",
    "swept_windows",
    "days_in_month",
    "horizon_days",
    "p90_censored",
]

#: In the view's order.
WINDOW_COLUMNS = [
    "month",
    "swept_windows",
    "days_in_month",
    "horizon_days",
]

COVERAGE_COLUMNS = {
    "ledger",
    "figure",
    "day_window",
    "numerator",
    "denominator",
    "population",
}


@pytest.mark.db
class TestVGrantRollupColumns:
    def test_the_set_of_columns_is_exactly_that_of_the_design(self, conn):
        assert _columns(conn, "v_grant_rollup") == ROLLUP_COLUMNS, (
            "every domain column of `grants` except `face_amount`, plus `grantor_id`: "
            "the figure that is added up is `aid_equivalent`"
        )


@pytest.mark.db
class TestVAwardColumns:
    def test_the_set_of_columns_is_exactly_that_of_the_design(self, conn):
        assert _columns(conn, "v_award") == AWARD_COLUMNS, (
            "`v_award` drops no award: it must carry `awardee_without_key`, which marks those "
            "with a null or masked NIF"
        )


@pytest.mark.db
class TestVPublicationDelayColumns:
    def test_the_columns_are_those_of_the_design_and_in_its_order(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'v_publication_delay'"
                " ORDER BY ordinal_position"
            )
            assert [f[0] for f in cur.fetchall()] == DELAY_COLUMNS, (
                "in this order, and no column is a percentage"
            )


@pytest.mark.db
class TestVSweptWindowsColumns:
    def test_the_columns_are_those_of_the_revision_and_in_its_order(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'v_swept_windows'"
                " ORDER BY ordinal_position"
            )
            assert [f[0] for f in cur.fetchall()] == WINDOW_COLUMNS, (
                "in this order, and no column is a percentage"
            )


@pytest.mark.db
class TestVCoverageColumns:
    def test_the_set_of_columns_is_exactly_that_of_the_design(self, conn):
        assert _columns(conn, "v_coverage") == COVERAGE_COLUMNS, (
            "`v_coverage` publishes numerator, denominator and population, never a percentage"
        )

    def test_window_is_text(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT data_type FROM information_schema.columns"
                " WHERE table_name = 'v_coverage' AND column_name = 'day_window'"
            )
            (kind,) = cur.fetchone()
        assert kind == "text"

    def test_numerator_and_denominator_are_numeric(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name, data_type FROM information_schema.columns"
                " WHERE table_name = 'v_coverage'"
                "   AND column_name IN ('numerator', 'denominator')"
            )
            kinds = dict(cur.fetchall())
        assert kinds == {"numerator": "numeric", "denominator": "numeric"}


def _seed_two_grants(conn) -> None:
    """One row with all three levels and one with `level3` NULL, the two cases the encoding treats
    differently: `E'\\x1E'` marks a level the source did not publish."""
    base = {
        "grant_date": "2025-01-15",
        "registration_date": "2025-01-16",
        "beneficiary_nif": "Q2866001G",
        "beneficiary_raw": "ENTIDAD BENEFICIARIA",
        "person_id": 5_543_201,
        "face_amount": Decimal("100.00"),
        "aid_equivalent": Decimal("100.00"),
        "aid_exceeds_face_amount": False,
        "instrument": 1,
        "instrument_raw": "SUBVENCION",
        "call_id": 1,
        "call_number": "NC1",
        "call_title": "CONVOCATORIA",
        "co_official_description": None,
        "level1": "ESTADO",
        "level2": "MINISTERIO DE X",
        "invente_code": None,
        "url_br": None,
        "has_project": False,
        "source_url": "https://fixture/views-schema",
        "parser_version": "test-views-schema",
    }
    rows = []
    for index, level3 in enumerate(["DIRECCION GENERAL DE Y", None]):
        row = dict(base)
        row.update(
            {
                "id": 960_000 + index,
                "grant_code": f"V{960_000 + index}",
                "level3": level3,
                "content_hash": f"{960_000 + index:064x}",
                "row_hash": f"{960_000 + index:064x}",
            }
        )
        rows.append(row)
    columns = list(rows[0].keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO grants ({', '.join(columns)}) VALUES ({placeholders})",
            rows,
        )


@pytest.mark.db
class TestTheJoinKeyIsThatOfTheGeneratedColumn:
    """The rollup joins with one equality against the generated `spelling_key`. If the view's encoding
    differed from the column's by a byte, the join would silently lose rows with a NULL level, so it
    is checked through the real join. That the join is that equality is tied in
    `test_live_definitions.py`."""

    def test_both_forms_find_their_grantor(self, conn):
        _seed_two_grants(conn)
        project_grantors(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM v_grant_rollup"
                " WHERE grantor_id IS NULL"
            )
            (orphans,) = cur.fetchone()
            cur.execute("SELECT count(*) FROM v_grant_rollup")
            (total,) = cur.fetchone()
        assert (orphans, total) == (0, 2)
