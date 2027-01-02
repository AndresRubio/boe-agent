"""One entity's dossier: what it received in grants and what it won in contracts, in
two blocks that are never added, plus the coverage rows of both ledgers, all read in
one snapshot. It reads an open connection and writes nothing.

Invariants:
- No field of `Dossier` holds a figure computed from both ledgers.
- Grant money is `aid_equivalent`. Contract money is `own_amount` of `v_award`, and
  a shared lot goes apart in `shared`, never summed.
- A grant belongs to a key by the rule of `entities._resolve`. Under NIF drift it
  can differ, since the stored state no longer holds the old link.
- A contract is a NIF's if `upper(awardee_nif)` is. An `idp:` entity has none.
- CPV figures carry no euros: a notice with several codes counts in each.
- A search spans both ledgers and merges by `key`, never adding their counts.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import psycopg

from boe_agent.db.entities import SOURCE
from boe_agent.db.reading import require_functions, read_several
from boe_agent.db.stored_figures import stored_name
from boe_agent.domain.dossier_input import Nif, Text

#: The relations the dossier reads.
REQUIRED_TABLES = (
    "entities", "entity_names", "grants", "v_award", "v_coverage",
    "v_sme_award", "v_notice_cpv", "v_coverage_pages",
)

#: The two coverage views, the only relations of the dossier that have a stored copy.
_COVERAGE_VIEWS = ("v_coverage", "v_coverage_pages")

#: What `read_dossier(saved=True)` reads: the stored copy where a coverage view was.
STORED_REQUIRED_TABLES = tuple(
    stored_name(table) if table in _COVERAGE_VIEWS else table for table in REQUIRED_TABLES)

#: `require_tables` only looks at relations, so the functions are checked apart.
SEARCH_FUNCTIONS = ("search_entities(text)", "search_awardees(text)")

#: What a search by text needs: it then reads a dossier.
REQUIRED_FUNCTIONS = SEARCH_FUNCTIONS

MAX_CANDIDATES = 20

#: The two `v_coverage` figures that say which days were looked at.
PERIOD_FIGURES = ("windows of the month swept", "summary completeness")


def period_query(relation: str) -> str:
    """The query for the windowed rows of those two figures. `relation` is
    `v_coverage` or its materialized copy, never user input; the parameter `figures`
    is `list(PERIOD_FIGURES)`."""
    return (
        f"SELECT ledger, figure, day_window, numerator, denominator, population FROM {relation}"
        " WHERE day_window IS NOT NULL AND figure = ANY(%(figures)s) ORDER BY ledger DESC, day_window"
    )


PERIOD_QUERY = period_query("v_coverage")


@dataclass(frozen=True)
class UniqueKey:
    """The request is one key (`nif:X` or `idp:N`). `without_dossier` counts the
    contracts that also matched without a whole NIF."""

    key: str
    without_dossier: int = 0


@dataclass(frozen=True)
class Candidates:
    """The request matches several keys: the first `MAX_CANDIDATES` and the true
    `total`. Each row is `(key, name, grant_spellings, grant_occurrences,
    contract_spellings, awards)`, with `None` for the ledger it did not match."""

    rows: tuple[tuple, ...]
    total: int
    without_dossier: int = 0


@dataclass(frozen=True)
class NothingFound:
    """The request matches no key; `without_dossier` counts the contracts that
    matched without a whole NIF."""

    without_dossier: int = 0


@dataclass(frozen=True)
class Header:
    """The row of `entities`; both fields are `None` for a NIF only in contracts."""

    key: str
    preferred_name: str | None
    entity_kind: str | None


@dataclass(frozen=True)
class GrantBlock:
    """What the entity received in current grants, in `aid_equivalent`."""

    n: int
    aid_equivalent: Decimal
    since: date | None
    until: date | None
    by_grantor: tuple[tuple, ...]
    by_call: tuple[tuple, ...]


@dataclass(frozen=True)
class ContractBlock:
    """What the NIF won in current contracts. `n` counts awards (one per lot and
    awardee); `own_amount` sums only the lots it won alone, and `shared` lists the
    others as `(document_id, lot, lot_awardees, lot_amount)`.

    `by_cpv` is `(cpv_code, cpv_labels, notices, lots)`, with `None` codes for what
    has no readable one. `with_sme_flag` defaults to `None`, not 0, so an unread
    block prints no `0/n` line."""

    nif: str
    n: int
    own_amount: Decimal
    notices: int
    by_buyer: tuple[tuple, ...]
    by_notice: tuple[tuple, ...]
    shared: tuple[tuple, ...] = ()
    by_cpv: tuple[tuple, ...] = ()
    with_sme_flag: int | None = None
    flag_per_award: tuple[tuple, ...] = ()


@dataclass(frozen=True)
class NotApplicable:
    """An `idp:` entity has no contract block, which is not an empty result."""

    reason: str = "no NIF, BOE is only matched by NIF"


@dataclass(frozen=True)
class Dossier:
    """The whole dossier. No field holds a figure of both ledgers."""

    header: Header
    grant_spellings: tuple[tuple[str, int], ...]
    boe_spellings: tuple[tuple[str, int], ...]
    grants: GrantBlock
    contracts: ContractBlock | NotApplicable
    companions: tuple[tuple, ...]
    period: tuple[tuple, ...]
    page_companions: tuple[tuple, ...] = ()

    @property
    def is_empty(self) -> bool:
        """Neither ledger has rows for this key."""
        without_contracts = isinstance(self.contracts, NotApplicable) or self.contracts.n == 0
        return self.grants.n == 0 and without_contracts


#: A current grant of this `person_id` carries a NIF, so its grants without one take that NIF.
_HAS_A_NIF = (
    "SELECT FROM grants s WHERE s.valid_to IS NULL AND s.beneficiary_nif IS NOT NULL"
    " AND s.person_id = {person_id}"
)

#: The current grants of `%(key)s`, by the rule of `entities._resolve`: its NIF, else
#: the smallest NIF seen with its `person_id`, else the stored entity's, else `idp:`.
#: `COLLATE "C"` matches Python's `min`, which compares code points.
#:
#: It starts from `%(nif)s` and `%(person_id)s`, the two halves of the key that
#: `query_parameters` takes apart, so every read of `grants` goes through an index.
#: `v_grant_key` states the same rule for all grants at once, and the tests compare the two.
_OWN_GRANTS = f"""
WITH person_ids AS (
    -- The `person_id`s whose grants without a NIF are of this key.
    -- Its smallest NIF is this one. A scalar subquery, as in `v_grant_key`, keeps the planner
    -- from joining all of `grants` to find it.
    SELECT g.person_id
    FROM (SELECT DISTINCT person_id FROM grants
          WHERE valid_to IS NULL AND beneficiary_nif = %(nif)s) AS g
    WHERE (SELECT min(s.beneficiary_nif COLLATE "C") FROM grants s
           WHERE s.valid_to IS NULL AND s.beneficiary_nif IS NOT NULL
             AND s.person_id = g.person_id) = %(nif)s
    UNION
    -- No current grant gives it a NIF, and the stored entity keeps this one.
    SELECT e.person_id
    FROM entities e
    WHERE e.key = %(key)s AND e.nif IS NOT NULL
      AND NOT EXISTS ({_HAS_A_NIF.format(person_id="e.person_id")})
    UNION
    -- Nothing gives it a NIF, and it is the one in an `idp:` key.
    SELECT %(person_id)s::bigint
    WHERE NOT EXISTS ({_HAS_A_NIF.format(person_id="%(person_id)s::bigint")})
      AND NOT EXISTS (SELECT FROM entities e
                      WHERE e.person_id = %(person_id)s::bigint AND e.nif IS NOT NULL)
),
own_grants AS (
    SELECT c.*
    FROM grants c
    WHERE c.valid_to IS NULL AND c.beneficiary_nif = %(nif)s
    UNION ALL
    SELECT c.*
    FROM grants c
    WHERE c.valid_to IS NULL AND c.beneficiary_nif IS NULL
      AND c.person_id IN (SELECT person_id FROM person_ids)
)
"""

_BIGINT = range(-2**63, 2**63)


def _person_id_of(key: str) -> int | None:
    """The `person_id` inside an `idp:` key, or `None` when `key` is not one as the database
    writes it (`'idp:' || person_id`), which no grant can have."""
    if not key.startswith("idp:"):
        return None
    text = key.removeprefix("idp:")
    try:
        number = int(text)
    except ValueError:
        return None
    return number if str(number) == text and number in _BIGINT else None


def query_parameters(key: str) -> dict:
    """The parameters of every dossier query for `key`. `nif` and `person_id` are the key taken
    apart, and at most one of them is not `None`."""
    return {
        "key": key,
        "nif": key.removeprefix("nif:") if key.startswith("nif:") else None,
        "person_id": _person_id_of(key),
        "figures": list(PERIOD_FIGURES),
        "source": SOURCE,
    }


_COMMON_QUERIES = {
    "header": (
        "SELECT key, preferred_name, entity_kind FROM entities WHERE key = %(key)s"
    ),
    "grant_spellings": (
        "SELECT name_raw, occurrences FROM entity_names"
        " WHERE entity_key = %(key)s AND source = %(source)s AND occurrences > 0"
        " ORDER BY occurrences DESC, name_raw"
    ),
    "grants": _OWN_GRANTS + (
        "SELECT count(*), coalesce(sum(aid_equivalent), 0),"
        " min(grant_date), max(grant_date) FROM own_grants"
    ),
    "by_grantor": _OWN_GRANTS + (
        "SELECT level1, level2, level3, count(*), sum(aid_equivalent) FROM own_grants"
        " GROUP BY level1, level2, level3 ORDER BY 5 DESC, 1, 2, 3"
    ),
    "by_call": _OWN_GRANTS + (
        "SELECT call_id, call_title, count(*), sum(aid_equivalent) FROM own_grants"
        " GROUP BY call_id, call_title ORDER BY 4 DESC, 1"
    ),
}


def _unwindowed_query(relation: str) -> str:
    return (
        f"SELECT ledger, figure, day_window, numerator, denominator, population FROM {relation}"
        " WHERE day_window IS NULL ORDER BY ledger DESC, figure"
    )


def _coverage_queries(*, saved: bool) -> dict[str, str]:
    """The three coverage reads of a dossier, from the live views or from their stored copies."""
    coverage, pages = (
        tuple(stored_name(view) for view in _COVERAGE_VIEWS) if saved else _COVERAGE_VIEWS)
    return {
        "companions": _unwindowed_query(coverage),
        "period": period_query(coverage),
        "page_companions": _unwindowed_query(pages),
    }

#: `v_award` holds only current rows. `own_amount` is `NULL` on a shared lot.
_OF_NIF = "FROM v_award WHERE upper(awardee_nif) = %(nif)s"

_CONTRACT_QUERIES = {
    "boe_spellings": (
        f"SELECT awardee_raw, count(*) {_OF_NIF}"
        " GROUP BY awardee_raw ORDER BY 2 DESC, 1"
    ),
    "contracts": (
        "SELECT count(*), coalesce(sum(own_amount), 0), count(DISTINCT document_id)"
        f" {_OF_NIF}"
    ),
    "contracts_by_buyer": (
        f"SELECT buyer_nif, buyer_raw, count(*), sum(own_amount) {_OF_NIF}"
        " GROUP BY buyer_nif, buyer_raw ORDER BY 4 DESC NULLS LAST, 1, 2"
    ),
    "contracts_by_notice": (
        f"SELECT document_id, lot, own_amount {_OF_NIF}"
        " ORDER BY own_amount DESC NULLS LAST, document_id, lot"
    ),
    "shared_contracts": (
        f"SELECT document_id, lot, lot_awardees, lot_amount {_OF_NIF}"
        " AND lot_awardees > 1"
        " ORDER BY lot_amount DESC, document_id, lot"
    ),
    # A code BOE labels two ways shows both; no readable code is the `NULL` row.
    "contracts_by_cpv": (
        "SELECT c.cpv_code,"
        " string_agg(DISTINCT c.cpv_label, ' | ' ORDER BY c.cpv_label),"
        " count(DISTINCT a.document_id), count(*)"
        " FROM v_award AS a"
        " LEFT JOIN v_notice_cpv AS c ON c.document_id = a.document_id"
        " WHERE upper(a.awardee_nif) = %(nif)s"
        " GROUP BY c.cpv_code"
        " ORDER BY 4 DESC, 3 DESC, 1 NULLS LAST"
    ),
    "contracts_sme_flag": (
        "SELECT document_id, lot, is_sme FROM v_sme_award"
        " WHERE upper(awardee_nif) = %(nif)s"
        " ORDER BY own_amount DESC NULLS LAST, document_id, lot"
    ),
}


def _merge(
    in_grants: Sequence[tuple], in_contracts: Sequence[tuple]
) -> tuple[list[tuple], int]:
    """Merges by `key` the rows of `search_entities` (`key, name, spellings,
    occurrences`) and of `search_awardees` into `(ordered candidates,
    without_dossier)`.

    Ordered by grant occurrences, then awards, then key. Not by their sum, which
    would add the two ledgers."""
    by_key: dict[str, list] = {}
    for key, name, spellings, occurrences in in_grants:
        by_key[key] = [key, name, spellings, occurrences, None, None]
    without_dossier = 0
    for key, _nif, name, spellings, awards, with_dossier, _doc, _lot in in_contracts:
        if not with_dossier:
            without_dossier += 1
            continue
        row = by_key.setdefault(key, [key, name, None, None, None, None])
        row[4], row[5] = spellings, awards

    def sort_order(row: list) -> tuple:
        return (row[3] is None, -(row[3] or 0), row[5] is None, -(row[5] or 0), row[0])

    return [tuple(row) for row in sorted(by_key.values(), key=sort_order)], without_dossier


def resolve(conn: psycopg.Connection, entry: Nif | Text) -> UniqueKey | Candidates | NothingFound:
    """From a request to one key, a list of candidates or nothing; it never picks
    among several. A `Nif` resolves without a query, since one known only from
    contracts has a dossier and no row in `entities`. Raises `IncompleteSchema`.
    Both of its read transactions are rolled back."""
    if isinstance(entry, Nif):
        return UniqueKey(f"nif:{entry.value}")
    require_functions(conn, tables=REQUIRED_TABLES, signatures=REQUIRED_FUNCTIONS)
    rows = read_several(
        conn,
        tables=REQUIRED_TABLES,
        queries={
            "grants": (
                "SELECT key, preferred_name, matching_spellings, matching_occurrences"
                " FROM search_entities(%s)",
                (entry.value,),
            ),
            "contracts": ("SELECT * FROM search_awardees(%s)", (entry.value,)),
        },
    )
    candidates, without_dossier = _merge(rows["grants"], rows["contracts"])
    if not candidates:
        return NothingFound(without_dossier)
    if len(candidates) == 1:
        return UniqueKey(candidates[0][0], without_dossier)
    return Candidates(tuple(candidates[:MAX_CANDIDATES]), len(candidates), without_dossier)


def read_dossier(
    conn: psycopg.Connection, key: str, *, saved: bool = False,
    tables: Sequence[str] | None = None,
) -> Dossier:
    """Reads the dossier of `key` in one `REPEATABLE READ` snapshot, rolled back on
    exit, so totals and companion figures describe the same state.

    `saved` reads the coverage from `mv_coverage` and `mv_coverage_pages`, which are as
    old as the copy; the entity's own totals are live either way. `tables` is what must
    exist, by default what the chosen read names. Raises `IncompleteSchema` if one is
    missing."""
    if tables is None:
        tables = STORED_REQUIRED_TABLES if saved else REQUIRED_TABLES
    parameters = query_parameters(key)
    nif = parameters["nif"]
    queries = {**_COMMON_QUERIES, **_coverage_queries(saved=saved)}
    if nif is not None:
        queries.update(_CONTRACT_QUERIES)
    rows = read_several(
        conn,
        tables=tables,
        queries={
            name: (sql, parameters if "%(" in sql else None)
            for name, sql in queries.items()
        },
    )

    header = rows["header"]
    n, euros, since, until = rows["grants"][0]
    contracts: ContractBlock | NotApplicable = NotApplicable()
    if nif is not None:
        m, awarded, notices = rows["contracts"][0]
        markers = tuple(rows["contracts_sme_flag"])
        contracts = ContractBlock(
            nif, m, awarded, notices,
            tuple(rows["contracts_by_buyer"]), tuple(rows["contracts_by_notice"]),
            tuple(rows["shared_contracts"]),
            by_cpv=tuple(rows["contracts_by_cpv"]),
            with_sme_flag=sum(1 for *_, is_sme in markers if is_sme is True),
            flag_per_award=markers,
        )
    return Dossier(
        header=Header(key, *header[0][1:]) if header else Header(key, None, None),
        grant_spellings=tuple(rows["grant_spellings"]),
        boe_spellings=tuple(rows.get("boe_spellings", ())),
        grants=GrantBlock(
            n, euros, since, until,
            tuple(rows["by_grantor"]), tuple(rows["by_call"]),
        ),
        contracts=contracts,
        companions=tuple(rows["companions"]),
        period=tuple(rows["period"]),
        page_companions=tuple(rows["page_companions"]),
    )
