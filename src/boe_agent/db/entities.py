"""The entity dimension: a `GROUP BY` over the current `grants` that maintains
`entities` and `entity_names`. It is derived and recomputable, so it is not versioned.

Invariants:
- An entity is a NIF, or its `person_id` when it has none. Spellings are never
  matched by similarity or normalised.
- Rebuilt by upsert. What stops appearing keeps its row with its counts at zero.
- An empty or shrunken result is an error and nothing is written. No flag skips it.
- Ties are broken by code point order in Python, never by `ORDER BY`.
- The transaction is the caller's, also when this raises.
"""

from __future__ import annotations

import warnings
from contextlib import contextmanager
from decimal import Decimal
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.db import lock, dimension
from boe_agent.domain.share import Share
from boe_agent.domain.errors import IngestError, HardStop
from boe_agent.domain.entity_kind import UNCLASSIFIED, kind_of

#: The ledger these spellings come from. `entities` has no source, since it is what
#: joins the two ledgers; a spelling has one, and the other ledger's are left alone.
SOURCE = "bdns"

#: Share of the previous current counts that a projection has to keep, or it is
#: refused whole. A share, not a fixed floor, so it holds as the dimension grows.
SHRINKAGE_THRESHOLD = 0.8

#: Up to this many bytes a spelling always fits in `entity_names_grain`. Longer ones
#: are put to the database, which compresses before measuring the index tuple.
SAFE_SPELLING_BYTE_LIMIT = 2650

#: Key of the `pg_advisory_xact_lock` that serialises projections. A literal, because
#: `hash()` differs between processes and they would take different locks.
LOCK_KEY = 50_008_0001

_GRANT_TABLE = "grants"
_ENTITY_TABLE = "entities"
_ENTITY_NAME_TABLE = "entity_names"

#: Deferred schema constraint: `preferred_name` has to be an observed spelling of the
#: same entity.
_DEFERRED_CONSTRAINT = "entities_preferred_name_observed"

#: The populations this module publishes. Each travels in its `Share`, so two
#: percentages over different rows cannot be mistaken for each other.
GRANTS_POPULATION = (
    "current grants of BDNS (grants WHERE valid_to IS NULL), "
    "not records received from the API"
)
MONEY_POPULATION = (
    "aid_equivalent of the current grants of BDNS "
    "(grants WHERE valid_to IS NULL); aid_equivalent and not face_amount, "
    "which overstates GUARANTEE instruments by up to 16.7x"
)
ENTITIES_POPULATION = "rows of the entity dimension (all sources)"
ENTITIES_WITH_NIF_POPULATION = (
    "entities of the dimension with a NIF (entities WHERE nif IS NOT NULL)"
)
MONEY_WITH_ENTITY_POPULATION = "current aid_equivalent euros with a row in entities"
RECOUNTS_POPULATION = (
    "current counts the dimension held before this pass "
    "(sum of entity_names.occurrences > 0 of this ledger)"
)


class NonPositivePersonId(IngestError):
    """A current grant holds a `person_id` that is not positive. Raised before the
    database is touched, so the caller's transaction stays usable. The schema and the
    parser refuse the value now; this covers rows stored before they did."""


class InconsistentDimension(HardStop):
    """A constraint of `entities` or `entity_names` refused a row this projection
    wrote. The caller has to `rollback()`. It is our bug, re-raised as an
    `IngestError` so the caller's handler sees it."""


class EntityWithoutRetainableSpelling(IngestError):
    """An entity is left with no spelling the index can store, so it has no
    `preferred_name` to write. Raised before the dimension is written; the caller's
    transaction stays usable."""


class UnretainableSpelling(UserWarning):
    """An observed spelling does not fit in `entity_names_grain` and is not stored.

    `beneficiary_raw` is unbounded `text` and a btree tuple is not. It warns and does
    not abort, or one such row would block the whole dimension while it stayed current."""


class SlumpedEntity(UserWarning):
    """An entity loses more than `1 - SHRINKAGE_THRESHOLD` of its current counts in
    one pass.

    It warns and does not refuse: 2,068 of the 2,238 entities of one real day (92.4%)
    have a single grant, so withdrawing one record is a 100% loss for that entity."""


class NifPersonIdDrift(UserWarning):
    """NIF and `person_id` stopped being 1:1. It warns and keeps writing, because
    `person_id` is an internal BDNS id with no public contract.

    A `person_id` with several NIFs goes to the NIF first in code point order, and the
    others keep NULL. A NIF with several `person_id`s keeps the smallest.
    Both choices are deterministic so the dimension stays recomputable.
    """


