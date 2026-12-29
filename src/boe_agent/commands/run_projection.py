"""The projection and recomputation steps of a pipeline run, and the rows its gate counts.

`commands/pipeline.py` folds the frozen results into its state.

- A source leaves as unprojected what did not come out clean and what it did not
  reach, each day with its reason.
- No reason, tally or event carries an exception message: a `psycopg.Error` goes
  as its class and SQLSTATE (`queue.failure_text`), any other as its class.
- It calls neither `db/writing` nor `migrations.apply`.

See docs/pipeline.md.
"""

import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import psycopg
from psycopg import sql

# Sibling commands may be imported; only the layers below may not import `commands/`.
from boe_agent.commands import run_alerts, queue, project_boe
from boe_agent.commands.run_sources_state import BY_NAME
from boe_agent.commands.run_readings import (
    read,
    reason,
    database_clock,
    previously_unprojected,
    touched,
)
from boe_agent.db import grantors as db_grantors
from boe_agent.db import runs
from boe_agent.db import buyers as db_buyers
from boe_agent.domain.errors import HardStop
from boe_agent.parsing.grants import EmptyInstrumentTaxonomy

#: Why a day stays in `unprojected` when its source did not project.
NO_PROJECTION_REASON = "the source did not project in this run"


@dataclass(frozen=True)
class Projection:
    """What a source's projection left.

    `closed` counts the current rows it closed on purpose, and `failed_step` is
    `(step, class)`.
    """

    cutoff: datetime
    finished: bool
    unprojected: Mapping[str, str]
    closed: int
    hard_stop: str | None
    failed_step: tuple[str, str] | None
    tallies: Mapping[str, int]


@dataclass(frozen=True)
class Recomputation:
    """What a source's recomputations left.

    `inconsistent` holds the keys of the inconsistent grantors or buyers, `None` if
    that recomputation did not run.
    """

    hard_stop: str | None
    failed_step: tuple[str, str] | None
    tallies: Mapping[str, Mapping[str, int]]
    seconds: Mapping[str, float]
    inconsistent: frozenset[str] | None


def _add_to(tallies: dict[str, int], summary: Mapping[str, Any] | None) -> None:
    """Add the integer counts of `summary` into `tallies`, leaving out lists and reasons."""
    for key, value in (summary or {}).items():
        if isinstance(value, int) and not isinstance(value, bool):
            tallies[key] = tallies.get(key, 0) + value


def project_source(conn: psycopg.Connection, name: str, *,
                   started_at: datetime) -> Projection:
    """Project the days L0 moved since the last finished projection, one per call.

    Adds the days left unprojected last time and those the source asks to redo. A
    `HardStop` ends the source and an empty instrument taxonomy fails the step. The
    cutoff is read before the days: under the lock nobody else writes L0, so each
    changed day is projected once. Each day commits; the reads are rolled back.
    """
    source = BY_NAME[name]
    carried_over = previously_unprojected(conn, name)
    cutoff = database_clock(conn)
    since = (
        read(conn, lambda: runs.last_finished_projection(conn, source=name))
        or read(conn, lambda: runs.first_started_at(conn))
        or started_at
    )
    # Plus the days to redo although L0 did not move: in BDNS, an expired accepted 0.
    to_reproject = read(conn, lambda: source.windows_to_reproject(conn))
    days = sorted(set(touched(conn, source, since)) | set(carried_over) | set(to_reproject))
    unprojected: dict[str, str] = {}
    tallies: dict[str, int] = {}

    def not_reached(since_index: int, exc: Exception) -> None:
        """Roll back the day that ended the projection and keep it and the rest."""
        conn.rollback()
        unprojected.update(
            (pending_day, f"not reached: {type(exc).__name__}")
            for pending_day in days[since_index:])

    def projection(*, hard_stop: str | None = None,
                   failed_step: tuple[str, str] | None = None) -> Projection:
        return Projection(
            cutoff=cutoff,
            finished=hard_stop is None and failed_step is None,
            unprojected=unprojected,
            closed=tallies.get(source.closed_key, 0),
            hard_stop=hard_stop,
            failed_step=failed_step,
            tallies=tallies,
        )

    for index, day in enumerate(days):
        one_day = date.fromisoformat(day)
        try:
            summary = source.project_range(conn, one_day, one_day)
        except HardStop as exc:
            not_reached(index, exc)
            return projection(hard_stop=type(exc).__name__)
        except EmptyInstrumentTaxonomy as exc:
            not_reached(index, exc)
            return projection(failed_step=("projection", type(exc).__name__))
        except project_boe.WholeDayQuarantined as exc:
            # The day committed before the guard fired, so what it withdrew counts
            # for the gate.
            conn.rollback()
            _add_to(tallies, exc.summary)
            unprojected[day] = type(exc).__name__
            continue
        except Exception as exc:
            conn.rollback()
            unprojected[day] = reason(exc)
            continue
        _add_to(tallies, summary)
        if day in summary["windows_with_failure"]:
            unprojected[day] = queue.cause_name(summary["failure_reasons"][day])
    return projection()


def recompute_source(conn: psycopg.Connection, name: str) -> Recomputation:
    """Rebuild the dimensions of `name`'s ledger, committing after each.

    A `HardStop` or any other exception rolls back and stops the ones left.
    """
    tallies: dict[str, dict[str, int]] = {}
    seconds: dict[str, float] = {}
    inconsistent: frozenset[str] | None = None
    hard_stop: str | None = None
    failed_step: tuple[str, str] | None = None
    for step, recomputation in BY_NAME[name].recomputations:
        started = time.monotonic()
        try:
            result = recomputation(conn)
            conn.commit()
        except HardStop as exc:
            conn.rollback()
            hard_stop = type(exc).__name__
            break
        except Exception as exc:
            conn.rollback()
            failed_step = (step, type(exc).__name__)
            break
        finally:
            seconds[step] = round(time.monotonic() - started, 3)
        if isinstance(result, db_buyers.BuyersResult):
            inconsistent = frozenset(run_alerts.inconsistent_buyers(result.inconsistent))
        elif isinstance(result, db_grantors.GrantorsResult):
            inconsistent = frozenset(
                run_alerts.inconsistent_grantors(result.inconsistent))
        tallies[step] = {}
        _add_to(tallies[step], result._asdict())
    return Recomputation(hard_stop, failed_step, tallies, seconds, inconsistent)


def _count_current(conn: psycopg.Connection, table_name: str) -> int:
    """The current rows (`valid_to IS NULL`) of `table_name`. Rolls the read back."""
    query = sql.SQL("SELECT count(*) FROM {t} WHERE valid_to IS NULL").format(
        t=sql.Identifier(table_name))
    row = read(conn, lambda: conn.execute(query).fetchone())
    assert row is not None  # an aggregate without GROUP BY always returns one row
    return int(row[0])


def current_rows(conn: psycopg.Connection) -> dict[str, int]:
    """Current rows of each ledger, by source."""
    return {name: _count_current(conn, f.current_table) for name, f in BY_NAME.items()}


def shrunk_ledgers(closed: Mapping[str, int], before: Mapping[str, int],
                   after: Mapping[str, int]) -> list[str]:
    """The ledgers with fewer current rows than before the fill, less the rows their
    projections closed on purpose (`closed`, by source).
    """
    return [
        f.ledger for name, f in BY_NAME.items()
        if after[name] < before[name] - closed.get(name, 0)
    ]
