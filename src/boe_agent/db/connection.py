"""Connections to Postgres: DSN resolution and a connection factory.

No pooling and no module-wide connection: whoever opens one closes it.
"""

import os

import psycopg
from psycopg.conninfo import conninfo_to_dict

#: The environment variable read when no connection string is passed.
DSN_VARIABLE = "BOE_AGENT_DSN"


class MissingDsn(Exception):
    """`BOE_AGENT_DSN` is unset or blank and nobody passed a string.

    There is no default, so that a command cannot write to whatever happens to listen there.
    Not an `IngestError`: an ingest loop must not swallow it."""


#: Added after the DSN's own `options`. JIT off: with 2025 loaded it compiled for 4-5 s before each
#: read of `v_coverage` and never paid it back. Set at start-up because a `ROLLBACK` undoes a `SET`.
SESSION_OPTIONS = "-c jit=off"


def dsn() -> str:
    """Returns `BOE_AGENT_DSN`; raises `MissingDsn` if it is unset or blank."""
    string = os.environ.get(DSN_VARIABLE, "")
    if not string.strip():
        raise MissingDsn(
            f"{DSN_VARIABLE} is not set: say which database to connect to, for example "
            f"`export {DSN_VARIABLE}=postgresql://boe:boe@localhost:5433/boe` for the "
            f"development database. There is no default"
        )
    return string


def connect_db(string: str | None = None) -> psycopg.Connection:
    """Opens a connection to `string`, or to `dsn()`, with `SESSION_OPTIONS`.

    Transaction: the caller's (`autocommit` is False).
    """
    string = string if string is not None else dsn()
    # Passing `options` hides the `PGOPTIONS` libpq would read, so both sources are kept, in libpq's order.
    own_options = conninfo_to_dict(string).get("options") or os.environ.get("PGOPTIONS")
    options = f"{own_options} {SESSION_OPTIONS}" if own_options else SESSION_OPTIONS
    conn = psycopg.connect(string, options=options)
    conn.autocommit = False
    return conn