class EntitiesResult(NamedTuple):
    """What one projection did, with the eight shares it publishes.
    `current_grants` is the denominator of the rest."""


    current_grants: int
    entities_new: int
    entities_updated: int
    entities_promoted: int
    entities_released: int
    entities_retained: int
    slumped_entities: int
    spellings_new: int
    spellings_updated: int
    spellings_retained_at_zero: int
    unretainable_spellings: int
    worst_slump: Share
    preserved_recounts_share: Share
    not_attributed_share: Share
    unattributed_money_share: Share
    nif_without_legal_form_share: Share
    utes_share: Share
    not_classified_share: Share
    unclassified_money_share: Share


class _Entity:
    """An entity being built, before it is written."""

    __slots__ = ("key", "nif", "person_id", "spellings")

    def __init__(self, key: str, nif: str | None) -> None:
        self.key = key
        self.nif = nif
        self.person_id: int | None = None
        self.spellings: dict[str, int] = {}

    @property
    def preferred_name(self) -> str:
        """The most frequent spelling over exact strings; a tie goes to the first in
        code point order. Sorted in Python because PostgreSQL's collation depends on
        the database."""
        return min(self.spellings.items(), key=lambda pair: (-pair[1], pair[0]))[0]


# --- reading ------------------------------------------------------------------


def _l1_aggregate(conn: psycopg.Connection) -> list[tuple]:
    """One row per (NIF, `person_id`, spelling) with its count of current rows and
    its sum of `aid_equivalent`. The caller owns the transaction.

    Counts and money come from one statement: under `READ COMMITTED`, two queries
    could publish a split that was never true at any single instant."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT beneficiary_nif, person_id, beneficiary_raw, count(*), "
                "       sum(aid_equivalent) "
                "FROM {t} WHERE valid_to IS NULL "
                "GROUP BY beneficiary_nif, person_id, beneficiary_raw"
            ).format(t=sql.Identifier(_GRANT_TABLE))
        )
        return cur.fetchall()


def _stored_entities(conn: psycopg.Connection) -> dict[str, tuple]:
    """`key -> (nif, person_id)` of what the dimension already holds."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT key, nif, person_id FROM {t}").format(
                t=sql.Identifier(_ENTITY_TABLE)
            )
        )
        return {key: (nif, person_id) for key, nif, person_id in cur.fetchall()}


