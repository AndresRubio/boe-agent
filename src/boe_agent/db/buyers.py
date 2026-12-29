"""The BOE buyer dimension: a `GROUP BY` over the current `contracts` that maintains
`buyers` and `buyer_spellings`. Derived and recomputable, so it is not versioned.

Invariants:
- A buyer is a `buyer_nif` as the source writes it. Names and places live in
  `buyer_spellings`, one row per observed combination.
- Rebuilt by upsert. What stops appearing keeps its row with its counts at zero.
- An empty or shrunken result is an error and nothing is written. No flag skips it.
- Department codes that lead to different domains are not arbitrated: the buyer is
  written unmapped and listed in `inconsistent`.
- The transaction is the caller's.
"""

from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.db import lock, dimension
from boe_agent.domain.grantor import ABSENT, SEPARATOR
from boe_agent.domain.share import Share
from boe_agent.domain.policy_domain import UNMAPPED_DOMAIN, domain_of
from boe_agent.domain.nif import CIF

#: Share of the previous current counts a pass has to keep, or it is refused whole.
#: The same floor as the grantors', over a population of tens of buyers.
BUYERS_SHRINKAGE_THRESHOLD = 0.8

#: Key of the `pg_advisory_xact_lock` that serialises these projections. A literal,
#: because `hash()` differs between processes.
LOCK_KEY = 50_013_0001

_CONTRACT_TABLE = "contracts"
_BUYER_TABLE = "buyers"
_SPELLING_TABLE = "buyer_spellings"

#: The populations this module publishes. Each travels in its `Share`: 18 over
#: buyers and 18 over contracts are different claims.
CONTRACTS_WITH_BUYER_POPULATION = (
    "current contracts with a buyer (contracts WHERE valid_to IS NULL AND "
    "buyer_nif IS NOT NULL)"
)
CONTRACTS_POPULATION = (
    "current contracts (contracts WHERE valid_to IS NULL), with a buyer or not"
)
BUYERS_POPULATION = "current buyers of this pass (distinct buyer_nif)"

#: Population of `retained_at_zero_share`: its numerator is outside
#: `BUYERS_POPULATION`, so over that denominator it could pass 100%.
KNOWN_BUYERS_POPULATION = (
    "known buyers (current and retained distinct buyer_nif)"
)


class BuyersResult(NamedTuple):
    """What one pass did, with its shares and two lists:
    `buyers_with_several_departments` (several codes, one domain) and `inconsistent`
    (codes in different domains, written unmapped and not counted as mapped).

    `coverage_share` and `contracts_with_buyer_share` are two because `buyer_nif` is
    nullable: merged, they would publish 100% over rows that lack a buyer."""

    current_contracts: int
    contracts_with_buyer: int
    current_buyers: int
    buyers_new: int
    buyers_updated: int
    buyers_retained_at_zero: int
    spellings_new: int
    spellings_updated: int
    spellings_retained_at_zero: int
    coverage_share: Share
    contracts_with_buyer_share: Share
    valid_nif_share: Share
    with_domain_share: Share
    with_several_spellings_share: Share
    retained_at_zero_share: Share
    distinct_domains_share: Share
    several_departments_share: Share
    inconsistent_share: Share
    buyers_with_several_departments: tuple[tuple[str, tuple[str, ...], int], ...]
    inconsistent: tuple[tuple[str, tuple[str, ...]], ...]


_Spelling = tuple[str, str | None, str | None, str | None]


class _Buyer:
    """A buyer being built, before it is written."""

    __slots__ = ("nif", "occurrences", "amount", "codes", "spellings")

    def __init__(self, nif: str):
        self.nif = nif
        self.occurrences = 0
        self.amount = Decimal(0)
        self.codes: set[str] = set()
        self.spellings: dict[_Spelling, int] = {}


def _spelling_key(spelling: _Spelling) -> str:
    """The string the generated column `spelling_key` computes, to compare stored
    spellings with the batch."""
    return SEPARATOR.join(
        value if value is not None else ABSENT for value in spelling
    )


# --- reading ------------------------------------------------------------------


