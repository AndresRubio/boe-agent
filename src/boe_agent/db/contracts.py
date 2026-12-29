"""The versioned contract store: L1 of BOE.

Like `versioned_grants`, nothing is deleted: a version is closed by setting
`valid_to` and the new one is added. The grain is `(document_id, lot, awardee_key)`,
since a lot of a framework agreement has several awardees.

A record whose `row_hash` matches the current version writes nothing, so
`ingested_at` never claims a second observation.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import NamedTuple

import psycopg

from boe_agent.domain.errors import IngestError
from boe_agent.parsing.notices import Contract, QuarantinedContract

TABLE_NAME = "contracts"
QUARANTINE_TABLE = "contract_quarantine"

#: The awardee part of a contract's grain. The function belongs to `0029` and backs
#: `contracts_single_current`; spelling out its `CASE` here would be a second
#: definition able to disagree with the index.
ROW_KEY = "awardee_key(awardee_nif, awardee_raw)"

#: The current rows of a notice with the grain of one `Contract`, with parameters
#: `(document_id, lot, nif, name)`.
_SAME_GRAIN = (
    "document_id = %s AND coalesce(lot, '-') = coalesce(%s, '-')"
    f" AND {ROW_KEY} = awardee_key(%s::text, %s::text)"
    " AND valid_to IS NULL"
)

#: The UNIQUE of `0010` that `put_in_quarantine` names in its `ON CONFLICT`, so the
#: column list is not written twice.
QUARANTINE_GRAIN_CONSTRAINT = "contract_quarantine_grain"

#: The outcomes of `put_in_quarantine`; after each, a pending row exists for the
#: grain. `replay` wrote nothing; `reopened` means a resolved row broke again.
QUARANTINE_NEW = "new"
QUARANTINE_REPLAY = "replay"
QUARANTINE_REOPENED = "reopened"
QUARANTINE_OUTCOMES = (
    QUARANTINE_NEW, QUARANTINE_REPLAY, QUARANTINE_REOPENED,
)

#: The outcomes of `save_contract`. `reparsed` means the parser changed and BOE did
#: not, so a `PARSER_VERSION` bump is not read as the source correcting itself.
CONTRACT_NEW = "new"
CONTRACT_UNCHANGED = "unchanged"
CONTRACT_MODIFIED = "modified"
CONTRACT_REPARSED = "reparsed"

#: Appended to `detail` on reopening, the only place left for the `resolved_at` being
#: erased. It does not pile up: `detail` is rebuilt from `EXCLUDED.detail`.
REOPENING_NOTE = (
    " [reopened: this notice had been resolved and the same grain broke again; "
    "previous resolved_at: "
)

#: CHECKs the source can violate, since they read what the notice publishes: note it
#: and carry on. `NULL` passes them all; only empty or impossible values do not.
_SOURCE_CHECKS = frozenset({
    "contracts_amount_not_negative",
    "contracts_lot_is_numeric",
    "contracts_awardee_not_empty",
    "contracts_awardee_nif_not_empty",
    "contracts_buyer_nif_not_empty",
    "contracts_buyer_raw_not_empty",
    "contracts_buyer_nuts_not_empty",
    "contracts_department_code_not_empty",
    "contracts_department_raw_not_empty",
    "contracts_procedure_code_not_empty",
    "contracts_procedure_raw_not_empty",
    "contracts_contract_type_code_not_empty",
    "contracts_contract_type_raw_not_empty",
    "contracts_cpv_raw_not_empty",
})

#: CHECKs only this code can violate. They propagate raw, not as `IngestError`,
#: which the runner reads as "odd source data, carry on".
_CHECKS_OF_THIS_CODE = frozenset({
    "contracts_row_hash_is_sha256_hex",
    # `0009` already guarantees the prefix of every notice id.
    "contracts_document_is_a_notice",
    "contracts_validity_coherent",
    "contracts_source_url_not_empty",
    "contracts_parser_version_not_empty",
    # Deduced by the parser, which never yields an empty tuple or `False`.
    "contracts_cpv_codes_not_empty",
    "contracts_is_sme_only_if",
})


class InconsistentContract(IngestError):
    """The row breaks a constraint the source can violate. `document_id`, `lot` and
    `constraint_name` are attributes so the runner need not parse the message."""

    def __init__(self, document_id: str, lot: str | None, constraint_name: str):
        super().__init__(f"{document_id} lot {lot}: {constraint_name}")
        self.document_id = document_id
        self.lot = lot
        self.constraint_name = constraint_name


def _grain(contract: Contract) -> tuple:
    """The parameters of `_SAME_GRAIN` for `contract`."""
    return (
        contract.document_id, contract.lot,
        contract.awardee_nif, contract.awardee_raw,
    )


def _current(cur, contract: Contract) -> tuple[str, datetime] | None:
    """`(row_hash, valid_from)` of the current version of the contract's grain, or
    `None`. By the whole grain: by lot alone it could close another awardee's row."""
    cur.execute(
        f"SELECT row_hash, valid_from FROM {TABLE_NAME} WHERE {_SAME_GRAIN}",
        _grain(contract),
    )
    return cur.fetchone()


