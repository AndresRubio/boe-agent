"""Captures and builds the three BDNS population fixtures: one NIF with many spellings, one UTE and
one day with records without a NIF.

    uv run python -m tests.fixtures.capture_grant_populations capture <raw_dir>
    uv run python -m tests.fixtures.capture_grant_populations build <raw_dir>

Only `capture` uses the network. The raw folder is never committed, because it has not passed the
guard. `build` writes nothing if the guard flags one record, and on a new day it flags every record
without a NIF. Read `tests/fixtures/README.md` before fabricating anything.
"""

from __future__ import annotations

import collections
import json
import sys
import time
from datetime import date
from pathlib import Path

from boe_agent.network.client import Client
from boe_agent.sources.bdns import (
    filter_natural_persons,
    grants_url,
    walk_day,
)
from tests.fixtures.natural_person_guard import review

TARGET = Path(__file__).resolve().parent

#: Seconds between pages. A public service of an administration: no tight loops, no parallel calls.
PAUSE = 2.0

#: One in 11 records of the most frequent spelling is kept. That leaves all 133 spellings, a strict
#: winner by frequency (395 against 191) and its span of dates. A flat cap would have tied them.
DOMINANT_STEP = 11

RED_CROSS_NIF = "Q2866001G"
UTE_NIF = "U02560001"
DAY_WITHOUT_NIF = date(2025, 11, 20)


def _walk_nif(client: Client, nif: str, page_size: int) -> dict:
    """Pages `concesiones/busqueda?nifCif=<nif>` with the checks `bdns.walk_day` applies to a day.

    Every record has to carry the NIF as its first token: BDNS drops a parameter it does not know and
    answers the whole table with status 200."""
    number, total, received, discarded = 0, None, 0, 0
    first_ids: dict[int, int] = {}
    records: list[dict] = []
    pages: list[dict] = []

    while True:
        envelope, url = client.get_json_with_url(
            grants_url(),
            params={"page": number, "pageSize": page_size, "nifCif": nif},
            requires_caveat=True,
        )
        assert isinstance(envelope, dict), type(envelope)
        content, declared_total = envelope["content"], envelope["totalElements"]
        if declared_total == 0:
            raise SystemExit(f"the source declares 0 records for nifCif={nif}")
        if total is None:
            total = declared_total
        elif declared_total != total:
            raise SystemExit(
                f"nifCif={nif} declared {total} at the start and {declared_total} "
                f"on page {number}: it changed while paging"
            )
        if content:
            first = content[0]["id"]
            if first in first_ids:
                raise SystemExit(
                    f"page {number} starts with the same record (id {first}) "
                    f"as page {first_ids[first]}"
                )
            first_ids[first] = number
            for record in content:
                token = (record.get("beneficiario") or "").split()
                if not token or token[0].upper() != nif:
                    raise SystemExit(
                        f"page {number} holds a record without {nif} as its first token: "
                        f"the nifCif filter is not being applied"
                    )
            survivors, discards = filter_natural_persons(content)
            received += len(content)
            discarded += discards
            records.extend(survivors)
            pages.append(
                {"number": number, "received": len(content), "discarded": discards, "url": url}
            )
            print(f"  page {number}: {len(content)} received, {discards} discarded", flush=True)
        if received >= total:
            break
        if not content:
            raise SystemExit(f"page {number} arrived empty with {total - received} missing")
        number += 1
        time.sleep(PAUSE)

    if received != total:
        raise SystemExit(f"{received} received for a totalElements of {total}")
    return {"query": f"nifCif={nif}", "page_size": page_size,
            "pages": pages, "total_elements": total, "records": records}


def _capture_day(client: Client, day: date, page_size: int) -> dict:
    pages: list[dict] = []
    records: list[dict] = []

    def on_receive(page) -> None:
        pages.append(
            {"number": page.number, "received": page.received,
             "discarded": page.discarded, "url": page.url}
        )
        records.extend(page.records)
        print(f"  page {page.number}: {page.received} received, {page.discarded} discarded",
              flush=True)
        time.sleep(PAUSE)

    summary = walk_day(client, day=day, page_size=page_size, on_receive=on_receive)
    return {"day": day.isoformat(), "page_size": page_size, "pages": pages,
            "summary": summary, "records": records}


def capture(raw_folder: Path) -> None:
    """The three downloads, one after the other. Live: sends requests to BDNS."""
    raw_folder.mkdir(parents=True, exist_ok=True)

    def save(name: str, download: dict) -> None:
        (raw_folder / name).write_text(json.dumps(download, ensure_ascii=False), encoding="utf-8")

    with Client(timeout=300.0) as client:
        print(f"F1 nifCif={RED_CROSS_NIF}")
        save("f1.json", _walk_nif(client, RED_CROSS_NIF, 1000))
        time.sleep(PAUSE)
        print(f"F2 nifCif={UTE_NIF}")
        save("f2.json", _walk_nif(client, UTE_NIF, 1000))
        time.sleep(PAUSE)
        print(f"F3 day {DAY_WITHOUT_NIF.isoformat()}")
        save("f3.json", _capture_day(client, DAY_WITHOUT_NIF, 10000))
    print("captured in", raw_folder)


