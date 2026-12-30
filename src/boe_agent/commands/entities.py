"""Rebuilds the entity dimension: `python -m boe_agent.commands.entities`.

It projects the whole current table, so it takes no window. Every figure is printed with its denominator
and the name of its population.
"""

from boe_agent.commands.recomputation import recompute
from boe_agent.db.entities import EntitiesResult, project_entities

USAGE = (
    "usage: python -m boe_agent.commands.entities\n"
    "  (no arguments; applies pending migrations and recomputes the beneficiaries in the BOE_AGENT_DSN database)"
)


def _inform(result: EntitiesResult) -> None:
    """Prints the counts and the eight shares."""
    print(
        f"{result.current_grants} current grants; "
        f"entities: {result.entities_new} new, "
        f"{result.entities_updated} updated, "
        f"{result.entities_promoted} promoted, "
        f"{result.entities_released} released, "
        f"{result.entities_retained} retained, "
        f"{result.slumped_entities} slumped; "
        f"spellings: {result.spellings_new} new, "
        f"{result.spellings_updated} updated, "
        f"{result.spellings_retained_at_zero} retained at zero, "
        f"{result.unretainable_spellings} unretainable"
    )
    for label, share in (
        ("preserved recounts", result.preserved_recounts_share),
        ("worst slump", result.worst_slump),
        ("unattributed grants", result.not_attributed_share),
        ("unattributed money", result.unattributed_money_share),
        ("NIF without a legal form", result.nif_without_legal_form_share),
        ("UTEs", result.utes_share),
        ("without an entity kind", result.not_classified_share),
        ("money without an entity kind", result.unclassified_money_share),
    ):
        percentage = (
            "no denominator" if share.percentage is None else f"{share.percentage:.3f}%"
        )
        print(
            f"  {label}: {share.numerator}/{share.denominator} = "
            f"{percentage}  [{share.population}]"
        )


def _main() -> None:
    recompute(project_entities, _inform)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("entities", _main, usage=USAGE, without_arguments=True)
