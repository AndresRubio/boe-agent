"""A mock BDNS for `concesiones/busqueda`, serving the captured day 2026-09-03.

It really paginates and builds BDNS's envelope, so asking twice for page 0, or stopping at
it, shows. The records whose `beneficiario` starts with `*` are synthetic
(tests/fixtures/README.md).
"""

import json
from datetime import date
from pathlib import Path

import httpx

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

#: The captured day: ISO for the L0 window, dd/mm/yyyy for the BDNS request.
DAY = date(2026, 9, 3)
BDNS_DAY = "03/09/2026"

#: Measured on the fixture on 2026-09-12: no broken filter or discard count can give them.
TOTAL = 600
ORGANISATIONS = 291
NATURAL_PERSONS = 309

#: Per page with pageSize=200, as the real download gave them.
DISCARDS_PER_PAGE_200 = (95, 85, 129)
SURVIVORS_PER_PAGE_200 = (105, 115, 71)

WARNING_TEXT = (
    "Los datos son de naturaleza dinámica y están sometidos a correcciones."
)


def document() -> dict:
    return json.loads(
        (FIXTURES / "grants_2026-09-03.json").read_text(encoding="utf-8")
    )


def day_records() -> list[dict]:
    """A fresh copy of the 600 records, in the server's order, since some tests mutate them."""
    return document()["registros"]


def envelope(records: list[dict], *, page: int, page_size: int) -> dict:
    """The paginated envelope BDNS would return for that page."""
    chunk = records[page * page_size : (page + 1) * page_size]
    total_pages = max(1, -(-len(records) // page_size))
    return {
        "content": chunk,
        "totalElements": len(records),
        "totalPages": total_pages,
        "last": page >= total_pages - 1,
        "number": page,
        "size": page_size,
        "advertencia": WARNING_TEXT,
    }


def server(records: list[dict] | None = None, *, requested: list | None = None,
           alter=None):
    """A handler for `httpx.MockTransport`.

    `requested`, when passed, collects each `(page, pageSize)` asked for.
    `alter(number, envelope) -> envelope | httpx.Response` breaks one page without
    rewriting the server.
    """
    if records is None:
        records = day_records()

    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        page = int(params.get("page", 0))
        page_size = int(params.get("pageSize", 20))
        if requested is not None:
            requested.append((page, page_size))
        body = envelope(records, page=page, page_size=page_size)
        if alter is not None:
            body = alter(page, body)
            if isinstance(body, httpx.Response):
                return body
        return httpx.Response(
            200,
            content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )

    return handler
