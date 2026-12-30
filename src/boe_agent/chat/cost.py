"""The cost gate: the estimated cost of a plan against a maximum, before the cursor opens.

Only the root's total cost counts. It is what separates a cartesian product
(`grant a, grant b`: 124,961,094 on the January and February copy) from the most expensive
reference query (145,514). The planner's cost is not time, so the maximum is generous and
the role's `statement_timeout` stays the only clock. `max_cost = 0` turns the gate off.
"""

#: 70 times the most expensive reference query measured and 7 times less than the cheapest
#: cartesian product.
MAX_COST = 10_000_000.0


class UnreadablePlan(Exception):
    """The `EXPLAIN` has no `Total Cost` at the root."""


class TooExpensive(Exception):
    """The estimated cost is over the maximum; `cost` and `max_cost` are the two figures."""

    def __init__(self, cost: float, max_cost: float):
        super().__init__(f"the query is too expensive (estimated cost {cost:.0f},"
                         f" the maximum is {max_cost:.0f})")
        self.cost = cost
        self.max_cost = max_cost


def review(plan, max_cost: float = MAX_COST) -> float:
    """The root `Total Cost` of `plan`; raises `TooExpensive` if it is over `max_cost` (unless
    `max_cost` is 0) and `UnreadablePlan` if there is none."""
    try:
        cost = float(plan[0]["Plan"]["Total Cost"])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise UnreadablePlan("the plan has no Total Cost at the root") from exc
    if max_cost and cost > max_cost:
        raise TooExpensive(cost, max_cost)
    return cost
