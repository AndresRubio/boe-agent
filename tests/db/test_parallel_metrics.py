"""The planner's estimate for the seven grant metrics, whose period predicate has two arms
(each a scalar subquery), so that reading `grants` is not estimated as almost no rows.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from boe_agent.db.grantors import project_grantors
from tests.db.test_metrics import _grant
from tests.db.test_fast_period import _read_plan_nodes
from tests.db.test_views import _seed_grants

pytestmark = pytest.mark.db


class TestThePlanOfTheGrantorConcentration:
    """With the one-arm predicate the planner estimated the read of `grants` at almost no rows and
    took a serial Index Scan even without a period (24 of the 51 s of `metrics` on a demo copy,
    measured). With an `OR` on a parameter the estimate is a large read.

    3,000 grants of 20 grantors, `ANALYZE` and no parallel workers, so only the estimate counts.
    Before, it was 15 rows (0.5 %); now hundreds. The 5 % threshold is far from both."""

    ROWS = 3_000
    THRESHOLD = Decimal("0.05")

    @pytest.fixture
    def seeded(self, migrated_connection):
        conn = migrated_connection
        _seed_grants(
            conn,
            [
                _grant(i, beneficiary_nif=f"A{i % 300:08d}",
                       grant_date=f"2025-0{1 + i % 2}-{1 + i % 28:02d}",
                       level2=f"MINISTERIO {i % 20}")
                for i in range(self.ROWS)
            ],
        )
        project_grantors(conn)
        conn.commit()
        conn.execute("ANALYZE")
        return conn

    def test_it_estimates_grants_as_a_large_read(self, seeded):
        conn = seeded
        try:
            conn.execute("SET LOCAL max_parallel_workers_per_gather = 0")
            row = conn.execute(
                "EXPLAIN (FORMAT JSON) SELECT * FROM v_metric_grantor_concentration"
            ).fetchone()
        finally:
            conn.rollback()
        assert row is not None
        reads = [n for n in _read_plan_nodes(row[0][0]["Plan"])
                 if n.get("Relation Name") == "grants"]
        assert reads, "the plan does not read `grants`"
        underestimated = [
            f"{n['Node Type']}: {n['Plan Rows']} of {self.ROWS}"
            for n in reads
            if Decimal(n["Plan Rows"]) < self.THRESHOLD * self.ROWS
        ]
        assert not underestimated, (
            "the plan estimates the read of `grants` at a tiny fraction, which picks the serial "
            "Index Scan: " + "; ".join(underestimated)
        )
