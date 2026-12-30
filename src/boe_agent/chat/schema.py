"""What each demo role reads and what the model sees: one list for both.

Only `schema_text_of` (the catalogue) and `closed_lists` (the values of a few columns of the
chat views) read the database. `demo_roles.sql` holds between `START_MARKER` and
`END_MARKER` what `permissions_block` generates, and a test requires them to be equal.

The chat does not read `public`: it reads `CHAT_SCHEMA`, one view per relation of
`CHAT_RELATIONS` that masks the NIF of natural persons, and one wrapper per function of
`FUNCTIONS`.
"""

from collections import defaultdict

from psycopg import errors
from psycopg.sql import SQL, Identifier, Literal

from boe_agent.db import stored_figures, runs
from boe_agent.db.migrations import IncompleteSchema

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

#: The base tables the model sees. Not `contracts`: `v_award` carries its useful columns and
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

CHAT_RELATIONS = VIEWS + CHAT_TABLES

#: The schema the chat role reads. `contracts` has no view there: `search_awardees`, which
#: reads it, runs as its owner (`SECURITY DEFINER`).
CHAT_SCHEMA = "demo_chat"

#: Columns a view of `CHAT_SCHEMA` leaves out. The two money columns invite wrong sums, and
#: the hashes of a grant, computed over the unmasked record, would confirm a guessed NIF.
#: Hiding them does not stop a sum of `lot_amount` without `represents_lot`: only the prompt
#: rule and the description of `v_award` do.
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

#: The stored figures (`mv_`) the pages read without a period. Their `GRANT` is conditional:
#: `demo_roles.sql` also runs on copies that predate them.
STORED_PAGE_RELATIONS = stored_figures.STORED_RELATIONS

#: Tables the pages read only some columns of. `runs` also holds `alerts` and `tallies`,
#: which the web does not show. The `GRANT` is conditional, as above.
PAGE_COLUMNS = {"runs": runs.WEB_COLUMNS}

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

#: What a row of each relation the model sees is, in one line.
DESCRIPTIONS = {
    "v_award": (
        "a current contract (notice, lot, awardee): own_amount per awardee; "
        "per lot, lot_amount where represents_lot"
    ),
    "v_published_notice": (
        "a downloaded BOE notice and its publication day, with or without a current "
        "contract; to count contracts or notices with a contract, join it to v_award"
    ),
    "v_coverage": (
        "one coverage figure (ledger, figure, day_window): numerator over denominator "
        "and the population it measures; never a percentage"
    ),
    "v_grant_rollup": (
        "a current BDNS grant with its grantor_id; the money is "
        "aid_equivalent, without the face amount"
    ),
    "v_metric_composition": (
        "one value of one axis of one ledger: grants by instrument, level1 or entity_kind, "
        "contracts by policy_domain; filter ledger and axis, do not add axes or ledgers"
    ),
    "v_metric_grantor_concentration": (
        "one grantor of grants, only by grantor_id (the name is in "
        "grantors): beneficiaries, euros, euros of the top one and top three, HHI"
    ),
    "v_metric_buyer_concentration": (
        "one buyer of contracts: awardees, euros, unkeyed and "
        "shared euros, euros of the largest and HHI index"
    ),
    "v_metric_beneficiary_dependency": (
        "one beneficiary (key): grantors that pay it, euros and those of the "
        "main grantor"
    ),
    "v_metric_month_end": (
        "one month of grants: euros of the month, of the last day and of the last 3 days"
    ),
    "v_metric_repeated_pairs": (
        "one (grantor, beneficiary) pair: grants, distinct months and euros"
    ),
    "v_metric_procedure": (
        "one contracting procedure (procedures_raw, in the plural: 'Abierto', "
        "'Restringido'…): notices, lots and euros once per lot, and unkeyed euros"
    ),
    "v_metric_route": (
        "one (classifier version, level1): calls and euros per award route "
        "class, as a range; never a share"
    ),
    "v_metric_overlap": (
        "a NIF that is both a grant beneficiary and a contract awardee: "
        "figures of each ledger apart, never added together"
    ),
    "v_publication_delay": (
        "one month of grants: grants and publication delay (min, p50, p90, "
        "max, in days) with its observation horizon"
    ),
    "v_call_route": (
        "one (call, level1) with current grants: grants, euros and its "
        "route class (regex-v1); null class if not classified"
    ),
    "v_swept_windows": (
        "one month of fetched grant windows: swept windows, days in the month "
        "and observation horizon in days"
    ),
    "grants": (
        "one version of a BDNS grant (current if valid_to is null); the "
        "money is aid_equivalent"
    ),
    "entities": (
        "one beneficiary entity of BDNS (key 'nif:…' or 'idp:…'), with its NIF or "
        "person_id and its kind"
    ),
    "entity_names": (
        "one spelling of an entity's name as the source published it "
        "(name_raw), with the times seen"
    ),
    "grantors": (
        "one grantor (payer) of BDNS, by its three normalized levels level1, "
        "level2 and level3"
    ),
    "grantor_spellings": (
        "one raw triple of BDNS levels (level1_raw, level2_raw, level3_raw), with "
        "the times seen and its grantor_id"
    ),
    "buyers": (
        "one BOE buyer by buyer_nif, with its policy_domain and its "
        "current contracts; current_award_amount already counts each lot once"
    ),
    "buyer_spellings": (
        "one raw spelling (name, nuts, department) under a BOE buyer_nif, "
        "with the times seen"
    ),
    "call_routes": (
        "the route class of a call under one classifier version "
        "(call_id, version): class, rule and method"
    ),
    "activities": (
        "one version of an entry of the BDNS activities catalogue (CNAE sections) "
        "(id, description); the current one has a null valid_to"
    ),
    "beneficiary_types": (
        "one version of an entry of the BDNS beneficiary types catalogue "
        "(id, description); the current one has a null valid_to"
    ),
    "purposes": (
        "one version of an entry of the BDNS purposes catalogue (id, "
        "description); the current one has a null valid_to"
    ),
    "instruments": (
        "one version of an entry of the BDNS aid instruments catalogue "
        "(id, description); the current one has a null valid_to"
    ),
    "objectives": (
        "one version of an entry of the BDNS objectives catalogue (id, "
        "description); the current one has a null valid_to"
    ),
    "regions": (
        "one version of a region of the BDNS catalogue (id, description, parent_id, "
        "level); the current one has a null valid_to"
    ),
    "regulations": (
        "one version of an entry of the BDNS regulations catalogue (id, "
        "description); the current one has a null valid_to"
    ),
    "sectors": (
        "one version of an entry of the BDNS sectors catalogue (id, "
        "description); the current one has a null valid_to"
    ),
}


