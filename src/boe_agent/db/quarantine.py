"""Quarantine of BDNS records that could not be normalised or that `grants` does
not admit, with the reason.

- A row holds the L0 coordinates of the record, never a copy.
- One row per grain (observation, position, parser): a replay writes nothing,
  and a resolved row that breaks again is reopened.
- No mask character and no `NUL` reaches `detail` or `partial`.
- The transaction is the caller's.
"""

from datetime import datetime
from typing import Any, NamedTuple

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from boe_agent.db.versioned_grants import (
    BIGINT,
    INTEGER,
    InconsistentRow,
    require_transaction,
    dirty_text,
    translate,
)

#: The table this module owns.
QUARANTINE = "quarantine"

#: Outcomes of `put_in_quarantine`. After any of them a pending row exists for the
#: grain; `reopened` means a resolved one broke again, which is worth reporting.
QUARANTINE_INSERTED = "inserted"
QUARANTINE_REPLAY = "replay"
QUARANTINE_REOPENED = "reopened"

#: So a caller can check it knows the outcome it got.
QUARANTINE_OUTCOMES = frozenset(
    {QUARANTINE_INSERTED, QUARANTINE_REPLAY, QUARANTINE_REOPENED}
)

#: Integer columns of `quarantine`: see `versioned_grants.BIGINT`.
_INTEGER_RANGES: dict[str, tuple[int, int]] = {
    "page_size": INTEGER,
    "page": INTEGER,
    "position": INTEGER,
    "origin_id": BIGINT,
}


class QuarantineRow(NamedTuple):
    """A whole row of `quarantine`. The SELECTs take their column list from
    `_fields`, so the order cannot drift from the type."""

    id: int
    source: str
    endpoint: str
    day_window: str
    page_size: int
    page: int
    fetched_at: datetime
    position: int
    origin_id: int | None
    invariant: str
    detail: str
    partial: dict | None
    parser_version: str
    detected_at: datetime
    resolved_at: datetime | None


def _sanitize(
    detail: str, partial: dict | None, coordinates: str
) -> tuple[str, dict | None]:
    """Replace a `detail` or `partial` that holds the mask character or a `NUL`:
    the detail by a note pointing to L0, `partial` by `None`."""
    if not dirty_text(detail) and not dirty_text(partial):
        return detail, partial
    return (
        "detail redacted: the diagnostic text held the character BDNS masks "
        "natural persons with, or a NUL byte, and is not stored. The raw record "
        f"is still in L0, at {coordinates}",
        None,
    )


def put_in_quarantine(
    conn: psycopg.Connection,
    *,
    source: str,
    endpoint: str,
    day_window: str,
    page_size: int,
    page: int,
    fetched_at: datetime | str,
    position: int,
    origin_id: int | None,
    invariant: str,
    detail: str,
    partial: dict | None,
    parser_version: str,
) -> str:
    """Record that an L0 record could not be normalised. Return `QUARANTINE_INSERTED`,
    `QUARANTINE_REPLAY` (nothing written) or `QUARANTINE_REOPENED`. Dirty `detail` or `partial`
    are redacted and an `origin_id` beyond `bigint` becomes NULL. Raises `InconsistentRow` for
    coordinates that do not fit or a classified constraint, `ValueError` under autocommit. The
    transaction is the caller's."""
    require_transaction(conn, "put_in_quarantine")
    _require_coordinates_that_fit(
        day_window, page_size=page_size, page=page, position=position
    )
    coordinates = (
        f"(window={day_window}, page_size={page_size}, page={page}, "
        f"fetched_at={fetched_at}, position={position})"
    )
    if origin_id is not None:
        minimum, maximum = _INTEGER_RANGES["origin_id"]
        if not minimum <= origin_id <= maximum:
            detail = (
                f"{detail} [origin_id left out: the record's id does not fit the "
                f"column (range {minimum} to {maximum}); it can still be read "
                f"from L0, at {coordinates}]"
            )
            origin_id = None
    detail, partial = _sanitize(detail, partial, coordinates)
    row = {
        "source": source,
        "endpoint": endpoint,
        "day_window": day_window,
        "page_size": page_size,
        "page": page,
        "fetched_at": fetched_at,
        "position": position,
        "origin_id": origin_id,
        "invariant": invariant,
        "detail": detail,
        "partial": None if partial is None else Jsonb(partial),
        "parser_version": parser_version,
    }
    try:
        with conn.cursor() as cur:
            if _still_pending(cur, row):
                return QUARANTINE_REPLAY
            return _insert_or_reopen(cur, row)
    except psycopg.errors.IntegrityError as exc:
        translate(
            exc,
            f"the quarantine of {day_window!r} (page {page}, position "
            f"{position}, origin_id {origin_id!r}, invariant "
            f"{invariant!r})",
        )


