"""Steps for `features/rules/`: a response is judged by its body before its
status, a failed count is never zero and an empty day is an error."""

import json
from datetime import date

import httpx
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.network.client import (
    STOPPED_BY_BLOCK,
    Client,
    ExpectedAbsence,
    InvalidResponse,
    Stop,
    WAFBlock,
)
from boe_agent.sources.bdns import EmptyWindow

scenarios("features/rules")

TEST_URL = "https://example.test/api"

# A minimal copy of the source's real block page, in its own encoding.
BLOCK_PAGE = (
    "<html>\n\t<head>\n\t\t<title>P&aacute;gina Rechazada</title>\n"
    "\t</head>\n\t<body><h1>Acceso Denegado</h1>\n"
    "<b>Explicaci&oacute;n:</b> La petici\xf3n realizada incumple alguna "
    "pol\xedtica de seguridad de la organizaci\xf3n</body></html>"
).encode("iso-8859-1")

BODIES = {
    "the firewall block page": BLOCK_PAGE,
    "whitespace and then the firewall block page": b"\n  \t" + BLOCK_PAGE,
    # \xf3 alone is not valid UTF-8, so any attempt to decode it raises.
    "an error message in latin-1": "Error de servidor: petici\xf3n rechazada".encode("latin-1"),
    "an empty body": b"",
    "a body of only whitespace": b"   \n\t  ",
    "the JSON value null": b"null",
    "a page that has no warning": b'{"content":[],"totalElements":0}',
    "JSON holding a non-ASCII name": (
        '{"content":[{"beneficiario":"CRUZ ROJA ESPAÑOLA"}],"advertencia":"x"}'.encode()
    ),
}


def _client(handler, **options) -> Client:
    return Client(transport=httpx.MockTransport(handler), base_wait=0, **options)


# --- the body before the status ------------------------------------------------


@given(parsers.parse("the source answers status {status:d} with {body}"))
def _source_answers(context, status, body):
    context["status"] = status
    context["body"] = BODIES[body]


def _request(context, *, requires_warning=False, retries=1):
    attempts = []

    def handler(request):
        attempts.append(request)
        return httpx.Response(context["status"], content=context["body"])

    with _client(handler, retries=retries) as client:
        try:
            context["value"] = client.get_json(TEST_URL, requires_caveat=requires_warning)
        except (WAFBlock, ExpectedAbsence, InvalidResponse) as exc:
            context["error"] = exc
        context["stop"] = client.stop
    context["attempts"] = len(attempts)


@when("the client asks for JSON")
def _asks_for_json(context):
    _request(context)


@when("the client asks for JSON that must carry the warning")
def _asks_for_json_with_warning(context):
    _request(context, requires_warning=True)


@when(parsers.parse("the client asks for JSON, allowing {retries:d} attempts"))
def _asks_with_retries(context, retries):
    _request(context, retries=retries)


@then("it is refused as a firewall block")
def _refused_as_block(context):
    assert isinstance(context.get("error"), WAFBlock)


@then("only one request was made")
def _one_request(context):
    assert context["attempts"] == 1


@then("the client stops at the block")
def _client_stopped(context):
    assert context["stop"] == Stop(STOPPED_BY_BLOCK, 1)


@then("it is refused as an invalid response that names the status")
def _refused_naming_status(context):
    """The message never speaks of UTF-8 or JSON: no decoding was attempted."""
    error = context.get("error")
    assert isinstance(error, InvalidResponse)
    assert str(context["status"]) in str(error)
    assert "UTF-8" not in str(error)
    assert "JSON" not in str(error)


@then("it is refused as an invalid response")
def _refused_as_invalid(context):
    assert isinstance(context.get("error"), InvalidResponse)


@then("the name arrives intact")
def _name_intact(context):
    assert "error" not in context
    assert context["value"]["content"][0]["beneficiario"].endswith("ESPAÑOLA")


@then("it is refused as an expected absence")
def _refused_as_absence(context):
    assert isinstance(context.get("error"), ExpectedAbsence)


# --- a failed count is never zero ----------------------------------------------


@given("the firewall blocks a count request")
def _blocked_count(context):
    context["client"] = _client(lambda _: httpx.Response(200, content=BLOCK_PAGE), retries=1)


@given("three counts by purpose, of which the second fails")
def _three_counts(context):
    requests = []

    def handler(request):
        requests.append(request)
        if len(requests) == 2:
            return httpx.Response(500, content=b"Internal Server Error")
        return httpx.Response(200, content=b'{"content":[],"totalElements":10,"advertencia":"x"}')

    context["client"] = _client(handler, retries=1)
    context["requests"] = requests


@when("the client asks for the count")
def _asks_for_count(context):
    with context["client"] as client:
        try:
            context["value"] = client.total_elements(TEST_URL)
        except WAFBlock as exc:
            context["error"] = exc


@when("their total is added up")
def _adds_up(context):
    with context["client"] as client:
        try:
            context["value"] = sum(
                client.total_elements(TEST_URL, params={"purpose": purpose})
                for purpose in (12, 15, 21)
            )
        except InvalidResponse as exc:
            context["error"] = exc


@then("it stops at the failed count")
def _stops_at_failure(context):
    assert isinstance(context.get("error"), InvalidResponse)
    assert len(context["requests"]) == 2  # the third is never asked


@then("no total is produced")
def _no_total(context):
    assert "value" not in context


# --- an empty day ----------------------------------------------------------------


@given("the source declares 0 records for the day")
def _empty_day(context):
    envelope = {
        "content": [],
        "totalElements": 0,
        "totalPages": 0,
        "last": True,
        "number": 0,
        "size": 200,
        "advertencia": "de naturaleza dinámica ... sometidos a correcciones",
    }
    context["day"] = date(2026, 9, 3)
    context["page_size"] = 200
    context["handler"] = lambda _: httpx.Response(200, content=json.dumps(envelope).encode())


@then("it is refused as a suspiciously empty day")
def _refused_as_empty(context):
    assert isinstance(context.get("error"), EmptyWindow)
