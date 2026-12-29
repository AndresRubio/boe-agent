"""The period of `v_coverage`, set by the reader with `SET LOCAL boe.period_since` / `period_until`.

With a period, each row that follows it counts only that period and ends its `population` with
`coverage.PERIOD_MARKER`: grants by `grant_date`, BDNS records and days by `day_window`, contracts
by the BOE day of their notice.

`seeded` covers every branch in January and February 2025 with different figures per month, and
adds L0, queue and BOE days in September 2026. The expected figures are written by hand in
`FIGURES`; the `seeded` docstring says where each one comes from.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from decimal import Decimal

import pytest
from psycopg import sql

from boe_agent.commands.coverage import PERIOD_MARKER
from boe_agent.db.connection import connect_db
from boe_agent.db.grantors import project_grantors
from boe_agent.db.buyers import project_buyers
from boe_agent.db.routes import classify_routes
from boe_agent.chat import execution, schema
from tests.support.demo_database import apply_roles, role_dsn
from tests.db.test_views import (
    EVERY_CASE,
    FORMALIZATION,
    TENDER,
    BUYER_TWO,
    BUYER_ONE,
    _award,
    _quarantine_record,
    _seed_every_case,
    _seed_grants,
    _seed_contracts,
    _seed_entity,
    _seed_boe_observation,
    _seed_fetch,
)
from tests.support.period import read_with_period

pytestmark = pytest.mark.db

JANUARY = ("2025-01-01", "2025-02-01")
FEBRUARY = ("2025-02-01", "2025-03-01")
SEPTEMBER_2026 = ("2026-09-01", "2026-10-01")
#: January 2025 to September 2026: everything seeded with a date.
ALL_SEEDED = ("2025-01-01", "2026-10-01")
NO_DATA = ("2024-01-01", "2024-02-01")

ALPHA = "A08435356"
BETA = "B96863766"
#: With no row in `entities`.
CE = "Q2866001G"

#: When every L0 page was fetched: after all its windows, so all count as swept.
FETCHED = "2026-09-14T10:00:00Z"

#: A lot withdrawn whole (8105 lot 3): its only version is closed.
WHOLLY_WITHDRAWN = ("BOE-B-2025-8105", "3", ALPHA, "ALFA, S.A.", "55.00", BUYER_ONE, "1")
#: The contract of `with_a_contract_without_notice`, with no row in `l0_documents`.
NO_NOTICE = ("BOE-B-2025-8199", None, ALPHA, "ALFA, S.A.", "77.00", BUYER_TWO, "1")

#: The BOE day of each L0 notice (8103, downloaded twice); 8140 is a tender, the rest formalizations.
DAYS = {
    "BOE-B-2025-8101": "2025-01-01",
    "BOE-B-2025-8102": "2025-01-20",
    "BOE-B-2025-8103": "2025-01-31",
    "BOE-B-2025-8160": "2025-01-15",
    "BOE-B-2025-8140": "2025-01-25",
    "BOE-B-2025-8104": "2025-02-01",
    "BOE-B-2025-8105": "2025-02-14",
    "BOE-B-2025-8106": "2025-02-20",
    "BOE-B-2025-8107": "2025-02-28",
    "BOE-B-2025-8108": "2025-02-05",
    "BOE-B-2025-8150": "2025-02-11",
    "BOE-B-2025-8170": "2025-02-12",
}

#: `(ledger, figure) -> (without period, january, february)`, each `(numerator, denominator)`,
#: by hand from the `seeded` docstring. The 31 rows with no window that follow the period.
FIGURES = {
    ("grants", "quarantine"): ((5, 9), (1, 4), (4, 5)),
    ("grants", "quarantine with a current grant"): ((3, 5), (1, 1), (2, 4)),
    ("grants", "unattributed grants"): ((2, 7), (1, 4), (1, 3)),
    ("grants", "unattributed money"): ((8, 625), (5, 115), (3, 510)),
    ("grants", "aid above face amount"): ((1, 7), (0, 4), (1, 3)),
    ("grants", "L0 discards"): ((5, 16), (1, 4), (4, 7)),
    ("grants", "L0 windows not reflected in L1"): ((3, 6), (1, 2), (1, 3)),
    ("grants", "grantor missing from grantors"): ((1, 7), (0, 4), (1, 3)),
    ("grants", "money of beneficiaries without a kind"): ((510, 610), (10, 110), (500, 500)),
    ("grants", "beneficiary missing from entities"): ((1, 5), (0, 3), (1, 2)),
    ("grants", "negative delay"): ((1, 7), (0, 4), (1, 3)),
    ("grants", "days in dead_letter"): ((1, 4), (1, 2), (0, 2)),
    ("grants", "withdrawn records"): ((1, 8), (0, 4), (1, 4)),
    ("grants", "withdrawn money"): ((120, 745), (0, 115), (120, 630)),
    ("grants", "call without a classified route"): ((1, 3), (1, 3), (1, 2)),
    ("grants", "money of calls without a route"): ((50, 625), (40, 115), (10, 510)),
    ("contracts", "quarantine"): ((3, 10), (2, 4), (1, 6)),
    ("contracts", "quarantine with a current contract"): ((1, 3), (1, 2), (0, 1)),
    ("contracts", "L0 formalizations with neither contract nor quarantine"): ((1, 11), (0, 4), (1, 7)),
    ("contracts", "awardee without a key"): ((6, 17), (3, 8), (3, 9)),
    ("contracts", "money without a key"): ((140, 4990), (100, 1850), (40, 3140)),
    ("contracts", "windows whose latest observation failed"): ((2, 6), (1, 2), (0, 2)),
    ("contracts", "buyer missing from buyers"): ((0, 17), (0, 8), (0, 9)),
    ("contracts", "contract without a buyer"): ((0, 17), (0, 8), (0, 9)),
    ("contracts", "days in dead_letter"): ((3, 5), (0, 1), (2, 3)),
    ("contracts", "withdrawn records"): ((2, 19), (1, 9), (1, 10)),
    ("contracts", "withdrawn money"): ((55, 5045), (0, 1850), (55, 3195)),
    ("contracts", "lot without a procedure"): ((1, 11), (0, 5), (1, 6)),
    ("contracts", "lot awarded at 0.00 euros"): ((2, 11), (0, 5), (2, 6)),
    ("contracts", "lot with several awardees"): ((5, 11), (2, 5), (3, 6)),
    ("contracts", "money in shared lots"): ((1550, 4990), (750, 1850), (800, 3140)),
}

#: The three rows with no window and no date; a new figure has to choose. Same with any period.
UNDATED = {
    ("grants", "beneficiary without an entity kind"): (1, 2),
    ("contracts", "buyer without a policy domain"): (1, 2),
    ("contracts", "contract without a publication date"): (0, 17),
}

#: The rows of `seeded` with a window: `(ledger, figure) -> {day_window: (n, d)}`.
BY_WINDOW = {
    ("grants", "L0 discards"): {
        "2025-01-10": (1, 3), "2025-01-31": (0, 1), "2025-02-01": (1, 3), "2025-02-14": (3, 3),
        "2025-02-20": (0, 1), "2026-09-03": (0, 5),
    },
    ("grants", "windows of the month swept"): {
        "2025-01": (2, 31), "2025-02": (3, 28), "2026-09": (1, 30),
    },
    ("contracts", "summary completeness"): {
        "2025-01-02": (5, 5), "2025-02-01": (2, 2), "2025-02-04": (3, 4), "2026-09-06": (1, 1),
    },
}

#: The `contract without a publication date` row of `with_a_contract_without_notice`, as text.
NEW_ROW = (
    "contracts", "contract without a publication date", None, "1", "18",
    "current contracts (without a notice in L0: outside every period)",
)

QUERY = "SELECT ledger, figure, day_window, numerator, denominator, population FROM v_coverage"
#: The rows as text, so that `numeric` compares with its scale.
TEXT_QUERY = ("SELECT ledger, figure, day_window, numerator::text, denominator::text,"
              " population FROM {}")


REFLECTION_FIGURE = "L0 windows not reflected in L1"


def _by_key(rows: list) -> dict:
    """`(ledger, figure, day_window) -> (numerator, denominator, population)`."""
    output = {(l, f, v): (n, d, p) for l, f, v, n, d, p in rows}
    assert len(output) == len(rows), "two rows with the same key"
    return output


def _figure_values(conn, period=None) -> dict:
    return _by_key(read_with_period(conn, QUERY, period))


def _figures_with(conn, adjustments: dict[str, str]) -> dict:
    """`_figure_values` with only `adjustments` set, in a rolled back transaction."""
    try:
        for name, value in adjustments.items():
            conn.execute(sql.SQL("SET LOCAL {} = {}").format(
                sql.Identifier(*name.split(".")), sql.Literal(value)))
        return _by_key(conn.execute(QUERY).fetchall())
    finally:
        conn.rollback()


def _without_window(figure_values: dict) -> dict:
    return {(l, f): pair for (l, f, v), pair in figure_values.items() if v is None}


def _with_window(figure_values: dict) -> dict:
    output: dict = {}
    for (l, f, v), (n, d, _) in figure_values.items():
        if v is not None:
            output.setdefault((l, f), {})[v] = (n, d)
    return output


def _pair(n, d) -> tuple[Decimal, Decimal]:
    return Decimal(n), Decimal(d)


def _c(i: int, day: str, nif: str | None, euros: str, call_title: int, **changes) -> dict:
    """A current grant with its own identity (`id`, `grant_code`, hashes)."""
    row = {
        "id": 930_000 + i,
        "grant_code": f"P{930_000 + i}",
        "content_hash": f"{930_000 + i:064x}",
        "row_hash": f"{930_000 + i:064x}",
        "grant_date": day,
        "registration_date": "2025-03-05",
        "beneficiary_nif": nif,
        "face_amount": Decimal(euros),
        "aid_equivalent": Decimal(euros),
        "call_id": call_title,
        "call_number": f"NC{call_title}",
        "call_title": {1: "CONVOCATORIA", 2: "OTRA CONVOCATORIA",
                       3: "TERCERA CONVOCATORIA"}[call_title],
    }
    row.update(changes)
    return row


def _closed_version(i: int, id_: int, day: str, euros: str, since: str, until: str) -> dict:
    """A closed version of record `id_` (its `grant_code` is `P<id_>`)."""
    return {
        "id": id_, "grant_code": f"P{id_}",
        "content_hash": f"{940_000 + i:064x}", "row_hash": f"{940_000 + i:064x}",
        "grant_date": day, "registration_date": "2025-03-05",
        "beneficiary_nif": ALPHA, "face_amount": Decimal(euros), "aid_equivalent": Decimal(euros),
        "valid_from": since, "valid_to": until,
    }


def _add_notice(conn, document_id: str, day: str, *, downloads: int = 1) -> list:
    """One `l0_documents` row per download; returns their `fetched_at`."""
    content = TENDER if document_id.endswith("8140") else FORMALIZATION
    fetched = []
    for download in range(downloads):
        fetched_at = f"2026-09-14T10:0{download}:00Z"
        conn.execute(
            "INSERT INTO l0_documents (source, endpoint, day_window, document_id,"
            " fetched_at, content, content_hash, source_url, parser_version)"
            " VALUES ('boe', 'notice', %s, %s, %s, %s, %s,"
            " 'https://www.boe.es/x', 'test-coverage-period')",
            (day, document_id, fetched_at, content,
             hashlib.sha256(f"{document_id}/{download}".encode()).hexdigest()),
        )
        fetched.append(fetched_at)
    return fetched


def _quarantine_notice(conn, document_id: str, day: str, fetched_at: str) -> None:
    conn.execute(
        "INSERT INTO contract_quarantine (source, endpoint, day_window, document_id,"
        " fetched_at, invariant, detail, parser_version)"
        " VALUES ('boe', 'notice', %s, %s, %s, 'no_amount', 'synthetic',"
        " 'test-coverage-period')",
        (day, document_id, fetched_at),
    )


def _enqueue(conn, source: str, days: dict[str, str]) -> None:
    for day, state in days.items():
        dead = state == "dead_letter"
        conn.execute(
            "INSERT INTO work_queue (source, day_window, state, attempts, last_error)"
            " VALUES (%s, %s, %s, %s, %s)",
            (source, day, state, 5 if dead else 0, "TransportError" if dead else None),
        )


@pytest.fixture
def seeded(migrated_connection):
    """Both ledgers in January and February 2025, and L0, the queue and BOE also in September 2026.

    Current grants (`_c`), registered on 5 March except g5:

    ===  ==========  =====  =====  ====  =======================================
    g    day         NIF    euros  call  also
    ===  ==========  =====  =====  ====  =======================================
    0    2025-01-10  ALFA   60     1
    1    2025-01-31  BETA   10     1
    2    2025-01-15  -      5      2     unattributed
    3    2025-02-01  BETA   500    1     a closed version before, 2025-01-25, 450
    4    2025-02-10  CE     7      3     CE has no row in `entities`
    5    2025-02-20  -      3      3     face amount 2 (flag), registered on the 19th
                                         (negative delay), another `level2` (no grantor)
    6    2025-01-20  ALFA   40     3
    ===  ==========  =====  =====  ====  =======================================

    January: 4 grants, 115 euros; February: 3, 510 euros. ALFA is `company` and BETA `unclassified`
    (1 of 2 entities with a NIF). Call 3 is seeded after `classify_routes`, so it has no route, and
    grants in both months, as call 1 does with one. W1 is a withdrawn record: two closed versions,
    January's (20, 100 euros) and the last, February's (3, 120 euros). Latest versions: January g0,
    g1, g2, g6 (115 euros); February g3, g4, g5, W1 (630 euros, 120 withdrawn). Filtering before the
    `DISTINCT ON` would make January see g3's closed version and W1's first one as latest.

    Open BDNS quarantine: q1 on 2025-01-10 with g0's `id` and two rows (two `parser_version`, one
    record); q2 on 2025-02-14 without `id`; q3 on 2025-02-20 with g5's `id`; q4 on 2025-02-01 with
    g3's `id` and q5 on 2025-02-01 without. Attempted records are the current grants plus q2 and q5:
    January 4, February 5.

    1 February is the border of the two one-month periods: each table `v_coverage` filters by the
    text of `day_window` has a row that day (q4 and q5, an L0 page, a day in each queue and a BOE
    observation), so a `<` written `<=` puts it in January and a `>=` written `>` drops it.

    BDNS L0, one page per window, `(records, discarded)`: 2025-01-10 (2, 1), 2025-01-31 (1, 0),
    2025-02-01 (2, 1), 2025-02-14 (0, 3), 2025-02-20 (1, 0), 2026-09-03 (5, 0). L1 has 1, 1, 2 (g3
    and q5), 1 (q2), 1 and 0 records: unreflected are 2025-01-10, 2025-02-14 and 2026-09-03.

    Contracts: those of `_seed_every_case` and 8108 (BETA, 2,000, February); withdrawn are GAMMA's
    in 8103 lot 1 (the lot stays live) and all of 8105 lot 3 (55 euros). By `DAYS`, January has
    8101, 8102 and 8103 (8 rows, 5 lots, 1,850 euros) and February 8104-8108 (9 rows, 6 lots, 3,140
    euros). Open quarantine on 8160 (January, no contract), 8103 (January, with contracts) and 8170
    (February, no contract). 8150 (February) is a formalization in L0 with neither.

    BOE, the last observation of each day: 2025-01-02 complete 5/5, 2025-01-03 failure, 2025-02-01
    complete 2/2, 2025-02-04 incomplete 3/4 (after a failure), 2026-09-05 failure, 2026-09-06
    complete 1/1. BDNS queue: 2025-01-05 `dead_letter`, 2025-01-06, 2025-02-01 and 2025-02-07
    done; BOE queue: 2025-01-08 done, 2025-02-01 and 2025-02-09 `dead_letter`, 2025-02-10 pending,
    2026-09-11 `dead_letter`."""
    conn = migrated_connection
    _seed_entity(conn, ALPHA, "EMPRESA ALFA", "company")
    _seed_entity(conn, BETA, "EMPRESA BETA", "unclassified")
    _seed_grants(conn, [
        _c(0, "2025-01-10", ALPHA, "60", 1),
        _c(1, "2025-01-31", BETA, "10", 1),
        _c(2, "2025-01-15", None, "5", 2),
        _c(3, "2025-02-01", BETA, "500", 1),
    ])
    project_grantors(conn)
    classify_routes(conn)
    _seed_grants(conn, [
        _c(4, "2025-02-10", CE, "7", 3),
        _c(5, "2025-02-20", None, "3", 3, face_amount=Decimal("2"), aid_exceeds_face_amount=True,
           registration_date="2025-02-19", level2="MINISTERIO DE Z"),
        _c(6, "2025-01-20", ALPHA, "40", 3),
    ])
    _seed_grants(conn, [
        _closed_version(0, 930_003, "2025-01-25", "450", "2026-09-01", "2026-09-02"),
        _closed_version(1, 930_100, "2025-01-20", "100", "2026-09-01", "2026-09-05"),
        _closed_version(2, 930_100, "2025-02-03", "120", "2026-09-05", "2026-09-10"),
    ])
    for day_window, records, discarded in (
        ("2025-01-10", 2, 1), ("2025-01-31", 1, 0), ("2025-02-01", 2, 1), ("2025-02-14", 0, 3),
        ("2025-02-20", 1, 0), ("2026-09-03", 5, 0),
    ):
        _seed_fetch(conn, day_window, fetched_at=FETCHED, records=records,
                    discarded=discarded, total_elements=records + discarded)
    for parser in ("p1", "p2"):
        _quarantine_record(conn, origin_id=930_000, fetched_at=FETCHED,
                           day_window="2025-01-10", parser_version=parser)
    _quarantine_record(conn, origin_id=None, fetched_at=FETCHED, day_window="2025-02-14",
                       position=1)
    _quarantine_record(conn, origin_id=930_005, fetched_at=FETCHED, day_window="2025-02-20")
    _quarantine_record(conn, origin_id=930_003, fetched_at=FETCHED, day_window="2025-02-01")
    _quarantine_record(conn, origin_id=None, fetched_at=FETCHED, day_window="2025-02-01",
                       position=1)

    _seed_every_case(conn)
    _seed_contracts(conn, [
        _award(40, ("BOE-B-2025-8108", None, BETA, "BETA, S.L.", "2000.00",
                    BUYER_ONE, "1")),
        _award(41, WHOLLY_WITHDRAWN, valid_to="2026-09-23"),
    ])
    assert {case[0] for case in EVERY_CASE} <= set(DAYS)
    fetched = {document_id: _add_notice(conn, document_id, day,
                                        downloads=2 if document_id.endswith("8103") else 1)
               for document_id, day in DAYS.items()}
    for document_id in ("BOE-B-2025-8160", "BOE-B-2025-8103", "BOE-B-2025-8170"):
        _quarantine_notice(conn, document_id, DAYS[document_id], fetched[document_id][0])

    _seed_boe_observation(conn, "2025-01-02", declared=5, stored=5,
                          observed_at="2025-01-02 10:00:00+00")
    _seed_boe_observation(conn, "2025-01-03", outcome="failure",
                          observed_at="2025-01-03 10:00:00+00")
    _seed_boe_observation(conn, "2025-02-01", declared=2, stored=2,
                          observed_at="2025-02-01 10:00:00+00")
    _seed_boe_observation(conn, "2025-02-04", outcome="failure",
                          observed_at="2025-02-04 10:00:00+00")
    _seed_boe_observation(conn, "2025-02-04", declared=4, stored=3,
                          observed_at="2025-02-04 11:00:00+00")
    _seed_boe_observation(conn, "2026-09-05", outcome="failure",
                          observed_at="2026-09-05 10:00:00+00")
    _seed_boe_observation(conn, "2026-09-06", declared=1, stored=1,
                          observed_at="2026-09-06 10:00:00+00")
    _enqueue(conn, "bdns", {"2025-01-05": "dead_letter", "2025-01-06": "done",
                            "2025-02-01": "done", "2025-02-07": "done"})
    _enqueue(conn, "boe", {"2025-01-08": "done", "2025-02-01": "dead_letter",
                           "2025-02-09": "dead_letter",
                           "2025-02-10": "pending", "2026-09-11": "dead_letter"})
    project_buyers(conn)
    conn.commit()
    return conn


@pytest.fixture
def with_a_contract_without_notice(seeded):
    """`seeded` plus 8199: a current contract (ALFA, buyer two, 77 euros, a lot with no number) whose
    notice is not in `l0_documents`."""
    _seed_contracts(seeded, [_award(42, NO_NOTICE)])
    seeded.commit()
    return seeded


class TestEachFigureByMonth:
    @pytest.mark.parametrize("key", FIGURES, ids=lambda key: "/".join(key))
    def test_without_period_in_january_and_february(self, seeded, key):
        everything, january, february = FIGURES[key]
        for period, expected in ((None, everything), (JANUARY, january), (FEBRUARY, february)):
            numerator, denominator, population = _without_window(_figure_values(seeded, period))[key]
            assert (numerator, denominator) == _pair(*expected), (period, key)
            assert population.endswith(PERIOD_MARKER) == (period is not None), population

    def test_the_rows_with_a_window_are_the_periods(self, seeded):
        assert _with_window(_figure_values(seeded)) == {
            key: {v: _pair(*pair) for v, pair in day_windows.items()}
            for key, day_windows in BY_WINDOW.items()
        }
        for period, month in ((JANUARY, "2025-01"), (FEBRUARY, "2025-02"),
                              (SEPTEMBER_2026, "2026-09")):
            assert _with_window(_figure_values(seeded, period)) == {
                key: {v: _pair(*pair) for v, pair in day_windows.items() if v.startswith(month)}
                for key, day_windows in BY_WINDOW.items()
            }, month


class TestPeriodCoveringEverything:
    def test_the_same_figures_and_the_flag_on_the_31(self, seeded):
        without = _figure_values(seeded)
        with_period = _figure_values(seeded, ALL_SEEDED)
        assert without.keys() == with_period.keys()
        assert {k: (n, d) for k, (n, d, _) in with_period.items()} == {
            k: (n, d) for k, (n, d, _) in without.items()}
        flagged = {k for k, (_, _, p) in with_period.items() if p.endswith(PERIOD_MARKER)}
        assert flagged == {(l, f, None) for l, f in FIGURES}
        for key in flagged:
            assert with_period[key][2] == without[key][2] + PERIOD_MARKER, key
        assert {(l, f) for l, f, v in with_period.keys() - flagged if v is None} == set(UNDATED)
        assert not any(p.endswith(PERIOD_MARKER) for _, _, p in without.values())


class TestASingleSetting:
    """`metrics` and `coverage` always set both ends; psql can set one. It is a period open on the
    other side, with the marker, and neither end takes the other's value."""

    def test_since_only_is_from_that_day_on(self, seeded):
        assert _figures_with(seeded, {"boe.period_since": "2025-02-01"}) == _figure_values(
            seeded, ("2025-02-01", "9999-01-01"))

    def test_until_only_is_everything_before(self, seeded):
        # Nothing in `seeded` predates January 2025, so this is January.
        figure_values = _figures_with(seeded, {"boe.period_until": "2025-02-01"})
        assert figure_values == _figure_values(seeded, JANUARY)
        assert {key: (n, d) for key, (n, d, p) in _without_window(figure_values).items()
                if key in FIGURES and p.endswith(PERIOD_MARKER)} == {
            key: _pair(*by_period[1]) for key, by_period in FIGURES.items()}


