"""Steps for a year's backfill: the reconciliation with the source's yearly
totals, the completeness of a range of days, the biggest day and a run that
would write nothing.

What was stored is read from the tables, and the sums it is compared with are
worked out here.
"""

import json
import shutil
import sys
import time
import warnings
from datetime import date
from decimal import Decimal

import httpx
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.commands import project, reconcile, sweep
from boe_agent.db import connection, counts, redacted_pages, taxonomies
from boe_agent.db.migrations import DEFAULT_DIRECTORY, apply
from boe_agent.domain.nif import extract_nif
from boe_agent.network import client as network_client
from boe_agent.parsing.grants import EmptyInstrumentTaxonomy
from boe_agent.sources import bdns
from tests.support.connections import UnclosableConnection
from tests.support.grants import load

scenarios(
    "features/workflows/the-reconciliation-states-its-coverage.feature",
    "features/workflows/the-biggest-day-of-the-year-completes.feature",
    "features/workflows/a-range-knows-which-days-were-never-attempted.feature",
    "features/workflows/a-backfill-that-writes-nothing-is-not-silent.feature",
)

SOURCE_URL = "https://fixture/bdd-backfill"
# Declared record counts measured at BDNS for the two biggest days of 2025.
MEASURED = {"2025-11-03": 2_199_126, "2025-12-01": 2_147_632}
TOLERATED_DRIFT = 0.05
# Seconds between live requests: BDNS is a public service.
NETWORK_PAUSE = 1.0
MEGA_PAGE_SIZE = 10_000
# A small share of each page, since a real mega-day is mostly natural persons.
ORGANISATIONS_PER_MEGA_PAGE = 136
# Three days, to tell a run that stops from one that notes each day's failure.
THREE_DAYS = ("2026-09-10", "2026-09-11", "2026-09-12")
EMPTY_REASON = "the source declares 0 records for this day"


def _count(conn, table: str, condition: str = "") -> int:
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {table} {condition}")
        return cur.fetchone()[0]


def _line_with(text: str, needle: str) -> str:
    lines = [line for line in text.splitlines() if needle in line]
    assert len(lines) == 1, (needle, text)
    return lines[0]


# --- reconciliation --------------------------------------------------------------


def _source_rows() -> list[dict]:
    return load("large_beneficiaries_2026-09-13.json")["registros"]