def _require_coordinates_that_fit(day_window: str, **coordinates: int) -> None:
    for field_name, value in coordinates.items():
        minimum, maximum = _INTEGER_RANGES[field_name]
        if not minimum <= value <= maximum:
            raise InconsistentRow(
                f"the quarantine of {day_window!r} has {field_name}={value}, which "
                f"does not fit its column (range {minimum} to {maximum}). This "
                f"code derives that coordinate from an L0 page, where it is "
                f"already an integer: a bug of ours"
            )


def _still_pending(cur: psycopg.Cursor, row: dict[str, Any]) -> bool:
    """Whether the grain of `row` has an unresolved row. Asked before inserting
    so a replay costs no write and no sequence value."""
    cur.execute(
        sql.SQL(
            "SELECT 1 FROM {t} WHERE source = %s AND endpoint = %s "
            "AND day_window = %s AND page_size = %s AND page = %s "
            "AND fetched_at = %s AND position = %s "
            "AND parser_version = %s AND resolved_at IS NULL"
        ).format(t=sql.Identifier(QUARANTINE)),
        tuple(
            row[c]
            for c in ("source", "endpoint", "day_window", "page_size", "page",
                      "fetched_at", "position", "parser_version")
        ),
    )
    return cur.fetchone() is not None


def _insert_or_reopen(cur: psycopg.Cursor, row: dict[str, Any]) -> str:
    """Write `row`, or reopen the resolved one of its grain, and return the
    outcome."""
    cur.execute(
        sql.SQL(
            "INSERT INTO {t} ({cols}) VALUES ({vals}) "
            "ON CONFLICT ON CONSTRAINT quarantine_grain DO UPDATE SET "
            "resolved_at = NULL, "
            "invariant = EXCLUDED.invariant, "
            "partial = EXCLUDED.partial, "
            "detail = EXCLUDED.detail || {note} || {t}.resolved_at || ']' "
            "WHERE {t}.resolved_at IS NOT NULL "
            # `xmax = 0` asks the engine which branch of the upsert ran: it is 0
            # on an inserted row. `_still_pending` may be stale by now.
            "RETURNING (xmax = 0)"
        ).format(
            t=sql.Identifier(QUARANTINE),
            cols=sql.SQL(", ").join(sql.Identifier(c) for c in row),
            vals=sql.SQL(", ").join(sql.Placeholder() * len(row)),
            note=sql.Literal(
                " [reopened: this row had been resolved and the same grain broke "
                "again; previous resolved_at: "
            ),
        ),
        tuple(row.values()),
    )
    returned = cur.fetchone()
    if returned is None:
        # A pending row appeared since `_still_pending`: a replay.
        return QUARANTINE_REPLAY
    (inserted,) = returned
    return QUARANTINE_INSERTED if inserted else QUARANTINE_REOPENED


