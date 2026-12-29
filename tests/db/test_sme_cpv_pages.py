"""The CPV of each notice and the SME mark of each award, as the pages read them.

Synthetic, seeded with the helpers of `test_views.py` and with the BOE day of each notice. The
expected figures are derived in the docstring of `seeded`; the amounts differ so that a wrong sum
cannot match by accident.
"""

from decimal import Decimal

import psycopg
import pytest
from psycopg import sql

from boe_agent.db.connection import connect_db
from boe_agent.chat import schema
from tests.support.demo_database import apply_roles, role_dsn
from tests.db.test_period import JANUARY, FEBRUARY, _add_notice
from tests.db.test_views import BUYER_TWO, BUYER_ONE, _seed_contracts
from tests.support.period import read_with_period

pytestmark = pytest.mark.db

#: The relations the pages role reads and the chat role does not.
RELATIONS_OF_0039 = (
    "v_sme_award", "v_coverage_pages", "v_notice_cpv", "v_metric_cpv", "v_metric_sme"
)
ONE, TWO = BUYER_ONE, BUYER_TWO
A, B, C, G = "A08435356", "B96863766", "B12345674", "G28197564"
#: Masked: its key is the name.
H = "****6603*"
L45 = "45000000 Trabajos de construcción"
L71 = "71000000 Servicios de arquitectura, construcción, ingeniería e inspección"
L71B = "71000000 Servicios de ingeniería"
L507 = "50700000 Servicios de reparación y mantenimiento de equipos de edificios"

#: `(document, lot, nif, name, amount, buyer, day, cpv_codes, cpv_raw, is_sme)`.
ROWS = (
    ("BOE-B-2025-9301", None, A, "ALFA, S.A.", "100.00", ONE, "2025-01-10", ["45000000"], L45, True),
    ("BOE-B-2025-9302", None, B, "BETA, S.L.", "200.00", ONE, "2025-01-11",
     ["45000000", "71000000"], f"{L45}\n{L71}", None),
    ("BOE-B-2025-9303", "1", C, "CE, S.L.", "300.00", ONE, "2025-01-12", ["50700000"], L507, True),
    ("BOE-B-2025-9303", "2", A, "ALFA, S.A.", "400.00", ONE, "2025-01-12", ["50700000"], L507, None),
    # A repeated code, and the label of the first line is not the lowest.
    ("BOE-B-2025-9304", "1", A, "ALFA, S.A.", "1000.00", ONE, "2025-02-03",
     ["71000000", "71000000"], f"{L71B}\n{L71}", True),
    ("BOE-B-2025-9304", "1", B, "BETA, S.L.", "1000.00", ONE, "2025-02-03",
     ["71000000", "71000000"], f"{L71B}\n{L71}", None),
    ("BOE-B-2025-9305", "1", C, "CE, S.L.", "600.00", TWO, "2025-02-04", ["45000000"], L45, True),
    ("BOE-B-2025-9305", "1", G, "GE, S.A.", "600.00", TWO, "2025-02-04", ["45000000"], L45, True),
    # An unreadable list: NULL codes, the text stays. Two awardees so that the companion counts
    # the lot and not its rows, dated the 1st of February so that an inclusive `until` would put
    # it in January too.
    ("BOE-B-2025-9306", None, H, "PERSONA ENMASCARADA", "50.00", TWO, "2025-02-01",
     None, "TEXTO SIN CODIGO", None),
    ("BOE-B-2025-9306", None, G, "GE, S.A.", "50.00", TWO, "2025-02-01",
     None, "TEXTO SIN CODIGO", True),
    # No buyer: in the CPV metric and both companions, not in `v_metric_sme`.
    ("BOE-B-2025-9307", None, A, "ALFA, S.A.", "33.00", None, "2025-01-13", ["45000000"], L45, True),
    # Closed after inserting it: counts nowhere.
    ("BOE-B-2025-9399", None, A, "ALFA, S.A.", "99999.00", ONE, "2025-02-06", ["45000000"], L45, True),
)

#: An earlier closed version of 9301/A with another mark and CPV. A join that did not require
#: `valid_to IS NULL` would give 9301/A two rows and two marks.
CLOSED_VERSION = ("BOE-B-2025-9301", None, A, "ALFA, S.A.", "100.00", ONE, "2025-01-10",
                  ["50700000"], L507, None)


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _contract(i: int, document_id, lot, nif, name, face_amount, buyer, _day,
              cpv_codes, cpv_raw, is_sme) -> dict:
    """A `contracts` row with the same keys in all, because `_seed_contracts` takes the columns
    from the first."""
    return {
        "document_id": document_id, "lot": lot, "awardee_nif": nif,
        "awardee_raw": name, "award_amount": Decimal(face_amount),
        "buyer_nif": buyer, "cpv_codes": cpv_codes, "cpv_raw": cpv_raw,
        "is_sme": is_sme, "row_hash": f"{93_000 + i:064x}",
    }


