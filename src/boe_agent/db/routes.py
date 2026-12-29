"""The award route of each call, stored: reads the titles in `grants`, classifies
them with `domain.route_classifier` and writes `call_routes`.

Invariants:
- It neither commits nor closes the connection.
- One row per `(call_id, version)`, never deleted. An unchanged row is not written,
  so its `xmin` and `classified_at` stay.
- A call with no current grant keeps its row (`retained`); the views start from the
  current grants, so it is not served.
- With several current titles, the one of the newest version is classified
  (`valid_from DESC, version_id DESC`) and the call is counted.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple

import psycopg

from boe_agent.domain.share import Share
from boe_agent.domain.route_classifier import METHOD, VERSION, Classification, classify

#: Population of `with_several_titles`; `v_coverage` uses the same words.
POPULATION = "calls with current grants"

#: Per call with current grants: the newest title and how many distinct ones it has.
TITLES_QUERY = (
    "SELECT call_id,"
    " (array_agg(call_title ORDER BY valid_from DESC, version_id DESC))[1],"
    " count(DISTINCT call_title)"
    " FROM grants WHERE valid_to IS NULL"
    " GROUP BY call_id ORDER BY call_id"
)

EXISTING_QUERY = (
    "SELECT call_id, route_class, rule, method FROM call_routes WHERE version = %s"
)

#: Only gets new rows and rows whose `(route_class, rule, method)` changed.
UPSERT_QUERY = (
    "INSERT INTO call_routes (call_id, version, route_class, rule, method)"
    " VALUES (%s, %s, %s, %s, %s)"
    " ON CONFLICT (call_id, version) DO UPDATE"
    " SET route_class = EXCLUDED.route_class, rule = EXCLUDED.rule,"
    " method = EXCLUDED.method, classified_at = now()"
)


class RoutesResult(NamedTuple):
    """What one pass did. No split by class: `metrics` prints the range next to its
    measured error, so the share never travels without it."""

    version: str
    current_calls: int
    new: int
    changed: int
    unchanged: int
    retained: int
    with_several_titles: Share


def classify_routes(
    conn: psycopg.Connection,
    *,
    classify: Callable[[str], Classification] = classify,
    version: str = VERSION,
    method: str = METHOD,
) -> RoutesResult:
    """Classifies the title of each call with current grants and writes the new or
    changed rows of `version` to `call_routes`. The caller commits.

    `classified_at` says when the classification last changed: a new title classified
    the same way does not touch the row. Running twice is harmless.
    `classify`, `version` and `method` are injected by tests only."""
    with conn.cursor() as cur:
        cur.execute(TITLES_QUERY)
        titles = cur.fetchall()
        cur.execute(EXISTING_QUERY, (version,))
        existing = {row[0]: tuple(row[1:]) for row in cur.fetchall()}

    new = changed = 0
    write = []
    for call_id, title, _ in titles:
        decision = classify(title)
        row = (decision.route_class, decision.rule, method)
        previous = existing.get(call_id)
        if previous == row:
            continue
        if previous is None:
            new += 1
        else:
            changed += 1
        write.append((call_id, version, *row))
    if write:
        with conn.cursor() as cur:
            cur.executemany(UPSERT_QUERY, write)

    current_rows = {row[0] for row in titles}
    return RoutesResult(
        version=version,
        current_calls=len(titles),
        new=new,
        changed=changed,
        unchanged=len(titles) - new - changed,
        retained=sum(1 for call_id in existing if call_id not in current_rows),
        with_several_titles=Share(sum(1 for row in titles if row[2] > 1), len(titles), POPULATION),
    )
