"""The cost gate: the root `Total Cost` of a plan against the maximum."""

import pytest

from boe_agent.chat import cost

PLAN = [{"Plan": {"Node Type": "Aggregate", "Total Cost": 124961094.55, "Plan Rows": 1,
                  "Plans": [{"Node Type": "Nested Loop", "Total Cost": 100.0}]}}]


def test_a_cheap_query_passes_and_returns_its_cost():
    assert cost.review([{"Plan": {"Total Cost": 145514.06}}], max_cost=10_000_000) == 145514.06


def test_an_expensive_query_raises_with_both_figures():
    with pytest.raises(cost.TooExpensive) as info:
        cost.review(PLAN, max_cost=10_000_000)
    assert info.value.cost == 124961094.55 and info.value.max_cost == 10_000_000
    assert "124961095" in str(info.value) and "10000000" in str(info.value)


def test_a_zero_maximum_turns_the_gate_off():
    assert cost.review(PLAN, max_cost=0) == 124961094.55


def test_a_plan_without_cost_does_not_just_pass():
    # An `EXPLAIN` without `Total Cost` is not a PostgreSQL plan: it is refused.
    with pytest.raises(cost.UnreadablePlan):
        cost.review([{"Plan": {"Node Type": "Result"}}], max_cost=10_000_000)
