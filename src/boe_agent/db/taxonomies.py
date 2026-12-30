"""Loads the 8 BDNS taxonomies, versioned append-only.

BDNS gives no modification date and warns that its data is corrected, so the
content hash is the only way to see that a record changed after publication.
No network. See docs/dimensions.md.
"""

from collections.abc import Callable
import hashlib
import json

import psycopg
from psycopg import sql

from boe_agent.domain.errors import IngestError

#: Stored with each row: the version of this logic that produced it.
PARSER_VERSION = "taxonomias/1"

#: Extra columns a record may carry besides id and descripcion. Only `regions`
#: has them.
_EXTRA_COLUMNS = {"id_padre": "parent_id", "nivel": "level"}

#: A batch keeping a smaller share of the current ids is refused: survivors, not size, or as many
#: other ids would empty the table. A ratio needs no per-table floor. In floating point `0.8 * n`
#: was checked to round right for every multiple of 5 up to 200,000.
SHRINKAGE_THRESHOLD = 0.8


class BatchWithDuplicateId(IngestError):
    """The batch has one id twice: which of the two is meant cannot be told."""


class EmptyBatch(IngestError):
    """The batch has no records. BDNS can answer HTTP 200 with nothing, and
    applying that would withdraw the whole taxonomy."""


class BrokenHierarchy(IngestError):
    """After the batch, a current row has a `parent_id` with no current row, or a
    `level` that does not follow from its parent. There is no foreign key because
    a versioned parent is not a single row."""


class ShrunkBatch(IngestError):
    """The batch keeps too few of the current ids (`SHRINKAGE_THRESHOLD`).

    It cannot be bypassed: a real recoding by the source is applied by lowering
    `SHRINKAGE_THRESHOLD` on purpose."""


def _verify_batch_not_empty(table_name: str, records: list[dict]) -> None:
    if not records:
        raise EmptyBatch(
            f"the batch of '{table_name}' is empty; nothing is applied: an empty "
            f"batch would tombstone the whole taxonomy"
        )


def _verify_batch_not_shrunk(
    table_name: str, records: list[dict], current: dict, incoming_ids: set
) -> None:
    """Raise `ShrunkBatch` if too few current ids survive. Call it after
    `_verify_no_duplicate_ids`."""
    survivors = len(incoming_ids & set(current))
    if survivors >= SHRINKAGE_THRESHOLD * len(current):
        return
    if len(records) < SHRINKAGE_THRESHOLD * len(current):
        detail = f"it brings {len(records)} records in total"
    else:
        detail = (
            f"it brings {len(records)} records, enough in number: the shrinkage "
            f"is not in the size of the batch, its ids are not the current ones"
        )
    raise ShrunkBatch(
        f"the batch of '{table_name}' keeps {survivors} of the {len(current)} "
        f"current rows, below the shrinkage threshold "
        f"({SHRINKAGE_THRESHOLD:.0%}): {detail}; nothing is applied"
    )


def _examples(rows: list, describe: Callable) -> str:
    """The first five cases as text, with "..." if there are more."""
    text = ", ".join(describe(*row) for row in rows[:5])
    return text + ", ..." if len(rows) > 5 else text


def _table_has_hierarchy(cur, table_name: str, sql_table: sql.Identifier) -> bool:
    """Whether the table has a `parent_id` column; `ValueError` if the table does
    not resolve.

    The catalog decides, not the batch: a batch without the key would switch the
    check off. `to_regclass` resolves the name through `search_path`, exactly as
    the writes do, which `current_schema()` would not."""
    cur.execute(
        "SELECT to_regclass(%(rel)s), EXISTS ("
        "SELECT 1 FROM pg_attribute "
        "WHERE attrelid = to_regclass(%(rel)s) "
        "AND attname = 'parent_id' AND NOT attisdropped"
        ")",
        {"rel": sql_table.as_string(None)},
    )
    relation, has_column = cur.fetchone()
    if relation is None:
        raise ValueError(
            f"cannot resolve table '{table_name}' in the search_path to decide "
            f"whether it has a hierarchy; unresolved, it cannot be said to have "
            f"none, and that answer would switch the check off"
        )
    return has_column


def _verify_hierarchy(cur, table_name: str, sql_table: sql.Identifier) -> None:
    """Raise `BrokenHierarchy` unless every current child points at a current
    row, roots have `level` 0 and children their parent's plus one.

    The level rule also catches cycles, which the orphan check lets through. It
    checks the state as written, inside `load`'s transaction."""
    cur.execute(
        sql.SQL(
            "SELECT h.id, h.parent_id FROM {t} h "
            "WHERE h.valid_to IS NULL AND h.parent_id IS NOT NULL "
            "AND NOT EXISTS ("
            "SELECT 1 FROM {t} p WHERE p.id = h.parent_id AND p.valid_to IS NULL"
            ") ORDER BY h.id"
        ).format(t=sql_table)
    )
    orphans = cur.fetchall()
    if orphans:
        examples = _examples(
            orphans, lambda id_, parent_id: f"{id_} (parent_id {parent_id})"
        )
        raise BrokenHierarchy(
            f"'{table_name}' is left with {len(orphans)} orphan row(s) after this "
            f"batch: their parent_id no longer has a current row to point at "
            f"({examples})"
        )

    cur.execute(
        sql.SQL(
            "SELECT id, level FROM {t} "
            "WHERE valid_to IS NULL AND parent_id IS NULL AND level <> 0 "
            "ORDER BY id"
        ).format(t=sql_table)
    )
    bad_roots = cur.fetchall()
    if bad_roots:
        examples = _examples(bad_roots, lambda id_, level: f"{id_} (level {level})")
        raise BrokenHierarchy(
            f"'{table_name}' is left with {len(bad_roots)} current root(s) with a "
            f"level other than 0 after this batch: no parent_id but described as "
            f"someone's descendant ({examples})"
        )

    cur.execute(
        sql.SQL(
            "SELECT h.id, h.level, p.id, p.level FROM {t} h "
            "JOIN {t} p ON p.id = h.parent_id AND p.valid_to IS NULL "
            "WHERE h.valid_to IS NULL AND h.level <> p.level + 1 "
            "ORDER BY h.id"
        ).format(t=sql_table)
    )
    bad_levels = cur.fetchall()
    if bad_levels:
        examples = _examples(
            bad_levels,
            lambda id_, level, parent_id, parent_level: (
                f"{id_} (level {level}, parent {parent_id} with level {parent_level})"
            ),
        )
        raise BrokenHierarchy(
            f"'{table_name}' is left with {len(bad_levels)} current row(s) whose "
            f"level is not their parent's plus one after this batch ({examples})"
        )