def _sums_by_nif(conn, year: int) -> dict[str, tuple[Decimal, Decimal, int]]:
    """`nif -> (aid equivalent, face amount, a person id)` of the year, summed here.

    The year is filtered with EXTRACT while production uses a date range, so that
    a wrong bound there does not cancel out against a copy of itself.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT beneficiary_nif, sum(aid_equivalent), sum(face_amount), "
            "       min(person_id) "
            "  FROM grants "
            " WHERE valid_to IS NULL AND beneficiary_nif IS NOT NULL "
            "   AND EXTRACT(YEAR FROM grant_date) = %s "
            " GROUP BY beneficiary_nif",
            (year,),
        )
        rows = cur.fetchall()
    conn.rollback()
    return {nif: (aid, face, person) for nif, aid, face, person in rows}


def _applied_migrations(conn) -> list[tuple]:
    # Row by row: a count would not tell one applied and another removed. The
    # table keeps its Spanish name until migration 0049.
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM migracion ORDER BY 1")
        rows = cur.fetchall()
    conn.rollback()
    return rows


@given("source totals equal to the aid equivalent of each NIF")
def _totals_from_our_sums(context, conn):
    sums = _sums_by_nif(conn, 2025)
    context["sums"] = sums
    context["rows"] = [
        {
            "idPersona": person,
            "beneficiario": f"{nif} ENTIDAD DEL AGREGADO",
            "ejercicio": 2025,
            "ayudaETotal": str(aid),
        }
        for nif, (aid, _, person) in sorted(sums.items())
    ]


@given("one source row with the name of an entity, no NIF and no person id")
def _row_with_name_only(context, conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT beneficiary_nif, beneficiary_raw FROM grants "
            " WHERE valid_to IS NULL AND beneficiary_nif IS NOT NULL "
            " ORDER BY beneficiary_nif, beneficiary_raw LIMIT 1"
        )
        nif, raw = cur.fetchone()
    conn.rollback()
    name = raw.split(" ", 1)[1]
    assert extract_nif(name) is None, name  # or the row would match by NIF
    context["copied_nif"] = nif
    context["rows"] = [{"beneficiario": name, "ejercicio": 2025, "ayudaETotal": "1000.00"}]


@given(parsers.parse("the {count:d} source rows of {year:d} and no grants of ours"))
def _rows_without_grants(context, conn, count, year):
    rows = _source_rows()
    context["rows"] = rows
    context["row_count"] = sum(row["ejercicio"] == year for row in rows)
    assert context["row_count"] == count
    assert _count(conn, "grants") == 0
    conn.rollback()


@given(parsers.parse("a database with only the first {count:d} migrations applied"))
def _half_migrated(context, db_connection, tmp_path, count):
    directory = tmp_path / "migrations"
    directory.mkdir()
    chosen = sorted(DEFAULT_DIRECTORY.glob("*.sql"))[:count]
    for file in chosen:
        shutil.copy(file, directory / file.name)
    assert len(apply(db_connection, directory)) == count
    db_connection.commit()
    context["migrations_before"] = _applied_migrations(db_connection)
    context["rows"] = _source_rows()


@when(parsers.parse("{year:d} is reconciled"))
def _reconciled(context, conn, year):
    totals = reconcile.l1_totals(conn, fiscal_year=year)
    retention = reconcile.quarantine_retention(conn, fiscal_year=year)
    conn.rollback()
    context["result"] = reconcile.reconcile(
        context["rows"], fiscal_year=year, totals=totals, retention=retention
    )


@then("every source row matches to the cent")
def _all_match(context):
    result = context["result"]
    assert result.discrepancies == (), result.discrepancies[:3]
    assert result.without_counterpart == ()
    assert result.without_key == ()
    assert result.reconciled_share.numerator == result.rows
    assert result.reconciled_share.denominator == result.rows
    assert result.rows == len(context["sums"])


@then(
    parsers.parse(
        "{count:d} of those entities have a face amount that differs from their aid "
        "equivalent"
    )
)
def _amounts_differ(context, count):
    # The control: if the source stops publishing them apart, the scenario above
    # would pass with the wrong column summed.
    assert sum(aid != face for aid, face, _ in context["sums"].values()) == count


@then(parsers.parse("the two totals of the day differ by {difference} euros"))
def _totals_differ(context, difference):
    aid = sum((v[0] for v in context["sums"].values()), Decimal(0))
    face = sum((v[1] for v in context["sums"].values()), Decimal(0))
    assert face - aid == Decimal(difference)


@then("that row has nothing to match on and gets no total of ours")
def _name_does_not_match(context):
    result = context["result"]
    assert result.rows == 1
    (cell,) = result.without_key
    assert cell.nif is None and cell.person_id is None
    assert cell.l1 is None and cell.key is None
    assert result.matching == () and result.discrepancies == ()


@then("the entity with that name has a total of its own")
def _copied_entity_exists(context, conn):
    # The control: "no match" would also hold for an entity we do not have.
    assert _sums_by_nif(conn, 2025)[context["copied_nif"]][0] > 0


@when(parsers.parse("the reconciliation command is run for {year:d}"))
def _runs_reconciliation(context, db_connection, year, monkeypatch, capsys):
    requests = []

    def handler(request):
        requests.append(request)
        rows = context["rows"]
        body = {
            "content": rows,
            "totalElements": len(rows),
            "totalPages": 1,
            "last": True,
            "number": 0,
            "size": len(rows),
            "advertencia": "Los datos son de naturaleza dinámica.",
        }
        return httpx.Response(200, content=json.dumps(body, ensure_ascii=False).encode())

    client_class = network_client.Client  # read before it is patched
    monkeypatch.setattr(
        network_client,
        "Client",
        lambda **_: client_class(transport=httpx.MockTransport(handler), retries=1),
    )
    # `_main` imports both inside the function, so they are patched at the source.
    monkeypatch.setattr(
        connection, "connect_db", lambda *_a, **_k: UnclosableConnection(db_connection)
    )
    monkeypatch.setattr(sys, "argv", ["boe_agent.commands.reconcile", str(year)])
    with pytest.raises(SystemExit) as exit_info:
        reconcile._main()
    context.update(exit=exit_info.value, printed=capsys.readouterr(), requests=requests)


@then("it fails, naming a table it cannot read")
def _fails_naming_table(context):
    code = context["exit"].code
    assert code not in (0, None), code
    message = f"{code}\n{context['printed'].out}\n{context['printed'].err}"
    assert "grants" in message or "l0_pages" in message, message


@then("the applied migrations are unchanged")
def _migrations_unchanged(context, db_connection):
    assert _applied_migrations(db_connection) == context["migrations_before"]


@then("it fails, and the report states its coverage over those rows")
def _report_states_coverage(context):
    assert context["exit"].code not in (0, None)
    output = context["printed"].out
    assert f"of {context['row_count']}" in _line_with(output, "COVERAGE")
    assert context["requests"]


# --- the biggest day ---------------------------------------------------------------


def _organisations(day: date, count: int, *, shift: int) -> list[dict]:
    """Invented organisation grants: only their number matters here."""
    base = day.toordinal() * 100_000 + shift
    return [
        {
            "id": base + i,
            "beneficiario": f"A{(base + i) % 100_000_000:08d} ORGANIZACION {i}",
            "fechaConcesion": day.isoformat(),
            "importe": 100.0 + i,
        }
        for i in range(count)
    ]


@given(
    parsers.parse("the {pages:d} pages of {day}, declaring {records:d} records, are stored")
)
def _mega_day_stored(context, conn, pages, day, records):
    assert -(-records // MEGA_PAGE_SIZE) == pages
    remaining = records
    for number in range(pages):
        received = min(MEGA_PAGE_SIZE, remaining)
        kept = min(ORGANISATIONS_PER_MEGA_PAGE, received)
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=day,
            page_size=MEGA_PAGE_SIZE,
            page=number,
            total_elements=records,
            records=_organisations(date.fromisoformat(day), kept, shift=number * 1000),
            discarded=received - kept,
            source_url=f"{SOURCE_URL}/{day}/{number}",
        )
        remaining -= received
    assert remaining == 0
    context.update(day=day, pages=pages, records=records)


@given("the daily counts say the day was ingested")
def _day_counted_as_ingested(context, conn):
    counts.record_observation(
        conn,
        day_window=context["day"],
        action=counts.ACTION_INGESTED,
        total_elements=context["records"],
    )
    conn.commit()


@given("one page from the middle of the day is missing")
def _page_missing(context, conn):
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM l0_pages WHERE day_window = %s AND page = %s",
            (context["day"], context["pages"] // 2),
        )
        assert cur.rowcount == 1
    conn.commit()


@then(parsers.parse("the stored pages cover all {records:d} records over {pages:d} pages"))
def _pages_cover_day(context, conn, records, pages):
    coverage = redacted_pages.coverage(conn, day_window=context["day"])
    conn.rollback()
    assert coverage["total_elements"] == records
    assert coverage["received"] == records
    assert coverage["pages"] == pages
    assert coverage["records"] + coverage["discarded"] == records
    assert coverage["discarded"] > coverage["records"]


@then("the coverage of the day is refused, naming the day")
def _coverage_refused(context, conn):
    with pytest.raises(redacted_pages.IrreconcilableCoverage) as refusal:
        redacted_pages.coverage(conn, day_window=context["day"])
    conn.rollback()
    assert context["day"] in str(refusal.value)


@when(parsers.parse("{first} and {second} are counted, one request each with a pause"))
def _counts_two_days(context, first, second):
    with network_client.Client(retries=3, timeout=60.0) as client:
        context["measured"] = {first: bdns.count_day(client, date.fromisoformat(first))}
        time.sleep(NETWORK_PAUSE)
        context["measured"][second] = bdns.count_day(client, date.fromisoformat(second))


@then(parsers.parse("{larger} has more records than {smaller}"))
def _has_more(context, larger, smaller):
    for count in context["measured"].values():
        assert isinstance(count, int) and not isinstance(count, bool) and count >= 0
    assert context["measured"][larger] > context["measured"][smaller], context["measured"]


@then("each count is compared with its documented figure, warning beyond 5%")
def _reports_drift(context):
    # A live figure moves for good reasons, so only the relation above can fail.
    for day, measured in context["measured"].items():
        documented = MEASURED[day]
        drift = abs(measured - documented) / documented
        if drift > TOLERATED_DRIFT:
            warnings.warn(
                f"drift on {day}: documented {documented}, measured {measured} ({drift:.1%})",
                UserWarning,
                stacklevel=1,
            )


# --- the completeness of a range -----------------------------------------------------


def _record_empty(conn, days) -> None:
    for day in days:
        counts.record_observation(
            conn, day_window=day.isoformat(), action=counts.ACTION_EMPTY, error=EMPTY_REASON
        )
    conn.commit()


@given(
    parsers.parse("the daily counts record an empty day for each day of 2025 from {since}")
)
def _half_year_recorded(conn, since):
    # Empty and not ingested: an empty day leaves nothing in L0 to be missing.
    _record_empty(conn, sweep.range_days(date.fromisoformat(since), date(2025, 12, 31)))


@given(parsers.parse("the daily counts say {day} was ingested, and no page is stored"))
def _ingested_without_pages(context, conn, day):
    counts.record_observation(
        conn, day_window=day, action=counts.ACTION_INGESTED, total_elements=600
    )
    conn.commit()
    assert _count(conn, "l0_pages") == 0
    conn.rollback()
    context["day"] = day


@given(
    parsers.parse("the other {count:d} days of {since} to {until} are recorded as empty")
)
def _neighbours_empty(context, conn, count, since, until):
    days = [
        day
        for day in sweep.range_days(date.fromisoformat(since), date.fromisoformat(until))
        if day.isoformat() != context["day"]
    ]
    assert len(days) == count, days
    assert context["day"] not in (since, until)
    _record_empty(conn, days)


@when(parsers.parse("the completeness of {since} to {until} is asked for"))
def _asks_completeness(context, conn, since, until):
    context["completeness"] = sweep.range_completeness(
        conn, since=date.fromisoformat(since), until=date.fromisoformat(until)
    )
    conn.rollback()


def _reasons(completeness: dict) -> list[str]:
    """Why the sweep command would not exit with 0 over this completeness."""
    return sweep.exit_reasons(
        {
            "days": completeness["requested_days"],
            "requested_days": completeness["requested_days"],
            "failures": 0,
            "windows_with_failure": [],
            "completeness": completeness,
        }
    )


@then(
    parsers.parse(
        "the day is covered, {covered:d} of {requested:d}, and the range is complete"
    )
)
def _range_complete(context, covered, requested):
    completeness = context["completeness"]
    assert completeness["covered"] == covered
    assert completeness["requested_days"] == requested
    assert completeness["unbacked"] == 0
    assert completeness["never_attempted"] == 0
    assert completeness["complete"] is True


@then("there is no reason to fail")
def _no_reason(context):
    assert _reasons(context["completeness"]) == []


@then(
    parsers.parse(
        "the day counts as not backed by stored pages, {count:d} of {requested:d}"
    )
)
def _day_not_backed(context, count, requested):
    completeness = context["completeness"]
    assert completeness["unbacked"] == count
    assert completeness["requested_days"] == requested
    assert completeness["covered"] == 0
    assert completeness["unbacked_windows"] == [context["day"]]


@then("the range is incomplete and the reason names the day")
def _reason_names_day(context):
    completeness = context["completeness"]
    assert completeness["complete"] is False
    reasons = _reasons(completeness)
    # The reason has to be the one about missing pages: the closing one only
    # names the two ends of the range.
    naming = [
        r for r in reasons if context["day"] in r and sweep.NO_BACKING_REASON in r
    ]
    assert len(naming) == 1, reasons


@then(
    parsers.parse(
        "{never:d} of the {requested:d} days were never attempted, reported as one stretch"
    )
)
def _never_attempted(context, never, requested):
    completeness = context["completeness"]
    assert completeness["never_attempted"] == never
    assert completeness["requested_days"] == requested
    assert completeness["never_attempted_ranges"] == [("2025-01-01", "2025-07-19")]


@then(parsers.parse("the days in all five states add up to {requested:d}"))
def _states_add_up(context, requested):
    completeness = context["completeness"]
    total = sum(
        completeness[key]
        for key in (
            "covered", "empty", "failed", "never_attempted", "unbacked"
        )
    )
    assert total == requested == completeness["requested_days"]


@then("the range is incomplete and the reason names the stretch and its denominator")
def _reason_names_stretch(context):
    completeness = context["completeness"]
    assert completeness["complete"] is False
    text = "; ".join(_reasons(completeness))
    assert "2025-01-01..2025-07-19" in text, text
    assert f"of the {completeness['requested_days']} days" in text, text


@when("the sweep command is asked for the completeness of 2025")
def _runs_completeness(context, conn, monkeypatch, capsys):
    monkeypatch.setattr(sweep, "connect_db", lambda *_a, **_k: UnclosableConnection(conn))
    monkeypatch.setattr(
        sys,
        "argv",
        ["boe_agent.commands.sweep", "--completeness", "2025-01-01", "2025-12-31"],
    )
    with pytest.raises(SystemExit) as exit_info:
        sweep._main()
    context.update(exit=exit_info.value, printed=capsys.readouterr())


@then("it fails, and every figure it prints has its denominator")
def _figures_have_denominators(context):
    assert context["exit"].code not in (0, None)
    output = context["printed"].out
    for name in ("covered", "empty", "failed", "NEVER ATTEMPTED"):
        assert " of 365" in _line_with(output, name), (name, output)


@then(parsers.parse("the {count:d} days never attempted are printed"))
def _stretch_printed(context, count):
    output = f"{context['printed'].out}\n{context['exit'].code}"
    assert f"{count} of 365" in output, output
    assert "2025-01-01" in output and "2025-07-19" in output, output


# --- a run that would write nothing --------------------------------------------------


@given(parsers.parse("the {count:d} organisations of {day} are stored under three days"))
def _stored_under_three_days(context, conn, count, day):
    fixture = load(f"grants_{day}.json")["registros"]
    organisations, _ = bdns.filter_natural_persons(fixture)
    assert len(organisations) == count
    third = count // 3
    chunks = [organisations[:third], organisations[third : 2 * third], organisations[2 * third :]]
    for stored_day, chunk in zip(THREE_DAYS, chunks, strict=True):
        records = [{**r, "fechaConcesion": stored_day} for r in chunk]
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=stored_day,
            page_size=len(records),
            page=0,
            total_elements=len(records),
            records=records,
            discarded=0,
            source_url=f"{SOURCE_URL}/{stored_day}/0",
        )
    conn.commit()


@given("the instrument list is loaded")
def _instruments_loaded(conn):
    taxonomies.load(
        conn, "instruments", load("instruments.json"), source_url=f"{SOURCE_URL}/instruments"
    )
    conn.commit()


@given("the instrument list is empty")
def _instruments_empty(conn):
    assert _count(conn, "instruments", "WHERE valid_to IS NULL") == 0
    conn.rollback()


@when("the three days are projected")
def _three_days_projected(context, conn):
    try:
        project.project_range(
            conn, date.fromisoformat(THREE_DAYS[0]), date.fromisoformat(THREE_DAYS[-1])
        )
    except EmptyInstrumentTaxonomy as exc:
        context["error"] = exc
    conn.rollback()


@then("the run stops, naming the taxonomy")
def _run_stops(context):
    # It surfaces raw, where a per-day failure would have been caught and noted.
    assert isinstance(context.get("error"), EmptyInstrumentTaxonomy)
    assert "taxonom" in str(context["error"]).lower()


@then("no grant and no quarantined record is written")
def _nothing_projected(conn):
    assert _count(conn, "grants") == 0
    assert _count(conn, "quarantine") == 0
    conn.rollback()


@then(parsers.parse("{count:d} grants are current and nothing is quarantined"))
def _all_projected(context, conn, count):
    assert "error" not in context
    assert _count(conn, "grants", "WHERE valid_to IS NULL") == count
    assert _count(conn, "quarantine") == 0
    conn.rollback()