def _guard_check(label: str, records: list[dict]) -> None:
    suspicions = review(records)
    summary = collections.Counter(s.cut for s in suspicions)
    print(f"  [guard] {label}: {len(records)} records reviewed, "
          f"suspicions: {dict(summary) or 'none'}")
    if suspicions:
        raise SystemExit(
            f"ABORTED without writing anything: {label} holds {len(suspicions)} records to "
            f"fabricate first. Cuts: {dict(summary)}. Ids: "
            f"{[s.record_id for s in suspicions[:20]]}. "
            f"See tests/fixtures/README.md. DO NOT LOWER THE GUARD."
        )


def _pages(download: dict) -> list[dict]:
    """`paginas_capturadas` as the three fixtures hold it."""
    return [{"numero": p["number"], "recibidos": p["received"],
             "descartados": p["discarded"]} for p in download["pages"]]


def _write(name: str, document: dict) -> None:
    (TARGET / name).write_text(
        json.dumps(document, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )
    print(f"  written {name}: {(TARGET / name).stat().st_size:,} bytes")


def _thin(records: list[dict]) -> tuple[list[dict], str, int]:
    """Keeps every other spelling whole and one in `DOMINANT_STEP` of the most frequent one, in the
    order of arrival.

    Taking the first N would cut its dates to the last months: the API answers by `fechaConcesion`
    descending."""
    occurrences = collections.Counter(r["beneficiario"] for r in records)
    dominant, times_dominant = occurrences.most_common(1)[0]
    seen = 0
    thinned: list[dict] = []
    for record in records:
        if record["beneficiario"] == dominant:
            if seen % DOMINANT_STEP == 0:
                thinned.append(record)
            seen += 1
        else:
            thinned.append(record)
    return thinned, dominant, times_dominant


def build(raw_folder: Path) -> None:
    """Writes the three fixtures from the raw downloads. Offline and deterministic but for the date.

    The keys and the `poblacion` text are the ones the committed fixtures and their tests use."""
    from boe_agent.domain.nif import extract_nif, is_ute

    captured = date.today().isoformat()

    # F1, one NIF with many spellings
    download = json.loads((raw_folder / "f1.json").read_text(encoding="utf-8"))
    records = download["records"]
    _guard_check(f"F1 {RED_CROSS_NIF}", records)
    times_in_source = collections.Counter(r["beneficiario"] for r in records)
    thinned, dominant, times_dominant = _thin(records)
    times_in_fixture = collections.Counter(r["beneficiario"] for r in thinned)
    non_dominant = len(records) - times_dominant
    assert len(times_in_fixture) == len(times_in_source), "spellings were lost"
    assert times_in_fixture.most_common(1)[0][0] == dominant, "the most frequent spelling changed"
    assert times_in_fixture[dominant] > times_in_fixture.most_common(2)[1][1], "a tie"
    _write("grants_nif_Q2866001G.json", {
        "_README": (
            "VERBATIM POPULATION, THINNED IN A SINGLE SPELLING. It is here so that the test that "
            "Q2866001G resolves to ONE entity through all its spellings can fail: "
            "grants_2026-09-03.json has 4 records and 1 spelling of it. Here there are 133 "
            "spellings, one NIF and one idPersona. NO TEST MAY ASSERT THE NUMBER 42: there are 42 "
            "in the 2026 year-to-date window, 100 in 2025 and 133 in the whole corpus. Rebuilt "
            "with tests/fixtures/capture_grant_populations.py. No record is fabricated. See "
            "tests/fixtures/README.md."
        ),
        "consulta": download["query"],
        "url_pagina_0": download["pages"][0]["url"],
        "capturado": captured,
        "reconstruible_con": "tests/fixtures/capture_grant_populations.py",
        "page_size_capturado": download["page_size"],
        "paginas_capturadas": _pages(download),
        "total_elements": download["total_elements"],
        "registros_en_la_fuente": len(records),
        "grafias_en_la_fuente": len(times_in_source),
        "adelgazamiento": {
            "regla": (
                f"every spelling but the most frequent one whole, and one in {DOMINANT_STEP} of "
                f"the most frequent, in the order the API returned them (fechaConcesion "
                f"descending). The file is a subsequence of the response, in its order."
            ),
            "paso_dominante": DOMINANT_STEP,
            "registros_no_dominantes": non_dominant,
            "veces_dominante_en_la_fuente": times_dominant,
            "veces_dominante_en_la_fixture": times_in_fixture[dominant],
            "veces_segunda_en_la_fixture": times_in_fixture.most_common(2)[1][1],
        },
        "registros_verbatim": len(thinned),
        "registros_sinteticos": 0,
        "grafias": len(times_in_fixture),
        "id_persona_distintos": len({r["idPersona"] for r in thinned}),
        "registros": thinned,
    })

    # F2, one UTE
    download = json.loads((raw_folder / "f2.json").read_text(encoding="utf-8"))
    records = download["records"]
    _guard_check(f"F2 {UTE_NIF}", records)
    assert all(
        (nif := extract_nif(r["beneficiario"])) is not None and is_ute(nif)
        for r in records
    )
    _write("grants_nif_U02560001.json", {
        "_README": (
            "VERBATIM POPULATION, COMPLETE. It is here because grants_2026-09-03.json has no NIF "
            "starting with U among its 291 organisations, so a test of the UTE flag would pass on "
            "it for ever. UTEs are 5 of 29,413 organisations (0.017 %) and one day does not reach. "
            "These are all the grants of a real UTE, which is an organisation and goes verbatim. "
            "Rebuilt with tests/fixtures/capture_grant_populations.py. No record is fabricated. See "
            "tests/fixtures/README.md."
        ),
        "consulta": download["query"],
        "url_pagina_0": download["pages"][0]["url"],
        "capturado": captured,
        "reconstruible_con": "tests/fixtures/capture_grant_populations.py",
        "page_size_capturado": download["page_size"],
        "paginas_capturadas": _pages(download),
        "total_elements": download["total_elements"],
        "registros_verbatim": len(records),
        "registros_sinteticos": 0,
        "grafias": len({r["beneficiario"] for r in records}),
        "id_persona_distintos": len({r["idPersona"] for r in records}),
        "forma_juridica": "U",
        "registros": records,
    })

    # F3, one day with records without a NIF
    download = json.loads((raw_folder / "f3.json").read_text(encoding="utf-8"))
    records = download["records"]
    _guard_check(f"F3 day {download['day']}", records)
    without_nif = [r for r in records if extract_nif(r["beneficiario"]) is None]
    utes = [r for r in records
            if (nif := extract_nif(r["beneficiario"])) and is_ute(nif)]
    _write("organisations_2025-11-20.json", {
        "_README": (
            "VERBATIM POPULATION, COMPLETE, ALREADY FILTERED. It is here so that a test of the "
            "unattributed share can fail: grants_2026-09-03.json has no record without a NIF. "
            "Numerator and denominator are both real, so neither may be subsampled. THIS FILE IS "
            "NOT A PAGE OF THE API: it holds the survivors of the natural person filter over the "
            "records the day returned, which is what L0 stores. The natural persons BDNS masked "
            "are not here, real or fabricated. The unattributed bucket is one entity per "
            "idPersona. Rebuilt with tests/fixtures/capture_grant_populations.py. No record is "
            "fabricated. See tests/fixtures/README.md."
        ),
        "dia": download["day"],
        "url_pagina_0": download["pages"][0]["url"],
        "capturado": captured,
        "reconstruible_con": "tests/fixtures/capture_grant_populations.py",
        "page_size_capturado": download["page_size"],
        "paginas_capturadas": _pages(download),
        "total_elements": download["summary"]["total_elements"],
        "recibidos": download["summary"]["received"],
        "descartados_persona_fisica": download["summary"]["discarded"],
        "registros_verbatim": len(records),
        "registros_sinteticos": 0,
        "organizaciones": len(records),
        "sin_nif_espanol": len(without_nif),
        # The headline figure, with its denominator and the name of its population.
        "cuota_no_atribuidos": {
            "numerador": len(without_nif),
            "denominador": len(records),
            "poblacion": "organizaciones del dia (no registros recibidos)",
            "porcentaje": round(100 * len(without_nif) / len(records), 3),
        },
        "sin_nif_id_persona_distintos": len({r["idPersona"] for r in without_nif}),
        "sin_nif_primeros_tokens_distintos": len(
            {r["beneficiario"].split()[0] for r in without_nif}
        ),
        "con_nif_espanol": len(records) - len(without_nif),
        "utes": len(utes),
        "registros": records,
    })


def main() -> None:
    actions = {"capture": capture, "build": build}
    if len(sys.argv) != 3 or sys.argv[1] not in actions:
        raise SystemExit("usage: capture_grant_populations.py {capture|build} <raw_dir>")
    actions[sys.argv[1]](Path(sys.argv[2]))


if __name__ == "__main__":
    main()
