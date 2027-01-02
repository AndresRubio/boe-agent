"""The demo's error pages (a half built schema or a silent copy is a 503 without a traceback)
and the relations its pages read, the union of their commands'. `test_pages.py` checks that
each page draws the lines of its command."""

import pytest
from fastapi.testclient import TestClient

from boe_agent.commands import search, coverage, dossier, metrics, delays
from boe_agent.chat import schema
from boe_agent.web.app import Settings, create_app
from tests.support.connections import database_dsn

pytestmark = pytest.mark.db


def test_a_half_built_schema_is_a_503_naming_it(db_connection, container_dsn):
    empty = database_dsn(container_dsn, db_connection.info.dbname)
    client = TestClient(create_app(Settings(pages_dsn=empty, chat_dsn=empty)))
    response = client.get("/coverage")
    assert response.status_code == 503
    assert "v_coverage" in response.text
    assert "Traceback" not in response.text


def test_the_page_list_is_the_union_of_their_commands():
    union = set()
    for module in (coverage, delays, search, metrics, dossier):
        union |= set(module.REQUIRED_TABLES)
    for module in (coverage, delays, metrics, dossier):
        union |= set(module.STORED_REQUIRED_TABLES)
    granted_ones = set(schema.PAGE_RELATIONS) | set(schema.STORED_PAGE_RELATIONS)
    assert granted_ones == union


def test_an_unresponsive_copy_is_a_503_without_traceback():
    # A closed port: the connection fails with `psycopg.OperationalError`.
    dead = "postgresql://x:y@127.0.0.1:1/boe"
    client = TestClient(create_app(Settings(pages_dsn=dead, chat_dsn=dead)))
    response = client.get("/coverage")
    assert response.status_code == 503
    assert "the demo database is not responding" in response.text
    assert "OperationalError" in response.text
    assert "Traceback" not in response.text
    assert "127.0.0.1" not in response.text and "x:y" not in response.text


def test_an_unknown_url_is_the_error_page_and_not_json(demo):
    # Without the handler FastAPI answers `{"detail":"Not Found"}`.
    response = demo["client"].get("/no-such-page")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert "404: no page has that address" in response.text
    assert "Not Found" not in response.text


def test_the_typed_path_is_not_echoed_on_the_404_page(demo):
    response = demo["client"].get("/zyx-odd-typing")
    assert response.status_code == 404
    assert "zyx-odd-typing" not in response.text


def test_a_disallowed_method_is_the_error_page_too(demo):
    # The other branch of the handler: a POST to a GET route is a 405.
    response = demo["client"].post("/coverage")
    assert response.status_code == 405
    assert response.headers["content-type"].startswith("text/html")
    assert "the request cannot be served" in response.text
