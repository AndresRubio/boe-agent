"""The BDNS grantor dimension: a `GROUP BY` over the current `grants` that maintains
`grantors` and `grantor_spellings`. Derived and recomputable, so it is not versioned.

Invariants:
- A grantor is a normalised triple of levels, built by `domain.grantor`. Two are
  never matched by similarity.
- Rebuilt by upsert. What stops appearing keeps its row with its counts at zero.
- An empty or shrunken result is an error and nothing is written. No flag skips it.
- Conflicting `invente_code`s in one grantor are not arbitrated: it is written
  without a code and listed in `inconsistent`.
- The transaction is the caller's.
"""

from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.db import lock, dimension
from boe_agent.domain.grantor import ABSENT, SEPARATOR, grantor_key
from boe_agent.domain.share import Share

#: Share of the previous current counts a pass has to keep, or it is refused whole.
#: Over 421 grantors it is a far lower absolute floor than over the entities.
GRANTORS_SHRINKAGE_THRESHOLD = 0.8

#: Key of the `pg_advisory_xact_lock` that serialises these projections. A literal,
#: because `hash()` differs between processes.
LOCK_KEY = 50_012_0001

_GRANT_TABLE = "grants"
_GRANTOR_TABLE = "grantors"
_SPELLING_TABLE = "grantor_spellings"

#: The populations this module publishes. Each travels in its `Share`: 66 over
#: grantors and 66 over grants are different claims.
GRANTS_POPULATION = (
    "current grants of BDNS (grants WHERE valid_to IS NULL), "
    "not records received from the API"
)
GRANTORS_POPULATION = (
    "current grantors of this pass (distinct triples after normalising)"
)
RECOUNTS_POPULATION = (
    "counts of current grants the dimension held before this pass "
    "(sum of grantors.current_grants)"
)


class GrantorsResult(NamedTuple):
    """What one pass did, with its shares and the `inconsistent` grantors, each with
    its levels and codes.

    An inconsistent grantor is written without a code, so it is not counted in
    `with_invente_code_share`. `distinct_level1s` is published because `0012` does not
    close the set of first levels with a CHECK: a new value shows up there."""

    current_grants: int
    current_grantors: int
    grantors_new: int
    grantors_updated: int
    grantors_retained_at_zero: int
    spellings_new: int
    spellings_updated: int
    spellings_retained_at_zero: int
    distinct_level1s: int
    coverage_share: Share
    with_invente_code_share: Share
    with_several_spellings_share: Share
    preserved_recounts_share: Share
    inconsistent_share: Share
    inconsistent: tuple[tuple[str, tuple[str, ...]], ...]


class _Grantor:
    """A grantor being built, before it is written."""

    __slots__ = ("key", "levels", "occurrences", "aid", "codes", "spellings")

    def __init__(self, key: str, levels: tuple[str, str | None, str | None]):
        self.key = key
        self.levels = levels
        self.occurrences = 0
        self.aid = Decimal(0)
        self.codes: set[str] = set()
        self.spellings: dict[tuple[str, str | None, str | None], int] = {}


def _spelling_key(triple: tuple[str, str | None, str | None]) -> str:
    """The string the generated column `spelling_key` computes, to compare stored
    spellings with the batch without reading them again."""
    level1, level2, level3 = triple
    return SEPARATOR.join(
        (level1, level2 if level2 is not None else ABSENT,
         level3 if level3 is not None else ABSENT)
    )


# --- reading ------------------------------------------------------------------


def _current_grants(conn: psycopg.Connection) -> int:
    """The count of current grants, from its own statement. The caller owns the
    transaction.

    Not the sum of `_l1_aggregate`: if both sides of `coverage_share` came from one
    query, a row the aggregate lost would leave both and the share would stay 100%."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT count(*) FROM {t} WHERE valid_to IS NULL").format(
                t=sql.Identifier(_GRANT_TABLE)
            )
        )
        row = cur.fetchone()
        assert row is not None  # an aggregate without GROUP BY always returns a row
        return row[0]


def _l1_aggregate(conn: psycopg.Connection) -> list[tuple]:
    """One row per raw triple of the current `grants`, with its count, its sum of
    `aid_equivalent` and its distinct `invente_code`s. The caller owns the transaction.

    One statement, because under `READ COMMITTED` several could publish a split that
    was never true at any single instant."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT level1, level2, level3, "
                "       count(*) AS occurrences, "
                "       sum(aid_equivalent) AS aid, "
                "       array_agg(DISTINCT invente_code) "
                "         FILTER (WHERE invente_code IS NOT NULL) AS codes "
                "FROM {t} WHERE valid_to IS NULL "
                "GROUP BY level1, level2, level3"
            ).format(t=sql.Identifier(_GRANT_TABLE))
        )
        return cur.fetchall()


