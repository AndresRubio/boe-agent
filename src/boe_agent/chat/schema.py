"""What each demo role reads and which of it the model is told about.

Only `schema_text_of` (the catalogue) and `closed_lists` (the values of a few columns of the
chat views) read the database. `demo_roles.sql` holds between `START_MARKER` and
`END_MARKER` what `permissions_block` generates, and a test requires them to be equal.

The chat does not read `public`: it reads `CHAT_SCHEMA`, which has one view per relation of
`CHAT_RELATIONS` and of `FLAT_RELATIONS`, with the NIF of natural persons masked, and one
wrapper per function of `FUNCTIONS`. The prompt describes only `PROMPT_RELATIONS`.
"""

from collections import defaultdict

from psycopg import errors
from psycopg.sql import SQL, Identifier, Literal

from boe_agent.db import stored_figures, runs
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.domain import award_route, entity_kind

PAGES_ROLE = "boe_demo_pages"
CHAT_ROLE = "boe_demo_chat"
#: The owner of the views and functions of `demo_chat`. It cannot log in and reads what the
#: pages read; without it they would run with the superuser's rights.
DEFINER_ROLE = "boe_demo_definer"

VIEWS = (
    "v_award",
    # The day the BOE published a notice, in place of `l0_documents`.
    "v_published_notice",
    "v_coverage",
    "v_grant_rollup",
    "v_metric_composition",
    "v_metric_grantor_concentration",
    "v_metric_buyer_concentration",
    "v_metric_beneficiary_dependency",
    "v_metric_month_end",
    "v_metric_repeated_pairs",
    "v_metric_procedure",
    "v_metric_route",
    "v_metric_overlap",
    "v_publication_delay",
    "v_call_route",
    "v_swept_windows",
)

TAXONOMIES = (
    "activities",
    "beneficiary_types",
    "purposes",
    "instruments",
    "objectives",
    "regions",
    "regulations",
    "sectors",
)

#: The base tables the chat reads. Not `contracts`: `v_award` carries its useful columns and
#: the lot rule, without `award_amount`.
CHAT_TABLES = (
    "grants",
    "entities",
    "entity_names",
    "grantors",
    "grantor_spellings",
    "buyers",
    "buyer_spellings",
    "call_routes",
    *TAXONOMIES,
)

#: The relations of `public` the chat reads. The reference queries of the evaluation use them.
CHAT_RELATIONS = VIEWS + CHAT_TABLES

#: The relations `demo_roles.sql` defines for the model, each with a single grain and nothing to
#: join.
FLAT_RELATIONS = (
    "current_grants",
    "grantor_totals",
    "beneficiary_totals",
    "contract_lots",
    "contract_awards",
    "buyer_totals",
    "awardee_totals",
)

#: What the prompt describes, in its order. The relations of `CHAT_RELATIONS` left out say the
#: same as a flat one in a shape the model got wrong: a join for each date, or a lot's money
#: repeated on every awardee.
PROMPT_RELATIONS = (
    *FLAT_RELATIONS,
    "v_metric_overlap",
    "v_metric_month_end",
    "v_publication_delay",
    "v_coverage",
)

#: The schema the chat role reads. `contracts` has no view there: `search_awardees`, which
#: reads it, runs as its owner (`SECURITY DEFINER`).
CHAT_SCHEMA = "demo_chat"

#: Columns a view of `CHAT_SCHEMA` leaves out. The two money columns invite wrong sums, and
#: the hashes of a grant, computed over the unmasked record, would confirm a guessed NIF.
NON_CHAT_COLUMNS = {
    "grants": ("content_hash", "row_hash", "face_amount"),
    "v_award": ("award_amount",),
}