def save_contract(
    conn, contract: Contract, *, source_url: str, fetched_at: datetime
) -> str:
    """Saves a contract, commits and returns one of the `CONTRACT_*`. `reparsed`
    rather than `modified` when the bytes were already in L0 as the current version
    was written (`fetched_at <= valid_from`).

    Raises `ValueError`, before writing, if `fetched_at` lacks a time zone, and
    `InconsistentContract` if the row breaks a CHECK the source can violate. It
    commits and rolls back itself; a failed first read leaves that to the caller."""
    if fetched_at is None or fetched_at.utcoffset() is None:
        raise ValueError(
            f"{contract.document_id} lot {contract.lot}: fetched_at without a time"
            f" zone ({fetched_at!r}); it has to be the timestamptz of L0"
        )
    with conn.cursor() as cur:
        previous = _current(cur, contract)

    if previous is not None and previous[0] == contract.row_hash:
        # Ends the read-only transaction, so a caller that keeps the connection open
        # is not left idle in transaction for a whole day of notices.
        conn.rollback()
        return CONTRACT_UNCHANGED

    try:
        with conn.cursor() as cur:
            if previous is not None:
                cur.execute(
                    f"UPDATE {TABLE_NAME} SET valid_to = now() WHERE {_SAME_GRAIN}",
                    _grain(contract),
                )
            cur.execute(
                f"INSERT INTO {TABLE_NAME} (document_id, lot, awardee_raw,"
                " awardee_nif, award_amount,"
                " buyer_nif, buyer_raw, buyer_nuts,"
                " department_code, department_raw,"
                " procedure_code, procedure_raw,"
                " contract_type_code, contract_type_raw,"
                " cpv_codes, cpv_raw, is_sme,"
                " row_hash, source_url, parser_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                " %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    contract.document_id, contract.lot,
                    contract.awardee_raw, contract.awardee_nif,
                    contract.award_amount,
                    contract.buyer_nif, contract.buyer_raw,
                    contract.buyer_nuts, contract.department_code,
                    contract.department_raw,
                    contract.procedure_code, contract.procedure_raw,
                    contract.contract_type_code, contract.contract_type_raw,
                    # A list, which psycopg sends as an array; a tuple goes as a
                    # record and `text[]` refuses it.
                    None if contract.cpv_codes is None else list(contract.cpv_codes),
                    contract.cpv_raw, contract.is_sme,
                    contract.row_hash, source_url, _parser_version(),
                ),
            )
        conn.commit()
    except psycopg.errors.CheckViolation as exc:
        conn.rollback()
        if exc.diag.constraint_name in _SOURCE_CHECKS:
            raise InconsistentContract(
                contract.document_id, contract.lot, exc.diag.constraint_name
            ) from exc
        raise
    except Exception:
        # Without this a `UniqueViolation` leaves the transaction aborted and every
        # later statement fails with `InFailedSqlTransaction`.
        conn.rollback()
        raise

    if previous is None:
        return CONTRACT_NEW
    return CONTRACT_REPARSED if fetched_at <= previous[1] else CONTRACT_MODIFIED


