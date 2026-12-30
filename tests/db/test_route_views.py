"""The route views of `0027`.

Three ESTADO calls and three LOCAL ones plus a LOCAL tombstone of 900 that counts
nowhere. After classifying, an AUTONOMICA call of 5 is seeded without a route: out of
the range and inside the companion figures.
"""

from decimal import Decimal

import pytest

from boe_agent.db.routes import classify_routes
from boe_agent.domain.route_classifier import VERSION
from tests.db.test_routes import OPEN_CALL, DIRECT, GROUPS, ICO, _grant
from tests.db.test_views import _seed_grants, _everything

pytestmark = pytest.mark.db

#: Titles whose class under `regex-v1` is checked: R1, R6 and R3.
AGREEMENT = "CONVENIO DE COLABORACION CON LA ENTIDAD Y"
ASSOCIATION = "SUBVENCION A LA ASOCIACION DE VECINOS SAN ROQUE"
PRIZES = "CONVOCATORIA DE PREMIOS 2025"

COLUMNS = (
    "ledger", "version", "level1", "calls", "euros",
    "direct_award_calls", "direct_award_euros",
    "r5_calls", "r5_euros", "r6_calls", "r6_euros",
    "competitive_calls", "competitive_euros",
    "agreement_calls", "agreement_euros",
    "undetermined_calls", "undetermined_euros",
)
ZERO = Decimal("0")


def _e(euros: str) -> dict:
    return {"face_amount": Decimal(euros), "aid_equivalent": Decimal(euros)}


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


@pytest.fixture
def seeded(conn):
    _seed_grants(conn, [
        _grant(0, 1, DIRECT, **_e("100.00")),
        _grant(1, 1, DIRECT, **_e("50.00")),
        _grant(2, 2, GROUPS, **_e("30.00")),
        _grant(3, 3, ICO, **_e("1000.00")),
        _grant(4, 4, AGREEMENT, level1="LOCAL", **_e("20.00")),
        _grant(5, 5, OPEN_CALL, level1="LOCAL", **_e("7.00")),
        _grant(6, 6, ASSOCIATION, level1="LOCAL", **_e("3.00")),
        _grant(7, 7, OPEN_CALL, level1="LOCAL", valid_to="2025-01-20 00:00:00+00", **_e("900.00")),
    ])
    classify_routes(conn)
    _seed_grants(conn, [_grant(8, 8, PRIZES, level1="AUTONOMICA", **_e("5.00"))])
    conn.commit()
    return conn


def _metric(conn) -> dict[str, dict]:
    return {
        row[2]: dict(zip(COLUMNS, row))
        for row in _everything(conn, f"SELECT {', '.join(COLUMNS)} FROM v_metric_route")
    }


class TestTheServedVersion:
    def test_one_row_per_current_call_and_another_version_does_not_classify(self, seeded):
        seeded.execute(
            "INSERT INTO call_routes (call_id, version, route_class, rule, method)"
            " VALUES (8, 'regex-test', 'agreement', 'R1', 'test')"
        )
        rows = _everything(
            seeded,
            "SELECT call_id, level1, grants, euros, route_class, rule, version"
            " FROM v_call_route ORDER BY call_id",
        )
        assert rows == [
            (1, "ESTADO", 2, Decimal("150.00"), "direct_award", "R2", VERSION),
            (2, "ESTADO", 1, Decimal("30.00"), "direct_award", "R5", VERSION),
            (3, "ESTADO", 1, Decimal("1000.00"), "undetermined", "none", VERSION),
            (4, "LOCAL", 1, Decimal("20.00"), "agreement", "R1", VERSION),
            (5, "LOCAL", 1, Decimal("7.00"), "competitive", "R7", VERSION),
            (6, "LOCAL", 1, Decimal("3.00"), "direct_award", "R6", VERSION),
            (8, "AUTONOMICA", 1, Decimal("5.00"), None, None, None),
        ]
        seeded.rollback()


class TestTheRange:
    def test_state(self, seeded):
        assert _metric(seeded)["ESTADO"] == {
            "ledger": "grants", "version": VERSION, "level1": "ESTADO",
            "calls": 3, "euros": Decimal("1180.00"),
            "direct_award_calls": 2, "direct_award_euros": Decimal("180.00"),
            "r5_calls": 1, "r5_euros": Decimal("30.00"),
            "r6_calls": 0, "r6_euros": ZERO,
            "competitive_calls": 0, "competitive_euros": ZERO,
            "agreement_calls": 0, "agreement_euros": ZERO,
            "undetermined_calls": 1, "undetermined_euros": Decimal("1000.00"),
        }

    def test_local(self, seeded):
        assert _metric(seeded)["LOCAL"] == {
            "ledger": "grants", "version": VERSION, "level1": "LOCAL",
            "calls": 3, "euros": Decimal("30.00"),
            "direct_award_calls": 1, "direct_award_euros": Decimal("3.00"),
            "r5_calls": 0, "r5_euros": ZERO,
            "r6_calls": 1, "r6_euros": Decimal("3.00"),
            "competitive_calls": 1,
            "competitive_euros": Decimal("7.00"),
            "agreement_calls": 1, "agreement_euros": Decimal("20.00"),
            "undetermined_calls": 0, "undetermined_euros": ZERO,
        }

    def test_the_call_without_route_is_not_there(self, seeded):
        assert set(_metric(seeded)) == {"ESTADO", "LOCAL"}


class TestTheRouteCompanions:
    def _pair(self, conn, figure):
        return _everything(
            conn,
            "SELECT numerator, denominator, population FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = %s AND day_window IS NULL",
            (figure,),
        )

    def test_the_call_without_route_is_counted(self, seeded):
        assert self._pair(seeded, "call without a classified route") == [
            (Decimal("1"), Decimal("7"), "calls with current grants")
        ]
        assert self._pair(seeded, "money of calls without a route") == [
            (Decimal("5.00"), Decimal("1215.00"), "current aid_equivalent euros")
        ]

    def test_an_empty_database_gives_zero_over_zero(self, conn):
        assert self._pair(conn, "call without a classified route") == [
            (ZERO, ZERO, "calls with current grants")
        ]
        assert self._pair(conn, "money of calls without a route") == [
            (ZERO, ZERO, "current aid_equivalent euros")
        ]
