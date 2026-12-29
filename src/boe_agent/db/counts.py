"""The count ledger of BDNS: one row per probe of a day.

A record of observations, not a cache of the truth. It compares nothing.

- The baseline for "did this day change?" is `redacted_pages.coverage()`, never
  a count of this table.
- `total_elements` and `error` exclude each other; `error_action` says what
  failed after the probe and goes with a count.
- A 0 is never stored as a count: an empty day is `ACTION_EMPTY`.
- The transaction is the caller's, also when this raises.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.db.redacted_pages import SOURCE_BDNS
from boe_agent.domain.errors import IngestError
from boe_agent.sources import bdns

#: Public so that callers can check the table exists without creating it.
TABLE_NAME = "daily_counts"

#: The closed set of `action`, as the CHECK `daily_counts_action_valid` has it.
ACTION_INGESTED = "ingested"
ACTION_REPAGINATED = "repaginated"
ACTION_UNCHANGED = "unchanged"
ACTION_EMPTY = "empty"
ACTION_FAILED = "failure"

ACTIONS = frozenset(
    {ACTION_INGESTED, ACTION_REPAGINATED, ACTION_UNCHANGED, ACTION_EMPTY, ACTION_FAILED}
)

#: A complete observation of a day: the probe matched an L0 snapshot that adds
#: up, or a walk left it so. It decides what confirms a shrinkage and what
#: expires an accepted 0.
COMPLETE_ACTIONS = frozenset({ACTION_INGESTED, ACTION_REPAGINATED, ACTION_UNCHANGED})

#: What counts as a verification: a day confirmed empty does, a failure does not.
_VERIFYING_ACTIONS = ACTIONS - {ACTION_FAILED}

#: CHECKs that describe a source anomaly: the total arrives as the source gave it.
_SOURCE_CHECKS = frozenset(
    {
        "daily_counts_total_elements_positive",
    }
)

#: CHECKs only a caller's fault can trip. They propagate outside `IngestError`.
_CHECKS_OF_THIS_CODE = frozenset(
    {
        "daily_counts_count_xor_error",
        "daily_counts_action_valid",
        "daily_counts_action_coherent",
        "daily_counts_window_is_iso",
        "daily_counts_error_not_empty",
        "daily_counts_error_action_not_empty",
    }
)


class InconsistentObservation(IngestError):
    """The source declared a `total_elements` of zero or less. The database
    refuses it, so no `if` can be forgotten."""


def record_observation(
    conn: psycopg.Connection,
    *,
    day_window: str,
    action: str,
    total_elements: int | None = None,
    error: str | None = None,
    error_action: str | None = None,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
    observed_at: datetime | None = None,
) -> None:
    """Write one row: `day_window` was probed and this was decided.

    `total_elements` and `error` describe the probe; `error_action` why the step
    after it failed. `observed_at` defaults to `now()`, the start of the
    transaction. Raises `InconsistentObservation` for a total not positive, which
    leaves the transaction aborted, and `ValueError` under autocommit."""
    if conn.autocommit:
        raise ValueError(
            "record_observation needs a connection with autocommit=False: the "
            "transaction is the caller's, and with autocommit=True there is none "
            "to control"
        )

    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {t} "
                    "(source, endpoint, day_window, observed_at, "
                    "total_elements, error, error_action, action) "
                    "VALUES (%s, %s, %s, COALESCE(%s, now()), %s, %s, %s, %s)"
                ).format(t=sql.Identifier(TABLE_NAME)),
                (
                    source,
                    endpoint,
                    day_window,
                    observed_at,
                    total_elements,
                    error,
                    error_action,
                    action,
                ),
            )
    except psycopg.errors.CheckViolation as exc:
        # An unclassified CHECK propagates: when in doubt, let it show.
        if exc.diag.constraint_name not in _SOURCE_CHECKS:
            raise
        raise InconsistentObservation(
            f"the observation of {day_window!r} ({source}/{endpoint}) declares "
            f"total_elements={total_elements!r}, which is not a positive count: "
            f"{exc.diag.constraint_name}"
        ) from exc


def last_observation(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> dict | None:
    """The latest observation of `day_window` as a dict of its eight columns, or
    `None`. The transaction is the caller's."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT source, endpoint, day_window, observed_at, "
                "total_elements, error, error_action, action FROM {t} "
                "WHERE source = %s AND endpoint = %s AND day_window = %s "
                "ORDER BY observed_at DESC LIMIT 1"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (source, endpoint, day_window),
        )
        row = cur.fetchone()
    if row is None:
        return None
    keys = (
        "source",
        "endpoint",
        "day_window",
        "observed_at",
        "total_elements",
        "error",
        "error_action",
        "action",
    )
    return dict(zip(keys, row, strict=True))