class TestPeriodWithoutData:
    def test_zero_of_zero_no_window_and_the_three_undated_as_usual(self, seeded):
        figure_values = _figure_values(seeded, NO_DATA)
        assert _with_window(figure_values) == {}
        without_window = _without_window(figure_values)
        assert {key: (n, d) for key, (n, d, _) in without_window.items() if key in FIGURES} == {
            key: _pair(0, 0) for key in FIGURES}
        assert {key: (n, d) for key, (n, d, _) in without_window.items()
                if key not in FIGURES} == {key: _pair(*pair) for key, pair in UNDATED.items()}


class TestAdditiveFiguresSumToTheTotal:
    """Month by month, numerators and denominators add up to the row without a period. September
    2026 is in the sum, because its L0, queue and BOE days are in no 2025 period."""

    NOT_ADDITIVE = {("grants", "call without a classified route")}

    def test_january_february_and_september_add_up_to_no_period(self, seeded):
        without = _without_window(_figure_values(seeded))
        months = [_without_window(_figure_values(seeded, p)) for p in (JANUARY, FEBRUARY, SEPTEMBER_2026)]
        for key in FIGURES.keys() - self.NOT_ADDITIVE:
            for column_name in (0, 1):
                assert sum(month[key][column_name] for month in months) == without[key][column_name], key

    def test_two_month_call_counts_in_each_and_once_in_the_total(
        self, seeded
    ):
        # Calls 1 (with a route) and 3 (without) grant in January and February; 2 only in January.
        key = ("grants", "call without a classified route")
        tallies = [_without_window(_figure_values(seeded, p))[key][:2] for p in (None, JANUARY, FEBRUARY)]
        assert tallies == [_pair(1, 3), _pair(1, 3), _pair(1, 2)]


