"""Captures and builds `large_beneficiaries_2026-09-13.json`.

    uv run python -m tests.fixtures.capture_large_beneficiaries capture <raw_dir>
    uv run python -m tests.fixtures.capture_large_beneficiaries build <raw_dir>

Only `capture` uses the network. The file holds every row of four large organisations, not a page of
the endpoint: page 0 of the aggregate is sorted by beneficiary descending, and 941 of its 1,000 rows
have no NIF. It holds no row without a NIF and no masked one, because natural persons live there.
See `tests/fixtures/README.md`.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from boe_agent.network.client import Client
from boe_agent.sources.bdns import (
    large_beneficiaries_url,
    walk_large_beneficiaries,
)
from tests.fixtures.natural_person_guard import review

TARGET = Path(__file__).resolve().parent
FILE = "large_beneficiaries_2026-09-13.json"

#: Seconds between requests. A public service of an administration: no parallel calls.
PAUSE = 2.0

PAGE_SIZE = 1000

#: `(NIF, what it is there for)`, in the order of capture and of the file. Each one is there for the
#: reconciliation state it makes possible.
ENTITIES: tuple[tuple[str, str], ...] = (
    (
        "U02560001",
        "matches to the cent: grants_nif_U02560001.json holds all its 180 grants",
    ),
    (
        "Q2866001G",
        "differs: grants_nif_Q2866001G.json is thinned (1,925 of 5,867), so its L1 sum is lower "
        "by construction",
    ),
    (
        "A85309219",
        "no counterpart in L1: the repository holds none of its grants",
    ),
    (
        "Q2818002D",
        "no counterpart in L1, a second case so that the state does not rest on one entity",
    ),
)

_README = (
    "VERBATIM POPULATION, COMPLETE PER ENTITY, COMPOSED ON PURPOSE. These are all the rows "
    "grandesbeneficiarios has for four large organisations, fetched one by one with nifCif. IT IS "
    "NOT A PAGE OF THE ENDPOINT and does not describe how the aggregate is spread: the real page 0 "
    "holds 941 rows without a NIF in 1,000, because the aggregate is sorted by beneficiary "
    "descending, and committing it would have meant fabricating 941 records. None is fabricated "
    "here and the guard flags none. U02560001 matches grants_nif_U02560001.json to the cent, "
    "Q2866001G differs because its fixture is thinned, and the other two have no counterpart in L1. "
    "NO FIGURE OF THIS FILE IS A SHARE OF THE ENDPOINT: the share with an extractable NIF of the "
    "aggregate (32,665 of 32,934 rows of 2025, 99.183 %) was measured apart. The rows without a "
    "NIF and the masked ones are not here: natural persons live there and a file in git is "
    "persistence. See tests/fixtures/README.md."
)


def capture(destination: Path) -> None:
    """Four sequential downloads. Live: sends requests to BDNS."""
    destination.mkdir(parents=True, exist_ok=True)
    with Client(retries=3, timeout=60.0) as client:
        for nif, _why in ENTITIES:
            rows: list[dict] = []
            summary = walk_large_beneficiaries(
                client,
                page_size=PAGE_SIZE,
                on_receive=rows.extend,
                nifCif=nif,
            )
            print(f"{nif}: {summary}")
            (destination / f"{nif}.json").write_text(
                json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False),
                encoding="utf-8",
            )
            time.sleep(PAUSE)


def build(raw: Path) -> None:
    records: list[dict] = []
    entities: list[dict] = []
    for nif, why in ENTITIES:
        rows = json.loads((raw / f"{nif}.json").read_text(encoding="utf-8"))["rows"]
        # A fixture that says it belongs to an entity has to be all of it.
        for row in rows:
            if row["beneficiario"].split()[:1] != [nif]:
                raise SystemExit(f"{nif}: a row does not carry that NIF as its first token")
        entities.append(
            {
                "nif": nif,
                "filas": len(rows),
                "ejercicios": sorted(f["ejercicio"] for f in rows),
                "id_persona": sorted({f["idPersona"] for f in rows}),
                "why": why,
            }
        )
        records.extend(rows)

    suspicions = review(records)
    if suspicions:
        raise SystemExit(
            f"DO NOT LOWER THE GUARD: {len(suspicions)} suspicions. Look at each one before "
            f"fabricating anything (tests/fixtures/README.md). "
            f"{[(s.record_id, s.cut) for s in suspicions]}"
        )

    doc = {
        "_README": _README,
        "endpoint": large_beneficiaries_url(),
        "consulta": "nifCif=<NIF>, one request per entity",
        "url_pagina_0": (
            f"{large_beneficiaries_url()}?page=0&pageSize={PAGE_SIZE}"
            f"&nifCif={ENTITIES[0][0]}"
        ),
        "capturado": "2026-09-13",
        "reconstruible_con": "tests/fixtures/capture_large_beneficiaries.py",
        "page_size_capturado": PAGE_SIZE,
        "entidades": entities,
        "registros_verbatim": len(records),
        "registros_sinteticos": 0,
        "filas": len(records),
        "con_nif_espanol": len(records),
        "sin_nif_espanol": 0,
        "registros": records,
    }
    (TARGET / FILE).write_text(
        json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"written {FILE}: {len(records)} rows, 0 fabricated")


def _main() -> None:
    actions = {"capture": capture, "build": build}
    if len(sys.argv) != 3 or sys.argv[1] not in actions:
        raise SystemExit(__doc__)
    actions[sys.argv[1]](Path(sys.argv[2]))


if __name__ == "__main__":
    _main()