def _current_contracts(conn: psycopg.Connection) -> tuple[int, int]:
    """`(all, with_a_buyer)` of the current `contracts`, from its own statement. The
    caller owns the transaction.

    Not the sum of `_l1_aggregate`: if both sides of `coverage_share` came from one
    query, a row the aggregate lost would leave both and the share would stay 100%."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*), count(buyer_nif) FROM {t} "
                "WHERE valid_to IS NULL"
            ).format(t=sql.Identifier(_CONTRACT_TABLE))
        )
        row = cur.fetchone()
        assert row is not None  # an aggregate without GROUP BY always returns a row
        total, with_buyer = row
        return total, with_buyer


def _l1_aggregate(conn: psycopg.Connection) -> list[tuple]:
    """One row per raw buyer quadruple of the current `contracts`, with its NIF, its
    count of awards and its money once per lot. The caller owns the transaction.

    One statement, so no split is published that was never true at once. It sums
    `lot_amount` where `represents_lot`: a lot with several awardees repeats its
    amount on every row."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT buyer_nif, buyer_raw, buyer_nuts, "
            "       department_code, department_raw, "
            "       count(*) AS occurrences, "
            "       coalesce(sum(lot_amount) FILTER (WHERE represents_lot), 0) "
            "         AS amount "
            "FROM v_award WHERE buyer_nif IS NOT NULL "
            "GROUP BY buyer_nif, buyer_raw, buyer_nuts, "
            "         department_code, department_raw"
        )
        return cur.fetchall()


def _stored_buyers(conn: psycopg.Connection) -> dict[str, int]:
    """`buyer_nif -> current_contracts` of what the dimension already holds. The
    caller owns the transaction."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT buyer_nif, current_contracts FROM {t}").format(
                t=sql.Identifier(_BUYER_TABLE)
            )
        )
        return dict(cur.fetchall())


def _stored_spellings(conn: psycopg.Connection) -> dict[tuple[str, str], int]:
    """`(buyer_nif, spelling_key) -> occurrences` of what is stored. The pair is the
    grain of the table. The caller owns the transaction."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT buyer_nif, spelling_key, occurrences FROM {t}").format(
                t=sql.Identifier(_SPELLING_TABLE)
            )
        )
        return {(nif, key): occurrences for nif, key, occurrences in cur.fetchall()}


# --- folding ------------------------------------------------------------------


def _fold(aggregate: list[tuple]) -> dict[str, _Buyer]:
    """The buyers of the raw aggregate, by published NIF.

    Sorted in Python because PostgreSQL's collation depends on the database, and the
    dimension has to be recomputable."""
    buyers: dict[str, _Buyer] = {}
    for nif, name, nuts, dept_code, dept_raw, occurrences, amount in aggregate:
        buyer = buyers.setdefault(nif, _Buyer(nif))
        buyer.occurrences += occurrences
        buyer.amount += amount
        if dept_code is not None:
            buyer.codes.add(dept_code)
        buyer.spellings[(name, nuts, dept_code, dept_raw)] = occurrences
    return dict(sorted(buyers.items()))


def _is_inconsistent(buyer: _Buyer) -> bool:
    """Do the department codes of `buyer` lead to more than one `policy_domain`?
    The domain counts, not the code, because it is what attributes money."""
    return len({domain_of(code) for code in buyer.codes}) > 1


# --- guards -------------------------------------------------------------------


def _verify_not_empty(
    with_buyer: int, buyers: dict[str, _Buyer], sustained: int
) -> None:
    dimension.verify_not_empty(
        len(buyers),
        current_rows=with_buyer,
        sustained=sustained,
        with_current=(
            f"the projection came out empty over {with_buyer} current contracts "
            f"with a buyer: each has a buyer_nif, so zero current buyers is a "
            f"failure of the projection"
        ),
        without_current=(
            f"no current contract has a buyer and the dimension holds {sustained} "
            f"counts of contracts across its current buyers: applying this would "
            f"set them all to zero and return a result that looks normal. Nothing "
            f"is written"
        ),
    )


def _verify_not_shrunk(survivors: int, previous: int) -> None:
    dimension.verify_not_shrunk(
        survivors,
        previous,
        threshold=BUYERS_SHRINKAGE_THRESHOLD,
        threshold_name="BUYERS_SHRINKAGE_THRESHOLD",
        keeps=(
            f"the pass keeps {survivors} of the {previous} counts of current "
            f"contracts the dimension's current buyers held"
        ),
    )