#: The union of the `REQUIRED_TABLES` of `coverage`, `delays`, `search`, `metrics` and
#: `dossier`: the pages run their code, never the model's SQL. Those not in `VIEWS` are left
#: out of the chat, so its prompt does not change with them.
PAGE_RELATIONS = (
    "work_queue", "grants", "contracts", "contract_quarantine", "grantors",
    "grantor_spellings", "quarantine", "entities", "entity_names", "l0_pages",
    "boe_observations", "buyers", "buyer_spellings", "call_routes", "v_award",
    "v_sme_award", "v_coverage", "v_coverage_pages", "v_notice_cpv",
    "v_metric_composition",
    "v_metric_grantor_concentration",
    "v_metric_buyer_concentration", "v_metric_buyer_concentration_top3",
    "v_metric_awardee_dependency", "v_metric_beneficiary_dependency",
    "v_metric_month_end", "v_metric_buyer_awardee_pairs",
    "v_metric_repeated_pairs", "v_metric_procedure", "v_metric_cpv",
    "v_metric_sme", "v_metric_route", "v_metric_overlap", "v_grantor_delay",
    "v_publication_delay",
    "v_call_route", "v_swept_windows",
)

#: The stored figures (`mv_`) the pages read without a period.
STORED_PAGE_RELATIONS = stored_figures.STORED_RELATIONS

#: Tables the pages read only some columns of. `runs` also holds `alerts` and `tallies`,
#: which the web does not show. The `GRANT` is conditional: a copy may lack the table.
PAGE_COLUMNS = {"runs": runs.WEB_COLUMNS}

#: What the owner of `demo_chat` reads beyond `CHAT_RELATIONS`, for `search_awardees` and the
#: flat relations.
DEFINER_RELATIONS = (
    "contracts",
    "v_award",
    "mv_metric_grantor_concentration",
    "mv_metric_beneficiary_dependency",
    "mv_metric_buyer_concentration",
    "mv_metric_buyer_awardee_pairs",
)

#: The functions that the allowed views and the pages call; a test compares them with what
#: `pg_depend` says the views call.
FUNCTIONS = (
    "search_awardees(text)",
    "search_grantors(text)",
    "search_calls(text)",
    "search_entities(text)",
    "search_buyers(text)",
    "awardee_key(text,text)",
    "normalize_search(text)",
)

#: Functions of `public` that chat views call. PostgreSQL checks EXECUTE on them against who
#: queries the view, not its owner, so the chat role needs it.
CHAT_VIEW_FUNCTIONS = ("awardee_key(text,text)",)

#: The session setting that passes the list of views to create to the `DO` of
#: `demo_roles.sql`, which takes no arguments.
CHAT_RELATIONS_SETTING = "boe_demo.chat_relations"

START_MARKER = "-- start of the block that chat/schema.py generates: do not edit by hand"
END_MARKER = "-- end of the generated block"

#: What a row of each relation of the prompt is, and how to count what it holds where that is
#: not one per row.
DESCRIPTIONS = {
    "current_grants": (
        "one row per current grant (BDNS). Grants: count(*). Beneficiaries:"
        " count(DISTINCT beneficiary_id). Calls: count(DISTINCT call_id)"
    ),
    "grantor_totals": (
        "one row per grantor with the totals of all its grants, without dates"
    ),
    "beneficiary_totals": (
        "one row per beneficiary with the totals of all its grants, without dates"
    ),
    "contract_lots": (
        "one row per lot of a contract notice (BOE), with the money of the lot."
        " Lots: count(*). Notices: count(DISTINCT notice_id)"
    ),
    "contract_awards": (
        "one row per contract, that is, one awardee of one lot. Contracts: count(*)."
        " Companies: count(DISTINCT awardee_nif)"
    ),
    "buyer_totals": (
        "one row per buyer with the totals of all its contracts,"
        " without dates"
    ),
    "awardee_totals": (
        "one row per awardee with a NIF, with the totals of all its contracts,"
        " without dates"
    ),
    "v_metric_overlap": (
        "one row per NIF that is both a grant beneficiary and a contract awardee; its two"
        " moneys are never added together"
    ),
    "v_metric_month_end": (
        "one row per month of grants: euros of the month, of its last day and of its last 3 days"
    ),
    "v_publication_delay": (
        "one row per month of grants: days from the award to its publication (median delay_p50,"
        " 90th percentile delay_p90)"
    ),
    "v_coverage": (
        "one data quality figure of one ledger: numerator out of denominator, never a percentage"
    ),
}


