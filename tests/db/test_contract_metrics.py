"""The three contract metrics: the buyer's top 3, the awardee's dependency and the pairs of buyer
and awardee.

Synthetic, seeded with the helpers of `test_views.py` and with the BOE day of each notice. The
expected figures are derived in the docstring of `seeded`; the amounts differ so that a wrong sum
cannot match by accident.
"""

from decimal import Decimal

import pytest

from tests.db.test_period import JANUARY, FEBRUARY, _add_notice
from tests.db.test_views import BUYER_TWO, BUYER_ONE, _seed_contracts
from tests.support.period import read_with_period

pytestmark = pytest.mark.db

#: The three views.
NEW_VIEWS = (
    "v_metric_buyer_concentration_top3",
    "v_metric_awardee_dependency",
    "v_metric_buyer_awardee_pairs",
)

#: A third buyer with no keyed awardee.
BUYER_THREE = "S2830149G"

A = "A08435356"
B = "B96863766"
C = "B12345674"
G = "G28197564"
H = "B84840685"

#: `(document, lot, NIF, name, amount, buyer, BOE day)`. The split is in the docstring of
#: `seeded`.
ROWS = (
    ("BOE-B-2025-9201", None, A, "ALFA, S.A.", "500.00", BUYER_ONE, "2025-01-10"),
    ("BOE-B-2025-9202", None, B, "BETA, S.L.", "300.00", BUYER_ONE, "2025-01-11"),
    ("BOE-B-2025-9203", "1", G, "GE, S.A.", "120.00", BUYER_ONE, "2025-01-12"),
    # The same awardee in lower case, in another lot of the same notice.
    ("BOE-B-2025-9203", "2", G.lower(), "GE, S.A.", "80.00", BUYER_ONE, "2025-01-12"),
    ("BOE-B-2025-9204", None, C, "CE, S.L.", "200.00", BUYER_ONE, "2025-01-13"),
    ("BOE-B-2025-9205", None, "****6603*", "PERSONA ENMASCARADA", "70.00", BUYER_ONE,
     "2025-01-14"),
    # A lot of three keyed awardees, one ceiling.
    ("BOE-B-2025-9206", "1", A, "ALFA, S.A.", "1000.00", BUYER_ONE, "2025-01-15"),
    ("BOE-B-2025-9206", "1", B, "BETA, S.L.", "1000.00", BUYER_ONE, "2025-01-15"),
    ("BOE-B-2025-9206", "1", H, "HACHE, S.L.", "1000.00", BUYER_ONE, "2025-01-15"),
    ("BOE-B-2025-9207", None, A, "ALFA, S.A.", "500.00", BUYER_TWO, "2025-01-16"),
    ("BOE-B-2025-9208", None, B, "BETA, S.L.", "400.00", BUYER_TWO, "2025-02-03"),
    ("BOE-B-2025-9209", None, B, "BETA, S.L.", "50.00", BUYER_ONE, "2025-02-04"),
    ("BOE-B-2025-9210", None, None, "PERSONA SIN NIF", "76.00", BUYER_THREE, "2025-01-17"),
    # A contract of A with no buyer: in none of the three.
    ("BOE-B-2025-9211", None, A, "ALFA, S.A.", "33.00", None, "2025-01-18"),
    # The tombstone counts nowhere.
    ("BOE-B-2025-9299", None, A, "ALFA, S.A.", "99999.00", BUYER_ONE, "2025-02-05"),
)


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _contract(i: int, document_id, lot, nif, name, face_amount, buyer) -> dict:
    """A `contracts` row with the same keys in all, because `_seed_contracts` takes the columns
    from the first."""
    return {
        "document_id": document_id, "lot": lot, "awardee_nif": nif,
        "awardee_raw": name, "award_amount": Decimal(face_amount),
        "buyer_nif": buyer, "row_hash": f"{92_000 + i:064x}",
    }


@pytest.fixture
def seeded(conn):
    """The rows of `ROWS`, each notice with its day in L0, and the tombstone closed.

    Buyer one (Q2826000H). Lot money: 500 + 300 + 120 + 80 + 200 + 70 (mask) + 1,000 (9206,
    once) + 50 = 2,320. Own per keyed awardee: A 500 (9206 is shared: 0), B 300 + 50 = 350, G
    120 + 80 = 200, C 200, H 0. Five keyed awardees; top 3 = 500 + 350 + 200 = 1,050 (G and C
    tie for third place: one enters, never both, which would give 1,250).

    Buyer two (S2801213F): A 500, B 400; 900, top 3 900. Buyer three (S2830149G): one contract
    of 76 with no NIF: 0 awardees, top 3 null. 9211 (A, 33, no `buyer_nif`) is in no view.

    Per awardee: A, 3 contracts (9201, 9206, 9207) in 2 buyers, own 500 + 500, the main one is
    a tie and the lower `buyer_nif` wins, Q2826000H; shared 1,000. B, 4 contracts (9202, 9206,
    9209, 9208), own 350 + 400, main S2801213F (money decides, not the NIF); shared 1,000. C, 1,
    200. G, 2 (both lots of 9203), 200. H, 1, only the shared lot: own 0, shared 1,000, and no
    main buyer.

    January: all but 9208, 9209 and the tombstone. February: 9208 and 9209."""
    _seed_contracts(conn, [_contract(i, *row[:-1]) for i, row in enumerate(ROWS)])
    for document_id, day in dict((f[0], f[-1]) for f in ROWS).items():
        _add_notice(conn, document_id, day)
    conn.execute("UPDATE contracts SET valid_to = now() WHERE document_id = 'BOE-B-2025-9299'")
    conn.commit()
    return conn