# --- writing ------------------------------------------------------------------


def _upsert_buyers(conn: psycopg.Connection, buyers: dict[str, _Buyer]) -> None:
    """Upserts the buyers on `buyer_nif`. The caller owns the transaction.

    `spellings` counts the current spellings of this pass, not the rows of
    `buyer_spellings`, which also keeps the ones retained at zero."""
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} (buyer_nif, department_code, "
                "  policy_domain, current_contracts, "
                "  current_award_amount, spellings) "
                "VALUES (%(nif)s, %(department)s, %(domain)s, %(occurrences)s, "
                "        %(amount)s, %(spellings)s) "
                "ON CONFLICT (buyer_nif) DO UPDATE SET "
                "  department_code = EXCLUDED.department_code, "
                "  policy_domain = EXCLUDED.policy_domain, "
                "  current_contracts = EXCLUDED.current_contracts, "
                "  current_award_amount = "
                "    EXCLUDED.current_award_amount, "
                "  spellings = EXCLUDED.spellings"
            ).format(t=sql.Identifier(_BUYER_TABLE)),
            [
                {
                    "nif": buyer.nif,
                    "department": _department_of(buyer),
                    "domain": _buyer_domain(buyer),
                    "occurrences": buyer.occurrences,
                    "amount": buyer.amount,
                    "spellings": len(buyer.spellings),
                }
                for buyer in buyers.values()
            ],
        )


def _department_of(buyer: _Buyer) -> str | None:
    """The only `department_code` of the buyer, or `None` if none or several were
    published. Keeping one of several would be choosing a ministry."""
    if len(buyer.codes) != 1:
        return None
    return next(iter(buyer.codes))


def _buyer_domain(buyer: _Buyer) -> int:
    """The `policy_domain` of the buyer: that of its codes if they lead to one,
    `UNMAPPED_DOMAIN` if to several, or that of no code.

    Not `domain_of(_department_of(buyer))`: with several codes the department is
    `None` even when they all map to one domain."""
    if not buyer.codes:
        return domain_of(None)
    if _is_inconsistent(buyer):
        return UNMAPPED_DOMAIN
    return domain_of(min(buyer.codes))


def _retain_buyers_at_zero(conn: psycopg.Connection, nifs: list[str]) -> None:
    """A buyer with no current row keeps its row with its counts at zero.
    `spellings` stays: the table requires `>= 1`. The caller owns the transaction."""
    if not nifs:
        return
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "UPDATE {t} SET current_contracts = 0, "
                "  current_award_amount = 0 WHERE buyer_nif = ANY(%s)"
            ).format(t=sql.Identifier(_BUYER_TABLE)),
            (nifs,),
        )


def _upsert_spellings(conn: psycopg.Connection, buyers: dict[str, _Buyer]) -> None:
    """The raw spellings of this pass with their counts. Written after `buyers`,
    which the FK points to. The caller owns the transaction."""
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} (buyer_nif, buyer_raw, nuts_raw, "
                "  department_code_raw, department_raw, occurrences) "
                "VALUES (%(nif)s, %(name)s, %(nuts)s, %(dept_code)s, "
                "        %(dept_raw)s, %(occurrences)s) "
                "ON CONFLICT (buyer_nif, spelling_key) "
                "DO UPDATE SET occurrences = EXCLUDED.occurrences"
            ).format(t=sql.Identifier(_SPELLING_TABLE)),
            [
                {
                    "nif": buyer.nif,
                    "name": spelling[0],
                    "nuts": spelling[1],
                    "dept_code": spelling[2],
                    "dept_raw": spelling[3],
                    "occurrences": occurrences,
                }
                for buyer in buyers.values()
                for spelling, occurrences in buyer.spellings.items()
            ],
        )


def _retain_spellings_at_zero(
    conn: psycopg.Connection, keys: list[tuple[str, str]]
) -> None:
    """A spelling no longer observed keeps its row with `occurrences = 0`. The caller
    owns the transaction."""
    if not keys:
        return
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "UPDATE {t} SET occurrences = 0 "
                "WHERE buyer_nif = %s AND spelling_key = %s"
            ).format(t=sql.Identifier(_SPELLING_TABLE)),
            keys,
        )


