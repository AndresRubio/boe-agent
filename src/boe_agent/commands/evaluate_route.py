"""Measures the award-route regex: `python -m boe_agent.commands.evaluate_route`.

No database, no migration, no network. It scores the three packaged label files and prints the January test
block, the February one and last the development set, seen while writing the regex and so optimistic.
Months are never added.

- Every figure is a pair `n/d = x.x%`, and `0/0 = no rows`.
- Exits 2 if a file is invalid or a non-exempt stratum is short of labels.
"""

from __future__ import annotations

import sys

from boe_agent.domain.route_classifier import (
    CLASS_ORDER, METHOD, VERSION, evaluate,
)
from boe_agent.domain.award_route import (
    UnlabelledSet, Pair, load_labels, load_test_set, load_february_test_set,
)

USAGE = (
    "usage: python -m boe_agent.commands.evaluate_route\n"
    "  (no arguments; scores the route regex on its three label files; no database, no network)"
)


def format_pair(p: Pair) -> str:
    """`n/d = x.x%`, or `0/0 = no rows`."""
    if not p.denominator:
        return f"{p.numerator}/{p.denominator} = no rows"
    return f"{p.numerator}/{p.denominator} = {p.percentage:.1f}%"


def inform(title: str, evaluations) -> None:
    """Prints one block: per stratum the matrix, precision and recall of each class, and the direct share
    labelled against predicted."""
    total = next(e.rows for e in evaluations if e.stratum == "ALL")
    print(f"{title}: {total} calls")
    for e in evaluations:
        if not e.rows:
            print(f"  {e.stratum}: 0 calls (no rows)")
            continue
        print(f"  {e.stratum}: {e.rows} calls")
        print("    matrix (row = labelled, column = predicted): " + " · ".join(CLASS_ORDER))
        for a in CLASS_ORDER:
            print(f"      {a}: " + " · ".join(str(e.matrix[(a, b)]) for b in CLASS_ORDER))
        for route_class in CLASS_ORDER:
            print(
                f"    {route_class}: precision {format_pair(e.precision[route_class])}"
                f" · recall {format_pair(e.recall[route_class])}"
            )
        print(
            f"    direct labelled {format_pair(e.direct_labelled)}"
            f" · predicted {format_pair(e.direct_predicted)}"
        )


def _measure(name: str, load):
    """Loads and evaluates a set, or exits 2. The two are apart so a `ValueError` from the classifier is
    not reported as an unusable file."""
    try:
        labels = load()
    except (ValueError, FileNotFoundError) as exc:
        print(f"cannot evaluate the {name} set: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    try:
        return evaluate(labels)
    except UnlabelledSet as exc:
        print(f"cannot evaluate the {name} set: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def _main() -> None:
    """Loads and scores the three sets before printing, so an unusable one leaves no half output."""
    january = _measure("January test", load_test_set)
    february = _measure("February test", load_february_test_set)
    development = _measure("development", load_labels)
    print(f"classifier: {METHOD} {VERSION}")
    inform("January test (first measure of regex-v1)", january)
    inform("February test (second measure of regex-v1)", february)
    inform("development (seen while writing the regex; optimistic)", development)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("evaluate_route", _main, usage=USAGE)