class TestTheBuyerTop3:
    QUERY = "SELECT * FROM v_metric_buyer_concentration_top3 ORDER BY buyer_nif"

    def test_the_rows_are_exact(self, seeded):
        assert read_with_period(seeded, self.QUERY) == [
            ("contracts", BUYER_ONE, 5, Decimal("2320.00"), Decimal("1050.00")),
            ("contracts", BUYER_TWO, 2, Decimal("900.00"), Decimal("900.00")),
            ("contracts", BUYER_THREE, 0, Decimal("76.00"), None),
        ]

    def test_top1_top3_and_euros_in_order_against_concentration(self, seeded):
        # The same denominator and awardees as `v_metric_buyer_concentration`, and
        # top1 <= top3 <= euros.
        rows = read_with_period(
            seeded,
            "SELECT t.buyer_nif, t.awardees, c.awardees, t.euros, c.euros,"
            "       c.top1_euros, t.top3_euros"
            "  FROM v_metric_buyer_concentration_top3 AS t"
            "  FULL JOIN v_metric_buyer_concentration AS c USING (buyer_nif)"
            " ORDER BY buyer_nif",
        )
        assert len(rows) == 3
        for buyer, n, n_c, euros, euros_c, top1, top3 in rows:
            assert (n, euros) == (n_c, euros_c), buyer
            if top1 is None:
                assert top3 is None, buyer
            else:
                assert top1 <= top3 <= euros, buyer


class TestAwardeeDependency:
    def test_the_rows_are_exact(self, seeded):
        # Neither the mask nor the null NIF has a row.
        assert read_with_period(
            seeded, "SELECT * FROM v_metric_awardee_dependency ORDER BY nif"
        ) == [
            ("contracts", A, 3, 2, Decimal("1000.00"), Decimal("500.00"), BUYER_ONE,
             Decimal("1000.00")),
            ("contracts", C, 1, 1, Decimal("200.00"), Decimal("200.00"), BUYER_ONE,
             Decimal("0")),
            ("contracts", H, 1, 1, Decimal("0"), Decimal("0"), None,
             Decimal("1000.00")),
            ("contracts", B, 4, 2, Decimal("750.00"), Decimal("400.00"), BUYER_TWO,
             Decimal("1000.00")),
            ("contracts", G, 2, 1, Decimal("200.00"), Decimal("200.00"), BUYER_ONE,
             Decimal("0")),
        ]


class TestBuyerAwardeePairs:
    QUERY = "SELECT * FROM v_metric_buyer_awardee_pairs ORDER BY buyer_nif, nif"

    def test_the_rows_are_exact(self, seeded):
        # G: two lots of a notice, 2 contracts and 1 notice. B in buyer one: 9202, 9206
        # (January) and 9209 (February), 3 notices in 2 months.
        assert read_with_period(seeded, self.QUERY) == [
            ("contracts", BUYER_ONE, A, 2, 2, 1, Decimal("500.00"), Decimal("1000.00")),
            ("contracts", BUYER_ONE, C, 1, 1, 1, Decimal("200.00"), Decimal("0")),
            ("contracts", BUYER_ONE, H, 1, 1, 1, Decimal("0"), Decimal("1000.00")),
            ("contracts", BUYER_ONE, B, 3, 3, 2, Decimal("350.00"), Decimal("1000.00")),
            ("contracts", BUYER_ONE, G, 2, 1, 1, Decimal("200.00"), Decimal("0")),
            ("contracts", BUYER_TWO, A, 1, 1, 1, Decimal("500.00"), Decimal("0")),
            ("contracts", BUYER_TWO, B, 1, 1, 1, Decimal("400.00"), Decimal("0")),
        ]

    def test_a_pair_without_any_day_in_l0_stays_with_null_months(self, conn):
        # A notice with no row in L0 adds no month and the pair stays; with no known month
        # `distinct_months` is null and not 0.
        _seed_contracts(conn, [_contract(0, "BOE-B-2025-9301", None, A, "ALFA, S.A.",
                                         "10.00", BUYER_ONE)])
        conn.commit()
        assert read_with_period(conn, self.QUERY) == [
            ("contracts", BUYER_ONE, A, 1, 1, None, Decimal("10.00"), Decimal("0")),
        ]

    def test_a_contract_without_buyer_does_not_go_in(self, seeded):
        # 9211: no pair without a buyer, and A keeps three contracts in two buyers.
        assert read_with_period(seeded, "SELECT count(*) FROM v_metric_buyer_awardee_pairs"
                                " WHERE buyer_nif IS NULL") == [(0,)]
        assert read_with_period(seeded, "SELECT contracts, buyers, euros"
                                "  FROM v_metric_awardee_dependency"
                                f" WHERE nif = '{A}'") == [(3, 2, Decimal("1000.00"))]

    def test_a_notice_with_two_days_counts_its_month_and_inflates_nothing(self, conn):
        # The aggregate admits a notice downloaded on 31 January and again on 1 February:
        # without a period, two months and one contract; in each month it enters and counts
        # that month only.
        _seed_contracts(conn, [_contract(0, "BOE-B-2025-9302", None, A, "ALFA, S.A.",
                                         "10.00", BUYER_ONE)])
        _add_notice(conn, "BOE-B-2025-9302", "2025-01-31")
        _add_notice(conn, "BOE-B-2025-9302", "2025-02-01")
        conn.commit()
        query = ("SELECT contracts, notices, distinct_months, euros"
                 "  FROM v_metric_buyer_awardee_pairs")
        assert read_with_period(conn, query) == [(1, 1, 2, Decimal("10.00"))]
        assert read_with_period(conn, query, JANUARY) == [(1, 1, 1, Decimal("10.00"))]
        assert read_with_period(conn, query, FEBRUARY) == [(1, 1, 1, Decimal("10.00"))]