class ObservedTotal(NamedTuple):
    """A ledger row as `totals_since` reads it. `total_elements` is `None` if the
    probe failed."""

    observed_at: datetime
    total_elements: int | None
    action: str


def totals_since(
    conn: psycopg.Connection,
    *,
    day_window: str,
    since: datetime,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> list[ObservedTotal]:
    """The probes of `day_window` observed strictly after `since`, oldest first:
    the observation at `since` cannot confirm itself. The transaction is the
    caller's."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT observed_at, total_elements, action FROM {t} "
                "WHERE source = %s AND endpoint = %s AND day_window = %s "
                "AND observed_at > %s ORDER BY observed_at"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (source, endpoint, day_window, since),
        )
        return [ObservedTotal(*row) for row in cur.fetchall()]


def windows_unverified_since(
    conn: psycopg.Connection,
    *,
    before_of: datetime,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> list[str]:
    """The windows whose last verification is before `before_of`, or that never
    verified, sorted. A window absent from the ledger is not listed. The
    transaction is the caller's."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT day_window FROM {t} "
                "WHERE source = %s AND endpoint = %s "
                "GROUP BY day_window "
                "HAVING max(observed_at) FILTER (WHERE action = ANY(%s)) < %s "
                "OR count(*) FILTER (WHERE action = ANY(%s)) = 0 "
                "ORDER BY day_window"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (
                source,
                endpoint,
                list(_VERIFYING_ACTIONS),
                before_of,
                list(_VERIFYING_ACTIONS),
            ),
        )
        return [row[0] for row in cur.fetchall()]


def range_breakdown(
    conn: psycopg.Connection,
    *,
    day_windows: Sequence[str],
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> dict[str, str | None]:
    """The last `action` of each of `day_windows`, `None` without rows, in their
    order. The calendar drives the query, so an empty ledger cannot read as
    clean. `ValueError` if `day_windows` is empty."""
    if not day_windows:
        raise ValueError(
            "range_breakdown needs at least one window: a breakdown of zero days "
            "would say nothing is missing without having looked"
        )

    calendar = list(day_windows)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT c.day_window, u.action "
                "FROM unnest(%s::text[]) AS c(day_window) "
                "LEFT JOIN LATERAL ("
                "  SELECT action FROM {t} AS o "
                "  WHERE o.source = %s AND o.endpoint = %s "
                "    AND o.day_window = c.day_window "
                "  ORDER BY o.observed_at DESC LIMIT 1"
                ") AS u ON true"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (calendar, source, endpoint),
        )
        found: dict[str, str | None] = dict(cur.fetchall())

    # Rebuilt from the calendar, so a lost day shows as `None`.
    breakdown: dict[str, str | None] = {v: found.get(v) for v in calendar}
    if len(breakdown) != len(set(calendar)):  # pragma: no cover - defensive
        raise ValueError(
            f"the breakdown has {len(breakdown)} days for a calendar of "
            f"{len(set(calendar))}: the query did not cover the calendar"
        )
    return breakdown
