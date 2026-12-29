"""Steps for ingesting one BDNS day: the day received, its coverage, what is a
source anomaly and what never reaches disk.

`@db` sits on scenarios and not on features, so that the ones that refuse before
the store start no Postgres.
"""

import json
import warnings
from datetime import date

import httpx
import psycopg
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.commands.ingest_day import ingest_day
from boe_agent.db import redacted_pages
from boe_agent.domain.errors import IngestError
from boe_agent.network.client import Client, WAFBlock
from boe_agent.sources import bdns
from tests.support import grants_server

scenarios(
    "features/workflows/the-day-asked-for-is-the-day-received.feature",
    "features/workflows/coverage-is-stated-only-when-the-pages-add-up.feature",
    "features/workflows/a-bug-of-ours-is-not-a-source-anomaly.feature",
    "features/workflows/no-natural-person-reaches-disk.feature",
)

SOURCE_URL = (
    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
    "?page=0&pageSize=200&fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026"
)

# The day of the fixture as BDNS wants it, and with day and month swapped: a
# readable date that names another day.
NETWORK_DAY = "03/09/2026"
SWAPPED_NETWORK_DAY = "09/03/2026"

ONE_ORGANISATION = {"id": 1, "beneficiario": "A28000000 ORG UNO", "importe": 10.5}
OTHER_ORGANISATION = {"id": 2, "beneficiario": "B28000001 ORG DOS", "importe": 20.0}
ONE_NATURAL_PERSON = {"id": 3, "beneficiario": "****1234* NOMBRE APELLIDO"}

# A constraint that `redacted_pages` lists on neither side.
UNCLASSIFIED_CHECK = "l0_pages_unclassified_test"


def _l0_rows(conn) -> int:
    # No rollback first: an aborted transaction has to make this query fail.
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM l0_pages")
        return cur.fetchone()[0]


def _ingest(conn, records=None, *, day: str, page_size: int, alter=None):
    handler = grants_server.server(records, alter=alter)
    with Client(transport=httpx.MockTransport(handler), retries=1) as client:
        return ingest_day(conn, client, date.fromisoformat(day), page_size=page_size)


def _ingest_blocked_at(conn, blocked_page: int, records=None, *, day: str):
    """An ingestion that the firewall cuts at `blocked_page`."""

    def alter(number, body):
        if number == blocked_page:
            return httpx.Response(200, content=b"<html>Rechazada</html>")
        return body

    with pytest.raises(WAFBlock):
        _ingest(conn, records, day=day, page_size=200, alter=alter)


# --- the day asked for ---------------------------------------------------------


@given(parsers.parse("the source serves {day} in pages of {page_size:d}"))
def _source_serves(context, day, page_size):
    records = grants_server.day_records()
    requested: list = []
    context.update(
        day=date.fromisoformat(day),
        page_size=page_size,
        records=records,
        requested=requested,
        # The server reads the list on each request, so later steps can change it.
        handler=grants_server.server(records, requested=requested),
    )


@given("one record of the first page has another day's grant date")
def _record_of_another_day(context):
    records = context["records"]
    records[7] = {**records[7], "fechaConcesion": "2025-01-15"}


@given("one record of the first page has no grant date")
def _record_without_date(context):
    records = context["records"]
    records[3] = {k: v for k, v in records[3].items() if k != "fechaConcesion"}


@given("the date filter is ignored and the whole table comes back")
def _whole_table(context):
    # The first 100 records are of the day asked for, so page 0 goes wrong only
    # after them: checking the first record alone would pass it.
    records = context["records"]
    for shift, index in enumerate(range(100, len(records))):
        another_day = date(2025, 1, 1 + shift % 28)
        records[index] = {**records[index], "fechaConcesion": another_day.isoformat()}


@given("one record of the first page has no beneficiary")
def _record_without_beneficiary(context):
    records = context["records"]
    records[11] = {k: v for k, v in records[11].items() if k != "beneficiario"}


@given("the source answers every page request with the first page")
def _page_parameter_ignored(context):
    # The lengths of three copies of page 0 add up to the declared total.
    records, requested = context["records"], context["requested"]

    def handler(request):
        page_size = int(request.url.params.get("pageSize", 20))
        requested.append((int(request.url.params.get("page", 0)), page_size))
        body = grants_server.envelope(records, page=0, page_size=page_size)
        return httpx.Response(200, content=json.dumps(body, ensure_ascii=False).encode())

    context["handler"] = handler


@then("it is refused because the date filter was ignored")
def _refused_for_date_filter(context):
    assert isinstance(context.get("error"), bdns.DateFilterIgnored)


