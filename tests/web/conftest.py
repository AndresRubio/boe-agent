"""A migrated and seeded database with the demo roles, and the app over it."""

from decimal import Decimal
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from boe_agent.db.grantors import project_grantors
from boe_agent.db.buyers import project_buyers
from boe_agent.chat import schema
from boe_agent.web.app import Settings, create_app
from tests.support.demo_database import apply_roles, role_dsn
from tests.support.stored_figures import recompute
from tests.db.test_metrics import _grant
from tests.db.test_views import (
    _seed_grants, _seed_contracts, _seed_entity, _seed_swept_window,
)

#: The NIF of the seeded contract whose awardee is shaped like a natural person.
DNI = "12345678Z"


@pytest.fixture
def demo(migrated_connection, container_dsn):
    conn = migrated_connection
    _seed_entity(conn, "Q2866001G", "CRUZ ROJA ESPAÑOLA", "unclassified")
    _seed_grants(conn, [_grant(1), _grant(2, aid_equivalent=Decimal("50.00"))])
    _seed_contracts(conn, [
        {},
        {"document_id": "BOE-B-2025-9001", "awardee_nif": DNI,
         "awardee_raw": "PERSONA FISICA DE PRUEBA"},
    ])
    # A swept window: without one `v_coverage` has no period rows and `/` comes out empty.
    _seed_swept_window(conn, "2025-01-15", "2025-01-20 06:00:00+00")
    # A second entity that matches "cruz", so `/dossier?q=cruz` gives candidates.
    _seed_entity(conn, "G28197564", "CRUZ BLANCA DE PRUEBA", "unclassified")
    # The app reads `buyers` so as not to link the buyer of the seeded contract (`Q2826000H`).
    project_buyers(conn)
    # Without grantors `/delays` draws no row per grantor.
    project_grantors(conn)
    conn.commit()
    # `/metrics` and `/coverage` without a period read the stored figures.
    recompute(conn)
    apply_roles(conn)
    base = conn.info.dbname
    pages_dsn = role_dsn(container_dsn, base, schema.PAGES_ROLE)
    chat_dsn = role_dsn(container_dsn, base, schema.CHAT_ROLE)
    app = create_app(Settings(pages_dsn=pages_dsn, chat_dsn=chat_dsn))
    return {"admin": conn, "pages_dsn": pages_dsn, "chat_dsn": chat_dsn,
            "client": TestClient(app)}


#: HTML elements without a closing tag: they open no level inside a line.
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "source", "track", "wbr",
})


class _Lines(HTMLParser):
    """Collects the text of each `class="ln"` element, descendants included, in document
    order."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self._stack: list[bool] = []  # for each open element: does it open a line?
        self._inside = 0

    def handle_starttag(self, tag, attrs):
        if tag in _VOID_TAGS:
            return
        is_line = "ln" in (dict(attrs).get("class") or "").split()
        if is_line:
            assert self._inside == 0, "a line inside another"
            self.lines.append("")
            self._inside += 1
        self._stack.append(is_line)

    def handle_endtag(self, tag):
        if tag in _VOID_TAGS:
            return
        assert self._stack, f"</{tag}> never opened"
        if self._stack.pop():
            self._inside -= 1

    def handle_data(self, data):
        if self._inside:
            self.lines[-1] += data


def lines_of(html: str) -> list[str]:
    """The exact text of each `class="ln"` element of a page, unescaped, hidden separators
    included. A parser and not a regex, because a line holds nested tags."""
    reader = _Lines()
    reader.feed(html)
    reader.close()
    assert reader._inside == 0, "a line never closed"
    return reader.lines


def split_up(lines: list[str]) -> list[str]:
    """A warning of several lines comes out as several."""
    return [chunk for line in lines for chunk in line.split("\n")]
