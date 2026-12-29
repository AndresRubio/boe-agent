"""The two tables behind the shrinkage of a BDNS day (0044).

`projected_snapshots` keeps the L0 snapshot each committed projection read, the
anchor that bounds how many tombstones a confirmed shrinkage may set.
`accepted_shrinkages` keeps what a person who checked the source accepted.

- It only inserts and reads.
- An acceptance holds until L0 speaks again (`current_acceptance`).
- "Newest" is the highest `id`: one writer at a time.
- The transaction is the caller's, the projection's, so that anchor, acceptance
  and L1 writes go in together.
"""

from datetime import datetime
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.db import counts, redacted_pages
from boe_agent.db.redacted_pages import SOURCE_BDNS
from boe_agent.sources import bdns

TABLE_NAME = "projected_snapshots"
ACCEPTED_TABLE = "accepted_shrinkages"

#: Every constraint of both tables is about values our code writes, so a
#: violation is a bug and propagates. A test ties the set to the catalog.
CONSTRAINTS_OF_THIS_CODE = frozenset(
    {
        "projected_snapshots_pkey",
        "projected_snapshots_source_not_empty",
        "projected_snapshots_endpoint_not_empty",
        "projected_snapshots_window_is_iso",
        "projected_snapshots_total_not_negative",
        "accepted_shrinkages_pkey",
        "accepted_shrinkages_source_not_empty",
        "accepted_shrinkages_endpoint_not_empty",
        "accepted_shrinkages_window_is_iso",
        "accepted_shrinkages_total_not_negative",
        "accepted_shrinkages_reason_not_empty",
    }
)

#: Not unique, so no write can violate them.
NON_CONSTRAINING_INDEXES = frozenset(
    {"projected_snapshots_by_window_idx", "accepted_shrinkages_by_window_idx"}
)


class ProjectedSnapshot(NamedTuple):
    """The L0 snapshot a committed projection read: its declared total and the
    time of its newest page."""

    total_elements: int
    observed_at: datetime


def last_projected_snapshot(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> ProjectedSnapshot | None:
    """The newest row of `day_window`, or `None`. The transaction is the
    caller's."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT total_elements, observed_at FROM {t} "
                "WHERE source = %s AND endpoint = %s AND day_window = %s "
                "ORDER BY id DESC LIMIT 1"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (source, endpoint, day_window),
        )
        row = cur.fetchone()
    return None if row is None else ProjectedSnapshot(row[0], row[1])


def last_note_at(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> datetime | None:
    """The `projected_at` of the newest row of `day_window`, or `None`.

    It tells whether an acceptance is spent: the projection that applies one
    records its snapshot with the same `now()`."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT projected_at FROM {t} "
                "WHERE source = %s AND endpoint = %s AND day_window = %s "
                "ORDER BY id DESC LIMIT 1"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (source, endpoint, day_window),
        )
        row = cur.fetchone()
    return None if row is None else row[0]


def record_projected_snapshot(
    conn: psycopg.Connection,
    *,
    day_window: str,
    snapshot: ProjectedSnapshot,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> bool:
    """Record the snapshot the running projection read, unless it is already the
    newest row. Return whether it inserted.

    `ValueError` under autocommit: the anchor would survive a rolled back
    projection."""
    if conn.autocommit:
        raise ValueError(
            "record_projected_snapshot needs a connection with autocommit=False: "
            "the anchor goes in the transaction of the projection that read it"
        )
    if last_projected_snapshot(
        conn, day_window=day_window, source=source, endpoint=endpoint
    ) == snapshot:
        return False
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {t} (source, endpoint, day_window, total_elements, observed_at) "
                "VALUES (%s, %s, %s, %s, %s)"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (source, endpoint, day_window, snapshot.total_elements, snapshot.observed_at),
        )
    return True


class AcceptedShrinkage(NamedTuple):
    """What a person accepted for a window: the total seen at the source (0 for
    an empty day), when and why."""

    total_elements: int
    accepted_at: datetime
    reason: str


def accept_shrinkage(
    conn: psycopg.Connection,
    *,
    day_window: str,
    total_elements: int,
    reason: str,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> None:
    """Record that a person accepts `total_elements` for `day_window`.

    `ValueError` under autocommit: it goes in the transaction of the projection
    that applies it. Whether the total is acceptable is the command's to check."""
    if conn.autocommit:
        raise ValueError(
            "accept_shrinkage needs a connection with autocommit=False: the "
            "acceptance goes in the transaction of the projection that applies it"
        )
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {t} (source, endpoint, day_window, total_elements, reason) "
                "VALUES (%s, %s, %s, %s, %s)"
            ).format(t=sql.Identifier(ACCEPTED_TABLE)),
            (source, endpoint, day_window, total_elements, reason),
        )


def last_accepted_shrinkage(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> AcceptedShrinkage | None:
    """The newest acceptance of `day_window`, still valid or not, or `None`."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT total_elements, accepted_at, reason FROM {t} "
                "WHERE source = %s AND endpoint = %s AND day_window = %s "
                "ORDER BY id DESC LIMIT 1"
            ).format(t=sql.Identifier(ACCEPTED_TABLE)),
            (source, endpoint, day_window),
        )
        row = cur.fetchone()
    return None if row is None else AcceptedShrinkage(*row)


def _source_returned_records(
    conn: psycopg.Connection,
    *,
    day_window: str,
    since: datetime,
    source: str,
    endpoint: str,
) -> bool:
    """Whether `daily_counts` holds a complete observation of `day_window`, later
    than `since`, with a positive total."""
    return any(
        row.action in counts.COMPLETE_ACTIONS
        and row.total_elements is not None
        and row.total_elements > 0
        for row in counts.totals_since(
            conn, day_window=day_window, since=since, source=source, endpoint=endpoint
        )
    )


def windows_with_expired_zero(
    conn: psycopg.Connection,
    *,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> list[str]:
    """The windows whose newest snapshot is an accepted 0 that no longer holds,
    sorted.

    A source back with the same total writes no L0 page, so the pipeline would
    not project the day again and its grants would stay buried."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT day_window FROM (SELECT DISTINCT ON (day_window) day_window, total_elements "
                "FROM {t} WHERE source = %s AND endpoint = %s "
                "ORDER BY day_window, id DESC) AS latest WHERE total_elements = 0 "
                "ORDER BY day_window"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (source, endpoint),
        )
        zeros = [row[0] for row in cur.fetchall()]
    return [
        day_window
        for day_window in zeros
        if current_acceptance(conn, day_window=day_window, source=source, endpoint=endpoint) is None
    ]


def current_acceptance(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> AcceptedShrinkage | None:
    """The newest acceptance of `day_window` if it still holds, else `None`.

    It expires once L0 has a page as new or newer. A 0 also expires on a later
    complete observation with records in `daily_counts`: a probe that matches L0
    writes no page, and the 0 would bury the day for good. A `failure` with a
    total does not expire it, as its walk did not finish."""
    acceptance = last_accepted_shrinkage(conn, day_window=day_window, source=source, endpoint=endpoint)
    if acceptance is None:
        return None
    last_page = redacted_pages.last_seen_page(
        conn, day_window=day_window, source=source, endpoint=endpoint
    )
    if last_page is not None and acceptance.accepted_at <= last_page:
        return None
    if acceptance.total_elements == 0 and _source_returned_records(
        conn, day_window=day_window, since=acceptance.accepted_at, source=source, endpoint=endpoint
    ):
        return None
    return acceptance