@then("it is refused because the beneficiary is missing")
def _refused_for_beneficiary(context):
    assert isinstance(context.get("error"), bdns.MissingBeneficiary)


@then("only the first page was asked for")
def _only_first_page(context):
    assert context["requested"] == [(0, context["page_size"])]


@then("it is refused as incomplete, naming the repeated record")
def _refused_for_repeated_page(context):
    error = context.get("error")
    assert isinstance(error, bdns.IncompletePagination)
    # The error has several causes; the message says it was this one.
    assert "the same record twice" in str(error)


@then("it is refused at the second page, before the counts would add up")
def _refused_at_the_repeat(context):
    assert len(context["requested"]) == 2
    # Three copies of the first page would still match the declared total.
    assert grants_server.TOTAL == context["page_size"] * 3


@when("2026-09-03 is counted as dd/mm/yyyy and again with day and month swapped")
def _counts_both_dates(context):
    with Client(retries=3, timeout=60.0) as client:
        for key, day in (("correct", NETWORK_DAY), ("swapped", SWAPPED_NETWORK_DAY)):
            context[key] = bdns.count_grants(client, fechaDesde=day, fechaHasta=day)


@then("the two counts differ")
def _counts_differ(context):
    for count in (context["correct"], context["swapped"]):
        assert isinstance(count, int) and not isinstance(count, bool)
        assert count >= 0
    assert context["correct"] != context["swapped"]


@then(
    parsers.parse(
        "the swapped count is compared with the {documented:d} records measured, "
        "warning beyond 5%"
    )
)
def _reports_drift(context, documented):
    # A live figure moves for good reasons, so drift only warns.
    measured = context["swapped"]
    gap = abs(measured - documented) / documented
    if gap > 0.05:
        warnings.warn(
            f"drift on {SWAPPED_NETWORK_DAY}: documented={documented}, "
            f"measured={measured}, gap={gap:.1%}",
            UserWarning,
            stacklevel=1,
        )


# --- coverage ------------------------------------------------------------------


@given(parsers.parse("{day} was ingested whole in pages of {page_size:d}"))
def _ingested_whole(conn, day, page_size):
    _ingest(conn, day=day, page_size=page_size)


@given(
    parsers.parse("{day} was ingested in pages of 200 and the firewall blocked the third page")
)
def _half_ingested(conn, day):
    _ingest_blocked_at(conn, 2, day=day)


@given(
    parsers.parse(
        "{day} was ingested, shrank to {shrunk:d} records and the firewall blocked "
        "the second page"
    )
)
def _shrinks_midway(conn, day, shrunk):
    """Page 0 then declares the new total and page 1 still declares the old one."""
    _ingest(conn, day=day, page_size=200)
    _ingest_blocked_at(conn, 1, grants_server.day_records()[:shrunk], day=day)


@given(
    parsers.parse(
        "{day} was ingested in pages of {small:d} and again in one page of {large:d}"
    )
)
def _ingested_twice(context, conn, day, small, large):
    _ingest(conn, day=day, page_size=small)
    context["second_run"] = _ingest(conn, day=day, page_size=large)


@given("nothing has been ingested")
def _nothing_ingested(conn):
    assert _l0_rows(conn) == 0


@when(parsers.parse("the coverage of {day} is asked for"))
def _asks_coverage(context, conn, day):
    try:
        context["coverage"] = redacted_pages.coverage(conn, day_window=day)
    except redacted_pages.IrreconcilableCoverage as exc:
        context["error"] = exc


def _refusal(context) -> str:
    error = context.get("error")
    assert isinstance(error, redacted_pages.IrreconcilableCoverage)
    return str(error)


@then(parsers.parse("it is refused, naming the {held:d} records held and the {declared:d} declared"))
def _refused_naming_held(context, held, declared):
    message = _refusal(context)
    assert str(held) in message and str(declared) in message


@then("it is refused as never ingested, which differs from having no records")
def _refused_as_never_ingested(context):
    message = _refusal(context)
    assert "has not been ingested" in message
    assert "not the same as having no records" in message


@then(parsers.parse("it is refused, naming both declared totals, {one:d} and {other:d}"))
def _refused_naming_totals(context, one, other):
    message = _refusal(context)
    assert str(one) in message and str(other) in message


@then(
    parsers.parse(
        "the coverage is {organisations:d} organisations and {discarded:d} natural "
        "persons over {total:d} declared"
    )
)
def _coverage_adds_up(context, organisations, discarded, total):
    coverage = context["coverage"]
    assert (coverage["records"], coverage["discarded"]) == (organisations, discarded)
    assert coverage["total_elements"] == total
    assert coverage["received"] == organisations + discarded == total