class TestContractWithoutNotice:
    """A contract whose notice is not in L0 is in every contract figure without a period, in none
    with one, and always in `contract without a publication date`. 8199 is one row, one lot, 77
    euros, one key, one notice with a contract."""

    NO_PERIOD = {
        ("contracts", "quarantine"): (3, 11),
        ("contracts", "awardee without a key"): (6, 18),
        ("contracts", "money without a key"): (140, 5067),
        ("contracts", "buyer missing from buyers"): (0, 18),
        ("contracts", "contract without a buyer"): (0, 18),
        ("contracts", "withdrawn records"): (2, 20),
        ("contracts", "withdrawn money"): (55, 5122),
        ("contracts", "lot without a procedure"): (1, 12),
        ("contracts", "lot awarded at 0.00 euros"): (2, 12),
        ("contracts", "lot with several awardees"): (5, 12),
        ("contracts", "money in shared lots"): (1550, 5067),
    }

    def _expected(self, column_name: int | None) -> dict:
        """`FIGURES` column `column_name`, or `NO_PERIOD` if `None`, plus the row for 8199."""
        expected = {key: _pair(*(self.NO_PERIOD.get(key, figure_values[0]) if column_name is None
                                 else figure_values[column_name]))
                    for key, figure_values in FIGURES.items()}
        expected.update({key: _pair(*pair) for key, pair in UNDATED.items()})
        expected[("contracts", "contract without a publication date")] = _pair(1, 18)
        return expected

    def test_all_without_period_none_with_it_and_always_in_its_own(
        self, with_a_contract_without_notice
    ):
        conn = with_a_contract_without_notice
        for period, column_name in ((None, None), (JANUARY, 1), (FEBRUARY, 2), (ALL_SEEDED, 0)):
            figure_values = {key: (n, d) for key, (n, d, _) in _without_window(_figure_values(conn, period)).items()}
            assert figure_values == self._expected(column_name), period