def _one_of(values) -> str:
    """`'a', 'b' or 'c'`."""
    *before, last = (f"'{value}'" for value in values)
    return f"{', '.join(before)} or {last}"


#: What a column holds, beside its name in the prompt, wherever it appears. A list that ends in
#: `…` is open: BOE and BDNS can publish a value nobody has seen.
COLUMN_NOTES = {
    "grant_date": "day of the award",
    "aid_equivalent": "euros",
    "instrument": (
        "'SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN', 'PRÉSTAMO', 'GARANTÍA',"
        " 'VENTAJA FISCAL'…; compare with ILIKE '%préstamo%'"
    ),
    "administration_level": _one_of(sorted(award_route.LEVELS)),
    "administration": "the ministry, the autonomous community, or the province or town",
    "granting_body": "the body inside it that grants",
    "beneficiary_id": "never null, unlike the NIF",
    "beneficiary_kind": _one_of(sorted(entity_kind.KINDS)),
    "award_route": _one_of(sorted(award_route.CLASSES)),
    "publication_date": "day of the notice in the BOE",
    "lot": "'-' if the notice has no lots",
    "lot_amount": "euros",
    "own_amount": "euros won alone; null in a shared lot",
    "awardee_without_key": "the BOE gives no usable NIF",
    "contract_type": "'Obras', 'Servicios', 'Suministros', 'Mixto - Servicios'…",
    "procedure": (
        "'Abierto', 'Restringido', 'Negociado sin publicidad', 'Negociado con publicidad'…;"
        " null if not stated"
    ),
    "buyer_nuts": "region code, 'ES300' is Madrid",
    "department": "the ministry or body the buyer belongs to",
    "month": "'YYYY-MM'",
}
#: The columns that mean something else in one relation.
COLUMN_NOTES_IN = {
    ("contract_lots", "awardees"): "how many share the lot",
    ("buyer_totals", "awardees"): "how many different ones",
    ("awardee_totals", "own_amount"): "euros won alone",
}
#: Columns the prompt leaves out: `ledger` says the same on every row of a metric view.
UNTOLD_COLUMNS = {
    "v_metric_overlap": ("ledger",),
    "v_metric_month_end": ("ledger",),
}


COLUMNS_QUERY = (
    "SELECT table_name, column_name, data_type FROM information_schema.columns"
    " WHERE table_schema = %s AND table_name = ANY(%s)"
    " ORDER BY table_name, ordinal_position"
)


def permissions_block() -> str:
    """The `GRANT` lines of the pages, of what the owner of `demo_chat` reads besides the chat's
    list and of the functions the chat views call, and a `SET`
    of `CHAT_RELATIONS_SETTING` with the chat list of `public`, one relation per line followed by each
    column of `NON_CHAT_COLUMNS` after a `-`. Fixed order, ending in `\\n`. Pure.

    Generated so that the list the tests check is the one the role grants."""
    lines = [f"GRANT SELECT ON public.{r} TO {PAGES_ROLE};"
             for r in sorted(PAGE_RELATIONS + STORED_PAGE_RELATIONS)]
    lines.extend(f"GRANT SELECT ON public.{r} TO {DEFINER_ROLE};"
                 for r in DEFINER_RELATIONS)
    lines.extend(
        f"DO $$ BEGIN IF to_regclass('public.{t}') IS NOT NULL THEN"
        f" GRANT SELECT ({', '.join(c)}) ON public.{t} TO {PAGES_ROLE}; END IF; END $$;"
        for t, c in sorted(PAGE_COLUMNS.items()))
    lines.extend(f"GRANT EXECUTE ON FUNCTION public.{f} TO {PAGES_ROLE};"
                 for f in FUNCTIONS)
    lines.extend(f"GRANT EXECUTE ON FUNCTION public.{f} TO {CHAT_ROLE};"
                 for f in CHAT_VIEW_FUNCTIONS)
    # The owner of the `demo_chat` wrappers calls the `public` functions with its own rights.
    lines.extend(f"GRANT EXECUTE ON FUNCTION public.{f} TO {DEFINER_ROLE};"
                 for f in FUNCTIONS)
    lines.append(f"SET {CHAT_RELATIONS_SETTING} = '")
    lines.extend(" ".join((r, *(f"-{c}" for c in NON_CHAT_COLUMNS.get(r, ()))))
                 for r in sorted(CHAT_RELATIONS))
    lines.append("';")
    return "".join(f"{line}\n" for line in lines)


