"""What a pipeline run knows about each source, as one frozen record per source, so no step needs
its own `if name == "bdns"`.

Not an entry point. The functions are wrapped in lambdas so that a test that replaces one in its
module is still seen by the run.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol

import psycopg

from boe_agent.commands import project, project_boe
from boe_agent.db import (
    versioned_grants,
    contracts,
    verbatim_documents,
    shrinkages,
    redacted_pages,
)
from boe_agent.db import grantors as db_grantors
from boe_agent.db import entities as db_entities
from boe_agent.db import buyers as db_buyers
from boe_agent.db import routes as db_routes


class Breakdown(Protocol):
    """What a recomputation returns: a `NamedTuple` with its counts."""

    def _asdict(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class RunSourcePhase:
    """A source as the run sees it.

    `closed_key` is the projection summary's count of current rows closed on purpose, which
    the gate subtracts. `daily_resweep` asks the last days again every day (BDNS registers grants
    months late) instead of claiming the oldest open day. `windows_to_reproject` are those to
    project again although their L0 has not moved."""

    name: str
    ledger: str
    current_table: str
    closed_key: str
    inconsistent_prefix: str
    daily_resweep: bool
    project_range: Callable[[psycopg.Connection, date, date], dict]
    touched_windows: Callable[[psycopg.Connection, datetime], list[str]]
    windows_to_reproject: Callable[[psycopg.Connection], list[str]]
    recomputations: tuple[tuple[str, Callable[[psycopg.Connection], Breakdown]], ...]


BDNS = RunSourcePhase(
    name="bdns",
    ledger="grants",
    current_table=versioned_grants.TABLE_NAME,
    closed_key="tombstones",
    inconsistent_prefix="inconsistent_grantor:",
    daily_resweep=True,
    project_range=lambda conn, since, until: project.project_range(conn, since, until),
    touched_windows=lambda conn, since: redacted_pages.touched_windows(conn, since=since),
    windows_to_reproject=lambda conn: shrinkages.windows_with_expired_zero(conn),
    recomputations=(
        ("entities", lambda conn: db_entities.project_entities(conn)),
        ("grantors", lambda conn: db_grantors.project_grantors(conn)),
        ("routes", lambda conn: db_routes.classify_routes(conn)),
    ),
)

BOE = RunSourcePhase(
    name="boe",
    ledger="contracts",
    current_table=contracts.TABLE_NAME,
    closed_key="withdrawn",
    inconsistent_prefix="inconsistent_buyer:",
    daily_resweep=False,
    project_range=lambda conn, since, until: project_boe.project_range(conn, since, until),
    touched_windows=lambda conn, since: verbatim_documents.touched_windows(conn, since=since),
    windows_to_reproject=lambda conn: [],
    recomputations=(("buyers", lambda conn: db_buyers.project_buyers(conn)),),
)

#: Each source by name, in the order the run plans, fills, projects and recomputes them.
BY_NAME: Mapping[str, RunSourcePhase] = {f.name: f for f in (BDNS, BOE)}

#: The sources' names, in that order.
SOURCES: tuple[str, ...] = tuple(BY_NAME)
