"""Rebuilds the grantor dimension: `python -m boe_agent.commands.grantors`.

It projects the whole current table, so it takes no window. Every figure is printed with its denominator
and the name of its population.
"""

from boe_agent.commands.recomputation import recompute
from boe_agent.db.grantors import GrantorsResult, project_grantors

USAGE = (
    "usage: python -m boe_agent.commands.grantors\n"
    "  (no arguments; applies pending migrations and recomputes the grantors in the BOE_AGENT_DSN database)"
)


def _inform(result: GrantorsResult) -> None:
    """Prints the counts, the five shares and a line per grantor written without a code for having two."""
    print(
        f"{result.current_grants} current grants; "
        f"grantors: {result.current_grantors} current, "
        f"{result.grantors_new} new, "
        f"{result.grantors_updated} updated, "
        f"{result.grantors_retained_at_zero} retained at zero; "
        f"spellings: {result.spellings_new} new, "
        f"{result.spellings_updated} updated, "
        f"{result.spellings_retained_at_zero} retained at zero; "
        f"{result.distinct_level1s} distinct first levels"
    )
    for label, share in (
        ("coverage", result.coverage_share),
        ("with an INVENTE code", result.with_invente_code_share),
        ("with several spellings", result.with_several_spellings_share),
        ("preserved recounts", result.preserved_recounts_share),
        ("with two INVENTE codes, written without a code", result.inconsistent_share),
    ):
        percentage = (
            "no denominator" if share.percentage is None else f"{share.percentage:.3f}%"
        )
        print(
            f"  {label}: {share.numerator}/{share.denominator} = "
            f"{percentage}  [{share.population}]"
        )
    for levels, codes in result.inconsistent:
        print(f"    {levels}: {', '.join(codes)} -> written without an INVENTE code")


def _main() -> None:
    recompute(project_grantors, _inform)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("grantors", _main, usage=USAGE, without_arguments=True)