@then(
    parsers.parse(
        "it is measured over {pages:d} page of {page_size:d}, although {stored:d} "
        "pages are stored"
    )
)
def _measured_over_latest_walk(context, conn, pages, page_size, stored):
    coverage = context["coverage"]
    assert (coverage["pages"], coverage["page_size"]) == (pages, page_size)
    assert _l0_rows(conn) == stored


@then(parsers.parse("it is measured over {pages:d} pages of {page_size:d}"))
def _measured_over_pages(context, pages, page_size):
    coverage = context["coverage"]
    assert (coverage["pages"], coverage["page_size"]) == (pages, page_size)


@then("the second ingestion stored its page as new and not as a correction")
def _second_run_is_new(context):
    # Coverage cannot tell the two apart, so the ingestion's own count says it.
    summary = context["second_run"]
    assert (summary["new"], summary["modified"], summary["recounted"]) == (1, 0, 0)


# --- source anomalies and our bugs ---------------------------------------------


def _page(context, *, records, discarded=0, page_size=200, total=None):
    """Keeps the page that `the page is saved` will write."""
    context["page"] = {
        "records": records,
        "discarded": discarded,
        "page_size": page_size,
        "total_elements": len(records) + discarded if total is None else total,
    }


@given(parsers.parse("a page of {count:d} records fetched with a page size of {page_size:d}"))
def _page_that_does_not_fit(context, conn, count, page_size):
    records = [{"id": i, "beneficiario": f"A{i:08d} ORG {i}"} for i in range(count)]
    _page(context, records=records, page_size=page_size)


@given("our own hash function returns something that is no sha256")
def _broken_hash(context, conn, monkeypatch):
    monkeypatch.setattr(redacted_pages, "canonical_hash", lambda _: "not-a-sha256")
    _page(context, records=[ONE_ORGANISATION], discarded=1)


@given("the table has a database check that nobody has classified")
def _unclassified_check(context, conn, monkeypatch):
    # Added live: in a migration it would fail the test that requires every
    # constraint to be classified.
    classified = redacted_pages._SOURCE_CHECKS | redacted_pages._CHECKS_OF_THIS_CODE
    assert UNCLASSIFIED_CHECK not in classified
    with conn.cursor() as cur:
        cur.execute(
            f"ALTER TABLE l0_pages ADD CONSTRAINT {UNCLASSIFIED_CHECK} "
            f"CHECK (parser_version <> 'unclassified')"
        )
    conn.commit()
    monkeypatch.setattr(redacted_pages, "PARSER_VERSION", "unclassified")
    _page(context, records=[ONE_ORGANISATION], discarded=1)


@given("a page of organisations whose text to be written carries a masked beneficiary")
def _serialisation_brings_one_back(context, conn, monkeypatch):
    clean = [ONE_ORGANISATION, OTHER_ORGANISATION]
    poisoned = json.dumps(
        [*clean, ONE_NATURAL_PERSON],
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    monkeypatch.setattr(redacted_pages, "serialize_canonical", lambda _: poisoned)
    _page(context, records=clean)


@when("the page is saved")
def _saves_page(context, conn):
    try:
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=grants_server.DAY.isoformat(),
            page=0,
            source_url=SOURCE_URL,
            **context["page"],
        )
    except (
        redacted_pages.InconsistentPage,
        redacted_pages.NaturalPersonInL0,
        psycopg.errors.CheckViolation,
    ) as exc:
        context["error"] = exc


@then("it is refused as a source anomaly")
def _refused_as_anomaly(context):
    error = context.get("error")
    assert isinstance(error, redacted_pages.InconsistentPage)
    assert isinstance(error, IngestError)  # what an ingestion catches and notes


@then("the error names the database check that the page broke")
def _names_the_check(context):
    message = str(context["error"])
    named = {check for check in redacted_pages._SOURCE_CHECKS if check in message}
    assert named == {"l0_pages_fit_in_their_page"}


@then("the database error surfaces as a bug")
def _surfaces_as_bug(context):
    error = context.get("error")
    assert isinstance(error, psycopg.errors.CheckViolation)
    assert not isinstance(error, IngestError)


@then("it is refused as a natural person")
def _refused_as_natural_person(context):
    assert isinstance(context.get("error"), redacted_pages.NaturalPersonInL0)


@then("nothing is stored")
def _nothing_stored(conn):
    assert _l0_rows(conn) == 0


@then("nothing is stored and the connection still works")
def _nothing_stored_and_usable(conn):
    # An ingestion carries on with the next page, so the transaction must not be
    # left aborted.
    assert _l0_rows(conn) == 0
    with conn.cursor() as cur:
        cur.execute("SELECT 1")
        assert cur.fetchone() == (1,)