@pytest.fixture
def seeded(conn):
    """The rows of `ROWS`, each notice with its day in L0, 9399 closed and `CLOSED_VERSION` under
    the current 9301/A.

    Eleven current rows, eight lots (9301, 9302, 9303/1, 9303/2, 9304/1, 9305/1, 9306, 9307) and
    seven notices. 9304/1 is shared by A (SME) and B (no mark): a mixed lot of 1,000. 9305/1 by C
    and G, both SME: a whole SME lot of 600. 9306 by H (no mark) and G (SME): mixed, 50.
    January: 9301, 9302, 9303, 9307; February: 9304, 9305, 9306, the last on the 1st.

    CPV per notice: 9301, 9305 and 9307 under 45000000; 9302 under 45000000 and 71000000 (the
    long label); 9303 under 50700000; 9304 once under 71000000, with the label of its first
    line; 9306 under none. Lots without a readable CPV: 9306, 1 of 8 (January 0 of 5, February
    1 of 3).

    Without an SME mark: 9302 (B), 9303/2 (A), 9304/1 (B) and 9306 (H), 4 of 11 rows (January
    2 of 5, February 2 of 6)."""
    # The closed one goes first with its dates, so the unique index of current rows ignores it.
    _seed_contracts(conn, [{
        **_contract(len(ROWS), *CLOSED_VERSION),
        "valid_from": "2026-01-01T00:00:00Z", "valid_to": "2026-02-01T00:00:00Z",
    }])
    _seed_contracts(conn, [_contract(i, *row) for i, row in enumerate(ROWS)])
    for document_id, day in dict((f[0], f[6]) for f in ROWS).items():
        _add_notice(conn, document_id, day)
    conn.execute("UPDATE contracts SET valid_to = now() WHERE document_id = 'BOE-B-2025-9399'")
    conn.commit()
    return conn


class TestTheCpvOfTheNotice:
    def test_the_rows_are_exact(self, seeded):
        # 9304 once despite the repeat, with the label of its first line; 9306 and 9399 are out.
        assert read_with_period(seeded, "SELECT * FROM v_notice_cpv ORDER BY document_id, cpv_code") == [
            ("BOE-B-2025-9301", "45000000", "Trabajos de construcción"),
            ("BOE-B-2025-9302", "45000000", "Trabajos de construcción"),
            ("BOE-B-2025-9302", "71000000",
             "Servicios de arquitectura, construcción, ingeniería e inspección"),
            ("BOE-B-2025-9303", "50700000",
             "Servicios de reparación y mantenimiento de equipos de edificios"),
            ("BOE-B-2025-9304", "71000000", "Servicios de ingeniería"),
            ("BOE-B-2025-9305", "45000000", "Trabajos de construcción"),
            ("BOE-B-2025-9307", "45000000", "Trabajos de construcción"),
        ]


class TestTheFlagPerAward:
    def test_one_row_per_row_of_v_award(self, seeded):
        columns = "document_id, coalesce(lot, '-'), awardee_raw"
        order = f"ORDER BY {columns}"
        awards = read_with_period(seeded, f"SELECT {columns} FROM v_award {order}")
        marks = {(f[0], f[1] or "-", f[3]): f[9] for f in ROWS}
        assert len(awards) == 11
        assert read_with_period(
            seeded, f"SELECT {columns}, is_sme FROM v_sme_award {order}"
        ) == [(*row, marks[row]) for row in awards]


class TestTheCompanions:
    QUERY = "SELECT * FROM v_coverage_pages ORDER BY figure"

    def test_without_period(self, seeded):
        assert read_with_period(seeded, self.QUERY) == [
            # 9306 G adds a marked row: 4 of 11.
            ("contracts", "awardee without an SME mark", None, Decimal("4"), Decimal("11"),
             "current contracts"),
            ("contracts", "lot without a readable CPV", None, Decimal("1"), Decimal("8"),
             "current lots"),
        ]

    def test_with_period(self, seeded):
        query = "SELECT figure, numerator, denominator, population FROM v_coverage_pages"
        assert sorted(read_with_period(seeded, query, JANUARY)) == [
            ("awardee without an SME mark", Decimal("2"), Decimal("5"),
             "current contracts, in the period"),
            ("lot without a readable CPV", Decimal("0"), Decimal("5"), "current lots, in the period"),
        ]
        # February: 9304/1 A and B, 9305/1 C and G, 9306 H and G; B and H have no mark.
        assert sorted(read_with_period(seeded, query, FEBRUARY)) == [
            ("awardee without an SME mark", Decimal("2"), Decimal("6"),
             "current contracts, in the period"),
            ("lot without a readable CPV", Decimal("1"), Decimal("3"), "current lots, in the period"),
        ]

    def test_the_columns_are_those_of_v_coverage(self, conn):
        query = (
            "SELECT column_name, data_type FROM information_schema.columns"
            " WHERE table_name = %s ORDER BY ordinal_position"
        )
        pages = conn.execute(query, ("v_coverage_pages",)).fetchall()
        assert pages
        assert pages == conn.execute(query, ("v_coverage",)).fetchall()


