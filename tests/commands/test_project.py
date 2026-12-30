"""The BDNS projection from L0 to L1 (`commands/project.py`), over the real fixture of
291 organisation records and the real instrument taxonomy.
"""

import subprocess
import sys
from datetime import date, timedelta
from decimal import Decimal

import pytest

from boe_agent.commands import project
from boe_agent.commands.project import (
    WindowResult,
    project_range,
    project_window,
    reprocess_quarantine,
)
from boe_agent.db import versioned_grants, quarantine, redacted_pages
from boe_agent.db.redacted_pages import canonical_hash, serialize_canonical
from boe_agent.sources import bdns
from boe_agent.sources.bdns import is_natural_person
from boe_agent.parsing.grants import NaturalPersonInL1

from tests.support import grants_server
from tests.support.day_in_l0 import (
    GRANT_INSTRUMENT_ID,
    PAGE_SIZE,
    SOURCE_URL_BASE,
    DAY_WINDOW,
    load_fixture_into_l0,
    load_l0_with_a_nul_in_one_call,
    load_instrument_taxonomy,
    seed_current,
    last_sequence_value,
)
from tests.support.sql_spy import SQLSpy


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


#: The description of `GRANT_INSTRUMENT_ID` with one word changed. A difference of
#: case or spacing would still match, since `_normalize_instrument` absorbs it.
CORRECTED_SUBSIDY_DESCRIPTION = (
    "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPARTIDA "
)


def _duplicate_id_in_l0(conn, *, page: int = 0, page_size: int = PAGE_SIZE) -> None:
    """Rewrite `page` in L0 with two survivors sharing an `id`, so `save_grants` raises
    `InconsistentRow` without touching the database by hand.
    """
    chunk = grants_server.day_records()[page * page_size : (page + 1) * page_size]
    survivors = [r for r in chunk if not is_natural_person(r)]
    discarded = len(chunk) - len(survivors)
    duplicated = [dict(r) for r in survivors]
    duplicated[1]["id"] = duplicated[0]["id"]
    redacted_pages.save_page(
        conn,
        source=redacted_pages.SOURCE_BDNS,
        endpoint=bdns.GRANTS_ENDPOINT,
        day_window=DAY_WINDOW,
        page_size=page_size,
        page=page,
        total_elements=grants_server.TOTAL,
        records=duplicated,
        discarded=discarded,
        source_url=SOURCE_URL_BASE.format(page=page),
    )


def _plant_natural_person_in_l0(conn, *, page: int = 0, page_size: int = PAGE_SIZE) -> None:
    """Write an observation of `page` straight into `l0_pages` with one masked
    beneficiary, simulating a filter that failed: `save_page` would refuse it. The
    counts are left as they were, so the snapshot still reconciles.
    """
    chunk = grants_server.day_records()[page * page_size : (page + 1) * page_size]
    survivors = [r for r in chunk if not is_natural_person(r)]
    discarded = len(chunk) - len(survivors)
    contaminated = [
        {**survivors[0], "beneficiario": "*1234567X MASKED NAME"},
        *survivors[1:],
    ]
    canonical = serialize_canonical(contaminated)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_pages (source, endpoint, day_window, page, page_size, "
            "total_elements, content, content_hash, records, discarded_records, "
            "source_url, parser_version) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                redacted_pages.SOURCE_BDNS,
                bdns.GRANTS_ENDPOINT,
                DAY_WINDOW,
                page,
                page_size,
                grants_server.TOTAL,
                canonical,
                canonical_hash(canonical),
                len(contaminated),
                discarded,
                SOURCE_URL_BASE.format(page=page),
                redacted_pages.PARSER_VERSION,
            ),
        )
    conn.commit()


def _fixture_aid_equivalent_sum() -> Decimal:
    records = grants_server.day_records()
    orgs = [r for r in records if not is_natural_person(r)]
    total = Decimal(0)
    for r in orgs:
        total += Decimal(str(r["ayudaEquivalente"]))
    return total


@pytest.mark.db
class TestEndToEnd:
    """The whole fixture, from L0 to L1, with the full taxonomy."""

    def test_a_full_load_yields_291_current_without_quarantine(self, conn):
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)

        result = project_window(conn, day_window=DAY_WINDOW)

        assert result == WindowResult(
            day_window=DAY_WINDOW,
            records_read=291,
            new=291,
            unchanged=0,
            corrected=0,
            reparsed=0,
            displaced=0,
            tombstones=0,
            quarantined=0,
            reopened=0,
            replaced=0,
        )
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 291
        assert quarantine.quarantine_pending(conn) == []

        with conn.cursor() as cur:
            cur.execute("SELECT SUM(aid_equivalent) FROM grants WHERE valid_to IS NULL")
            (total_sum,) = cur.fetchone()
        assert total_sum == _fixture_aid_equivalent_sum()


