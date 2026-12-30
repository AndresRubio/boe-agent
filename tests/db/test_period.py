"""The period of the metrics.

A reader sets `boe.period_since` and `boe.period_until` (whole months, half open) and each metric
filters the rows it adds up: grants by `grant_date`, contracts by the BOE day of their notice.
Without a setting each view gives everything, which the other tests pin view by view.

`seed_two_months` holds January and February 2025 in both ledgers, with rows on the first day of
each month. Every test reads in a transaction that ends in `rollback`.
"""

import hashlib
from decimal import Decimal

import psycopg
import pytest

from boe_agent.db.connection import connect_db
from boe_agent.db.grantors import project_grantors
from boe_agent.db.buyers import project_buyers
from boe_agent.db.routes import classify_routes
from boe_agent.chat import schema
from tests.support.demo_database import apply_roles, role_dsn
from tests.db.test_metrics import _grant
from tests.db.test_views import (
    EVERY_CASE,
    BUYER_TWO,
    BUYER_ONE,
    _award,
    _seed_every_case,
    _seed_grants,
    _seed_contracts,
    _seed_entity,
)
from tests.support.period import read_with_period

pytestmark = pytest.mark.db

#: The fourteen metrics, written out rather than enumerated: one more would have to decide what
#: "in the period" means.
METRICS = (
    "v_metric_grantor_concentration",
    "v_metric_beneficiary_dependency",
    "v_metric_repeated_pairs",
    "v_metric_composition",
    "v_metric_month_end",
    "v_metric_buyer_concentration",
    "v_metric_overlap",
    "v_metric_procedure",
    "v_metric_route",
    "v_metric_buyer_concentration_top3",
    "v_metric_awardee_dependency",
    "v_metric_buyer_awardee_pairs",
    "v_metric_cpv",
    "v_metric_sme",
)

#: `(since, until)`: the first day of the first month and of the month after the last.
JANUARY = ("2025-01-01", "2025-02-01")
FEBRUARY = ("2025-02-01", "2025-03-01")
BOTH = ("2025-01-01", "2025-03-01")
NO_DATA = ("2024-01-01", "2024-02-01")

ALPHA = "A08435356"
BETA = "B96863766"
#: The default beneficiary of `_seed_grants`.
CE = "Q2866001G"

#: The BOE day of each seeded notice. 8101 and 8104 fall on the first day of their month; 8103
#: was downloaded twice.
DAYS = {
    "BOE-B-2025-8101": "2025-01-01",
    "BOE-B-2025-8102": "2025-01-20",
    "BOE-B-2025-8103": "2025-01-31",
    "BOE-B-2025-8109": "2025-01-10",
    "BOE-B-2025-8104": "2025-02-01",
    "BOE-B-2025-8105": "2025-02-14",
    "BOE-B-2025-8106": "2025-02-20",
    "BOE-B-2025-8107": "2025-02-28",
    "BOE-B-2025-8108": "2025-02-05",
}


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _add_notice(conn, document_id: str, day: str, *, downloads: int = 1) -> None:
    """One `l0_documents` row per download of the notice, with its day."""
    for copy_number in range(downloads):
        conn.execute(
            "INSERT INTO l0_documents (source, endpoint, day_window, document_id,"
            " fetched_at, content, content_hash, source_url, parser_version)"
            " VALUES ('boe', 'notice', %s, %s, %s, '<xml/>', %s,"
            " 'https://www.boe.es/x', 'test-period')",
            (day, document_id, f"2026-09-14T10:0{copy_number}:00Z",
             hashlib.sha256(f"{document_id}/{copy_number}".encode()).hexdigest()),
        )


def _sorted_rows(rows: list) -> list:
    """The views have no order of their own, and `sorted` cannot compare NULLs."""
    return sorted(rows, key=repr)


@pytest.fixture
def two_months(conn):
    """January and February 2025 in both ledgers (`seed_two_months`)."""
    return seed_two_months(conn)


