"""Steps for fetching a BOE day: every declared notice is stored, a missing one
fails the run and a Sunday is observed.

It runs over `tests/fixtures/boe/`, captured live with every natural person
fabricated. The declared notices are read by regex from the bytes served and the
stored ones from the table, so neither side comes from the code under test.
"""

import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

import httpx
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.commands import fetch_boe
from boe_agent.db import verbatim_documents as docs
from boe_agent.network.client import DEFAULT_PAUSE, Client, ExpectedAbsence
from boe_agent.sources import boe
from tests.support.connections import open_without_lock
from tests.support.sql_spy import SQLSpy

scenarios(
    "features/workflows/every-declared-notice-is-stored.feature",
    "features/workflows/a-day-with-a-missing-notice-fails.feature",
    "features/workflows/a-sunday-is-observed-not-assumed.feature",
)

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "boe"
# A day with a single notice, under a department's 'texto'.
LIGHT_DAY = date(2025, 8, 15)
# BOE's error answer: well-formed XML with status 404.
ERROR_ENVELOPE = b"<response><status><code>404</code></status></response>"

# A section header as the capture script indents it. Departments sit deeper.
_SECTION_HEADER = re.compile(r'^ {7}"codigo": "([^"]+)",$', re.MULTILINE)
_IDENTIFIER = re.compile(r"BOE-B-\d{4}-\d+")


# --- the fixture, read without the code under test ------------------------------


def _summary_bytes(day: date) -> bytes:
    return (FIXTURE / f"summary-{day.strftime('%Y%m%d')}.json").read_bytes()


def declared_in_raw(raw_summary: bytes) -> list[str]:
    """The identifiers that section 5A declares, cut out of the raw text.

    Section 5B uses the same identifier prefix, so the text is cut at the
    section headers. Raises when it finds nothing, or the comparison would be
    one empty set against another.
    """
    text = raw_summary.decode("utf-8")
    headers = list(_SECTION_HEADER.finditer(text))
    assert headers, "no section header recognised: did the fixture's indent change?"
    for i, header in enumerate(headers):
        if header.group(1) != boe.PROCUREMENT_SECTION:
            continue
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        found = list(dict.fromkeys(_IDENTIFIER.findall(text[header.end() : end])))
        assert found, "section 5A of the raw summary holds no identifier"
        return found
    raise AssertionError(f"the raw summary has no section {boe.PROCUREMENT_SECTION}")


def _departments_5a(raw_summary: bytes) -> list[dict]:
    """The departments of section 5A. BOE publishes a single child as a bare
    object and several as a list."""

    def as_list(node):
        return node if isinstance(node, list) else [node]

    data = json.loads(raw_summary.decode("utf-8"))
    return [
        department
        for daily in as_list(data["data"]["sumario"]["diario"])
        for section in as_list(daily.get("seccion"))
        if section.get("codigo") == boe.PROCUREMENT_SECTION
        for department in as_list(section.get("departamento"))
    ]


# --- the doubles ------------------------------------------------------------------


class FixtureTransport:
    """Serves the fixture's bytes and keeps what it served."""

    def __init__(self, day: date, *, failing: frozenset[str] = frozenset()):
        self.day = day
        self.failing = failing
        self.requested: list[str] = []
        self.served: dict[str, bytes] = {}
        self.raw_summary = b""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requested.append(url)
        if "/sumario/" in url:
            self.raw_summary = _summary_bytes(self.day)
            return httpx.Response(200, content=self.raw_summary)
        identifier = url.rsplit("id=", 1)[-1]
        if identifier in self.failing:
            return httpx.Response(404, content=ERROR_ENVELOPE)
        raw = (FIXTURE / "notices" / f"{identifier}.xml").read_bytes()
        self.served[identifier] = raw
        return httpx.Response(200, content=raw)

    def client(self) -> Client:
        return Client(transport=httpx.MockTransport(self), retries=1)