def _stored_spellings(conn: psycopg.Connection) -> list[tuple]:
    """`(id, entity_key, name_raw, source, occurrences)` of this ledger's spellings.

    Zero counts are read too, so a spelling seen again is an update. Without the
    `source` filter the other ledger's spellings would be zeroed here, and past the
    threshold `ShrunkDimension` would block this projection for good."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT id, entity_key, name_raw, source, occurrences FROM {t} "
                "WHERE source = %s"
            ).format(t=sql.Identifier(_ENTITY_NAME_TABLE)),
            (SOURCE,),
        )
        return cur.fetchall()


# --- key resolution -----------------------------------------------------------


def _resolve(
    aggregate: list[tuple], stored: dict[str, tuple]
) -> tuple[dict[str, _Entity], dict[str, str]]:
    """The entities of the L1 aggregate with their keys decided.

    Returns `(entities_by_key, promotions)`, where `promotions` maps an existing
    `idp:N` key to the `nif:X` key it belongs to now."""
    _verify_positive_person_id(aggregate)

    nifs_by_person_id: dict[int, set[str]] = {}
    for nif, person_id, _name, _occurrences, _money in aggregate:
        if nif is not None:
            nifs_by_person_id.setdefault(person_id, set()).add(nif)

    # A published key is not unlearned: a stored NIF that this pass lacks is more
    # likely a gap in the source than a correction.
    stored_nif_by_person_id = {
        person_id: nif for nif, person_id in stored.values() if nif is not None and person_id
    }

    def _bucket_nif(person_id: int) -> str | None:
        """The NIF of a row without one, if its `person_id` has one elsewhere."""
        batch = nifs_by_person_id.get(person_id)
        if batch:
            return min(batch)
        return stored_nif_by_person_id.get(person_id)

    entities: dict[str, _Entity] = {}
    person_ids_by_key: dict[str, set[int]] = {}
    for nif, person_id, name, occurrences, _money in aggregate:
        effective = nif if nif is not None else _bucket_nif(person_id)
        key = f"nif:{effective}" if effective is not None else f"idp:{person_id}"
        entity = entities.get(key)
        if entity is None:
            entity = entities[key] = _Entity(key, effective)
        entity.spellings[name] = entity.spellings.get(name, 0) + occurrences
        person_ids_by_key.setdefault(key, set()).add(person_id)

    _assign_person_id(entities, person_ids_by_key)

    promotions = _safe_promotions(entities, stored)
    _single_owner_per_person_id(entities)
    # A promotion whose target just lost the `person_id` it was based on is dropped.
    promotions = {
        old: new
        for old, new in promotions.items()
        if entities[new].person_id == int(old.removeprefix("idp:"))
    }
    return entities, promotions


def _verify_positive_person_id(aggregate: list[tuple]) -> None:
    """Raises `NonPositivePersonId` if the aggregate holds a `person_id` that is not
    positive."""
    bad = sorted({row[1] for row in aggregate if row[1] is not None and row[1] <= 0})
    if not bad:
        return
    raise NonPositivePersonId(
        f"a current grant holds {len(bad)} non-positive person_id(s) "
        f"{bad[:5]}: `entities` builds its generated primary key on that value "
        f"('idp:' || person_id) and `entities_person_id_positive` refuses it. "
        f"Nothing is written. Those rows predate `grants_person_id_positive`; "
        f"reprocess them from L0, where the parser now sends them to quarantine"
    )


def _single_owner_per_person_id(entities: dict[str, _Entity]) -> None:
    """Leaves each `person_id` with one entity of the batch, the key first in code
    point order, sets the others to `None` and warns `NifPersonIdDrift`.

    An `idp:N` entity never loses: its `person_id` is part of its generated key, and
    `'idp:' < 'nif:'`. Without this the upsert would fail on
    `entities_person_id_unique` after writing."""
    owner: dict[int, str] = {}
    for key, entity in sorted(entities.items()):
        person_id = entity.person_id
        if person_id is None:
            continue
        previous = owner.get(person_id)
        if previous is None:
            owner[person_id] = key
            continue
        winner, loser = sorted((previous, key))
        owner[person_id] = winner
        entities[loser].person_id = None
        warnings.warn(
            f"NIF<->person_id drift: {previous} and {key} both claim person_id "
            f"{person_id} in one batch; {winner} keeps it and {loser} is left "
            f"without one. The rows of grants keep theirs, so only a back "
            f"reference is lost",
            NifPersonIdDrift,
            stacklevel=4,
        )


def _safe_promotions(
    entities: dict[str, _Entity], stored: dict[str, tuple]
) -> dict[str, str]:
    """The `idp:N` -> `nif:X` promotions that can be made.

    When the target key already exists it warns `NifPersonIdDrift`, moves nothing and
    gives the batch entity the `person_id` its row already stores. `_promote` changes
    a primary key, so promoting onto an existing one would fail after writing, on
    every later run too."""
    promotions: dict[str, str] = {}
    for key, entity in sorted(entities.items()):
        if entity.nif is None or entity.person_id is None:
            continue
        old = f"idp:{entity.person_id}"
        if old not in stored:
            continue
        if key not in stored:
            promotions[old] = key
            continue
        warnings.warn(
            f"NIF<->person_id drift: {key} already exists and person_id "
            f"{entity.person_id} is still held by {old}, so there is no promotion: "
            f"both rows stay and {key} keeps the person_id it had. No spelling is "
            f"lost",
            NifPersonIdDrift,
            stacklevel=3,
        )
        entity.person_id = stored[key][1]
    return promotions


def _assign_person_id(
    entities: dict[str, _Entity], person_ids_by_key: dict[str, set[int]]
) -> None:
    """Gives each `person_id` to one entity only (`entities_person_id_unique`) and
    warns `NifPersonIdDrift` when that takes a choice."""
    owner: dict[int, str] = {}
    for key, person_ids in sorted(person_ids_by_key.items()):
        for person_id in person_ids:
            previous = owner.get(person_id)
            if previous is None:
                owner[person_id] = key
            elif previous != key:
                winner, loser = sorted((previous, key))
                owner[person_id] = winner
                warnings.warn(
                    f"NIF<->person_id drift: person_id {person_id} appears under "
                    f"{previous} and {key}; {winner} keeps it and {loser} is left "
                    f"without one. The rows of grants keep theirs",
                    NifPersonIdDrift,
                    stacklevel=3,
                )

    owned: dict[str, set[int]] = {}
    for person_id, key in owner.items():
        owned.setdefault(key, set()).add(person_id)

    for key, entity in entities.items():
        candidates = owned.get(key, set())
        if len(candidates) > 1:
            warnings.warn(
                f"NIF<->person_id drift: {key} appears with several person_ids "
                f"({sorted(candidates)}); the row keeps the smallest. Measured 1:1 "
                f"over 23,922 NIFs, both ways, with no violation",
                NifPersonIdDrift,
                stacklevel=3,
            )
        entity.person_id = min(candidates) if candidates else None



class _Fits(Exception):
    """The trial spelling entered the index. Raised to roll back the SAVEPOINT, so
    the trial row is not kept."""


def _sift_unretainable_spellings(
    conn: psycopg.Connection, entities: dict[str, _Entity]
) -> int:
    """Removes the spellings `entity_names_grain` cannot hold and returns how many,
    warning `UnretainableSpelling` for each. Raises
    `EntityWithoutRetainableSpelling` if an entity is left with none.

    The caller owns the transaction. It may create an `ON COMMIT DROP` temporary
    table: `entity_names` has an immediate FOREIGN KEY and the entity may not exist
    yet."""
    candidates = [
        (entity, name)
        for entity in entities.values()
        for name in list(entity.spellings)
        if len(name.encode("utf-8")) > SAFE_SPELLING_BYTE_LIMIT
    ]
    if not candidates:
        return 0

    set_aside = 0
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE IF NOT EXISTS _entity_name_fits ("
            "  entity_key text, name_raw text, source text,"
            "  UNIQUE (entity_key, name_raw, source)"
            ") ON COMMIT DROP"
        )
        for entity, name in candidates:
            try:
                with conn.transaction():
                    cur.execute(
                        "INSERT INTO _entity_name_fits VALUES (%s, %s, %s)",
                        (entity.key, name, SOURCE),
                    )
                    raise _Fits
            except _Fits:
                continue
            except psycopg.errors.ProgramLimitExceeded:
                del entity.spellings[name]
                set_aside += 1
                warnings.warn(
                    f"unretainable spelling in {entity.key}: "
                    f"{len(name.encode('utf-8'))} bytes do not fit in "
                    f"entity_names_grain. That spelling is not stored; the entity "
                    f"and its other spellings are. The raw record stays whole in "
                    f"grants and in L0",
                    UnretainableSpelling,
                    stacklevel=3,
                )

    empty = sorted(key for key, entity in entities.items() if not entity.spellings)
    if empty:
        raise EntityWithoutRetainableSpelling(
            f"{len(empty)} entities are left with no spelling the index can hold: "
            f"{empty[:5]}. Nothing is written: without a spelling there is no "
            f"preferred_name, and without an entity their grants would have no row "
            f"in entities"
        )
    return set_aside


# --- guards -------------------------------------------------------------------


def _verify_not_empty(
    current_rows: int,
    entities: dict[str, _Entity],
    spellings_with_recount: int,
    sustained_recounts: int = 0,
) -> None:
    # Both messages carry counts and spellings: counts are what would be destroyed,
    # spellings are the rows they live in.
    dimension.verify_not_empty(
        len(entities),
        current_rows=current_rows,
        sustained=spellings_with_recount,
        with_current=(
            f"the projection came out empty over {current_rows} current grants: "
            f"every current row has a beneficiary and a person_id, so zero entities "
            f"is a failure of the projection. Both figures come from one statement, "
            f"so a concurrent write cannot explain it"
        ),
        without_current=(
            f"there is no current grant and the entity dimension holds "
            f"{sustained_recounts} current counts across {spellings_with_recount} "
            f"spellings: applying this would set them all to zero and return a "
            f"result that looks normal. Nothing is written"
        ),
    )


def _verify_not_shrunk(survivors: int, before: int, worst: Share | None) -> None:
    """Raises `ShrunkDimension` if the surviving counts fall below
    `SHRINKAGE_THRESHOLD` of those before; `worst` is named in the message."""
    dimension.verify_not_shrunk(
        survivors,
        before,
        threshold=SHRINKAGE_THRESHOLD,
        threshold_name="SHRINKAGE_THRESHOLD",
        keeps=(
            f"the projection keeps {survivors} of the {before} current counts the "
            f"entity dimension held"
        ),
        detail=(
            ""
            if worst is None
            else (
                f" The largest slump is {worst.population}: "
                f"{worst.numerator}/{worst.denominator}."
            )
        ),
    )


# --- writing ------------------------------------------------------------------


# --- escritura ----------------------------------------------------------------


def _promote(conn: psycopg.Connection, promotions: dict[str, str]) -> int:
    """Gives their NIF to the `idp:` entities that acquired one. The key changes and
    `ON UPDATE CASCADE` moves the spellings.

    Runs before the upsert, which would not see the new key clash with the old."""
    if not promotions:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL("UPDATE {t} SET nif = %(nif)s WHERE key = %(old)s").format(
                t=sql.Identifier(_ENTITY_TABLE)
            ),
            [
                {"old": old, "nif": new.removeprefix("nif:")}
                for old, new in promotions.items()
            ],
        )
    return len(promotions)


def _release_person_id(
    conn: psycopg.Connection,
    entities: dict[str, _Entity],
    stored: dict[str, tuple],
    promotions: dict[str, str],
) -> int:
    """Frees a `person_id` from the row that holds it when this pass gives it to
    another, and returns how many rows were freed.

    Only rows with a NIF: on an `idp:N` row the `person_id` is part of the generated
    key, and NULL would break its NOT NULL."""
    new_owner = {
        entity.person_id: key
        for key, entity in entities.items()
        if entity.person_id is not None
    }
    to_release = [
        key
        for key, (nif, person_id) in stored.items()
        if nif is not None
        and person_id is not None
        and key not in promotions
        and new_owner.get(person_id, key) != key
    ]
    if not to_release:
        return 0
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("UPDATE {t} SET person_id = NULL WHERE key = ANY(%s)").format(
                t=sql.Identifier(_ENTITY_TABLE)
            ),
            (to_release,),
        )
    return len(to_release)


def _upsert_entities(conn: psycopg.Connection, entities: dict[str, _Entity]) -> None:
    """Upserts the entities.

    Arbitrates on `ON CONFLICT (key)`: `nif` has no unique index of its own, on
    purpose. `key`, `legal_form` and `is_ute` are generated. `entity_kind` is written
    on every pass because it depends on two CSVs, so changing them means re-projecting."""
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} "
                "  (nif, person_id, preferred_name, preferred_name_source, "
                "   entity_kind) "
                "VALUES (%(nif)s, %(person_id)s, %(name)s, %(source)s, %(kind)s) "
                "ON CONFLICT (key) DO UPDATE SET "
                "  person_id = EXCLUDED.person_id, "
                "  preferred_name = EXCLUDED.preferred_name, "
                "  preferred_name_source = EXCLUDED.preferred_name_source, "
                "  entity_kind = EXCLUDED.entity_kind, "
                # Moves even when no value changes: it says how old the summary is,
                # not when it changed.
                "  projected_at = now()"
            ).format(t=sql.Identifier(_ENTITY_TABLE)),
            [
                {
                    "nif": e.nif,
                    "person_id": e.person_id,
                    "name": e.preferred_name,
                    "source": SOURCE,
                    "kind": kind_of(e.nif),
                }
                for e in entities.values()
            ],
        )


def _upsert_spellings(conn: psycopg.Connection, entities: dict[str, _Entity]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} (entity_key, name_raw, source, occurrences) "
                "VALUES (%(key)s, %(name)s, %(source)s, %(occurrences)s) "
                "ON CONFLICT (entity_key, name_raw, source) "
                "DO UPDATE SET occurrences = EXCLUDED.occurrences"
            ).format(t=sql.Identifier(_ENTITY_NAME_TABLE)),
            [
                {
                    "key": entity.key,
                    "name": name,
                    "source": SOURCE,
                    "occurrences": occurrences,
                }
                for entity in entities.values()
                for name, occurrences in entity.spellings.items()
            ],
        )


def _retain_at_zero(conn: psycopg.Connection, ids: list[int]) -> None:
    """A spelling with no current row keeps its row with `occurrences = 0`."""
    if not ids:
        return
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("UPDATE {t} SET occurrences = 0 WHERE id = ANY(%s)").format(
                t=sql.Identifier(_ENTITY_NAME_TABLE)
            ),
            (ids,),
        )


def _force_deferred_constraint(conn: psycopg.Connection) -> None:
    """Checks `_DEFERRED_CONSTRAINT` now, so a failure comes out of
    `project_entities` and not at `COMMIT`, then defers it again.

    The caller owns the transaction. PostgreSQL does not expose the previous mode,
    so a caller that had set it `IMMEDIATE` gets `DEFERRED` back."""
    with conn.cursor() as cur:
        cur.execute(f"SET CONSTRAINTS {_DEFERRED_CONSTRAINT} IMMEDIATE")
        cur.execute(f"SET CONSTRAINTS {_DEFERRED_CONSTRAINT} DEFERRED")


# --- shares -------------------------------------------------------------------


def unattributed_share(conn: psycopg.Connection) -> Share:
    """The current grants whose beneficiary has no extractable Spanish NIF, over all
    current grants. Reads only; the caller owns the transaction.

    The unattributed bucket is almost entirely Spanish spending outside Spain, not a
    defect. Read from `grants`, since the dimension groups rows."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FILTER (WHERE beneficiary_nif IS NULL), count(*) "
                "FROM {t} WHERE valid_to IS NULL"
            ).format(t=sql.Identifier(_GRANT_TABLE))
        )
        row = cur.fetchone()
        assert row is not None  # an aggregate without GROUP BY always returns a row
        numerator, denominator = row
    return Share(numerator, denominator, GRANTS_POPULATION)


