"""The web's events: `web.request` for each request, `web.error` for each error page and
`chat.rejection` for each question that never reaches the model. Mostly without a database:
the copy is dead on purpose."""

import pytest
from fastapi.testclient import TestClient

from boe_agent.web import quota as quota_module
from boe_agent.web.app import MAX_QUESTION_LENGTH, Settings, create_app
from tests.support.event_log import captured
from tests.web.conftest import DNI, lines_of

DEAD = "postgresql://x:y@127.0.0.1:1/boe"


class Mute:
    name = "mute"

    def translate(self, messages, *, timeout):
        raise AssertionError("none of these questions reaches the model")


def _client(**remainder):
    return TestClient(create_app(Settings(pages_dsn=DEAD, chat_dsn=DEAD, **remainder)))


def test_the_route_is_the_template_one_and_not_the_requested_one():
    with captured() as events:
        response = _client().get("/dossier/A08435356")
    assert response.status_code == 503
    [recorded_request] = events.named("web.request")
    assert recorded_request["route"] == "/dossier/{nif}" and recorded_request["method"] == "GET"
    assert recorded_request["status"] == 503 and recorded_request["level"] == "ERROR"
    assert isinstance(recorded_request["ms"], int)
    assert "A08435356" not in events.text


def test_the_url_query_does_not_reach_the_log():
    with captured() as events:
        _client().get("/search", params={"q": f"payments of {DNI}"})
    [recorded_request] = events.named("web.request")
    assert recorded_request["route"] == "/search"
    assert DNI not in events.text and "payments" not in events.text


def test_an_error_page_logs_its_class():
    with captured() as events:
        _client().get("/coverage")
    [error] = events.named("web.error")
    assert error["exception"] == "OperationalError" and error["route"] == "/coverage"
    assert error["level"] == "ERROR" and "127.0.0.1" not in events.text


def test_a_route_that_does_not_exist():
    with captured() as events:
        assert _client().get("/no-such").status_code == 404
    [recorded_request] = events.named("web.request")
    assert recorded_request["route"] == "unrouted" and recorded_request["level"] == "INFO"


def test_questions_that_do_not_reach_the_model_say_why():
    c = quota_module.Quota(per_minute=6, per_day=500, clock=lambda: 1000.0)
    client = _client(translator=Mute(), schema_text="E", examples=(), quota=c)
    with captured() as events:
        client.get("/ask", params={"q": "x" * (MAX_QUESTION_LENGTH + 1)})
        with c.slot():
            assert client.get("/ask", params={"q": f"{DNI}?"}).status_code == 503
        _client().get("/ask", params={"q": "and?"})       # without a model
    rejections = [(e["reason"], e["status"]) for e in events.named("chat.rejection")]
    assert rejections == [("question_too_long", 200), ("busy", 503), ("without_model", 200)]
    assert events.named("chat.question") == [] and DNI not in events.text


@pytest.mark.parametrize("break_it, exception_class", (
    ("REVOKE SELECT ON mv_coverage FROM boe_demo_pages", "InsufficientPrivilege"),
    ("ALTER TABLE buyers RENAME COLUMN buyer_nif TO other", "UndefinedColumn"),
))
def test_a_missing_permission_or_column_has_its_page(demo, break_it, exception_class):
    """A half rebuilt copy: the page names the class and nothing of psycopg's message, which
    names the relation or the column."""
    demo["admin"].execute(break_it)
    demo["admin"].commit()
    with captured() as events:
        response = demo["client"].get("/coverage")
    assert response.status_code == 503
    assert lines_of(response.text) == [exception_class]
    [error] = events.named("web.error")
    assert error["exception"] == exception_class and error["route"] == "/coverage"
    for text in (response.text, events.text):
        assert "permission denied" not in text and "buyer_nif" not in text
