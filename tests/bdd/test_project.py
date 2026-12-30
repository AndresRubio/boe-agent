"""Steps for projecting L0 into grants: corrections keep history, quarantine is
reprocessed without the network and an empty batch closes nothing."""

from datetime import date

from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.commands import project
from boe_agent.commands.project import WindowResult
from boe_agent.db import quarantine, redacted_pages, taxonomies, versioned_grants
from boe_agent.sources import bdns
from boe_agent.sources.bdns import is_natural_person
from tests.support import grants_server
from tests.support.day_in_l0 import (
    DAY_WINDOW,
    GRANT_INSTRUMENT_ID,
    PAGE_SIZE,
    SOURCE_URL_BASE,
    load_fixture_into_l0,
    load_instrument_taxonomy,
    seed_current,
)
from tests.support.grants import load
from tests.support.sql_spy import SQLSpy

scenarios(
    "features/workflows/a-correction-keeps-the-old-version.feature",
    "features/workflows/quarantine-is-reprocessed-without-network.feature",
    "features/workflows/an-empty-batch-never-closes-a-day.feature",
)

# An id the fixture's instrument list leaves free.
MOVED_GRANT_INSTRUMENT_ID = 3
# The organisations of the fixture's day: 289 grants and 2 guarantees.
DAY_RECORDS = 291
SEEDED_ID = 900000001


def _project(context, conn, day_window=DAY_WINDOW) -> None:
    context["result"] = project.project_window(conn, day_window=day_window)


def _nothing_happened(day_window: str, **counts) -> WindowResult:
    """A result with every count at zero except the ones given."""
    zeros = dict.fromkeys(WindowResult._fields[1:], 0)
    return WindowResult(day_window=day_window, **{**zeros, **counts})


