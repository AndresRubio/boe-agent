"""L0 for whole documents: one row per document fetched.

The sibling of `redacted_pages`, with no filter at the edge: the BOE keeps every
awardee, so `content` is the exact bytes the source sent. A document has its own
identifier, and no `page_size` or `total_elements`.
"""

import hashlib
from datetime import datetime

import psycopg

from boe_agent.domain.errors import IngestError

#: Version of the 5A walk and of the storage convention, what would change the
#: stored rows for identical bytes. Nothing is parsed here.
PARSER_VERSION = "boe_documentos_l0/1"

SOURCE_BOE = "boe"
SUMMARY_ENDPOINT = "summary"
NOTICE_ENDPOINT = "notice"

TABLE_NAME = "l0_documents"

#: CHECKs the source can break: the year and the prefix come from the summary.
_SOURCE_CHECKS = frozenset({
    "l0_documents_prefix_matches_endpoint",
    "l0_documents_year_matches_window",
})

#: CHECKs only this module can break. They propagate outside `IngestError`.
_CHECKS_OF_THIS_CODE = frozenset({
    "l0_documents_hash_is_sha256_hex",
    "l0_documents_content_not_empty",
    "l0_documents_endpoint_known",
    "l0_documents_window_is_iso_date",
})


class InconsistentDocument(IngestError):
    """The row to write breaks a CHECK the source can break."""


def document_hash(content: str) -> str:
    """sha256 of the document as stored."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def save_document(
    conn,
    *,
    source: str,
    endpoint: str,
    day_window: str,
    document_id: str,
    content: str,
    source_url: str,
) -> str:
    """Store a document and commit. Return `"new"`, `"unchanged"` (no write, not
    even `fetched_at`) or `"modified"` (the old row stays).

    It commits or rolls back in all cases: `fetched_at` is the start of the
    transaction, so an open read would date the next document too early."""
    new_hash = document_hash(content)

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT content_hash FROM {TABLE_NAME}"
            " WHERE source = %s AND endpoint = %s AND day_window = %s"
            "   AND document_id = %s"
            " ORDER BY fetched_at DESC LIMIT 1",
            (source, endpoint, day_window, document_id),
        )
        last = cur.fetchone()

    if last is not None and last[0] == new_hash:
        # Zero SQL: moving `fetched_at` would claim an observation nobody made.
        conn.rollback()
        return "unchanged"

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO {TABLE_NAME} (source, endpoint, day_window, document_id,"
                " content, content_hash, source_url, parser_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (source, endpoint, day_window, document_id, content,
                 new_hash, source_url, PARSER_VERSION),
            )
        conn.commit()
    except psycopg.errors.CheckViolation as exc:
        conn.rollback()
        if exc.diag.constraint_name in _SOURCE_CHECKS:
            raise InconsistentDocument(
                f"{document_id}: {exc.diag.constraint_name}"
            ) from exc
        raise

    return "new" if last is None else "modified"


def documents_of(
    conn,
    day_window: str,
    *,
    source: str = SOURCE_BOE,
    endpoint: str = NOTICE_ENDPOINT,
) -> set[str]:
    """The identifiers stored for a window at one endpoint.

    With the summary endpoint it tells, without the network, whether a day the
    ledger calls fetched has its summary in L0: the summary is written first."""
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT document_id FROM {TABLE_NAME}"
            " WHERE source = %s AND endpoint = %s AND day_window = %s",
            (source, endpoint, day_window),
        )
        return {f[0] for f in cur.fetchall()}


def touched_windows(conn, *, since: datetime) -> list[str]:
    """The BOE windows with a document stored since `since` (inclusive), sorted.
    `since` needs a time zone; the transaction is the caller's.

    `fetched_at` is enough: an identical document writes nothing."""
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT day_window FROM {TABLE_NAME} WHERE source = %s AND fetched_at >= %s",
            (SOURCE_BOE, since),
        )
        return sorted(row[0] for row in cur.fetchall())


def notices_of(conn, day_window: str, *, source: str = SOURCE_BOE) -> list[tuple]:
    """`(document_id, content, source_url, fetched_at)` of the latest observation
    of each notice of a window, by identifier.

    Only the latest: projecting both versions of a corrected document would write
    two L1 versions in one run."""
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT ON (document_id)"
            f" document_id, content, source_url, fetched_at FROM {TABLE_NAME}"
            " WHERE source = %s AND endpoint = %s AND day_window = %s"
            " ORDER BY document_id, fetched_at DESC",
            (source, NOTICE_ENDPOINT, day_window),
        )
        return cur.fetchall()