def _stored_grantors(conn: psycopg.Connection) -> dict[str, tuple[int, int]]:
    """`key -> (id, current_grants)` of what the dimension already holds. The caller
    owns the transaction."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT key, id, current_grants FROM {t}").format(
                t=sql.Identifier(_GRANTOR_TABLE)
            )
        )
        return {key: (id_, occurrences) for key, id_, occurrences in cur.fetchall()}


def _stored_spellings(conn: psycopg.Connection) -> dict[str, int]:
    """`spelling_key -> occurrences` of what is stored. The key is unique across the
    table. The caller owns the transaction."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT spelling_key, occurrences FROM {t}").format(
                t=sql.Identifier(_SPELLING_TABLE)
            )
        )
        return dict(cur.fetchall())


# --- folding ------------------------------------------------------------------


def _fold(aggregate: list[tuple]) -> dict[str, _Grantor]:
    """The grantors of the raw aggregate, by normalised key.

    Sorted in Python because PostgreSQL's collation depends on the database, and the
    dimension has to be recomputable."""
    grantors: dict[str, _Grantor] = {}
    for level1, level2, level3, occurrences, aid, codes in aggregate:
        levels = grantor_key(level1, level2, level3)
        key = _spelling_key(levels)
        grantor = grantors.setdefault(key, _Grantor(key, levels))
        grantor.occurrences += occurrences
        grantor.aid += aid
        grantor.codes.update(codes or ())
        grantor.spellings[(level1, level2, level3)] = occurrences
    return dict(sorted(grantors.items()))


def _is_inconsistent(grantor: _Grantor) -> bool:
    """Does `grantor` carry two or more INVENTE codes?"""
    return len(grantor.codes) > 1


def _code_of(grantor: _Grantor) -> str | None:
    """The only `invente_code` of the grantor's rows, or `None` if there is none or
    several. Choosing one would publish a link to INVENTE nobody checked, and
    refusing to write would freeze the whole dimension."""
    return None if _is_inconsistent(grantor) else next(iter(grantor.codes), None)


# --- guards -------------------------------------------------------------------


def _verify_not_empty(
    current_rows: int, grantors: dict[str, _Grantor], sustained: int
) -> None:
    dimension.verify_not_empty(
        len(grantors),
        current_rows=current_rows,
        sustained=sustained,
        with_current=(
            f"the projection came out empty over {current_rows} current grants: "
            f"every current row has level1, so zero current grantors is a failure "
            f"of the projection"
        ),
        without_current=(
            f"there is no current grant and the dimension holds {sustained} counts "
            f"of grants across its current grantors: applying this would set them "
            f"all to zero and return a result that looks normal. Nothing is written"
        ),
    )


def _verify_not_shrunk(survivors: int, previous: int) -> None:
    dimension.verify_not_shrunk(
        survivors,
        previous,
        threshold=GRANTORS_SHRINKAGE_THRESHOLD,
        threshold_name="GRANTORS_SHRINKAGE_THRESHOLD",
        keeps=(
            f"the pass keeps {survivors} of the {previous} counts of current "
            f"grants the dimension's current grantors held"
        ),
    )


# --- writing ------------------------------------------------------------------


def _upsert_grantors(
    conn: psycopg.Connection, grantors: dict[str, _Grantor]
) -> None:
    """Upserts the grantors. `key` is the only column to arbitrate on: it is
    generated, so no INSERT can write it differently. The caller owns the
    transaction."""
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} (level1, level2, level3, invente_code, "
                "  current_grants, current_aid_equivalent, spellings) "
                "VALUES (%(level1)s, %(level2)s, %(level3)s, %(code)s, "
                "        %(occurrences)s, %(aid)s, %(spellings)s) "
                "ON CONFLICT (key) DO UPDATE SET "
                "  invente_code = EXCLUDED.invente_code, "
                "  current_grants = EXCLUDED.current_grants, "
                "  current_aid_equivalent = EXCLUDED.current_aid_equivalent, "
                "  spellings = EXCLUDED.spellings"
            ).format(t=sql.Identifier(_GRANTOR_TABLE)),
            [
                {
                    "level1": c.levels[0],
                    "level2": c.levels[1],
                    "level3": c.levels[2],
                    "code": _code_of(c),
                    "occurrences": c.occurrences,
                    "aid": c.aid,
                    "spellings": len(c.spellings),
                }
                for c in grantors.values()
            ],
        )


def _retain_grantors_at_zero(conn: psycopg.Connection, keys: list[str]) -> None:
    """A grantor with no current row keeps its row with its counts at zero.
    `spellings` stays: the table requires `>= 1` and the spellings are still there.
    The caller owns the transaction."""
    if not keys:
        return
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "UPDATE {t} SET current_grants = 0, "
                "  current_aid_equivalent = 0 WHERE key = ANY(%s)"
            ).format(t=sql.Identifier(_GRANTOR_TABLE)),
            (keys,),
        )