def share_of_unattributed_money(conn: psycopg.Connection) -> Share:
    """The share of current `aid_equivalent` whose entity has no NIF. Reads only; the
    caller owns the transaction.

    Published next to the rankings, which order money. It can differ widely from the
    share of records when the unattributed grants are few and large."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT coalesce(sum(aid_equivalent) FILTER "
                "         (WHERE beneficiary_nif IS NULL), 0), "
                "       coalesce(sum(aid_equivalent), 0) "
                "FROM {t} WHERE valid_to IS NULL"
            ).format(t=sql.Identifier(_GRANT_TABLE))
        )
        row = cur.fetchone()
        assert row is not None  # an aggregate without GROUP BY always returns a row
        numerator, denominator = row
    return Share(numerator, denominator, MONEY_POPULATION)


def share_of_nif_without_legal_form(conn: psycopg.Connection) -> Share:
    """The entities with a NIF that is not a legal person's, over all entities of the
    dimension. Reads only; the caller owns the transaction.

    A counted figure, not a guard: BDNS publishes foreign natural persons by name and
    with no mask, and hiding the figure would lose track of the money."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FILTER "
                "         (WHERE nif IS NOT NULL AND legal_form IS NULL), "
                "       count(*) FROM {t}"
            ).format(t=sql.Identifier(_ENTITY_TABLE))
        )
        row = cur.fetchone()
        assert row is not None  # an aggregate without GROUP BY always returns a row
        numerator, denominator = row
    return Share(numerator, denominator, ENTITIES_POPULATION)


