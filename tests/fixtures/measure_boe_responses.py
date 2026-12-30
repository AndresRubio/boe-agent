"""Measures two properties of BOE responses: byte stability and the shape of a light day.

    uv run python -m tests.fixtures.measure_boe_responses

Live: three requests. They are made with the client's `Accept: application/json`, although notices
are served as XML and BOE answers 200 all the same. A different header would be a different
experiment from the one already measured.
"""

import json
from datetime import date

from boe_agent.network.client import Client
from boe_agent.sources import boe

#: A notice of 2025-03-12.
REFERENCE_NOTICE = "BOE-B-2025-8957"

#: A holiday Friday: if `departamento` or `seccion` ever collapses to a lone object, it is on such
#: a day.
LIGHT_DAY = date(2025, 8, 15)


def byte_stability(client: Client) -> None:
    """Whether the same document fetched twice is identical byte for byte.

    "Running again writes nothing" rests on it: if BOE serialised the XML anew on each request, the
    hash would change and each run would record a false modification."""
    url = boe.notice_url(REFERENCE_NOTICE)
    a = client.get_text(url)
    b = client.get_text(url)
    print(f"[1-2] {REFERENCE_NOTICE} fetched twice:")
    print(f"      identical={a == b}  len={len(a)}/{len(b)}")
    if a != b:
        i = next(j for j, (x, y) in enumerate(zip(a, b)) if x != y)
        print(f"      first difference at character {i}:")
        print(f"        a: {a[max(0, i-40):i+40]!r}")
        print(f"        b: {b[max(0, i-40):i+40]!r}")


def light_day(client: Client, day: date) -> None:
    """Whether `departamento` or `seccion` collapses to a lone object on a light day, as the
    serialiser does with `item`."""
    text = client.get_text(boe.summary_url(day))
    summary_doc = json.loads(text)["data"]["sumario"]
    daily = summary_doc["diario"]
    print(f"[3] {day.isoformat()} ({day.strftime('%A')}):")
    print(f"      diario={type(daily).__name__}")
    d0 = daily[0] if isinstance(daily, list) else daily
    sec = d0["seccion"]
    print(f"      seccion={type(sec).__name__}"
          f" n={len(sec) if isinstance(sec, list) else 1}")
    codes = [x.get("codigo") for x in (sec if isinstance(sec, list) else [sec])]
    print(f"      codes={codes}")
    for x in (sec if isinstance(sec, list) else [sec]):
        if x.get("codigo") != boe.PROCUREMENT_SECTION:
            continue
        dep = x["departamento"]
        n_dep = len(dep) if isinstance(dep, list) else 1
        print(f"      5A departamento={type(dep).__name__} n={n_dep}")
        lone = sum(
            1 for d in (dep if isinstance(dep, list) else [dep])
            if not isinstance(d.get("item"), list)
        )
        print(f"      departments with a lone `item`: {lone}/{n_dep}")
        print(f"      5A identifiers: {len(boe.identifiers_5a(json.loads(text)))}")


if __name__ == "__main__":
    with Client() as client:
        byte_stability(client)
        light_day(client, LIGHT_DAY)