@pytest.mark.db
class TestTombstones:
    """A disappearance is a tombstone, never a DELETE, and the projection must report it."""

    def test_record_vanishing_from_l0_gets_tombstone_seen_in_the_result(self, conn):
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=DAY_WINDOW)

        # All three pages declare one record less: shrinking only one would break the snapshot.
        records = grants_server.day_records()
        new_total = len(records) - 1
        vanished_id = None
        page = 0
        start = 0
        while start < len(records):
            chunk = records[start : start + PAGE_SIZE]
            if page == 0:
                last_survivor_idx = max(
                    i for i, r in enumerate(chunk) if not is_natural_person(r)
                )
                vanished_id = chunk[last_survivor_idx]["id"]
                chunk = chunk[:last_survivor_idx] + chunk[last_survivor_idx + 1 :]
            survivors = [r for r in chunk if not is_natural_person(r)]
            discarded = len(chunk) - len(survivors)
            redacted_pages.save_page(
                conn,
                source=redacted_pages.SOURCE_BDNS,
                endpoint=bdns.GRANTS_ENDPOINT,
                day_window=DAY_WINDOW,
                page_size=PAGE_SIZE,
                page=page,
                total_elements=new_total,
                records=survivors,
                discarded=discarded,
                source_url=SOURCE_URL_BASE.format(page=page),
            )
            start += PAGE_SIZE
            page += 1
        assert vanished_id is not None

        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.records_read == 290
        assert result.tombstones == 1
        assert result.new == 0
        assert result.corrected == 0
        assert result.reparsed == 0
        assert result.quarantined == 0

        current_ids = {f["id"] for f in versioned_grants.current_rows(conn, day_window=DAY_WINDOW)}
        assert vanished_id not in current_ids
        assert len(current_ids) == 290


@pytest.mark.db
class TestParserQuarantineDoesNotBuryTheRecord:
    """A record the source still publishes gets no tombstone, though the parser set it
    aside: BDNS rewrites one word of an instrument's description.
    """

    def test_a_regressing_taxonomy_does_not_set_289_tombstones(self, conn):
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        first = project_window(conn, day_window=DAY_WINDOW)
        assert first.new == 291

        load_instrument_taxonomy(
            conn,
            redact={GRANT_INSTRUMENT_ID: CORRECTED_SUBSIDY_DESCRIPTION},
        )

        second = project_window(conn, day_window=DAY_WINDOW)

        assert second.quarantined == 289
        assert second.tombstones == 0
        # 2 records enter here. The reconciliation sum would not notice the others being
        # buried, because `tombstones` is outside it.
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 291
        assert second.records_read == (
            second.new
            + second.unchanged
            + second.corrected
            + second.reparsed
            + second.displaced
            + second.quarantined
        )

    def test_and_so_it_does_not_fabricate_289_first_appearances(self, conn):
        """With tombstones in place, fixing the taxonomy would bring the 289 back as `new`,
        each with a second version claiming events that never happened.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=DAY_WINDOW)
        load_instrument_taxonomy(
            conn,
            redact={GRANT_INSTRUMENT_ID: CORRECTED_SUBSIDY_DESCRIPTION},
        )
        project_window(conn, day_window=DAY_WINDOW)

        load_instrument_taxonomy(conn)  # the source undoes the correction
        third = project_window(conn, day_window=DAY_WINDOW)

        assert third.new == 0
        assert third.unchanged == 291
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM grants WHERE grant_date = %s", (DAY_WINDOW,)
            )
            (versions,) = cur.fetchone()
            cur.execute(
                "SELECT count(*) FROM grants WHERE grant_date = %s "
                "AND valid_to IS NOT NULL",
                (DAY_WINDOW,),
            )
            (tombstoned,) = cur.fetchone()
        assert versions == 291, "one version per record, none fabricated"
        assert tombstoned == 0

    def test_a_store_rejection_does_not_bury_its_id_either(self, conn):
        """A rejection from the store (a NUL the parser does not check) leaves the previous
        version of the `id` current.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        project_window(conn, day_window=DAY_WINDOW)
        contaminated_id = load_l0_with_a_nul_in_one_call(conn)

        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.quarantined == 1
        assert result.tombstones == 0
        assert contaminated_id in {f["id"] for f in versioned_grants.current_rows(conn, day_window=DAY_WINDOW)}