def ute_share(conn: psycopg.Connection) -> Share:
    """The entities marked as UTE, over the entities with a NIF. Reads only; the
    caller owns the transaction.

    It is a share because `is_ute` reads the shape of the identifier: a foreign one
    shaped `U` + 7 digits + `[0-9A-J]` is marked without being a UTE."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FILTER (WHERE is_ute), count(*) "
                "FROM {t} WHERE nif IS NOT NULL"
            ).format(t=sql.Identifier(_ENTITY_TABLE))
        )
        row = cur.fetchone()
        assert row is not None  # an aggregate without GROUP BY always returns a row
        numerator, denominator = row
    return Share(numerator, denominator, ENTITIES_WITH_NIF_POPULATION)


def unclassified_share(conn: psycopg.Connection) -> Share:
    """The entities with `entity_kind = UNCLASSIFIED`, over the entities with a NIF.
    Reads only; the caller owns the transaction. Entities without a NIF are left out,
    since no mapping could ever classify them."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FILTER (WHERE entity_kind = %s), count(*) "
                "FROM {t} WHERE nif IS NOT NULL"
            ).format(t=sql.Identifier(_ENTITY_TABLE)),
            (UNCLASSIFIED,),
        )
        row = cur.fetchone()
        assert row is not None  # an aggregate without GROUP BY always returns a row
        numerator, denominator = row
    return Share(numerator, denominator, ENTITIES_WITH_NIF_POPULATION)