def seed_two_months(conn):
    """January and February 2025 in both ledgers. A function too, because `test_fast_period.py`
    seeds the same into another database.

    Grants, one grantor (the base of `_seed_grants`):

    ===  ==========  ======  =====  ====
    g    day         NIF     euros  call
    ===  ==========  ======  =====  ====
    0    2025-01-01  ALPHA   60     1
    1    2025-01-31  BETA    10     1
    2    2025-02-01  BETA    500    1
    3    2025-02-28  ALPHA   5      1
    4    2025-02-10  CE      7      2
    ===  ==========  ======  =====  ====

    January: 2 grants, 70 euros, top 1 ALPHA (60). February: 3, 512, top 1 BETA (500). All: 582,
    top 1 BETA (510).

    Contracts: the ten lots of `_seed_every_case`, 8108 (BETA, buyer one, 2,000, own) and 8109
    (CE, buyer two, 3, own), dated by `DAYS`. January: 8101, 8102, 8103, 8109. February: 8104 to
    8108. The three NIFs have a row in `entities`."""
    for nif, name in ((ALPHA, "EMPRESA ALFA"), (BETA, "EMPRESA BETA"), (CE, "ENTIDAD CE")):
        _seed_entity(conn, nif, name, "company")
    grants = (
        (ALPHA, "2025-01-01", "60", 1),
        (BETA, "2025-01-31", "10", 1),
        (BETA, "2025-02-01", "500", 1),
        (ALPHA, "2025-02-28", "5", 1),
        (CE, "2025-02-10", "7", 2),
    )
    _seed_grants(
        conn,
        [
            _grant(i, beneficiary_nif=nif, grant_date=day, registration_date="2025-03-05",
                   face_amount=Decimal(euros), aid_equivalent=Decimal(euros),
                   call_id=call_title, call_number=f"NC{call_title}",
                   call_title="CONVOCATORIA" if call_title == 1 else "OTRA CONVOCATORIA")
            for i, (nif, day, euros, call_title) in enumerate(grants)
        ],
    )
    _seed_every_case(conn)
    _seed_contracts(
        conn,
        [
            _award(40, ("BOE-B-2025-8108", None, BETA, "BETA, S.L.", "2000.00",
                        BUYER_ONE, "1")),
            _award(41, ("BOE-B-2025-8109", None, CE, "ENTIDAD CE", "3.00",
                        BUYER_TWO, "1")),
        ],
    )
    assert {case[0] for case in EVERY_CASE} | {"BOE-B-2025-8108", "BOE-B-2025-8109"} == set(DAYS)
    for document_id, day in DAYS.items():
        _add_notice(conn, document_id, day, downloads=2 if document_id.endswith("8103") else 1)
    project_grantors(conn)
    project_buyers(conn)
    classify_routes(conn)
    conn.commit()
    return conn


class TestWithoutPeriodNothingChanges:
    def test_without_setting_it_equals_a_period_covering_everything(self, two_months):
        # A view ignoring the period would pass here too; `TestPeriodWithoutData` proves that
        # each one reads it.
        for view_name in METRICS:
            without = _sorted_rows(read_with_period(two_months, f"SELECT * FROM {view_name}"))
            assert without, f"{view_name}: with no rows the comparison would see nothing"
            assert without == _sorted_rows(read_with_period(two_months, f"SELECT * FROM {view_name}", BOTH)), view_name

    def test_a_contract_without_notice_in_l0_counts_when_there_is_no_period(self, conn):
        # Without a period a contract is not lost for lacking its notice in L0; with one it has
        # no date and is in none.
        _seed_entity(conn, ALPHA, "EMPRESA ALFA", "company")
        _seed_grants(conn, [_grant(0, beneficiary_nif=ALPHA)])
        _seed_contracts(conn, [{"awardee_nif": ALPHA}])
        project_buyers(conn)
        conn.commit()
        queries = {
            "v_metric_procedure": "SELECT * FROM v_metric_procedure",
            "v_metric_buyer_concentration": "SELECT * FROM v_metric_buyer_concentration",
            "v_metric_overlap": "SELECT * FROM v_metric_overlap",
            "v_metric_composition": "SELECT * FROM v_metric_composition"
                                     " WHERE ledger = 'contracts'",
        }
        for view_name, query in queries.items():
            assert len(read_with_period(conn, query)) == 1, view_name
            assert read_with_period(conn, query, BOTH) == [], view_name