class _ByteRememberingTransport(httpx.HTTPTransport):
    """The real transport, keeping the bytes that came over the wire."""

    def __init__(self) -> None:
        super().__init__()
        self.bodies: list[bytes] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = super().handle_request(request)
        response.read()
        self.bodies.append(response.content)
        return response


def _serve(context, day: date, transport) -> None:
    context.update(day=day, day_window=day.isoformat(), transport=transport)


# --- what the table holds ------------------------------------------------------------


def _stored(conn, day_window: str, endpoint: str = "notice") -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT document_id FROM l0_documents"
            " WHERE endpoint = %s AND day_window = %s",
            (endpoint, day_window),
        )
        return {row[0] for row in cur.fetchall()}


def _rows(conn, day_window: str) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT document_id, content, content_hash, fetched_at"
            " FROM l0_documents WHERE day_window = %s ORDER BY document_id",
            (day_window,),
        )
        return cur.fetchall()


# --- the days ---------------------------------------------------------------------


@given(parsers.parse("the BOE summary of {day} and its {count:d} notices"))
def _day_fixture(context, day, count):
    published = date.fromisoformat(day)
    declared = declared_in_raw(_summary_bytes(published))
    assert len(declared) == count  # the fixture still declares what was measured
    _serve(context, published, FixtureTransport(published))
    context["declared"] = declared


@given(
    parsers.parse(
        "the BOE summary of {day}, whose only department nests its notice under 'texto'"
    )
)
def _day_fixture_with_text(context, day):
    published = date.fromisoformat(day)
    (department,) = _departments_5a(_summary_bytes(published))
    # Or 'texto' would not be the only way to the notice.
    assert department.get("item") is None
    assert isinstance(department["texto"]["item"], dict)
    _serve(context, published, FixtureTransport(published))


@given(parsers.parse("the notice {identifier} answers 404"))
def _notice_fails(context, identifier):
    assert identifier in context["declared"]
    context["transport"] = FixtureTransport(context["day"], failing=frozenset({identifier}))
    context["failing"] = identifier


@given("the day has already been fetched")
def _already_fetched(context, conn):
    with context["transport"].client() as client:
        fetch_boe.fetch_day(conn, client, context["day"])
    context["rows_before"] = _rows(conn, context["day_window"])
    assert context["rows_before"]
    # One transport serves both runs, so mark where the first one ends. It has to
    # have asked for every notice, or the count of the second proves nothing.
    first = list(context["transport"].requested)
    notices = [url for url in first if "/sumario/" not in url]
    assert len(notices) == len(set(notices)) == len(context["declared"])
    context["first_requests"] = len(first)


def _summary_answers_404(context, day: date) -> None:
    requested: list[str] = []

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(404, content=ERROR_ENVELOPE)

    _serve(context, day, handler)
    context["requested"] = requested


@given(parsers.parse("the Sunday {day} has no edition, as captured"))
def _sunday_without_edition(context, day):
    sunday = date.fromisoformat(day)
    recorded = json.loads((FIXTURE / "manifest.json").read_text(encoding="utf-8"))[day]
    assert recorded["state"] == "no_edition"
    assert recorded["exception_raised"] == "ExpectedAbsence"
    assert recorded["is_missing_edition"] is True
    assert boe.is_missing_edition(sunday) is True
    _summary_answers_404(context, sunday)


@given(parsers.parse("the summary of Wednesday {day} answers 404"))
def _wednesday_404(context, day):
    wednesday = date.fromisoformat(day)
    assert boe.is_missing_edition(wednesday) is False
    _summary_answers_404(context, wednesday)


@given(parsers.parse("the Sunday {day} answers with a summary and a notice"))
def _sunday_with_edition(context, day):
    sunday = date.fromisoformat(day)
    assert boe.is_missing_edition(sunday) is True
    _serve(context, sunday, FixtureTransport(LIGHT_DAY))
    context["declared"] = declared_in_raw(_summary_bytes(LIGHT_DAY))