def quarantine_pending(
    conn: psycopg.Connection, *, day_window: str | None = None
) -> list[QuarantineRow]:
    """The unresolved rows, in insertion order: all of them, or those of one
    `day_window`. The transaction is the caller's."""
    query = sql.SQL("SELECT {cols} FROM {t} WHERE resolved_at IS NULL").format(
        cols=sql.SQL(", ").join(sql.Identifier(c) for c in QuarantineRow._fields),
        t=sql.Identifier(QUARANTINE),
    )
    parameters: tuple = ()
    if day_window is not None:
        query = query + sql.SQL(" AND day_window = %s")
        parameters = (day_window,)
    query = query + sql.SQL(" ORDER BY id")

    with conn.cursor() as cur:
        cur.execute(query, parameters)
        return [QuarantineRow(*row) for row in cur.fetchall()]


class OpenCause(NamedTuple):
    """A quarantine cause with open rows, by `(invariant, detail)`.
    `first_detection` looks at all its rows, resolved ones included; `is_new`
    says that first time is at or after the `since` asked."""

    invariant: str
    detail: str
    open_rows: int
    first_detection: datetime
    is_new: bool


def open_causes(conn: psycopg.Connection, *, since: datetime) -> list[OpenCause]:
    """The open rows of `quarantine` grouped by `(invariant, detail)`, sorted.
    `since` needs a time zone.

    A cause seen, resolved and back is not new, or it would alert every time it
    returns. Sorted in Python because `ORDER BY` depends on the collation."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT invariant, detail, "
                "       count(*) FILTER (WHERE resolved_at IS NULL), "
                "       min(detected_at) "
                "FROM {t} GROUP BY invariant, detail "
                "HAVING count(*) FILTER (WHERE resolved_at IS NULL) > 0"
            ).format(t=sql.Identifier(QUARANTINE)),
        )
        rows = cur.fetchall()
    return sorted(
        OpenCause(invariant, detail, open_rows, first_seen, first_seen >= since)
        for invariant, detail, open_rows, first_seen in rows
    )


def _is_open(cur: psycopg.Cursor, quarantine_id: int) -> bool:
    """Whether the row is unresolved; `ValueError` if it does not exist."""
    cur.execute(
        sql.SQL("SELECT resolved_at FROM {t} WHERE id = %s").format(
            t=sql.Identifier(QUARANTINE)
        ),
        (quarantine_id,),
    )
    row = cur.fetchone()
    if row is None:
        raise ValueError(f"no quarantine row has id={quarantine_id!r}")
    (resolved_at,) = row
    return resolved_at is None


def mark_resolved(conn: psycopg.Connection, *, quarantine_id: int) -> None:
    """Set `resolved_at = now()` on a row. An already resolved row gets no write,
    so the time it was resolved is kept; a missing id is `ValueError`, as is
    autocommit. The transaction is the caller's."""
    require_transaction(conn, "mark_resolved")
    table_name = sql.Identifier(QUARANTINE)
    with conn.cursor() as cur:
        if not _is_open(cur, quarantine_id):
            return
        cur.execute(
            sql.SQL("UPDATE {t} SET resolved_at = now() WHERE id = %s").format(t=table_name),
            (quarantine_id,),
        )


#: Appended to the `detail` of a row `mark_replaced` closes. No `*` or `NUL`:
#: `quarantine_detail_not_masked` and Postgres would refuse them.
REPLACED_NOTE = (
    " [replaced: a later projection of its window judged the record again, from "
    "another L0 observation or with another parser; it was not admitted]"
)


def mark_replaced(conn: psycopg.Connection, *, quarantine_id: int) -> None:
    """Close a row that a later projection of its window replaced, appending
    `REPLACED_NOTE` in the same statement.

    Not `mark_resolved`: "resolved" means the record is in `grants`, and this one
    is not. Left open it would be counted once per row in `v_coverage`. Same
    errors as `mark_resolved`; the transaction is the projection's."""
    require_transaction(conn, "mark_replaced")
    table_name = sql.Identifier(QUARANTINE)
    with conn.cursor() as cur:
        if not _is_open(cur, quarantine_id):
            return
        cur.execute(
            sql.SQL(
                "UPDATE {t} SET resolved_at = now(), detail = detail || %s "
                "WHERE id = %s AND resolved_at IS NULL"
            ).format(t=table_name),
            (REPLACED_NOTE, quarantine_id),
        )