class TestPeriodWithoutData:
    @pytest.mark.parametrize("view_name", METRICS)
    def test_no_row(self, two_months, view_name):
        assert read_with_period(two_months, f"SELECT * FROM {view_name}"), view_name
        assert read_with_period(two_months, f"SELECT * FROM {view_name}", NO_DATA) == []


class TestAdditiveFiguresAddUpToTheWhole:
    """The additive figures, month by month, add up to the two months without a period. What is
    dated the 1st of a month counts in that month only."""

    def _by_key(self, conn, query: str, period=None) -> dict:
        return {row[:-1]: row[-1] for row in read_with_period(conn, query, period)}

    def _sum_by_months(self, conn, query: str) -> dict:
        january = self._by_key(conn, query, JANUARY)
        february = self._by_key(conn, query, FEBRUARY)
        assert january and february, query
        return {
            key: january.get(key, Decimal("0")) + february.get(key, Decimal("0"))
            for key in january.keys() | february.keys()
        }

    def test_end_of_month(self, two_months):
        everything = _sorted_rows(read_with_period(two_months, "SELECT * FROM v_metric_month_end"))
        assert everything == [
            ("grants", "2025-01", 2, Decimal("70.00"), Decimal("10.00"), Decimal("10.00")),
            ("grants", "2025-02", 3, Decimal("512.00"), Decimal("5.00"), Decimal("5.00")),
        ]
        assert read_with_period(two_months, "SELECT * FROM v_metric_month_end", JANUARY) == [everything[0]]
        assert read_with_period(two_months, "SELECT * FROM v_metric_month_end", FEBRUARY) == [everything[1]]

    def test_composition_euros_and_rows(self, two_months):
        for column_name in ("euros", "rows"):
            query = f"SELECT ledger, axis, value, {column_name} FROM v_metric_composition"
            everything = self._by_key(two_months, query)
            assert everything == self._sum_by_months(two_months, query)

    def test_procedure_euros_and_lots(self, two_months):
        for column_name in ("euros", "lots", "unkeyed_euros", "notices"):
            query = f"SELECT procedure_code, {column_name} FROM v_metric_procedure"
            assert self._by_key(two_months, query) == self._sum_by_months(two_months, query)

    def test_procedure_in_figures(self, two_months):
        # January: 8101 (1,000), 8102 (70 and 30, no key), 8109 (3); 8103 (500 and 250).
        # February: 8104 (40, no key, no procedure), 8105 (0 and 0), 8106 (300), 8108 (2,000);
        # 8107 (800).
        query = ("SELECT procedure_code, notices, lots, euros, unkeyed_euros"
                 " FROM v_metric_procedure")
        assert _sorted_rows(read_with_period(two_months, query, JANUARY)) == _sorted_rows([
            ("1", 3, 4, Decimal("1103.00"), Decimal("100.00")),
            ("3", 1, 2, Decimal("750.00"), Decimal("0")),
        ])
        assert _sorted_rows(read_with_period(two_months, query, FEBRUARY)) == _sorted_rows([
            ("1", 3, 4, Decimal("2300.00"), Decimal("0")),
            ("3", 1, 1, Decimal("800.00"), Decimal("0")),
            (None, 1, 1, Decimal("40.00"), Decimal("40.00")),
        ])