def _parser_version() -> str:
    from boe_agent.parsing.notices import PARSER_VERSION

    return PARSER_VERSION


def put_in_quarantine(
    conn,
    quarantine: QuarantinedContract,
    *,
    source: str,
    endpoint: str,
    day_window: str,
    fetched_at,
) -> str:
    """Records an awarding notice that was not understood, commits and returns one of
    `QUARANTINE_OUTCOMES`.

    Idempotent for the same observation and parser; a resolved row that breaks again
    is reopened with a note in `detail`. It commits and rolls back itself."""
    version = _parser_version()
    grain = (
        source, endpoint, day_window, quarantine.document_id, fetched_at, version,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT 1 FROM {QUARANTINE_TABLE}"
                " WHERE source = %s AND endpoint = %s AND day_window = %s"
                "   AND document_id = %s AND fetched_at = %s AND parser_version = %s"
                "   AND resolved_at IS NULL",
                grain,
            )
            if cur.fetchone() is not None:
                # Ends the read-only transaction without writing.
                conn.rollback()
                return QUARANTINE_REPLAY

            cur.execute(
                f"INSERT INTO {QUARANTINE_TABLE} (source, endpoint, day_window,"
                " document_id, fetched_at, invariant, detail, partial,"
                " parser_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                f" ON CONFLICT ON CONSTRAINT {QUARANTINE_GRAIN_CONSTRAINT}"
                " DO UPDATE SET resolved_at = NULL,"
                "   invariant = EXCLUDED.invariant,"
                "   partial = EXCLUDED.partial,"
                "   detail = EXCLUDED.detail || %s ||"
                f"     {QUARANTINE_TABLE}.resolved_at || ']'"
                f" WHERE {QUARANTINE_TABLE}.resolved_at IS NOT NULL"
                " RETURNING (xmax = 0)",
                (
                    source, endpoint, day_window, quarantine.document_id,
                    fetched_at, quarantine.invariant, quarantine.detail,
                    json.dumps(quarantine.partial) if quarantine.partial else None,
                    version, REOPENING_NOTE,
                ),
            )
            row = cur.fetchone()
        if row is None:
            # Someone left it pending between the `SELECT` and the `INSERT`.
            conn.rollback()
            return QUARANTINE_REPLAY
    except Exception:
        # As in `save_contract`: an aborted transaction would cascade into the
        # day's other quarantines.
        conn.rollback()
        raise

    conn.commit()
    (inserted,) = row
    return QUARANTINE_NEW if inserted else QUARANTINE_REOPENED


def mark_quarantine_resolved(conn, *, day_window: str, document_id: str) -> int:
    """Closes the pending quarantines of a notice, commits and returns how many.

    Only after this pass wrote the notice's contracts, or read it as one that awards
    nothing and closed them. By `(day_window, document_id)`, whatever `fetched_at`
    or parser version. An exception leaves the transaction to the caller."""
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE {QUARANTINE_TABLE} SET resolved_at = now()"
            " WHERE day_window = %s AND document_id = %s AND resolved_at IS NULL",
            (day_window, document_id),
        )
        closed = cur.rowcount
    conn.commit()
    return closed


def current_rows(conn, document_id: str) -> list[tuple]:
    """The current versions of a notice, ordered by lot and then by awardee key
    (`COLLATE "C"`), so the awardees of one lot have a fixed order."""
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT document_id, lot, awardee_raw, awardee_nif,"
            f" award_amount FROM {TABLE_NAME}"
            " WHERE document_id = %s AND valid_to IS NULL"
            f" ORDER BY coalesce(lot, '-'), {ROW_KEY} COLLATE \"C\"",
            (document_id,),
        )
        return cur.fetchall()


