"""The planner's estimate with the period read through scalar subqueries over `v_period`.

That no view joins `v_period` again is tied by the catalog
(`tests/db/test_live_definitions.py::TestThePeriodIsReadOnce`).
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from boe_agent.db.grantors import project_grantors
from tests.db.test_metrics import _grant
from tests.db.test_views import _seed_grants

pytestmark = pytest.mark.db

def _read_plan_nodes(plan: dict):
    """The nodes of `plan` outside its `InitPlan`s and `SubPlan`s: grant metrics read the few current
    grants without a NIF through a partial index in an `InitPlan`, small on purpose."""
    yield plan
    for child in plan.get("Plans", []):
        if child.get("Parent Relationship") not in ("InitPlan", "SubPlan"):
            yield from _read_plan_nodes(child)


class TestThePlanOfTheGrantorConcentration:
    """With `CROSS JOIN v_period` the planner saw `current_setting` per row, estimated `rows=2` and
    took a Nested Loop (11 s for the chat role, over its `statement_timeout`; measured). With scalar
    subqueries the estimate is that of a range with unknown ends (0.5 %) and the plan a Hash Join.

    3,000 grants of 20 grantors, `ANALYZE` and no parallel workers, as the chat role has them.
    The 0.2 % threshold sits between 1 row (0.03 %) and 15 (0.5 %)."""

    ROWS = 3_000
    THRESHOLD = Decimal("0.002")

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

    def test_it_does_not_estimate_grants_at_almost_no_rows(self, seeded):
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
            "the plan estimates the read of `grants` at almost no rows, the per row form: "
            + "; ".join(underestimated)
        )