def _versions_by_id(conn) -> dict[int, list[tuple]]:
    """Every version of every grant, closed ones included, oldest first, as
    `(version_id, valid_to, content_hash, row_hash, instrument)`."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, version_id, valid_to, content_hash, row_hash, instrument "
            "FROM grants ORDER BY id, version_id"
        )
        rows = cur.fetchall()
    versions: dict[int, list[tuple]] = {}
    for grant_id, *version in rows:
        versions.setdefault(grant_id, []).append(tuple(version))
    return versions


def _one_current_each(versions: dict[int, list[tuple]]) -> bool:
    # Counting versions alone would accept a grant closed and never reopened.
    return all(len(v) == 1 and v[0][1] is None for v in versions.values())


# --- corrections ----------------------------------------------------------------


@given("the 291 grants of 2026-09-03 are projected")
def _day_projected(context, conn, monkeypatch):
    load_fixture_into_l0(conn)
    load_instrument_taxonomy(conn)
    spy = SQLSpy(monkeypatch)
    first = project.project_window(conn, day_window=DAY_WINDOW)
    assert first.new == DAY_RECORDS and first.quarantined == 0
    # The first run inserts in a batch, so this proves the spy sees writes.
    assert spy.of_type("INSERT") != []
    spy.statements.clear()
    context["spy"] = spy


@when("the amount of one record is corrected and the day is projected again")
def _amount_corrected(context, conn):
    page = grants_server.day_records()[:PAGE_SIZE]
    survivors = [r for r in page if not is_natural_person(r)]
    corrected_id = survivors[0]["id"]
    redacted_pages.save_page(
        conn,
        source=redacted_pages.SOURCE_BDNS,
        endpoint=bdns.GRANTS_ENDPOINT,
        day_window=DAY_WINDOW,
        page_size=PAGE_SIZE,
        page=0,
        total_elements=grants_server.TOTAL,
        records=[
            {**r, "importe": r["importe"] + 1} if r["id"] == corrected_id else r
            for r in survivors
        ],
        discarded=len(page) - len(survivors),
        source_url=SOURCE_URL_BASE.format(page=0),
    )
    context["corrected_id"] = corrected_id
    _project(context, conn)


@when("the day is projected again with nothing changed")
def _projected_unchanged(context, conn):
    _project(context, conn)


@when("the instrument of 289 grants moves to another id and the day is projected again")
def _instrument_moved(context, conn):
    records = [
        {**r, "id": MOVED_GRANT_INSTRUMENT_ID} if r["id"] == GRANT_INSTRUMENT_ID else r
        for r in load("instruments.json")
    ]
    summary = taxonomies.load(
        conn, "instruments", records, source_url="https://fixture/instruments-corrected"
    )
    assert summary["new"] == 1 and summary["tombstones"] == 1, summary
    _project(context, conn)


@then("that grant has a closed version and a current one")
def _two_versions(context, conn):
    old, new = _versions_by_id(conn)[context["corrected_id"]]
    assert old[1] is not None
    assert new[1] is None


@then("the other 290 grants keep their one current version")
def _rest_unmoved(context, conn):
    versions = _versions_by_id(conn)
    del versions[context["corrected_id"]]
    assert len(versions) == DAY_RECORDS - 1
    assert _one_current_each(versions)


@then("all 291 grants keep their one current version")
def _all_unmoved(conn):
    versions = _versions_by_id(conn)
    assert len(versions) == DAY_RECORDS
    assert _one_current_each(versions)


@then("the run only reads the database")
def _only_reads(context):
    assert context["spy"].writes() == []
    assert context["spy"].of_type("SELECT") != []


@then(parsers.parse("the run reports {corrected:d} corrected and {unchanged:d} unchanged"))
def _reports_corrections(context, corrected, unchanged):
    # The whole result, so that no other figure can move unnoticed.
    assert context["result"] == _nothing_happened(
        DAY_WINDOW, records_read=DAY_RECORDS, corrected=corrected, unchanged=unchanged
    )


@then(
    parsers.parse(
        "{affected:d} grants have a closed version and a current one, and the rest keep one"
    )
)
def _reparsed_have_two(context, conn, affected):
    versions = _versions_by_id(conn)
    assert len(versions) == DAY_RECORDS
    reparsed = {i: v for i, v in versions.items() if len(v) == 2}
    assert len(reparsed) == affected
    for grant_id, (old, new) in reparsed.items():
        assert old[1] is not None, grant_id
        assert new[1] is None, grant_id
    rest = {i: v for i, v in versions.items() if i not in reparsed}
    assert len(rest) == DAY_RECORDS - affected
    assert _one_current_each(rest)
    context["reparsed"] = reparsed


@then("each new version comes from the same source record with other values")
def _same_record_other_values(context):
    for grant_id, (old, new) in context["reparsed"].items():
        _, _, old_content, old_row, old_instrument = old
        _, _, new_content, new_row, new_instrument = new
        assert new_content == old_content, grant_id
        assert new_row != old_row, grant_id
        assert old_instrument == GRANT_INSTRUMENT_ID, grant_id
        assert new_instrument == MOVED_GRANT_INSTRUMENT_ID, grant_id


@then(parsers.parse("the run reports {reparsed:d} reparsed and {unchanged:d} unchanged"))
def _reports_reparsed(context, reparsed, unchanged):
    result = context["result"]
    assert result.reparsed == reparsed
    assert result.unchanged == unchanged
    assert result.new == 0
    assert result.corrected == 0
    assert result.tombstones == 0
    assert result.quarantined == 0


# --- quarantine ------------------------------------------------------------------


@given(
    parsers.parse(
        "{pending:d} records of 2026-09-03 are quarantined because the instrument "
        "list lacks their instrument"
    )
)
def _quarantined_day(conn, pending):
    load_fixture_into_l0(conn)
    load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))
    result = project.project_window(conn, day_window=DAY_WINDOW)
    assert result.quarantined == pending
    assert len(quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)) == pending


@when("the instrument list is completed and the quarantine is reprocessed")
def _reprocessed(context, conn):
    load_instrument_taxonomy(conn)
    context["summary"] = project.reprocess_quarantine(conn)


@then(parsers.parse("{admitted:d} records are admitted and the quarantine is empty"))
def _admitted(context, conn, admitted):
    assert context["summary"]["admitted"] == admitted
    assert quarantine.quarantine_pending(conn) == []


@then(parsers.parse("{total:d} grants of the day are current"))
def _day_is_whole(conn, total):
    # Read from the table: a reprocess that wrote nothing and only marked the
    # rows resolved would pass the step above.
    assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == total


# --- the empty batch --------------------------------------------------------------


@given(parsers.parse("a grant is current for {day}, a day with no stored records"))
def _seeded_grant(context, conn, day):
    context["version_id"] = seed_current(
        conn, id_=SEEDED_ID, grant_date=date.fromisoformat(day), day_window=day
    )
    context["day_window"] = day
    assert redacted_pages.read_window(conn, day_window=day) == []


@given(parsers.parse("{day} has neither stored records nor grants"))
def _untouched_day(context, conn, day):
    context["day_window"] = day
    assert redacted_pages.read_window(conn, day_window=day) == []
    assert versioned_grants.current_rows(conn, day_window=day) == []


@when(parsers.parse("the day {day} is projected"))
def _projects_day(context, conn, day):
    try:
        _project(context, conn, day)
    except versioned_grants.EmptyBatch as exc:
        context["error"] = exc


@then("it is refused as an empty batch")
def _refused_as_empty_batch(context):
    assert isinstance(context.get("error"), versioned_grants.EmptyBatch)


@then("that grant still has its one version, still current")
def _seeded_untouched(context, conn):
    # Every version, not only the current ones: closing it and inserting it again
    # would give a new `version_id`.
    with conn.cursor() as cur:
        cur.execute("SELECT version_id, valid_to FROM grants WHERE id = %s", (SEEDED_ID,))
        rows = cur.fetchall()
    assert rows == [(context["version_id"], None)]
    current = versioned_grants.current_rows(conn, day_window=context["day_window"])
    assert [row["id"] for row in current] == [SEEDED_ID]


@then("the run reports zero of everything")
def _zero_result(context):
    assert "error" not in context
    assert context["result"] == _nothing_happened(context["day_window"])


@then("that day still has no grants and no quarantined records")
def _day_still_empty(context, conn):
    day = context["day_window"]
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM grants WHERE grant_date = %s", (day,))
        assert cur.fetchone() == (0,)
    assert quarantine.quarantine_pending(conn, day_window=day) == []
