"""The BOE observation ledger: one row each time a day is tried and its outcome
found.

It answers what `verbatim_documents` cannot: which days of a range were ever
tried. It decides no outcome and compares no edition sequence.
"""

from collections.abc import Sequence
from datetime import datetime

import psycopg
from psycopg import sql

from boe_agent.domain.errors import IngestError

TABLE_NAME = "boe_observations"

#: The values of `outcome`: `complete` (all that was declared is stored), `incomplete`, `no_5a`
#: (summary without section 5A), `no_edition` (no summary: Sunday, holiday) and `failure` (no
#: observable outcome).
OUTCOME_COMPLETE = "complete"
OUTCOME_INCOMPLETE = "incomplete"
OUTCOME_NO_5A = "no_5a"
OUTCOME_NO_EDITION = "no_edition"
OUTCOME_FAILED = "failure"

OUTCOMES = frozenset({
    OUTCOME_COMPLETE,
    OUTCOME_INCOMPLETE,
    OUTCOME_NO_5A,
    OUTCOME_NO_EDITION,
    OUTCOME_FAILED,
})

#: What a re-run compares. Not `observed_at`, or every run would write a row for
#: days that did not change.
_OBSERVED_COLUMNS = ("outcome", "summary_id", "declared", "stored", "error")

#: What a read returns, in order.
_COLUMNS = ("day_window", "observed_at", *_OBSERVED_COLUMNS)

#: CHECKs the source can break: the BOE writes the summary identifier.
_SOURCE_CHECKS = frozenset({
    "boe_observations_summary_id_well_formed",
    "boe_observations_summary_year_matches_window",
})

#: CHECKs only this code can break. They propagate outside `IngestError`, or a
#: mistyped outcome would note a month of anomalous days and go on.
_CHECKS_OF_THIS_CODE = frozenset({
    "boe_observations_window_is_iso_date",
    "boe_observations_outcome_valid",
    "boe_observations_outcome_coherent",
    "boe_observations_declared_not_negative",
    "boe_observations_stored_not_negative",
    "boe_observations_error_not_empty",
})


class InconsistentObservation(IngestError):
    """The observation breaks a CHECK the source can break: the summary
    identifier. A test ties both lists of CHECKs to `pg_constraint`."""


def record_observation(
    conn: psycopg.Connection,
    *,
    day_window: str,
    outcome: str,
    summary_id: str | None = None,
    declared: int | None = None,
    stored: int | None = None,
    error: str | None = None,
    observed_at: datetime | None = None,
) -> str:
    """Record how `day_window` came out and commit. Return `"new"`,
    `"unchanged"` (writes nothing) or `"changed"` (the old row stays).

    Raises `InconsistentObservation` for a summary id that is malformed or of
    another year; other violations propagate. It commits, or rolls back."""
    last = last_observation(conn, day_window=day_window)
    if last is not None:
        observed = (outcome, summary_id, declared, stored, error)
        if tuple(last[c] for c in _OBSERVED_COLUMNS) == observed:
            # No write.
            conn.rollback()
            return "unchanged"

    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {t} (day_window, observed_at, outcome,"
                    " summary_id, declared, stored, error)"
                    " VALUES (%s, COALESCE(%s, now()), %s, %s, %s, %s, %s)"
                ).format(t=sql.Identifier(TABLE_NAME)),
                (day_window, observed_at, outcome, summary_id,
                 declared, stored, error),
            )
        conn.commit()
    except psycopg.errors.CheckViolation as exc:
        conn.rollback()
        # Only the source's CHECKs are translated; the rest propagate.
        if exc.diag.constraint_name not in _SOURCE_CHECKS:
            raise
        raise InconsistentObservation(
            f"the observation of {day_window!r} declares summary_id={summary_id!r}: "
            f"{exc.diag.constraint_name}"
        ) from exc

    return "new" if last is None else "changed"


def last_observation(conn: psycopg.Connection, *, day_window: str) -> dict | None:
    """The latest observation of `day_window`, or `None` if it was never tried.

    In `l0_documents` a Sunday with no edition and a day nobody looked at leave
    the same trace, none. The transaction is the caller's."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT {c} FROM {t} WHERE day_window = %s"
                " ORDER BY observed_at DESC LIMIT 1"
            ).format(
                c=sql.SQL(", ").join(sql.Identifier(x) for x in _COLUMNS),
                t=sql.Identifier(TABLE_NAME),
            ),
            (day_window,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return dict(zip(_COLUMNS, row, strict=True))


def range_coverage(
    conn: psycopg.Connection, *, day_windows: Sequence[str]
) -> dict[str, dict | None]:
    """The latest observation of each of `day_windows`, `None` without one, in
    their order. It means "complete against the summary the source served".
    `ValueError` if `day_windows` is empty; the transaction is the caller's."""
    if not day_windows:
        raise ValueError(
            "range_coverage needs at least one window: a coverage of zero days "
            "would say nothing is missing without having looked"
        )

    calendar = list(day_windows)
    outer_columns = sql.SQL(", ").join(
        sql.SQL("u.{}").format(sql.Identifier(x)) for x in _COLUMNS[1:]
    )
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT c.day_window, {cu}"
                " FROM unnest(%s::text[]) AS c(day_window)"
                " LEFT JOIN LATERAL ("
                "   SELECT {ci} FROM {t} AS o"
                "   WHERE o.day_window = c.day_window"
                "   ORDER BY o.observed_at DESC LIMIT 1"
                " ) AS u ON true"
            ).format(
                cu=outer_columns,
                ci=sql.SQL(", ").join(sql.Identifier(x) for x in _COLUMNS[1:]),
                t=sql.Identifier(TABLE_NAME),
            ),
            (calendar,),
        )
        rows = cur.fetchall()

    # A NULL `observed_at`, a NOT NULL column, marks a day with no observation.
    found = {
        f[0]: dict(zip(_COLUMNS, f, strict=True)) if f[1] is not None else None
        for f in rows
    }

    # Rebuilt from the calendar, so a lost day shows as `None`. With this line a
    # mutation removing the `LEFT` above is equivalent: do not drop this one.
    coverage: dict[str, dict | None] = {v: found.get(v) for v in calendar}
    if len(coverage) != len(set(calendar)):  # pragma: no cover - defensive
        raise ValueError(
            f"the coverage has {len(coverage)} days for a calendar of "
            f"{len(set(calendar))}: the query did not cover the calendar"
        )
    return coverage


def days_never_attempted(
    conn: psycopg.Connection, *, day_windows: Sequence[str]
) -> list[str]:
    """The days of `day_windows` with no observation, in calendar order.

    A failed day was tried and is not listed, and neither is a Sunday with no
    edition. The transaction is the caller's."""
    return [v for v, o in range_coverage(conn, day_windows=day_windows).items()
            if o is None]