#: Closed-list columns that the SQL review checks and whose values are read from the database,
#: with the relation they are read from.
CLOSED_LISTS = {
    "administration_level": "current_grants",
    "procedure": "contract_lots",
    "contract_type": "contract_lots",
}
#: The ones the project itself writes, so their values are known without reading.
OWN_LISTS = {
    "beneficiary_kind": entity_kind.KINDS,
    "award_route": award_route.CLASSES,
}
LIST_QUERY = SQL("SELECT DISTINCT {c} FROM {e}.{r} WHERE {c} IS NOT NULL")
#: The `statement_timeout` of each read of `closed_lists`, inside its transaction only. About
#: 2.5 times the slowest one measured with a cold cache (measurements.md), and the one that
#: scans `grants` fits in the 20 minutes `demo.sh` waits for the web.
LIST_LIMIT = "5min"


def closed_lists(conn) -> dict[str, frozenset[str]]:
    """The values of each closed-list column: `OWN_LISTS`, and the distinct non-null ones of
    `CLOSED_LISTS`, read from `CHAT_SCHEMA` under `LIST_LIMIT`, not the role's 10 s,
    which are for the model's SQL. Rolls back, and the limit with it. Raises `IncompleteSchema`
    if a relation or column is missing."""
    lists = dict(OWN_LISTS)
    try:
        conn.execute(SQL("SET LOCAL statement_timeout = {}").format(Literal(LIST_LIMIT)))
        for column_name, relation in CLOSED_LISTS.items():
            query = LIST_QUERY.format(
                c=Identifier(column_name), e=Identifier(CHAT_SCHEMA), r=Identifier(relation))
            try:
                rows = conn.execute(query).fetchall()
            except (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege) as exc:
                raise IncompleteSchema(f"the chat cannot see {relation}.{column_name}") from exc
            lists[column_name] = frozenset(str(v) for (v,) in rows)
    finally:
        conn.rollback()
    return lists


def _column_line(relation: str, column_name: str, kind: str) -> str:
    note = COLUMN_NOTES_IN.get((relation, column_name)) or COLUMN_NOTES.get(column_name)
    return f"  {column_name} {kind}" + (f" -- {note}" if note else "")


def schema_text_of(conn) -> str:
    """Each relation of `PROMPT_RELATIONS`: `name — description` and below it one line per column
    with its type and its note, as the connection sees them in `CHAT_SCHEMA`. Read from the
    catalogue, so a new column appears on its own. Rolls back. Raises `IncompleteSchema` if a
    relation is missing."""
    try:
        rows = conn.execute(COLUMNS_QUERY, (CHAT_SCHEMA, list(PROMPT_RELATIONS))).fetchall()
    finally:
        conn.rollback()
    columns = defaultdict(list)
    for relation, column_name, kind in rows:
        if column_name not in UNTOLD_COLUMNS.get(relation, ()):
            columns[relation].append(_column_line(relation, column_name, kind))
    missing = [r for r in PROMPT_RELATIONS if r not in columns]
    if missing:
        raise IncompleteSchema(f"the chat cannot see: {', '.join(missing)}")
    return "\n".join("\n".join((f"{r} — {DESCRIPTIONS[r]}", *columns[r]))
                     for r in PROMPT_RELATIONS)
