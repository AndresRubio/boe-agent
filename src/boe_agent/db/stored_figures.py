"""The names of the materialized views that store the figures of the pages with no period.

`STORED_VIEWS` repeats `commands.metrics.VIEWS`, because `db/` does not import `commands/`;
`tests/db/test_stored_figures.py` compares them.
"""

from __future__ import annotations

PREFIX = "mv_"


def stored_name(view_name: str) -> str:
    """Returns the name of the materialized view that stores the rows of `view_name`.

    Transaction: none, the database is not touched."""
    return PREFIX + view_name.removeprefix("v_")


#: What `/metrics` and `/coverage` read without a period. `/delays` and `/dossier` read the
#: coverage ones for their coverage lines.
STORED_VIEWS: tuple[str, ...] = (
    "v_coverage",
    "v_coverage_pages",
    "v_metric_grantor_concentration",
    "v_metric_beneficiary_dependency",
    "v_metric_repeated_pairs",
    "v_metric_composition",
    "v_metric_month_end",
    "v_metric_buyer_concentration",
    "v_metric_buyer_concentration_top3",
    "v_metric_awardee_dependency",
    "v_metric_buyer_awardee_pairs",
    "v_metric_overlap",
    "v_metric_procedure",
    "v_metric_cpv",
    "v_metric_sme",
    "v_metric_route",
)

STORED_RELATIONS: tuple[str, ...] = tuple(stored_name(v) for v in STORED_VIEWS)
