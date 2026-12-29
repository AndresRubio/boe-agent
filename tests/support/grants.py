"""From a BDNS fixture to `grants` rows without the pipeline.

`seed` writes the table directly, so a fixture need not be split into one day windows. The
parser is the real one, so `beneficiary_nif` and `aid_equivalent` are production's.
"""

import json
from pathlib import Path
from typing import Any

from boe_agent.parsing.grants import (
    PARSER_VERSION,
    Grant,
    instrument_index,
    parse,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

#: The grant fixtures by name, so that a renamed one breaks here.
F_RED_CROSS = "grants_nif_Q2866001G.json"
F_UTE = "grants_nif_U02560001.json"
F_DAY_WITHOUT_NIF = "organisations_2025-11-20.json"

COLUMNS = list(Grant._fields) + ["source_url", "parser_version"]


def load(name: str) -> Any:
    """The JSON of fixture `name`, an object or a list, read afresh so it can be mutated."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


INSTRUMENTS = instrument_index(
    [(t["id"], t["descripcion"]) for t in load("instruments.json")]
)


def parse_all(records: list[dict]) -> list[Grant]:
    """The records parsed by the real parser. All must parse, or the test's population would
    be smaller than it says."""
    grants = []
    for record in records:
        result = parse(record, instruments=INSTRUMENTS)
        assert isinstance(result, Grant), result
        grants.append(result)
    return grants


def grants_of(name: str) -> list[Grant]:
    """The parsed grants of fixture `name`."""
    return parse_all(load(name)["registros"])


def seed(
    conn, grants: list[Grant], *, source_url: str = "https://fixture/grants"
) -> None:
    """Writes current versions of the grants directly. No commit."""
    placeholders = ", ".join(f"%({c})s" for c in COLUMNS)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO grants ({', '.join(COLUMNS)}) VALUES ({placeholders})",
            [
                {**c._asdict(), "source_url": source_url, "parser_version": PARSER_VERSION}
                for c in grants
            ],
        )


def tombstone_where(conn, table_name: str, condition: str, parameters=()) -> int:
    """Closes the current versions of `table_name` matching `condition`, as the store does when
    the source stops publishing a record, and returns how many. No commit."""
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE {table_name} SET valid_to = now() WHERE valid_to IS NULL AND {condition}",
            parameters,
        )
        return cur.rowcount


def tombstone(conn, ids) -> int:
    """`tombstone_where` for those grant ids."""
    return tombstone_where(conn, "grants", "id = ANY(%s)", (list(ids),))