def share_of_unclassified_money(conn: psycopg.Connection) -> Share:
    """The current `aid_equivalent` of `UNCLASSIFIED` entities, over that of the
    current grants with a row in `entities`. Reads only; the caller owns the
    transaction.

    The same figure as `money of beneficiaries without a kind` in `v_coverage`. An
    `INNER JOIN`, because money the dimension has not seen is not unclassified."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT coalesce(sum(c.aid_equivalent) FILTER "
                "         (WHERE e.entity_kind = %s), 0), "
                "       coalesce(sum(c.aid_equivalent), 0) "
                "FROM {c} c JOIN {e} e ON e.nif = c.beneficiary_nif "
                "WHERE c.valid_to IS NULL"
            ).format(
                c=sql.Identifier(_GRANT_TABLE), e=sql.Identifier(_ENTITY_TABLE)
            ),
            (UNCLASSIFIED,),
        )
        row = cur.fetchone()
        assert row is not None  # an aggregate without GROUP BY always returns a row
        numerator, denominator = row
    return Share(numerator, denominator, MONEY_WITH_ENTITY_POPULATION)


#: The floor for listing `Q` bodies without a kind: one million euros of current
#: `aid_equivalent`.
MIN_AID_Q = Decimal("1000000")


class BodyWithoutKind(NamedTuple):
    """A `Q` NIF (public body) with no `entity_kind`: the name the source showed
    (without the NIF), the first month it was granted something (`YYYY-MM`, quoted in
    the CSV's `note`) and its current `aid_equivalent`."""

    nif: str
    observed_name: str
    since: str
    aid_equivalent: Decimal


def unclassified_q_bodies(
    conn: psycopg.Connection, *, minimum: Decimal = MIN_AID_Q
) -> list[BodyWithoutKind]:
    """The `Q` NIFs still unclassified whose current `aid_equivalent` is at least
    `minimum`, most money first and by NIF on a tie. The caller owns the transaction.

    Giving a body its kind stays a person editing the CSV."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT e.nif, "
                "       regexp_replace(e.preferred_name, '^' || e.nif || ' ', ''), "
                "       to_char(min(c.grant_date), 'YYYY-MM'), "
                "       sum(c.aid_equivalent) "
                "FROM {c} c JOIN {e} e ON e.nif = c.beneficiary_nif "
                "WHERE c.valid_to IS NULL AND e.entity_kind = %s AND e.legal_form = 'Q' "
                "GROUP BY e.nif, e.preferred_name "
                "HAVING sum(c.aid_equivalent) >= %s"
            ).format(c=sql.Identifier(_GRANT_TABLE), e=sql.Identifier(_ENTITY_TABLE)),
            (UNCLASSIFIED, minimum),
        )
        rows = [BodyWithoutKind(*row) for row in cur.fetchall()]
    return sorted(rows, key=lambda body: (-body.aid_equivalent, body.nif))


# --- the projection -----------------------------------------------------------


class _Shrinkage(NamedTuple):
    """The current counts the dimension held before the pass and what survives of
    them, in total and per entity."""

    before: int
    survivors: int
    before_by_entity: dict[str, int]
    after_by_entity: dict[str, int]


def _effective_key(promotions: dict[str, str], key: str) -> str:
    """The key of a stored thing after the promotions. An entity that acquires a NIF
    changes key, and counting that as a loss would trip the shrinkage guard."""
    return promotions.get(key, key)


def _grant_totals(aggregate: list[tuple]) -> tuple[int, int, Decimal, Decimal]:
    """`(current_rows, records_without_nif, total_money, money_without_nif)`."""
    current_rows = sum(row[3] for row in aggregate)
    records_without_nif = sum(row[3] for row in aggregate if row[0] is None)
    total_money = sum((row[4] for row in aggregate), Decimal(0))
    money_without_nif = sum(
        (row[4] for row in aggregate if row[0] is None), Decimal(0)
    )
    return current_rows, records_without_nif, total_money, money_without_nif


def _batch_spellings(entities: dict[str, _Entity]) -> dict[tuple[str, str, str], int]:
    """`(key, name, source) -> occurrences` of everything this pass brings."""
    return {
        (entity.key, name, SOURCE): occurrences
        for entity in entities.values()
        for name, occurrences in entity.spellings.items()
    }


def _preserved_recounts(
    counted: list[tuple],
    batch: dict[tuple[str, str, str], int],
    promotions: dict[str, str],
) -> _Shrinkage:
    """What survives per entity: `min(before, after)` over all its spellings, so one
    entity's growth cannot hide another's loss.

    Per entity, not per spelling, because the source rewrites names (`CP CARRER LOPE
    DE VEGA, 9-11` -> `CP LOPE DE VEGA 9`, same NIF): on 2026-09-23, per spelling, 33
    of 35 `SlumpedEntity` warnings were rewrites and 2 were the day's tombstones."""
    before_by_entity: dict[str, int] = {}
    for _id, key, _name, _source, occurrences in counted:
        effective = _effective_key(promotions, key)
        before_by_entity[effective] = before_by_entity.get(effective, 0) + occurrences
    batch_by_entity: dict[str, int] = {}
    for (key, _name, _source), occurrences in batch.items():
        batch_by_entity[key] = batch_by_entity.get(key, 0) + occurrences
    after_by_entity = dimension.surviving_counts(before_by_entity, batch_by_entity)
    before = sum(before_by_entity.values())
    survivors = sum(after_by_entity.values())
    return _Shrinkage(before, survivors, before_by_entity, after_by_entity)


def _slumped_entities(before: dict[str, int], after: dict[str, int]) -> list[str]:
    """The entities that lose more than `1 - SHRINKAGE_THRESHOLD` of their current
    counts in this pass, by key in a stable order."""
    return sorted(
        key
        for key, count in before.items()
        if after[key] < SHRINKAGE_THRESHOLD * count
    )


def _warn_of_slumped(slumped: list[str], worst: Share, shrinkage: _Shrinkage) -> None:
    """Warns `SlumpedEntity` when there are slumped entities. `stacklevel=3` points
    the warning at the caller of `project_entities`."""
    if not slumped:
        return
    warnings.warn(
        f"{len(slumped)} entities lose more than "
        f"{1 - SHRINKAGE_THRESHOLD:.0%} of their current counts in this pass; the "
        f"largest drop is {worst.population}: "
        f"{worst.numerator}/{worst.denominator}. The global guard does not refuse, "
        f"because the loss is small over the whole table: "
        f"{shrinkage.survivors}/{shrinkage.before}",
        SlumpedEntity,
        stacklevel=3,
    )


def _spellings_to_zero(
    counted: list[tuple],
    batch: dict[tuple[str, str, str], int],
    promotions: dict[str, str],
) -> list[int]:
    """Ids of the counted `entity_names` this pass does not bring."""
    return [
        id_
        for id_, key, name, source, _occurrences in counted
        if (_effective_key(promotions, key), name, source) not in batch
    ]


def _write(
    conn: psycopg.Connection,
    entities: dict[str, _Entity],
    stored: dict[str, tuple],
    promotions: dict[str, str],
    to_zero: list[int],
) -> tuple[int, int]:
    """The writes, in order: promotion, release, upserts and zeroing, then the
    deferred constraint. Returns `(promoted, released)`. A database error comes out
    as `InconsistentDimension`. The caller owns the transaction."""
    with _dimension_errors():
        promoted = _promote(conn, promotions)
        released = _release_person_id(conn, entities, stored, promotions)
        _upsert_entities(conn, entities)
        _upsert_spellings(conn, entities)
        _retain_at_zero(conn, to_zero)
        _force_deferred_constraint(conn)
    return promoted, released


def _prior_keys(
    stored: dict[str, tuple],
    prior_spellings: list[tuple],
    promotions: dict[str, str],
) -> tuple[set[str], set[str], set[tuple[str, str, str]]]:
    """`(prior, prior_of_this_ledger, prior_triples)`, after the promotions.

    `prior` is every row of `entities`, so one the other ledger wrote is not counted
    as new. "Retained" looks only at this ledger's, or every entity that exists only
    in the other one would count."""
    prior = {_effective_key(promotions, key) for key in stored}
    prior_of_this_ledger = {
        _effective_key(promotions, key) for _id, key, _n, _s, _o in prior_spellings
    }
    prior_triples = {
        (_effective_key(promotions, key), name, source)
        for _id, key, name, source, _occurrences in prior_spellings
    }
    return prior, prior_of_this_ledger, prior_triples


def project_entities(conn: psycopg.Connection) -> EntitiesResult:
    """Recomputes the whole dimension from the current `grants` and returns the
    result with its shares. Needs `conn.autocommit` False; the caller commits.

    Raises `EmptyDimension`, `ShrunkDimension`, `NonPositivePersonId`,
    `EntityWithoutRetainableSpelling` or `InconsistentDimension`.

    It reads the whole table because `occurrences` counts current rows of all of it."""
    # First: it avoids a deadlock between two passes that promote in different order,
    # and it opens the transaction the sieve's SAVEPOINT needs.
    lock.take_for_recomputation(conn, LOCK_KEY, "project_entities")

    aggregate = _l1_aggregate(conn)
    stored = _stored_entities(conn)
    prior_spellings = _stored_spellings(conn)
    entities, promotions = _resolve(aggregate, stored)
    current_rows, records_without_nif, total_money, money_without_nif = _grant_totals(
        aggregate
    )

    # Before the guards and any write: a removed spelling cannot be
    # `preferred_name`, and an entity left with none must abort with nothing written.
    unretainable = _sift_unretainable_spellings(conn, entities)

    counted = [spelling for spelling in prior_spellings if spelling[4] > 0]
    _verify_not_empty(
        current_rows,
        entities,
        len(counted),
        sum(spelling[4] for spelling in counted),
    )

    batch = _batch_spellings(entities)
    shrinkage = _preserved_recounts(counted, batch, promotions)
    slumped = _slumped_entities(shrinkage.before_by_entity, shrinkage.after_by_entity)
    worst = _worst_slump(shrinkage.before_by_entity, shrinkage.after_by_entity)
    _verify_not_shrunk(
        shrinkage.survivors, shrinkage.before, worst if slumped else None
    )
    _warn_of_slumped(slumped, worst, shrinkage)
    to_zero = _spellings_to_zero(counted, batch, promotions)

    promoted, released = _write(conn, entities, stored, promotions, to_zero)

    prior, prior_of_this_ledger, prior_triples = _prior_keys(
        stored, prior_spellings, promotions
    )
    return EntitiesResult(
        current_grants=current_rows,
        entities_new=len(set(entities) - prior),
        entities_updated=len(set(entities) & prior),
        entities_promoted=promoted,
        entities_released=released,
        entities_retained=len(prior_of_this_ledger - set(entities)),
        slumped_entities=len(slumped),
        spellings_new=len(set(batch) - prior_triples),
        spellings_updated=len(set(batch) & prior_triples),
        spellings_retained_at_zero=len(to_zero),
        unretainable_spellings=unretainable,
        worst_slump=worst,
        preserved_recounts_share=Share(
            shrinkage.survivors, shrinkage.before, RECOUNTS_POPULATION
        ),
        not_attributed_share=Share(records_without_nif, current_rows, GRANTS_POPULATION),
        unattributed_money_share=Share(money_without_nif, total_money, MONEY_POPULATION),
        nif_without_legal_form_share=share_of_nif_without_legal_form(conn),
        utes_share=ute_share(conn),
        not_classified_share=unclassified_share(conn),
        unclassified_money_share=share_of_unclassified_money(conn),
    )


@contextmanager
def _dimension_errors():
    """Re-raises any database error of the writes as `InconsistentDimension`."""
    try:
        yield
    except psycopg.Error as exc:
        constraint_name = getattr(exc.diag, "constraint_name", None) or "(unnamed)"
        raise InconsistentDimension(
            f"the dimension refused a row this projection tried to write: "
            f"{constraint_name}. The caller's transaction is broken and must be "
            f"rolled back; the constraint name is the diagnosis and the original "
            f"error is the cause"
        ) from exc


def _worst_slump(
    before: dict[str, int], after: dict[str, int]
) -> Share:
    """The entity that keeps the smallest share of its counts, by key on a tie.
    Published on healthy passes too, to read the global figure against."""
    if not before:
        return Share(0, 0, "no entity had counts before this pass")
    key = min(before, key=lambda c: (after[c] / before[c], c))
    return Share(
        after[key], before[key], f"current counts of entity {key}"
    )