class TestTheCpvMetric:
    QUERY = "SELECT * FROM v_metric_cpv ORDER BY cpv_code NULLS LAST"

    def test_without_period(self, seeded):
        # 45: 9301, 9302, 9305 and 9307, 100 + 200 + 600 + 33; 71: 9302 and 9304, 200 + 1,000;
        # the NULL row is 9306.
        assert read_with_period(seeded, self.QUERY) == [
            ("contracts", "45000000", "Trabajos de construcción", 4, 4, Decimal("933.00")),
            ("contracts", "50700000",
             "Servicios de reparación y mantenimiento de equipos de edificios",
             1, 2, Decimal("700.00")),
            ("contracts", "71000000",
             "Servicios de arquitectura, construcción, ingeniería e inspección"
             " | Servicios de ingeniería",
             2, 2, Decimal("1200.00")),
            ("contracts", None, None, 1, 1, Decimal("50.00")),
        ]

    def test_with_period(self, seeded):
        assert read_with_period(seeded, self.QUERY, JANUARY) == [
            ("contracts", "45000000", "Trabajos de construcción", 3, 3, Decimal("333.00")),
            ("contracts", "50700000",
             "Servicios de reparación y mantenimiento de equipos de edificios",
             1, 2, Decimal("700.00")),
            ("contracts", "71000000",
             "Servicios de arquitectura, construcción, ingeniería e inspección",
             1, 1, Decimal("200.00")),
        ]
        assert read_with_period(seeded, self.QUERY, FEBRUARY) == [
            ("contracts", "45000000", "Trabajos de construcción", 1, 1, Decimal("600.00")),
            ("contracts", "71000000", "Servicios de ingeniería", 1, 1, Decimal("1000.00")),
            ("contracts", None, None, 1, 1, Decimal("50.00")),
        ]

    def test_it_is_not_added_across_codes(self, seeded):
        # 9302 counts under two codes: 9 lots where there are 8, and its 200 twice.
        assert read_with_period(seeded, "SELECT sum(lots), sum(euros) FROM v_metric_cpv") == [
            (9, Decimal("2883.00"))]
        assert read_with_period(seeded, "SELECT sum(lots), sum(euros) FROM v_metric_procedure") == [
            (8, Decimal("2683.00"))]


class TestTheSmeMetric:
    QUERY = "SELECT * FROM v_metric_sme ORDER BY buyer_nif"

    def test_without_period(self, seeded):
        # ONE: 9301 and 9303/1 whole SME, 9302 and 9303/2 unmarked, 9304/1 mixed. TWO: 9305/1
        # whole SME, 9306 mixed: 4 awards, 3 marked, 600 whole and 50 mixed. 9307 has no buyer.
        assert read_with_period(seeded, self.QUERY) == [
            ("contracts", ONE, 6, 3, 5, 2, Decimal("2000.00"), Decimal("400.00"),
             Decimal("1000.00")),
            ("contracts", TWO, 4, 3, 2, 1, Decimal("650.00"), Decimal("600.00"),
             Decimal("50.00")),
        ]

    def test_with_period_and_sum_by_months(self, seeded):
        january = read_with_period(seeded, self.QUERY, JANUARY)
        february = read_with_period(seeded, self.QUERY, FEBRUARY)
        assert january == [
            ("contracts", ONE, 4, 2, 4, 2, Decimal("1000.00"), Decimal("400.00"), Decimal("0")),
        ]
        assert february == [
            ("contracts", ONE, 2, 1, 1, 0, Decimal("1000.00"), Decimal("0"), Decimal("1000.00")),
            ("contracts", TWO, 4, 3, 2, 1, Decimal("650.00"), Decimal("600.00"),
             Decimal("50.00")),
        ]
        # Each lot has one month and one buyer: January plus February is the figure without a
        # period, column by column.
        sums: dict[str, list] = {}
        for row in january + february:
            prior = sums.setdefault(row[1], [0] * 7)
            sums[row[1]] = [x + y for x, y in zip(prior, row[2:])]
        assert [("contracts", buyer, *values) for buyer, values in sorted(sums.items())] == (
            read_with_period(seeded, self.QUERY))


def test_the_pages_role_reads_the_new_ones(migrated_connection, container_dsn):
    """The roles file grants the pages role every relation its commands read. A missing one would
    be a 503 on a page the day of the deploy."""
    apply_roles(migrated_connection)
    conn = connect_db(
        role_dsn(container_dsn, migrated_connection.info.dbname, schema.PAGES_ROLE))
    denied = []
    try:
        for relation in RELATIONS_OF_0039:
            try:
                conn.execute(sql.SQL("SELECT count(*) FROM public.{}").format(
                    sql.Identifier(relation))).fetchone()
            except psycopg.errors.InsufficientPrivilege:
                denied.append(relation)
            finally:
                conn.rollback()
    finally:
        conn.close()
    assert denied == []
