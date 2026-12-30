"""Rebuilds the buyer dimension of BOE: `python -m boe_agent.commands.buyers`.

It projects the whole current table, so it takes no window. Every figure is printed with its denominator
and the name of its population.
"""

from boe_agent.commands.recomputation import recompute
from boe_agent.db.buyers import BuyersResult, project_buyers

USAGE = (
    "usage: python -m boe_agent.commands.buyers\n"
    "  (no arguments; applies pending migrations and recomputes the buyers in the BOE_AGENT_DSN database)"
)


def _inform(result: BuyersResult) -> None:
    """Prints the counts, the nine shares, a line per buyer with several departments and one per buyer
    left unmapped because its codes lead to different domains."""
    print(
        f"{result.current_contracts} current contracts; "
        f"buyers: {result.current_buyers} current, "
        f"{result.buyers_new} new, "
        f"{result.buyers_updated} updated, "
        f"{result.buyers_retained_at_zero} retained at zero; "
        f"spellings: {result.spellings_new} new, "
        f"{result.spellings_updated} updated, "
        f"{result.spellings_retained_at_zero} retained at zero"
    )
    for label, share in (
        ("coverage", result.coverage_share),
        ("contracts with a buyer", result.contracts_with_buyer_share),
        ("with a valid NIF", result.valid_nif_share),
        ("with a domain", result.with_domain_share),
        ("with several spellings", result.with_several_spellings_share),
        ("retained at zero", result.retained_at_zero_share),
        ("distinct domains", result.distinct_domains_share),
        ("with several departments of one domain", result.several_departments_share),
        ("with codes of different domains, written unmapped", result.inconsistent_share),
    ):
        percentage = (
            "no denominator" if share.percentage is None else f"{share.percentage:.3f}%"
        )
        print(
            f"  {label}: {share.numerator}/{share.denominator} = "
            f"{percentage}  [{share.population}]"
        )
    for nif, codes, domain in result.buyers_with_several_departments:
        print(
            f"    {nif}: {', '.join(codes)} -> department left empty, "
            f"domain {domain}"
        )
    for nif, codes in result.inconsistent:
        print(f"    {nif}: {', '.join(codes)} -> different domains, written unmapped")


def _main() -> None:
    recompute(project_buyers, _inform)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("buyers", _main, usage=USAGE, without_arguments=True)
