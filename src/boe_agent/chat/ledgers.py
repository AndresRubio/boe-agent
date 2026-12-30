"""Which ledgers the query of a response read.

Three layers: a `ledger` column in the result, the relations named in the text and, if the
text names none, the plan's. The column never narrows what the query read. The plan errs both
ways: `v_coverage` reads tables of both ledgers even when filtered to one, and a function in
the SELECT list does not appear in it.

`LEDGER_OF` is written here because `chat/` does not import `commands/`; a test requires it
to match `commands.metrics`, except `v_metric_overlap`, which counts here as both.
"""

import re
from collections.abc import Callable

from boe_agent.chat import lexicon

GRANTS = "grants"
CONTRACTS = "contracts"
_C = frozenset({GRANTS})
_K = frozenset({CONTRACTS})

LEDGER_OF: dict[str, frozenset[str]] = {
    # The metric views, as `commands.metrics.LEDGERS`.
    "v_metric_grantor_concentration": _C,
    "v_metric_beneficiary_dependency": _C,
    "v_metric_repeated_pairs": _C,
    "v_metric_composition": _C | _K,
    "v_metric_month_end": _C,
    "v_metric_buyer_concentration": _K,
    # Read only by the `/metrics` page, listed to match `commands.metrics.LEDGERS`.
    "v_metric_buyer_concentration_top3": _K,
    "v_metric_awardee_dependency": _K,
    "v_metric_buyer_awardee_pairs": _K,
    # Crosses both ledgers although its `ledger` column says `contracts` on every row, so
    # `ledgers_read` handles it apart.
    "v_metric_overlap": _C | _K,
    "v_metric_procedure": _K,
    # Only of `/metrics`, too.
    "v_metric_cpv": _K,
    "v_metric_sme": _K,
    "v_metric_route": _C,
    # The other views.
    "v_award": _K,
    # The chat reads a notice's day here; the plan of this view names `l0_documents`.
    "v_published_notice": _K,
    "v_grant_rollup": _C,
    "v_publication_delay": _C,
    "v_call_route": _C,
    "v_swept_windows": _C,
    # The base tables, also those only the plan sees.
    "grants": _C, "quarantine": _C, "entities": _C, "entity_names": _C,
    "grantors": _C, "grantor_spellings": _C, "call_routes": _C,
    "l0_pages": _C, "daily_counts": _C,
    "activities": _C, "beneficiary_types": _C, "purposes": _C,
    "instruments": _C,
    "objectives": _C, "regions": _C, "regulations": _C, "sectors": _C,
    "contracts": _K, "contract_quarantine": _K, "buyers": _K,
    "buyer_spellings": _K,
    "l0_documents": _K, "boe_observations": _K,
    # The flat relations of `demo_chat`.
    "current_grants": _C, "grantor_totals": _C, "beneficiary_totals": _C,
    "contract_lots": _K, "contract_awards": _K, "buyer_totals": _K, "awardee_totals": _K,
    # The searches.
    "search_entities": _C, "search_grantors": _C,
    "search_calls": _C,
    "search_buyers": _K, "search_awardees": _K,
}

_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]*")
# One left-to-right pass, so that a `--` inside a literal is not a comment, nor a `ledger = '…'`
# inside a comment or literal a filter. A quoted identifier is a chunk too, and its name counts.
_CHUNKS = re.compile(
    r"(?P<filter_>\b(?i:ledger)\s*=\s*'(?P<ledger>grants|contracts)'(?!'))"
    rf"|(?P<name>{lexicon.BETWEEN_QUOTES})|{lexicon.STRING}|{lexicon.COMMENT_PATTERN}",
    re.S,
)
# Where a name is an output column: after `AS`, and in an `ORDER BY` up to its first parenthesis.
# Neither can hold a relation, since a subquery needs the parenthesis.
_OUTPUT_COLUMN = re.compile(r'\bas\s+"?[a-z_][a-z0-9_]*|\border\s+by\b[^()]*')
# What stops a `ledger = '…'` from filtering to one ledger.
_NEGATION = re.compile(r"<>|!=|\bnot\b|\bor\b")


def by_column(columns, rows) -> frozenset[str] | None:
    """The values of the `ledger` column, if there is one, there are rows and all are ledgers.
    A value that is not text (a Postgres array, a jsonb dict) is no ledger: `None`."""
    if "ledger" not in columns or not rows:
        return None
    i = list(columns).index("ledger")
    if not all(isinstance(row[i], str) for row in rows):
        return None
    field_values = frozenset(row[i] for row in rows)
    return field_values if field_values <= (_C | _K) else None


def _names(sql: str) -> set[str]:
    """The identifiers of `sql`, in lower case, without literals, comments or output columns."""
    clean = _CHUNKS.sub(lambda m: m[0] if m["filter_"] or m["name"] else " ", sql)
    return set(_IDENTIFIER.findall(_OUTPUT_COLUMN.sub(" ", clean.lower())))


def by_names(sql: str) -> frozenset[str] | None:
    """The ledgers of the relations and functions the text names; a CTE named like a
    table counts, so it errs towards more. `v_coverage` counts as one ledger only if the text
    filters it with `ledger = '…'` for one and has no `<>`, `!=`, `not` or `or`."""
    cited = {m["ledger"] for m in _CHUNKS.finditer(sql) if m["filter_"]}
    names = _names(sql)
    ledgers: set[str] = set()
    for name in names & LEDGER_OF.keys():
        ledgers |= LEDGER_OF[name]
    if "v_coverage" in names:
        one = len(cited) == 1 and not _NEGATION.search(sql.lower())
        ledgers |= cited if one else (_C | _K)
    return frozenset(ledgers) or None


def by_plan(plan) -> frozenset[str]:
    """The ledgers of every `Relation Name` and `Function Name` of an `EXPLAIN (FORMAT JSON)`
    plan."""
    ledgers: set[str] = set()

    def walk(node):
        if isinstance(node, dict):
            for key in ("Relation Name", "Function Name"):
                if node.get(key) in LEDGER_OF:
                    ledgers.update(LEDGER_OF[node[key]])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(plan)
    return frozenset(ledgers)


def ledgers_read(columns, rows, sql: str,
                 plan: Callable[[], object]) -> frozenset[str]:
    """The union of the `ledger` column and what the text names (or, if it names nothing, what
    the plan reads; only then is `plan()` called). The column is written by the query, so it
    never narrows. A composition query filtered to one ledger warns of both on purpose:
    widening the `v_coverage` filter rule is the owner's decision."""
    if "v_metric_overlap" in _names(sql):
        return _C | _K
    return (by_column(columns, rows) or frozenset()) | (
        by_names(sql) or by_plan(plan())
    )