class TestPeriodDoesNotOutliveItsTransaction:
    def test_the_next_transaction_reads_the_rows_without_a_period(self, with_a_contract_without_notice):
        # After a transaction with `SET LOCAL` the session holds '' and not NULL, which the label
        # and every predicate must read as nothing set.
        conn = with_a_contract_without_notice
        before = Counter(read_with_period(conn, TEXT_QUERY.format("v_coverage")))
        assert read_with_period(conn, "SELECT count(*) FROM v_coverage", JANUARY)
        assert read_with_period(conn, "SELECT current_setting('boe.period_since', true)") == [("",)]
        assert read_with_period(conn, "SELECT since, until, period_label FROM v_period") == [(None, None, "")]
        assert Counter(read_with_period(conn, TEXT_QUERY.format("v_coverage"))) == before


class TestDemoRoles:
    def test_the_pages_set_the_period_and_read_the_flag(self, seeded, container_dsn):
        # The pages role cannot read `v_period`; `v_coverage` reads it with its owner's rights.
        apply_roles(seeded)
        pages = connect_db(role_dsn(container_dsn, seeded.info.dbname, schema.PAGES_ROLE))
        try:
            figure_values = _without_window(_figure_values(pages, FEBRUARY))
        finally:
            pages.close()
        assert {key for key, (_, _, p) in figure_values.items()
                if p.endswith(PERIOD_MARKER)} == set(FIGURES)
        assert figure_values[("grants", "unattributed grants")][:2] == _pair(1, 3)

    def test_the_chat_card_reads_the_rows_without_a_period(
        self, with_a_contract_without_notice, container_dsn
    ):
        # The chat cannot set a period (`set_config` is revoked, its guard passes only a SELECT).
        conn = with_a_contract_without_notice
        owner = read_with_period(conn, "SELECT ledger, figure, numerator, denominator, population"
                                 " FROM v_coverage WHERE day_window IS NULL")
        apply_roles(conn)
        chat = connect_db(role_dsn(container_dsn, conn.info.dbname, schema.CHAT_ROLE))
        try:
            card = execution.coverage_of(chat, {"grants", "contracts"})
        finally:
            chat.close()
        ledger, figure, _, numerator, denominator, population = NEW_ROW
        assert (ledger, figure, Decimal(numerator), Decimal(denominator), population) in card
        assert Counter(card) == Counter(owner)