class TestStructurallyNoNetwork:
    """No function of the module can receive an HTTP client, whatever the parameter is
    called. `tests/support/test_network_scanner.py` checks the imports.
    """

    def test_no_public_function_declares_a_client_parameter(self):
        """The exact list of parameters of each function, since a `session=None` would do a
        client's job under another name.
        """
        import inspect

        expected_signatures = {
            "project_window": ["conn", "day_window"],
            "project_range": ["conn", "since", "until", "on_complete"],
            "reprocess_quarantine": ["conn", "day_window"],
            "_main": [],
        }
        for name, expected in expected_signatures.items():
            function = getattr(project, name)
            parameters = list(inspect.signature(function).parameters)
            assert parameters == expected, (
                f"{name} has the parameters {parameters}, expected exactly "
                f"{expected}: a parameter added without a decision fails here, "
                f"one that brings back an HTTP client under another name included"
            )


class TestStructuralPurity:
    """Importing the module in a clean interpreter must load no network library:
    `sources.bdns` imports `Client` under `TYPE_CHECKING` only.
    """

    def test_importing_the_module_loads_neither_httpx_nor_boe_agent_http(self):
        code = (
            "import sys\n"
            "import boe_agent.commands.project\n"
            "forbidden = sorted(\n"
            "    m for m in ('httpx', 'boe_agent.network.client') if m in sys.modules\n"
            ")\n"
            "print(','.join(forbidden))\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, (
            f"the checking subprocess failed before it could check anything: "
            f"stderr={result.stderr!r}"
        )
        loaded = result.stdout.strip()
        assert loaded == "", f"forbidden modules loaded transitively: {loaded}"


@pytest.mark.db
class TestReconciliation:
    """Records read must equal the four state counters plus the quarantined. Counters
    against counters cannot tell "recorded" from "counted", so each quarantine is also
    checked against its row.
    """

    def test_read_equals_states_plus_quarantine_with_incomplete_taxonomy(self, conn):
        """With the dominant instrument missing, 289 of 291 are quarantined and 2 enter. The
        split is asserted too: two swapped counters would still add up.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))

        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.records_read == 291
        assert result.records_read == (
            result.new
            + result.unchanged
            + result.corrected
            + result.reparsed
            + result.displaced
            + result.quarantined
        )
        assert (result.new, result.quarantined) == (2, 289)
        assert result.quarantined == len(quarantine.quarantine_pending(conn, day_window=DAY_WINDOW))

    def test_read_equals_states_plus_the_stores_rejection(self, conn):
        """Here the store's rejections are not empty, so leaving them out of `quarantined`
        would show.
        """
        contaminated_id = load_l0_with_a_nul_in_one_call(conn)
        load_instrument_taxonomy(conn)

        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.records_read == 291
        assert result.quarantined >= 1
        assert result.records_read == (
            result.new
            + result.unchanged
            + result.corrected
            + result.reparsed
            + result.displaced
            + result.quarantined
        )
        assert result.quarantined == len(quarantine.quarantine_pending(conn, day_window=DAY_WINDOW))
        pending = quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)
        assert any(f.origin_id == contaminated_id for f in pending)


@pytest.mark.db
class TestBugsThatAreNotRecorded:
    """`NaturalPersonInL1` and `InconsistentRow` are our bugs: they propagate from the
    window and from the range instead of being recorded as failures.
    """

    def test_natural_person_in_l1_propagates_raw_from_project(self, conn):
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        _plant_natural_person_in_l0(conn)

        with pytest.raises(NaturalPersonInL1):
            project_range(conn, grants_server.DAY, grants_server.DAY)

    def test_a_window_aborted_by_a_bug_leaves_no_half_done_quarantines(self, conn):
        """Pages 0 and 1 have already written quarantine rows, uncommitted, when the bug
        shows: they must be rolled back.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))
        _plant_natural_person_in_l0(conn, page=2)  # late: 0 and 1 have been walked by then

        with pytest.raises(NaturalPersonInL1):
            project_window(conn, day_window=DAY_WINDOW)

        assert versioned_grants.current_rows(conn, day_window=DAY_WINDOW) == []
        assert quarantine.quarantine_pending(conn) == []

    def test_natural_person_in_l1_propagates_raw_from_reprocess_quarantine(self, conn):
        """Reprocessing does not record our bugs as failures either."""
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))
        project_window(conn, day_window=DAY_WINDOW)  # leaves rows in quarantine
        assert quarantine.quarantine_pending(conn, day_window=DAY_WINDOW) != []

        _plant_natural_person_in_l0(conn)
        load_instrument_taxonomy(conn)  # full taxonomy: it would reprocess well but for the bug

        with pytest.raises(NaturalPersonInL1):
            reprocess_quarantine(conn)