class TestWhatIsNotAddedIsComputedInside:
    """`distinct_months`, the HHI and the top 1 come from the rows of the period."""

    def test_a_pair_in_two_months_is_one_in_each_month(self, two_months):
        query = ("SELECT grants, distinct_months, euros FROM v_metric_repeated_pairs"
                 f" WHERE key = 'nif:{ALPHA}'")
        assert read_with_period(two_months, query) == [(2, 2, Decimal("65.00"))]
        assert read_with_period(two_months, query, JANUARY) == [(1, 1, Decimal("60.00"))]
        assert read_with_period(two_months, query, FEBRUARY) == [(1, 1, Decimal("5.00"))]

    def test_the_grantor_top1_and_hhi(self, two_months):
        query = ("SELECT beneficiaries, euros, top1_euros, hhi"
                 " FROM v_metric_grantor_concentration")
        ((beneficiaries, euros, top1, _),) = read_with_period(two_months, query)
        assert (beneficiaries, euros, top1) == (3, Decimal("582.00"), Decimal("510.00"))
        # January: ALPHA 60, BETA 10 -> (6/7)² + (1/7)² = 0.755102 -> 7551.02.
        assert read_with_period(two_months, query, JANUARY) == [
            (2, Decimal("70.00"), Decimal("60.00"), Decimal("7551.02")),
        ]

    def test_the_main_grantor_and_its_money(self, two_months):
        query = ("SELECT grants, grantors, euros, main_grantor_euros"
                 f" FROM v_metric_beneficiary_dependency WHERE key = 'nif:{BETA}'")
        assert read_with_period(two_months, query) == [(2, 1, Decimal("510.00"), Decimal("510.00"))]
        assert read_with_period(two_months, query, JANUARY) == [(1, 1, Decimal("10.00"), Decimal("10.00"))]

    def test_the_buyer_top1_and_hhi(self, two_months):
        # Without a period buyer one has BETA on top (8108, 2,000 own) and ALPHA (1,000): HHI
        # 5/9. In January 8108 is out: ALPHA alone has own money, HHI 10,000; 8 contracts, lot
        # money 1,000 + 70 + 30 + 500 + 250. Buyer two without a period: BETA 300 and CE 3, HHI
        # 90,009 / 91,809 -> 9803.94; in January only CE.
        query = "SELECT * FROM v_metric_buyer_concentration ORDER BY buyer_nif"
        assert read_with_period(two_months, query) == [
            ("contracts", BUYER_ONE, 14, 2, Decimal("3890.00"), Decimal("140.00"),
             Decimal("2000.00"), Decimal("5555.56"), Decimal("750.00")),
            ("contracts", BUYER_TWO, 4, 2, Decimal("1103.00"), Decimal("0"),
             Decimal("300.00"), Decimal("9803.94"), Decimal("800.00")),
        ]
        assert read_with_period(two_months, query, JANUARY) == [
            ("contracts", BUYER_ONE, 8, 2, Decimal("1850.00"), Decimal("100.00"),
             Decimal("1000.00"), Decimal("10000.00"), Decimal("750.00")),
            ("contracts", BUYER_TWO, 1, 1, Decimal("3.00"), Decimal("0"),
             Decimal("3.00"), Decimal("10000.00"), Decimal("0")),
        ]

    def test_the_route_adds_the_grants_of_the_period(self, two_months):
        query = "SELECT level1, calls, euros FROM v_metric_route"
        assert read_with_period(two_months, query) == [("ESTADO", 2, Decimal("582.00"))]
        assert read_with_period(two_months, query, JANUARY) == [("ESTADO", 1, Decimal("70.00"))]
        assert read_with_period(two_months, query, FEBRUARY) == [("ESTADO", 2, Decimal("512.00"))]


class TestOneCallInTwoLevel1:
    """`v_call_route` has a row per call and `level1`, so a call with grants of two levels repeats
    its route; `v_metric_route` takes it with `DISTINCT` or each grant would count twice."""

    def test_each_level1_adds_its_euros_once(self, conn):
        _seed_grants(conn, [
            _grant(0, grant_date="2025-01-10", face_amount=Decimal("60"),
                   aid_equivalent=Decimal("60"), level1="ESTADO"),
            _grant(1, grant_date="2025-02-10", face_amount=Decimal("10"),
                   aid_equivalent=Decimal("10"), level1="AUTONOMICA"),
        ])
        classify_routes(conn)
        conn.commit()
        # The premise: one call, classified, in two rows.
        assert _sorted_rows(read_with_period(
            conn, "SELECT call_id, level1, route_class IS NOT NULL FROM v_call_route"
        )) == [(1, "AUTONOMICA", True), (1, "ESTADO", True)]
        query = "SELECT level1, calls, euros FROM v_metric_route ORDER BY level1"
        per_level = [("AUTONOMICA", 1, Decimal("10.00")), ("ESTADO", 1, Decimal("60.00"))]
        assert read_with_period(conn, query) == per_level
        assert read_with_period(conn, query, BOTH) == per_level
        assert read_with_period(conn, query, JANUARY) == [("ESTADO", 1, Decimal("60.00"))]