COLUMNS_QUERY = (
    "SELECT table_name, column_name, data_type FROM information_schema.columns"
    " WHERE table_schema = %s AND table_name = ANY(%s)"
    " ORDER BY table_name, ordinal_position"
)


def permissions_block() -> str:
    """The `GRANT` lines of the pages and of the functions the chat views call, and a `SET`
    of `CHAT_RELATIONS_SETTING` with the chat list, one relation per line followed by each
    column of `NON_CHAT_COLUMNS` after a `-`. Fixed order, ending in `\\n`. Pure.

    Generated so that the list the model sees is the one the role grants."""
    lines = [f"GRANT SELECT ON public.{r} TO {PAGES_ROLE};"
             for r in sorted(PAGE_RELATIONS)]
    lines.extend(
        f"DO $$ BEGIN IF to_regclass('public.{t}') IS NOT NULL THEN"
        f" GRANT SELECT ({', '.join(c)}) ON public.{t} TO {PAGES_ROLE}; END IF; END $$;"
        for t, c in sorted(PAGE_COLUMNS.items()))
    lines.extend(
        f"DO $$ BEGIN IF to_regclass('public.{r}') IS NOT NULL THEN"
        f" GRANT SELECT ON public.{r} TO {PAGES_ROLE}; END IF; END $$;"
        for r in sorted(STORED_PAGE_RELATIONS))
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


#: Closed-list columns that the SQL review checks, and the chat relations their values are
#: read from. `v_call_route` and `v_metric_route` also carry `level1`, with the values of
#: `grants`: reading them would slow the start for nothing new.
CLOSED_LISTS = {
    "level1": ("grants", "v_grant_rollup", "grantors"),
    "procedure_raw": ("v_award",),
    "procedures_raw": ("v_metric_procedure",),
    "contract_type_raw": ("v_award",),
}
LIST_QUERY = SQL("SELECT DISTINCT {c} FROM {e}.{r} WHERE {c} IS NOT NULL")
#: The `statement_timeout` of each read of `closed_lists`, inside its transaction only. About
#: 2.5 times the slowest one measured with a cold cache (measurements.md), and the two that
#: scan `grants` fit in the 20 minutes `demo.sh` waits for the web.
LIST_LIMIT = "5min"


def closed_lists(conn) -> dict[str, dict[str, frozenset[str]]]:
    """The distinct non-null values of each column of `CLOSED_LISTS` per relation, read from
    `CHAT_SCHEMA` under `LIST_LIMIT`, not the role's 10 s, which are for the model's SQL.
    Rolls back, and the limit with it. Raises `IncompleteSchema` if a relation or column is
    missing. The values are read from the database because their spelling differs by table."""
    lists: dict[str, dict[str, frozenset[str]]] = {}
    try:
        conn.execute(SQL("SET LOCAL statement_timeout = {}").format(Literal(LIST_LIMIT)))
        for column_name, relations in CLOSED_LISTS.items():
            lists[column_name] = {}
            for relation in relations:
                query = LIST_QUERY.format(
                    c=Identifier(column_name), e=Identifier(CHAT_SCHEMA), r=Identifier(relation))
                try:
                    rows = conn.execute(query).fetchall()
                except (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege) as exc:
                    raise IncompleteSchema(f"the chat cannot see {relation}.{column_name}") from exc
                lists[column_name][relation] = frozenset(str(v) for (v,) in rows)
    finally:
        conn.rollback()
    return lists


def schema_text_of(conn) -> str:
    """Each relation the model sees, in the order of `CHAT_RELATIONS`: `name — description`
    and below it its columns with their types, as the connection sees them in `CHAT_SCHEMA`.
    Read from the catalogue, so a new column appears on its own. Rolls back. Raises
    `IncompleteSchema` if a relation is missing."""
    relations = CHAT_RELATIONS
    try:
        rows = conn.execute(COLUMNS_QUERY, (CHAT_SCHEMA, list(relations))).fetchall()
    finally:
        conn.rollback()
    columns = defaultdict(list)
    for table_name, column_name, kind in rows:
        columns[table_name].append(f"{column_name} {kind}")
    missing = [r for r in relations if r not in columns]
    if missing:
        raise IncompleteSchema(f"the chat cannot see: {', '.join(missing)}")
    return "\n".join(
        f"{r} — {DESCRIPTIONS[r]}\n  {', '.join(columns[r])}" for r in relations
    )