def _ids_by_key(conn: psycopg.Connection) -> dict[str, int]:
    """`key -> id` of every row of `grantors`, to write spellings against. Read after
    the upsert, which is when new grantors get an `id`. The caller owns the
    transaction."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT key, id FROM {t}").format(
                t=sql.Identifier(_GRANTOR_TABLE)
            )
        )
        return dict(cur.fetchall())


def _upsert_spellings(
    conn: psycopg.Connection,
    grantors: dict[str, _Grantor],
    ids: dict[str, int],
) -> None:
    """The raw spellings of this pass with their counts. The caller owns the
    transaction."""
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} (grantor_id, level1_raw, level2_raw, "
                "  level3_raw, occurrences) "
                "VALUES (%(id)s, %(n1)s, %(n2)s, %(n3)s, %(occurrences)s) "
                "ON CONFLICT (grantor_id, spelling_key) "
                "DO UPDATE SET occurrences = EXCLUDED.occurrences"
            ).format(t=sql.Identifier(_SPELLING_TABLE)),
            [
                {
                    "id": ids[grantor.key],
                    "n1": triple[0],
                    "n2": triple[1],
                    "n3": triple[2],
                    "occurrences": occurrences,
                }
                for grantor in grantors.values()
                for triple, occurrences in grantor.spellings.items()
            ],
        )


def _retain_spellings_at_zero(conn: psycopg.Connection, keys: list[str]) -> None:
    """A spelling no longer observed keeps its row with `occurrences = 0`. The caller
    owns the transaction."""
    if not keys:
        return
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("UPDATE {t} SET occurrences = 0 WHERE spelling_key = ANY(%s)").format(
                t=sql.Identifier(_SPELLING_TABLE)
            ),
            (keys,),
        )


# --- the projection -----------------------------------------------------------


def project_grantors(conn: psycopg.Connection) -> GrantorsResult:
    """Recomputes the whole dimension from the current `grants` and returns the
    result with its shares. Needs `conn.autocommit` False; the caller commits.

    Raises `EmptyDimension` or `ShrunkDimension` before writing anything. It reads
    the whole table because the counts are over all current rows."""
    lock.take_for_recomputation(conn, LOCK_KEY, "project_grantors")

    aggregate = _l1_aggregate(conn)
    total_grants = _current_grants(conn)
    stored = _stored_grantors(conn)
    prior_spellings = _stored_spellings(conn)

    grantors = _fold(aggregate)
    current_rows = sum(row[3] for row in aggregate)

    previous = sum(occurrences for _id, occurrences in stored.values())
    _verify_not_empty(current_rows, grantors, previous)
    survivors = sum(
        dimension.surviving_counts(
            {key: occurrences for key, (_id, occurrences) in stored.items()},
            {key: c.occurrences for key, c in grantors.items()},
        ).values()
    )
    _verify_not_shrunk(survivors, previous)

    absent = [
        key
        for key, (_id, occurrences) in stored.items()
        if key not in grantors and occurrences > 0
    ]
    batch = {
        _spelling_key(triple)
        for grantor in grantors.values()
        for triple in grantor.spellings
    }
    spellings_to_zero = [
        key
        for key, occurrences in prior_spellings.items()
        if key not in batch and occurrences > 0
    ]

    _upsert_grantors(conn, grantors)
    _retain_grantors_at_zero(conn, absent)
    _upsert_spellings(conn, grantors, _ids_by_key(conn))
    _retain_spellings_at_zero(conn, spellings_to_zero)

    with_code = sum(1 for c in grantors.values() if _code_of(c) is not None)
    inconsistent = tuple(
        (" / ".join(n or "(absent)" for n in c.levels), tuple(sorted(c.codes)))
        for c in grantors.values()
        if _is_inconsistent(c)
    )
    with_several = sum(1 for c in grantors.values() if len(c.spellings) > 1)
    covered = sum(c.occurrences for c in grantors.values())
    return GrantorsResult(
        current_grants=current_rows,
        current_grantors=len(grantors),
        grantors_new=len(set(grantors) - set(stored)),
        grantors_updated=len(set(grantors) & set(stored)),
        grantors_retained_at_zero=len(absent),
        spellings_new=len(batch - set(prior_spellings)),
        spellings_updated=len(batch & set(prior_spellings)),
        spellings_retained_at_zero=len(spellings_to_zero),
        distinct_level1s=len({c.levels[0] for c in grantors.values()}),
        coverage_share=Share(covered, total_grants, GRANTS_POPULATION),
        with_invente_code_share=Share(
            with_code, len(grantors), GRANTORS_POPULATION
        ),
        with_several_spellings_share=Share(
            with_several, len(grantors), GRANTORS_POPULATION
        ),
        preserved_recounts_share=Share(
            survivors, previous, RECOUNTS_POPULATION
        ),
        inconsistent_share=Share(
            len(inconsistent), len(grantors), GRANTORS_POPULATION
        ),
        inconsistent=inconsistent,
    )