class TestASharedLotIsNotSplit:
    """The lot windows of `v_award` run over every current contract and the date is the
    notice's, so a lot enters or leaves whole. 8107 lot 1 is shared by BETA and a mask, whose
    row represents it."""

    def test_each_shared_lot_enters_whole_in_its_month(self, two_months):
        query = ("SELECT notices, lots, euros FROM v_metric_procedure"
                 " WHERE procedure_code = '3'")
        assert read_with_period(two_months, query, JANUARY) == [(1, 2, Decimal("750.00"))]
        assert read_with_period(two_months, query, FEBRUARY) == [(1, 1, Decimal("800.00"))]

    def test_its_awardees_are_all_there_or_none(self, two_months):
        # 8103 lot 1 (January): BETA, ALPHA and a mask, one ceiling of 500.
        query = ("SELECT count(*), count(DISTINCT lot_amount) FROM v_award"
                 " WHERE document_id = 'BOE-B-2025-8103' AND lot = '1'")
        assert read_with_period(two_months, query) == [(3, 1)]
        query = ("SELECT nif, shared_euros FROM v_metric_overlap ORDER BY nif")
        assert read_with_period(two_months, query, JANUARY) == [
            (ALPHA, Decimal("750.00")), (BETA, Decimal("750.00")),
        ]


class TestOverlapAsksForBothSides:
    def test_each_side_by_its_date_and_both_inside(self, two_months):
        # CE has a contract in January and a grant in February: in no month.
        query = "SELECT * FROM v_metric_overlap ORDER BY nif"
        assert read_with_period(two_months, query) == [
            ("contracts", ALPHA, 5, Decimal("1000.00"), 2, Decimal("65.00"), Decimal("750.00")),
            ("contracts", BETA, 6, Decimal("2300.00"), 2, Decimal("510.00"), Decimal("1550.00")),
            ("contracts", CE, 1, Decimal("3.00"), 1, Decimal("7.00"), Decimal("0")),
        ]
        assert read_with_period(two_months, query, JANUARY) == [
            ("contracts", ALPHA, 3, Decimal("1000.00"), 1, Decimal("60.00"), Decimal("750.00")),
            ("contracts", BETA, 2, Decimal("0"), 1, Decimal("10.00"), Decimal("750.00")),
        ]
        assert read_with_period(two_months, query, FEBRUARY) == [
            ("contracts", ALPHA, 2, Decimal("0"), 1, Decimal("5.00"), Decimal("0")),
            ("contracts", BETA, 4, Decimal("2300.00"), 1, Decimal("500.00"), Decimal("800.00")),
        ]


class TestPeriodDoesNotOutliveItsTransaction:
    def test_the_next_transaction_sees_none(self, two_months):
        assert read_with_period(two_months, "SELECT since, until FROM v_period") == [(None, None)]
        months = "SELECT month FROM v_metric_month_end ORDER BY month"
        assert read_with_period(two_months, months, JANUARY) == [("2025-01",)]
        # Same connection, another transaction: the setting is now '' and not NULL.
        assert read_with_period(
            two_months, "SELECT current_setting('boe.period_since', true)"
        ) == [("",)]
        assert read_with_period(two_months, "SELECT since, until FROM v_period") == [(None, None)]
        assert read_with_period(two_months, months) == [("2025-01",), ("2025-02",)]


class TestThePagesSetThePeriod:
    """The pages role sets both settings without privilege and reads a filtered metric:
    `v_period` calls only `current_setting`, which the roles file does not revoke."""

    def test_set_local_and_a_filtered_metric(self, two_months, container_dsn):
        apply_roles(two_months)
        pages = connect_db(role_dsn(container_dsn, two_months.info.dbname, schema.PAGES_ROLE))
        try:
            assert read_with_period(pages, "SELECT month FROM v_metric_month_end", FEBRUARY) == [("2025-02",)]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                read_with_period(pages, "SELECT * FROM v_published_notice")
        finally:
            pages.close()