def _verify_no_duplicate_ids(table_name: str, records: list[dict]) -> None:
    seen: set = set()
    for record in records:
        id_ = record["id"]
        if id_ in seen:
            raise BatchWithDuplicateId(
                f"the batch of '{table_name}' has id {id_} twice"
            )
        seen.add(id_)


def content_hash_of(record: dict) -> str:
    """The sha256 hex of the canonical JSON of the whole record, as received, so
    a change in a field not yet stored also makes a new version.

    For `regions` the record is the node `bdns.flatten_regions` derives: hashing
    the raw nested subtree would mark every ancestor of a change as modified."""
    canonical = json.dumps(
        record, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _insert(cur, sql_table: sql.Identifier, record: dict, hash_: str, source_url: str) -> None:
    columns = ["id", "description", "content_hash", "source_url", "parser_version"]
    field_values = [record["id"], record["descripcion"], hash_, source_url, PARSER_VERSION]
    for key, column_name in _EXTRA_COLUMNS.items():
        if key in record:
            columns.append(column_name)
            field_values.append(record[key])
    cur.execute(
        sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql_table,
            sql.SQL(", ").join(sql.Identifier(c) for c in columns),
            sql.SQL(", ").join(sql.Placeholder() for _ in columns),
        ),
        field_values,
    )


def _tombstone(cur, sql_table: sql.Identifier, id_: int) -> None:
    cur.execute(
        sql.SQL("UPDATE {} SET valid_to = now() WHERE id = %s AND valid_to IS NULL").format(
            sql_table
        ),
        (id_,),
    )


def load(conn: psycopg.Connection, table_name: str, records: list[dict], source_url: str) -> dict:
    """Apply `records` to `table_name`, append-only, and return the counts of `new`, `modified`,
    `unchanged` and `tombstones`. Raises `EmptyBatch`, `BatchWithDuplicateId` or `ShrunkBatch`
    before writing, `BrokenHierarchy` after writing, and `ValueError` under autocommit. It
    commits its own transaction, or rolls it back on any exception."""
    if conn.autocommit:
        raise ValueError(
            "load needs a connection with autocommit=False: the all-or-nothing "
            "of the batch depends on controlling the transaction explicitly"
        )
    _verify_batch_not_empty(table_name, records)
    _verify_no_duplicate_ids(table_name, records)

    sql_table = sql.Identifier(table_name)
    counters = {"new": 0, "modified": 0, "unchanged": 0, "tombstones": 0}

    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT id, content_hash FROM {} WHERE valid_to IS NULL").format(
                    sql_table
                )
            )
            current: dict[int, str] = dict(cur.fetchall())
            incoming_ids = {record["id"] for record in records}
            _verify_batch_not_shrunk(table_name, records, current, incoming_ids)

            for record in records:
                id_ = record["id"]
                hash_ = content_hash_of(record)

                if id_ not in current:
                    _insert(cur, sql_table, record, hash_, source_url)
                    counters["new"] += 1
                elif current[id_] == hash_:
                    counters["unchanged"] += 1
                else:
                    _tombstone(cur, sql_table, id_)
                    _insert(cur, sql_table, record, hash_, source_url)
                    counters["modified"] += 1

            # BDNS deletes nothing, so an absent id is an observation: withdrawn,
            # or corrected under another id.
            vanished_ids = list(set(current) - incoming_ids)
            cur.execute(
                sql.SQL(
                    "UPDATE {} SET valid_to = now() "
                    "WHERE valid_to IS NULL AND id = ANY(%s)"
                ).format(sql_table),
                (vanished_ids,),
            )
            counters["tombstones"] = cur.rowcount

            # The table decides, not the batch (`_table_has_hierarchy`).
            if _table_has_hierarchy(cur, table_name, sql_table):
                _verify_hierarchy(cur, table_name, sql_table)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return counters


INSTRUMENTS_TABLE = "instruments"


def current_instruments(conn: psycopg.Connection) -> list[tuple[int, str]]:
    """The current `(id, description)` rows of `instruments`, as
    `parsing.grants.instrument_index` expects. The transaction is the caller's."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT id, description FROM {t} WHERE valid_to IS NULL").format(
                t=sql.Identifier(INSTRUMENTS_TABLE)
            )
        )
        return cur.fetchall()