class TestPeriod:
    """The top 3, the main buyer and `distinct_months` are computed inside the period."""

    def test_in_january(self, seeded):
        # Without 9208 and 9209. Buyer one: 2,320 - 50 = 2,270; B 300; top 3 500 + 300 + 200 =
        # 1,000. Buyer two: only A. B: 9202 and 9206, one buyer, which becomes the main one.
        assert read_with_period(seeded, TestTheBuyerTop3.QUERY, JANUARY) == [
            ("contracts", BUYER_ONE, 5, Decimal("2270.00"), Decimal("1000.00")),
            ("contracts", BUYER_TWO, 1, Decimal("500.00"), Decimal("500.00")),
            ("contracts", BUYER_THREE, 0, Decimal("76.00"), None),
        ]
        assert read_with_period(
            seeded,
            f"SELECT * FROM v_metric_awardee_dependency WHERE nif = '{B}'", JANUARY,
        ) == [("contracts", B, 2, 1, Decimal("300.00"), Decimal("300.00"), BUYER_ONE,
               Decimal("1000.00"))]

    def test_a_pair_in_two_months_is_one_in_each_month(self, seeded):
        query = ("SELECT contracts, notices, distinct_months, euros, shared_euros"
                 "  FROM v_metric_buyer_awardee_pairs"
                 f" WHERE buyer_nif = '{BUYER_ONE}' AND nif = '{B}'")
        assert read_with_period(seeded, query) == [(3, 3, 2, Decimal("350.00"), Decimal("1000.00"))]
        assert read_with_period(seeded, query, JANUARY) == [
            (2, 2, 1, Decimal("300.00"), Decimal("1000.00"))]
        assert read_with_period(seeded, query, FEBRUARY) == [(1, 1, 1, Decimal("50.00"), Decimal("0"))]

    @pytest.fixture
    def with_february_1(self, seeded):
        """`seeded` plus a contract of A in buyer two whose notice came out on 1 February, the
        first day outside January. An inclusive `until` would put it in January."""
        _seed_contracts(seeded, [_contract(50, "BOE-B-2025-9212", None, A, "ALFA, S.A.",
                                           "1000.00", BUYER_TWO)])
        _add_notice(seeded, "BOE-B-2025-9212", "2025-02-01")
        seeded.commit()
        return seeded

    @pytest.mark.parametrize("view_name", NEW_VIEWS)
    @pytest.mark.parametrize("month", [JANUARY, FEBRUARY], ids=["january", "february"])
    def test_one_month_is_the_view_of_that_month_alone(self, with_february_1, view_name, month):
        # The view with a period is the view without one over the contracts of that period. The
        # others are closed in a transaction that is undone; no lot is split.
        seeded = with_february_1
        query = f"SELECT * FROM {view_name}"
        with_period = sorted(read_with_period(seeded, query, month), key=repr)
        since, until = month
        try:
            seeded.execute(
                "UPDATE contracts SET valid_to = now() WHERE valid_to IS NULL"
                " AND document_id NOT IN (SELECT document_id FROM l0_documents"
                "                           WHERE day_window >= %s AND day_window < %s)",
                (since, until),
            )
            only_the_month = sorted(seeded.execute(query).fetchall(), key=repr)
        finally:
            seeded.rollback()
        assert with_period, view_name
        assert with_period == only_the_month, view_name
