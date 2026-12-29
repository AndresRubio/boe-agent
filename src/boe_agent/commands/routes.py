"""Classifies the award route of every call: `python -m boe_agent.commands.routes`.

It applies pending migrations, reads titles from `grants`, writes `call_routes`, commits and prints.
No request to a source.

- No split per class and no percentage: the range belongs to `commands/metrics.py`, next to its measured
  error. A lone share here would be the single figure the project rejected.
- A second run in a row writes nothing.
"""

from boe_agent.commands.recomputation import recompute
from boe_agent.db.routes import RoutesResult, classify_routes

USAGE = (
    "usage: python -m boe_agent.commands.routes\n"
    "  (no arguments; applies pending migrations and classifies the calls in the BOE_AGENT_DSN database)"
)


def _inform(result: RoutesResult) -> None:
    """Prints what the pass did and the share of calls with more than one current title."""
    several = result.with_several_titles
    print(
        f"{result.version}: {result.current_calls} calls with"
        f" current grants; {result.new} new, {result.changed} changed,"
        f" {result.unchanged} unchanged; {result.retained} rows retained without"
        " current grants"
    )
    print(
        f"  with more than one current title: {several.numerator}/{several.denominator}"
        f"  [{several.population}]"
    )
    print("  the range and its measured error: python -m boe_agent.commands.metrics")


def _main() -> None:
    """It writes `call_routes`, so it applies pending migrations: on the development database that freezes
    them, which is the owner's call."""
    recompute(classify_routes, _inform)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("routes", _main, usage=USAGE, without_arguments=True)