def keys(conn, contracts: Sequence[Contract]) -> list[tuple[str | None, str]]:
    """`(lot, awardee key)` of each contract, in order. Reads and rolls back.

    The database computes the key, because `awardee_key` of `0029` is the one the
    index uses. `lot` keeps its `None`, which compares equal in Python."""
    if not contracts:
        return []
    with conn.cursor() as cur:
        cur.execute(
            "SELECT t.lot, awardee_key(t.nif, t.name)"
            " FROM unnest(%s::text[], %s::text[], %s::text[])"
            "      WITH ORDINALITY AS t(lot, nif, name, sort_order)"
            " ORDER BY t.sort_order",
            (
                [c.lot for c in contracts],
                [c.awardee_nif for c in contracts],
                [c.awardee_raw for c in contracts],
            ),
        )
        rows = [tuple(row) for row in cur.fetchall()]
    conn.rollback()
    return rows


def close_absent(
    conn,
    document_id: str,
    read_keys: Iterable[tuple[str | None, str]],
    *,
    rejected_lots: Iterable[str | None] = (),
) -> list[tuple[str | None, str]]:
    """Closes the current rows of `document_id` that the last read of the notice no
    longer brings, commits and returns their `(lot, key)`.

    `read_keys` come from `keys()`. Rows of a lot in `rejected_lots` stay. With no
    keys read, everything current is closed, which the runner asks for a notice that
    awards nothing. With nothing to close it writes nothing and rolls back."""
    rows_read = set(read_keys)
    untouchables = set(rejected_lots)
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT lot, {ROW_KEY} FROM {TABLE_NAME}"
            " WHERE document_id = %s AND valid_to IS NULL"
            f" ORDER BY coalesce(lot, '-'), {ROW_KEY} COLLATE \"C\"",
            (document_id,),
        )
        current_now = [tuple(row) for row in cur.fetchall()]

    absent = [
        (lot, key) for lot, key in current_now
        if lot not in untouchables and (lot, key) not in rows_read
    ]
    if not absent:
        # No write, as on the `unchanged` path.
        conn.rollback()
        return []

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE {TABLE_NAME} SET valid_to = now()"
                " WHERE document_id = %s AND valid_to IS NULL"
                f"   AND (coalesce(lot, '-'), {ROW_KEY}) IN ("
                "     SELECT coalesce(t.lot, '-'), t.key"
                "       FROM unnest(%s::text[], %s::text[]) AS t(lot, key))",
                (
                    document_id,
                    [lot for lot, _ in absent],
                    [key for _, key in absent],
                ),
            )
        conn.commit()
    except Exception:
        # As in `save_contract`: do not leave the transaction aborted.
        conn.rollback()
        raise
    return absent


def quarantine_pending(conn, day_window: str) -> list[tuple]:
    """One `(document_id, invariant, detail)` per notice pending quarantine in
    `day_window`, from its newest row, ordered by id. Reads only.

    A notice two parser versions fail on has two pending rows, both kept as history,
    and naming it twice would count two where there is one."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT ON (document_id) document_id, invariant, detail"
            f" FROM {QUARANTINE_TABLE}"
            " WHERE day_window = %s AND resolved_at IS NULL"
            " ORDER BY document_id, id DESC",
            (day_window,),
        )
        return cur.fetchall()


class OpenCause(NamedTuple):
    """A quarantine cause with open rows. `first_detection` looks at all its rows,
    resolved ones included; `is_new` says it is at or after `since`."""

    invariant: str
    open_rows: int
    first_detection: datetime
    is_new: bool


def open_causes(conn: psycopg.Connection, *, since: datetime) -> list[OpenCause]:
    """The open rows of `contract_quarantine` grouped by `invariant`, in order.
    `since` carries a time zone; the caller owns the transaction.

    `detail` is not grouped on: it can carry an identifier (5 of 6 distinct ones on
    5433 held a NIF), so each row would be its own cause. A cause seen, resolved and
    back is not new."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT invariant, "
            "       count(*) FILTER (WHERE resolved_at IS NULL), "
            "       min(detected_at) "
            f"FROM {QUARANTINE_TABLE} GROUP BY invariant "
            "HAVING count(*) FILTER (WHERE resolved_at IS NULL) > 0"
        )
        rows = cur.fetchall()
    return sorted(
        OpenCause(invariant, open_rows, first_seen, first_seen >= since)
        for invariant, open_rows, first_seen in rows
    )