# --- the projection -----------------------------------------------------------


def project_buyers(conn: psycopg.Connection) -> BuyersResult:
    """Recomputes the whole dimension from the current `contracts` and returns the
    result with its shares. Needs `conn.autocommit` False; the caller commits.

    Raises `EmptyDimension` or `ShrunkDimension` before writing anything. It reads
    the whole table because the counts are over all current rows."""
    lock.take_for_recomputation(conn, LOCK_KEY, "project_buyers")

    aggregate = _l1_aggregate(conn)
    total_contracts, contracts_with_buyer = _current_contracts(conn)
    stored = _stored_buyers(conn)
    prior_spellings = _stored_spellings(conn)

    buyers = _fold(aggregate)

    previous = sum(stored.values())
    _verify_not_empty(contracts_with_buyer, buyers, previous)
    survivors = sum(
        dimension.surviving_counts(
            stored, {nif: buyer.occurrences for nif, buyer in buyers.items()}
        ).values()
    )
    _verify_not_shrunk(survivors, previous)

    absent = [
        nif
        for nif, occurrences in stored.items()
        if nif not in buyers and occurrences > 0
    ]
    batch = {
        (buyer.nif, _spelling_key(spelling))
        for buyer in buyers.values()
        for spelling in buyer.spellings
    }
    spellings_to_zero = [
        key
        for key, occurrences in prior_spellings.items()
        if key not in batch and occurrences > 0
    ]

    _upsert_buyers(conn, buyers)
    _retain_buyers_at_zero(conn, absent)
    _upsert_spellings(conn, buyers)
    _retain_spellings_at_zero(conn, spellings_to_zero)

    domains = {_buyer_domain(buyer) for buyer in buyers.values()}
    with_domain = sum(1 for buyer in buyers.values()
                      if _buyer_domain(buyer) != UNMAPPED_DOMAIN)
    several = tuple(
        (buyer.nif, tuple(sorted(buyer.codes)), _buyer_domain(buyer))
        for buyer in buyers.values()
        if len(buyer.codes) > 1 and not _is_inconsistent(buyer)
    )
    inconsistent = tuple(
        (buyer.nif, tuple(sorted(buyer.codes)))
        for buyer in buyers.values()
        if _is_inconsistent(buyer)
    )
    with_valid_nif = sum(1 for nif in buyers if CIF.match(nif))
    with_several = sum(1 for buyer in buyers.values() if len(buyer.spellings) > 1)
    covered = sum(buyer.occurrences for buyer in buyers.values())
    return BuyersResult(
        current_contracts=total_contracts,
        contracts_with_buyer=contracts_with_buyer,
        current_buyers=len(buyers),
        buyers_new=len(set(buyers) - set(stored)),
        buyers_updated=len(set(buyers) & set(stored)),
        buyers_retained_at_zero=len(absent),
        spellings_new=len(batch - set(prior_spellings)),
        spellings_updated=len(batch & set(prior_spellings)),
        spellings_retained_at_zero=len(spellings_to_zero),
        coverage_share=Share(
            covered, contracts_with_buyer, CONTRACTS_WITH_BUYER_POPULATION
        ),
        contracts_with_buyer_share=Share(
            contracts_with_buyer, total_contracts, CONTRACTS_POPULATION
        ),
        valid_nif_share=Share(with_valid_nif, len(buyers), BUYERS_POPULATION),
        with_domain_share=Share(with_domain, len(buyers), BUYERS_POPULATION),
        with_several_spellings_share=Share(with_several, len(buyers), BUYERS_POPULATION),
        retained_at_zero_share=Share(
            len(absent), len(buyers) + len(absent), KNOWN_BUYERS_POPULATION
        ),
        distinct_domains_share=Share(
            len(domains), len(buyers), BUYERS_POPULATION
        ),
        several_departments_share=Share(len(several), len(buyers), BUYERS_POPULATION),
        inconsistent_share=Share(len(inconsistent), len(buyers), BUYERS_POPULATION),
        buyers_with_several_departments=several,
        inconsistent=inconsistent,
    )
