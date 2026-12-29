"""Entry point that ingests one day of BDNS into L0:

    python -m boe_agent.commands.ingest_day 2026-09-03

One day, not a range: several days are `commands/sweep.py`. The loop lives here
and not in `db/redacted_pages` because a store does not reach the network.
"""

from collections.abc import Callable
from datetime import date
import sys

import psycopg

from boe_agent.commands.arguments import read_day
from boe_agent.db import redacted_pages
from boe_agent.db.writing import open_for_writing
from boe_agent.sources import bdns
from boe_agent.network.client import Client


def ingest_day(
    conn: psycopg.Connection,
    client: Client,
    day: date,
    *,
    page_size: int = redacted_pages.DEFAULT_PAGE_SIZE,
    on_complete: Callable[[int, str], None] | None = None,
) -> dict:
    """Walk all of `day` in `concesiones/busqueda` into L0, one transaction per page.

    Resumes an interrupted day, and `from_page` says where it started. Raises, with
    the committed pages kept, `EmptyWindow`, `IncompletePagination`,
    `DateFilterIgnored`, `NaturalPersonInL0`, `InconsistentPage` or what the client
    raises. `on_complete(page, state)` runs as each page commits.
    """
    # ISO, never the API's `dd/mm/yyyy`: `09/03/2026` with day and month swapped
    # returns another day without an error.
    day_window = day.isoformat()
    counters = dict.fromkeys(redacted_pages.PAGE_STATES, 0)

    def on_receive(page: bdns.GrantsPage) -> None:
        state = redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=day_window,
            page_size=page.page_size,
            page=page.number,
            total_elements=page.total_elements,
            records=page.records,
            discarded=page.discarded,
            source_url=page.url,
        )
        counters[state] += 1
        if on_complete is not None:
            on_complete(page.number, state)

    # The rollback closes the read-only transaction, which would otherwise hold a
    # snapshot for the whole download.
    resumption = redacted_pages.stored_resumption(
        conn,
        day_window=day_window,
        source=redacted_pages.SOURCE_BDNS,
        endpoint=bdns.GRANTS_ENDPOINT,
        page_size=page_size,
    )
    conn.rollback()

    summary = bdns.walk_day(
        client,
        day=day,
        page_size=page_size,
        on_receive=on_receive,
        resumption=resumption,
    )
    return {**summary, **counters}


USAGE = "usage: python -m boe_agent.commands.ingest_day YYYY-MM-DD"


def _main() -> None:
    """Ingest one day into L0, after taking the run lock and applying migrations."""
    if len(sys.argv) != 2:
        raise SystemExit(USAGE)
    day = read_day(sys.argv[1], USAGE)

    conn = open_for_writing()
    try:
        with Client() as client:
            # Each page is reported as it commits, so a broken download still
            # shows what was written.
            summary = ingest_day(
                conn,
                client,
                day,
                on_complete=lambda page, state: print(
                    f"page {page}: {state}"
                ),
            )
            print(summary)
    finally:
        conn.close()


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("ingest_day", _main, usage=USAGE, arguments=sys.argv[1:])