@pytest.mark.db
class TestZeroWritesThroughTheDriver:
    """A stable window emits no write, measured around the whole of `project_window` and
    not only the store. `tests/bdd/test_project.py` covers the window with no
    quarantine.
    """

    def test_a_stable_window_with_quarantine_emits_no_write(
        self, conn, monkeypatch
    ):
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(
            conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID})
        )
        project_window(conn, day_window=DAY_WINDOW)
        sequence_before = last_sequence_value(conn)

        spy = SQLSpy(monkeypatch)
        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.unchanged == 2
        assert result.quarantined == 289
        assert spy.writes() == []
        assert last_sequence_value(conn) == sequence_before

    def test_the_spy_sees_the_writes_of_the_first_pass(self, conn, monkeypatch):
        """The canary for the test above."""
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(
            conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID})
        )

        spy = SQLSpy(monkeypatch)
        project_window(conn, day_window=DAY_WINDOW)

        assert len(spy.of_type("INSERT")) >= 289


@pytest.mark.db
class TestRepeatedIdIsASourceAnomaly:
    """A repeated `id` comes from the source, so it is `ForeignWindow`: that window fails
    and the sweep goes on.
    """

    def test_from_project_window_it_propagates_and_is_not_our_bug(self, conn):
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        _duplicate_id_in_l0(conn)

        with pytest.raises(versioned_grants.DuplicateId) as excinfo:
            project_window(conn, day_window=DAY_WINDOW)

        # It is not one of those that abort the run.
        assert not isinstance(excinfo.value, project._UNRECORDED_BUGS)
        assert not isinstance(excinfo.value, versioned_grants.InconsistentRow)
        assert "repeated id" in str(excinfo.value)

    def test_from_project_range_it_is_recorded_as_failure_and_other_days_continue(self, conn):
        """The bad day is one failure and the other three are projected."""
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        _duplicate_id_in_l0(conn)

        summary = project_range(
            conn, grants_server.DAY, grants_server.DAY + timedelta(days=3)
        )

        assert summary["failures"] == 1
        assert summary["windows_with_failure"] == [DAY_WINDOW]
        assert summary["day_windows"] == 3  # the next three days, empty in L0 and in L1
        assert versioned_grants.current_rows(conn, day_window=DAY_WINDOW) == []

    def test_the_day_projects_again_once_the_source_stops_duplicating(self, conn):
        """Once L0 holds an observation without the duplicate, the day goes in whole."""
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)
        _duplicate_id_in_l0(conn)
        with pytest.raises(versioned_grants.DuplicateId):
            project_window(conn, day_window=DAY_WINDOW)

        load_fixture_into_l0(conn)  # a new observation, without the duplicate

        result = project_window(conn, day_window=DAY_WINDOW)

        assert result.new == 291
        assert len(versioned_grants.current_rows(conn, day_window=DAY_WINDOW)) == 291


@pytest.mark.db
class TestProjectWindowRange:
    def test_a_failed_window_is_recorded_and_the_others_continue(self, conn):
        seed_current(conn, id_=900000002, grant_date=date(2026, 9, 5), day_window="2026-09-05")
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)

        summary = project_range(conn, date(2026, 9, 3), date(2026, 9, 5))

        assert summary["day_windows"] == 2  # 09-03 and 09-04 (empty in L0 and in L1: zero)
        assert summary["failures"] == 1
        assert summary["windows_with_failure"] == ["2026-09-05"]
        assert summary["new"] == 291
        assert summary["records_read"] == 291

    def test_a_range_without_failures_has_empty_failure_reasons(self, conn):
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn)

        summary = project_range(conn, date(2026, 9, 3), date(2026, 9, 4))

        assert summary["failures"] == 0
        assert summary["failure_reasons"] == {}

    def test_a_reversed_range_raises(self, conn):
        with pytest.raises(ValueError):
            project_range(conn, date(2026, 9, 5), date(2026, 9, 3))