@given("the live BOE and a store that refuses every write")
def _live_boe(context, monkeypatch):
    def _forbidden(*args, **kwargs):
        raise AssertionError("this scenario stores nothing")

    monkeypatch.setattr(docs, "save_document", _forbidden)
    context["transport"] = _ByteRememberingTransport()


# --- fetching ------------------------------------------------------------------------


@when("the day is fetched")
def _fetched(context, conn):
    with context["transport"].client() as client:
        context["result"] = fetch_boe.fetch_day(conn, client, context["day"])


@when("the day is fetched again")
def _fetched_again(context, conn, monkeypatch):
    context["spy"] = SQLSpy(monkeypatch)
    _fetched(context, conn)


@when("the fetch command is run for the day")
def _runs_command(context, db_connection, monkeypatch, capsys):
    # An empty database, so that the command has to create the schema itself.
    handler = context["transport"]
    monkeypatch.setattr(fetch_boe, "open_for_writing", open_without_lock(db_connection))
    monkeypatch.setattr(
        fetch_boe,
        "Client",
        lambda: Client(transport=httpx.MockTransport(handler), retries=1),
    )
    monkeypatch.setattr(sys, "argv", ["fetch_boe", context["day_window"]])
    try:
        fetch_boe._main()
    except SystemExit as exit_:
        context.update(exit_code=exit_.code, raised=None)
    except ExpectedAbsence as exc:
        context.update(exit_code=None, raised=exc)
    else:
        raise AssertionError("the command returned without an exit code")
    context["output"] = capsys.readouterr()


@when(parsers.parse("{identifier} is asked for once, at the project's pace"))
def _asked_live(context, identifier):
    transport = context["transport"]
    # An injected transport turns the pause off, and this one does go out.
    with Client(transport=transport, retries=1, pause=DEFAULT_PAUSE) as client:
        context["text"] = client.get_text(boe.notice_url(identifier))
    context["identifier"] = identifier
    (context["raw"],) = transport.bodies


# --- what was stored ------------------------------------------------------------------


@then(
    parsers.parse(
        "the stored notices are exactly the {count:d} declared in the raw summary"
    )
)
def _sets_are_equal(context, conn, count):
    declared = set(declared_in_raw(context["transport"].raw_summary))
    assert len(declared) == count
    stored = _stored(conn, context["day_window"])
    assert stored == declared, {
        "declared and not stored": sorted(declared - stored),
        "stored and not declared": sorted(stored - declared),
    }


@then(
    parsers.parse(
        "they include the notices of the {count:d} departments, out of {total:d}, "
        "that have a single one"
    )
)
def _single_notice_departments(context, conn, count, total):
    departments = _departments_5a(context["transport"].raw_summary)
    assert len(departments) == total
    # Walking a bare object as a list reads its keys and drops the department.
    single = [
        d["item"]["identificador"] for d in departments if isinstance(d.get("item"), dict)
    ]
    assert len(single) == count
    stored = _stored(conn, context["day_window"])
    assert [i for i in single if i not in stored] == []


@then(parsers.parse("{identifier} is the only notice stored"))
def _only_notice(context, conn, identifier):
    assert _stored(conn, context["day_window"]) == {identifier}


@then(parsers.parse("the day is complete, {stored:d} of {declared:d}"))
def _day_complete(context, stored, declared):
    result = context["result"]
    assert (result.stored, result.declared) == (stored, declared)
    assert result.missing == []
    assert (result.without_edition, result.without_5a) == (False, False)


@then("only the summary is asked for")
def _only_summary(context):
    second = context["transport"].requested[context["first_requests"] :]
    # One request per day: without the summary the coverage would be a belief.
    assert len(second) == 1 and "/sumario/" in second[0], second[:3]


@then(parsers.parse("nothing is inserted and the {count:d} documents stay as they were"))
def _nothing_inserted(context, conn, count):
    assert context["spy"].statements  # or the spy saw nothing
    assert context["spy"].of_type("INSERT") == []
    after = _rows(conn, context["day_window"])
    assert len(after) == count
    assert after == context["rows_before"]  # `fetched_at` included


