"""Entry point that loads the 8 BDNS taxonomies:

    python -m boe_agent.commands.taxonomies

The loop lives here and not in `db/taxonomies` because a store does not reach the
network.
"""

from collections.abc import Callable

import psycopg

from boe_agent.db.writing import open_for_writing
from boe_agent.db.taxonomies import load
from boe_agent.sources import bdns
from boe_agent.network.client import Client

USAGE = (
    "usage: python -m boe_agent.commands.taxonomies\n"
    "  (no arguments; asks BDNS for the 8 taxonomies, applies the pending migrations "
    "and stores them in the BOE_AGENT_DSN database)"
)


def load_all(
    conn: psycopg.Connection,
    client: Client,
    on_complete: Callable[[str, dict], None] | None = None,
) -> dict[str, dict]:
    """Fetch and load the 8 taxonomies in order, never concurrently against the API.

    Returns the counters of `load` by table name, and `on_complete` gets each as it
    commits. The stored `source_url` is the one actually requested, with `vpd=GE`,
    which `taxonomy_url` leaves out.
    """
    # `regions` arrives as a tree; the others are already the flat list `load` expects.
    results = {}
    for name in bdns.TAXONOMIES:
        data, effective_url = bdns.fetch_taxonomy(client, name)
        records = bdns.flatten_regions(data) if name == "regions" else data
        counters = load(conn, name, records, effective_url)
        results[name] = counters
        if on_complete is not None:
            on_complete(name, counters)
    return results


def _main() -> None:
    """Load the 8 taxonomies, after taking the run lock and applying migrations."""
    conn = open_for_writing()
    try:
        with Client() as client:
            # Each table is reported as it ends, so earlier ones show if one fails.
            load_all(
                conn,
                client,
                on_complete=lambda table_name, counters: print(f"{table_name}: {counters}"),
            )
    finally:
        conn.close()


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("taxonomies", _main, usage=USAGE, without_arguments=True)