@then(
    parsers.parse(
        "the result still says {stored:d} of {declared:d} stored, {skipped:d} of them "
        "skipped"
    )
)
def _rerun_result(context, stored, declared, skipped):
    """So that a run that asks for nothing does not read as an empty day."""
    result = context["result"]
    assert (result.stored, result.declared) == (stored, declared)
    assert result.skipped == skipped
    assert result.missing == []
    assert (result.without_edition, result.without_5a) == (False, False)


@then(
    parsers.parse(
        "for each of the {count:d} notices the bytes received, the stored hash and the "
        "stored text agree"
    )
)
def _content_matches(context, conn, count):
    served = context["transport"].served
    hashes = []
    for document_id, content, content_hash, _ in _rows(conn, context["day_window"]):
        if document_id not in served:
            continue  # the summary
        from_wire = hashlib.sha256(served[document_id]).hexdigest()
        from_store = hashlib.sha256(content.encode("utf-8")).hexdigest()
        assert from_wire == content_hash == from_store, document_id
        hashes.append(content_hash)
    # Distinct, so that a constant hash or an empty loop cannot pass.
    assert len(hashes) == len(set(hashes)) == count
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes)


# --- what the command says -------------------------------------------------------------


@then(parsers.parse("the command exits with {code:d}"))
def _exit_code(context, code):
    assert context["raised"] is None, context["raised"]
    assert context["exit_code"] == code


@then(parsers.parse("it reports {stored:d} of {declared:d} stored"))
def _reports_denominator(context, stored, declared):
    output = context["output"]
    assert f"{stored} of {declared}" in output.out + output.err, output


@then(
    parsers.parse(
        "it names {identifier} as the {missing:d} of {declared:d} to ask for again"
    )
)
def _names_missing(context, identifier, missing, declared):
    error = context["output"].err
    assert identifier in error
    assert "missing" in error
    assert f"{missing} of {declared}" in error


@then("nothing is reported missing")
def _nothing_missing(context):
    assert context["output"].err.strip() == ""


@then(parsers.parse("{count:d} notices are stored"))
def _notice_count(context, db_connection, count):
    stored = _stored(db_connection, context["day_window"])
    assert len(stored) == count
    assert context.get("failing") not in stored


@then("it says there was no edition, and does not mention section 5A")
def _says_no_edition(context):
    # A day with no edition has no section to miss.
    output = context["output"].out
    assert "no edition" in output, output
    assert "5A" not in output, output


@then("it does not say there was no edition")
def _does_not_say_no_edition(context):
    assert "no edition" not in context["output"].out


@then("the summary was asked for exactly once")
def _asked_once(context):
    # A shortcut by calendar would never ask, nor see a special edition.
    (url,) = context["requested"]
    assert "/sumario/" in url


@then("nothing is stored")
def _nothing_stored(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM l0_documents")
        assert cur.fetchone() == (0,)


@then("the absence is raised as an error and there is no exit code")
def _absence_raised(context):
    assert isinstance(context["raised"], ExpectedAbsence), context["exit_code"]
    assert context["exit_code"] is None


@then("the declared notice and the summary are stored")
def _sunday_stored(context, db_connection):
    assert _stored(db_connection, context["day_window"]) == set(context["declared"])
    assert _stored(db_connection, context["day_window"], "summary")


# --- live ---------------------------------------------------------------------------


@then("the bytes received hash to the same value as the text that would be stored")
def _live_bytes_match(context):
    # `document_hash` is what `save_document` puts in `content_hash`.
    assert hashlib.sha256(context["raw"]).hexdigest() == docs.document_hash(context["text"])


@then("the answer is a notice and nothing was stored")
def _live_is_a_notice(context):
    boe.require_document(context["text"], context["identifier"])  # raises on an error answer
    with pytest.raises(AssertionError, match="stores nothing"):
        docs.save_document(
            None, source="boe", endpoint="notice", day_window="2025-03-12",
            document_id=context["identifier"], content="x", source_url="x",
        )
