"""The scheduled run, `commands/pipeline.py`, from the lock to the filling of L0 and the run's
row.

`run_command` is driven over a migrated database with a fixed `now`, a client `factory` with
fake transports and a `load_taxonomies` that notes its calls. No socket is opened. Effects are
read from `runs`, `run_sources` and the queue. The backup and the demo dump run real `pg_dump`
and `pg_restore` in the session's container. Unless a test says otherwise the local copy (5434)
is stopped; the tests of the copy use the container as 5434, with a database of a unique name."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import psycopg
import pytest

from psycopg.conninfo import conninfo_to_dict, make_conninfo

from tests.support import grants_server
from tests.support.demo_database import ROLES_SQL
from tests.support.connections import database_dsn, does_not_open
from tests.support.pg_tools import container_tools
from tests.support.event_log import captured
from tests.commands.test_sweep import FakeSource, records
from tests.commands.test_sweep_boe import FakeBoe
from tests.db.test_entities import _row
from tests.db.test_views import _seed_contracts
from tests.db.test_dumps import (
    OLD_ONES,
    _databases,
    _delete,
    _close_connections,
    _address_on_its_network,
    _rows,
    _list_databases,
    _rename,
    _serve_an_earlier_copy,
)
from tests.support.grants import F_UTE, grants_of, seed
from tests.support.day_in_l0 import load_small_day_into_l0

from boe_agent.commands import (
    queue,
    run_backups,
    project,
    project_boe,
    event_log,
    pipeline,
)
from boe_agent.db import lock, runs, dimension, dumps
from boe_agent.db import queue as db_queue
from boe_agent.db import grantors as db_grantors
from boe_agent.db import verbatim_documents, redacted_pages
from boe_agent.db.connection import connect_db
from boe_agent.db import entities as db_entities
from boe_agent.db import buyers as db_buyers
from boe_agent.db.migrations import SchemaState
from tests.support.earlier_migrations import apply_those_before
from boe_agent.db.taxonomies import load
from boe_agent.domain.calendar import range_days
from boe_agent.domain.entity_kind import outside_bodies
from boe_agent.sources import bdns
from boe_agent.sources.bdns import is_natural_person
from boe_agent.parsing.grants import NaturalPersonInL1, EmptyInstrumentTaxonomy
from boe_agent.network.client import Client

pytestmark = pytest.mark.db

MADRID = ZoneInfo("Europe/Madrid")

# A Friday: `today` is 2026-11-13 and `yesterday` 2026-11-12.
FRIDAY = datetime(2026, 11, 13, 8, 0, tzinfo=MADRID)
SATURDAY = datetime(2026, 11, 14, 8, 0, tzinfo=MADRID)
SUNDAY = datetime(2026, 11, 15, 9, 0, tzinfo=MADRID)
MONDAY = datetime(2026, 11, 16, 9, 0, tzinfo=MADRID)

FIXTURES = Path(__file__).parents[1] / "fixtures"

# A stopped local copy: nothing listens on port 1.
STOPPED_COPY_DSN = "postgresql://nobody@127.0.0.1:1/postgres"


def _d(iso: str) -> date:
    return date.fromisoformat(iso)


def _minus_days(iso: str, days: int) -> str:
    return (_d(iso) - timedelta(days=days)).isoformat()


def _next_day(iso: str) -> str:
    return _minus_days(iso, -1)


# With `FRIDAY`: the first day of the daily re-sweep and the last of the deep pass, derived from
# `RESWEEP_DAYS` so that changing it keeps the dates right.
RESWEEP_START = _minus_days("2026-11-12", pipeline.RESWEEP_DAYS - 1)
END_OF_DEEP_PASS = _minus_days("2026-11-12", pipeline.RESWEEP_DAYS)
# Fifteen days of the deep pass, before the daily re-sweep.
DEEP_PASS_START = _minus_days(END_OF_DEEP_PASS, 14)


def _iso_days(since: str, until: str) -> list[str]:
    return [day.isoformat() for day in range_days(_d(since), _d(until))]


@pytest.fixture
def conn(migrated_connection):
    """The migrated database with the instrument taxonomy loaded, as the run finds it on 5433."""
    data = json.loads((FIXTURES / "instruments.json").read_text(encoding="utf-8"))
    load(migrated_connection, "instruments", data, source_url="https://fixture/instruments")
    return migrated_connection


def _seed_queue(conn, source: str, since: str, until: str) -> None:
    """Queues `[since, until]` of `source` and leaves it `done`, through `db.queue`."""
    db_queue.enqueue(conn, source=source, day_windows=_iso_days(since, until))
    conn.commit()
    for job in db_queue.claim(
        conn, source=source, n=len(_iso_days(since, until)), since=since, until=until
    ):
        db_queue.complete(conn, job)


def _dead_letter(conn, source: str, day_window: str, error: str) -> None:
    """Leaves `day_window` in `dead_letter` with `error`, as after five failures."""
    conn.execute(
        "UPDATE work_queue SET state = 'dead_letter', attempts = %s, "
        "last_error = %s WHERE source = %s AND day_window = %s",
        (db_queue.MAX_ATTEMPTS, error, source, day_window),
    )
    conn.commit()


def _quiet_boe(since: str, until: str) -> FakeBoe:
    """A BOE that publishes every day of `[since, until]` without section 5A."""
    boe = FakeBoe()
    for day in range_days(_d(since), _d(until)):
        boe.without_5a(day)
    return boe


class Factory:
    """The run's client `factory`: a new one per call, with the fake transport of its source and
    `retries=1`. More than `row_limit` clients raise, so a pass repeating for ever fails instead
    of hanging.

    With `block_the_first_of_bdns`, the first BDNS client answers the WAF block page: in a weekly
    run that is the taxonomies client, which goes before the filling."""

    def __init__(self, fake_bdns: FakeSource, fake_boe: FakeBoe, *,
                 cap: int | None = 1000, row_limit: int | None = None,
                 block_the_first_of_bdns: bool = False) -> None:
        self.fakes: dict[str, FakeSource | FakeBoe] = {"bdns": fake_bdns, "boe": fake_boe}
        self.cap = cap
        self.row_limit = row_limit
        self.block_the_first_of_bdns = block_the_first_of_bdns
        self.built: list[str] = []

    def __call__(self, source: str) -> Client:
        if self.row_limit is not None and len(self.built) >= self.row_limit:
            raise AssertionError(f"more than {self.row_limit} clients")
        first_of_bdns = source == "bdns" and "bdns" not in self.built
        self.built.append(source)
        if first_of_bdns and self.block_the_first_of_bdns:
            transport_double = httpx.MockTransport(
                lambda recorded_request: httpx.Response(200, content=b"<html>Rejected</html>")
            )
        else:
            transport_double = httpx.MockTransport(self.fakes[source].handler)
        return Client(transport=transport_double, retries=1, cap=self.cap)


class TaxonomiesThatRequest:
    """A `load_taxonomies` that really requests the first taxonomy through the client it receives."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, conn, client) -> None:
        self.calls += 1
        bdns.fetch_taxonomy(client, bdns.TAXONOMIES[0])


class Taxonomies:
    """The run's `load_taxonomies`: notes each call and raises `error` if given."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls = 0
        self.error = error

    def __call__(self, conn, client) -> None:
        self.calls += 1
        if self.error is not None:
            raise self.error


@pytest.fixture
def tools(container_id) -> dumps.Tools:
    """`pg_dump` and `pg_restore` inside the session's container."""
    return container_tools(container_id)


@pytest.fixture
def demo_roles(monkeypatch):
    """The repository's `demo_roles.sql` instead of the image's."""
    monkeypatch.setattr(run_backups, "DEMO_ROLES", ROLES_SQL)


@pytest.fixture
def copy(container_dsn, demo_roles):
    """The local copy of the test: the DSN of the container's `postgres` database, standing in for
    5434, and a unique database name. It drops `<base>`, `<base>_new` and `<base>_old` at the end."""
    base = f"demo_{uuid.uuid4().hex[:12]}"
    try:
        yield database_dsn(container_dsn, "postgres"), base
    finally:
        _delete(container_dsn, base, f"{base}_new", f"{base}_old")


@pytest.fixture
def run_command(conn, tmp_path, container_dsn, tools):
    """Runs `pipeline.run_command` over `conn` with the `now`, factory and taxonomy double given.
    Backup and dump come from the database of `conn`; `copy` is `(copy_dsn, base)`, and without
    it 5434 is stopped."""

    def _run_it(factory: Factory, *, now: datetime = FRIDAY,
                taxonomies_: Taxonomies | None = None,
                copy: tuple[str, str] | None = None,
                tools_: dumps.Tools | None = None) -> pipeline.Report:
        copy_dsn, base = copy if copy is not None else (STOPPED_COPY_DSN, "boe")
        return pipeline.run_command(
            conn,
            settings=pipeline.Settings(
                image="abc1234", data=tmp_path,
                dsn=database_dsn(container_dsn, conn.info.dbname), copy_dsn=copy_dsn,
            ),
            now=now,
            factory=factory,
            load_taxonomies=taxonomies_ if taxonomies_ is not None else Taxonomies(),
            tools=tools_ if tools_ is not None else tools,
            copy_database_name=base,
        )

    return _run_it


def _query(conn, query: str, parameters: tuple = ()) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(query, parameters)
        columns = [c.name for c in cur.description]
        rows = [dict(zip(columns, row, strict=True)) for row in cur.fetchall()]
    conn.rollback()
    return rows


def _run(conn, run_id: int) -> dict:
    [row] = _query(conn, "SELECT * FROM runs WHERE id = %s", (run_id,))
    return row


def _source(conn, run_id: int, source: str) -> dict:
    [row] = _query(
        conn, "SELECT * FROM run_sources WHERE run_id = %s AND source = %s",
        (run_id, source),
    )
    return row


def _queue(conn, source: str) -> dict[str, dict]:
    return {
        row["day_window"]: row
        for row in _query(
            conn,
            "SELECT day_window, state, attempts, last_error FROM work_queue "
            "WHERE source = %s ORDER BY day_window",
            (source,),
        )
    }


def _whole_queue(conn) -> list[dict]:
    return _query(conn, "SELECT * FROM work_queue ORDER BY source, day_window")


def _organisations(day: str, since: int, count: int) -> list[dict]:
    """`count` real organisations of the 2026-09-03 fixture from number `since`, redated to `day`.
    They project cleanly, unlike `records()`, whose synthetic records all end in quarantine."""
    organisations = [
        {**r, "fechaConcesion": day}
        for r in grants_server.day_records()
        if not is_natural_person(r)
    ]
    return organisations[since:since + count]


def _grants_of_the_day(conn, day: str) -> int:
    [row] = _query(
        conn, "SELECT count(*) AS n FROM grants WHERE grant_date = %s AND valid_to IS NULL",
        (_d(day),),
    )
    return row["n"]


def _all_done(conn, source: str, since: str, until: str) -> bool:
    queued = _queue(conn, source)
    return all(queued[day]["state"] == "done" for day in _iso_days(since, until))


def _projected_days(events, source: str) -> list[str]:
    """The windows of `source` the run projected, from `projection.window` events."""
    return [e["day_window"] for e in events.named("projection.window") if e["source"] == source]


def _warning_keys(report: pipeline.Report) -> set[str]:
    return {a.key for a in report.alerts}


# --- The schema ------------------------------------------------------------


def test_with_a_pending_migration_it_refuses_without_writing(db_connection, tmp_path, capsys):
    """The run applies no migration: it exits with 2 and names it on stderr. Before `0049` there is
    no `runs` table to write the refusal to."""
    apply_those_before(db_connection, tmp_path, "0049")

    report = pipeline.run_command(
        db_connection,
        settings=pipeline.Settings(
            image="abc1234", data=tmp_path, dsn="postgresql://nobody@127.0.0.1:1/nothing",
            copy_dsn=STOPPED_COPY_DSN,
        ),
        now=FRIDAY,
        factory=Factory(FakeSource(), FakeBoe(), row_limit=0),
        load_taxonomies=Taxonomies(AssertionError("must not be loaded")),
    )

    assert report.result == "refused"
    assert report.exit_code == 2
    assert report.run_id is None
    assert "0049_english_names" in capsys.readouterr().err
    assert db_connection.execute("SELECT to_regclass('migrations')").fetchone() == (None,)


def test_an_altered_schema_writes_a_refused_run_without_sources(conn, run_command, monkeypatch):
    """With the `runs` table present, the refusal leaves its row and no `run_sources`, and the queue
    is not touched."""
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    before = _whole_queue(conn)
    monkeypatch.setattr(
        pipeline.migrations, "state",
        lambda conn_, directory: SchemaState((), (), ("0007_x",)),
    )

    report = run_command(Factory(FakeSource(), FakeBoe(), row_limit=0))

    assert (report.result, report.exit_code) == ("refused", 2)
    run = _run(conn, report.run_id)
    assert run["result"] == "refused"
    assert run["weekly"] is False
    assert run["alerts"] == []
    assert run["tallies"]["schema"]["altered"] == ["0007_x"]
    assert _query(conn, "SELECT * FROM run_sources") == []
    assert _whole_queue(conn) == before


# --- The windows -----------------------------------------------------------


def test_windows_end_yesterday_in_madrid(conn, run_command):
    _seed_queue(conn, "bdns", DEEP_PASS_START, "2026-11-09")
    _seed_queue(conn, "boe", DEEP_PASS_START, "2026-11-09")
    source = FakeSource()
    boe = _quiet_boe("2026-11-10", "2026-11-12")

    report = run_command(Factory(source, boe))

    bdns_row = _source(conn, report.run_id, "bdns")
    assert (bdns_row["since"], bdns_row["until"]) == (RESWEEP_START, "2026-11-12")
    assert RESWEEP_START in source.probes and "2026-11-12" in source.probes
    assert max(source.probes) == "2026-11-12"
    boe_row = _source(conn, report.run_id, "boe")
    assert (boe_row["since"], boe_row["until"]) == ("2026-11-10", "2026-11-12")
    assert boe.requested_summaries == ["2026-11-10", "2026-11-11", "2026-11-12"]
    assert _run(conn, report.run_id)["tallies"]["deep"]["until"] == END_OF_DEEP_PASS
    assert bdns_row["projection_finished"] is True
    assert bdns_row["projection_cutoff"] is not None


def test_an_empty_queue_does_not_load_itself(conn, run_command):
    """A new database is loaded by hand."""
    source, boe = FakeSource(), FakeBoe()

    report = run_command(Factory(source, boe))

    for name in ("bdns", "boe"):
        row = _source(conn, report.run_id, name)
        assert row["skipped"] == "empty queue"
        assert (row["since"], row["until"], row["passes"]) == (None, None, 0)
    assert source.requests == [] and boe.requests == []
    assert _whole_queue(conn) == []


def test_a_young_queue_enqueues_no_days_before_its_first_day(conn, run_command):
    """The daily re-sweep does not stretch a younger queue backwards."""
    _seed_queue(conn, "bdns", "2026-10-01", "2026-11-09")

    report = run_command(Factory(FakeSource(), FakeBoe()))

    bounds = db_queue.range_ends(conn, source="bdns")
    conn.rollback()
    assert bounds == ("2026-10-01", "2026-11-12")
    assert _source(conn, report.run_id, "bdns")["since"] == "2026-10-01"


def test_after_weeks_off_the_window_starts_at_the_first_new_day(conn, run_command):
    """The queue ends long before the daily re-sweep: the window starts on the first new day and
    reaches yesterday, and the deep pass does not rearm a range that already had those new days
    `pending`."""
    end_at = _minus_days(RESWEEP_START, 45)
    first_new_day = _next_day(end_at)
    _seed_queue(conn, "bdns", _minus_days(end_at, 31), end_at)
    _seed_queue(conn, "boe", _minus_days(end_at, 31), end_at)

    report = run_command(Factory(FakeSource(), _quiet_boe(first_new_day, "2026-11-12")))

    assert _source(conn, report.run_id, "bdns")["since"] == first_new_day
    queue = _queue(conn, "bdns")
    assert all(queue[v]["state"] == "done" for v in _iso_days(first_new_day, "2026-11-12"))
    assert _run(conn, report.run_id)["tallies"]["deep"]["rearmed"] is False


# --- The stops -------------------------------------------------------------


def _block_the_probe(number: int):
    """An `alter` that answers probe number `number` with the WAF block page (HTML with status 200)."""
    probed: list[str] = []

    def alter(recorded_request, body):
        if recorded_request.page_size == 1:
            probed.append(recorded_request.day_window)
            if len(probed) == number:
                return httpx.Response(200, content=b"<html>Rejected</html>")
        return body

    return alter


def test_bdns_block_lets_boe_run_and_next_run_that_day_stays_away(
    conn, run_command
):
    """A block stops its source for the rest of the day in Madrid and the other goes on. The queue
    reaches further back than the daily re-sweep, so the deep pass the block prevents leaves the
    weekly to be done."""
    _seed_queue(conn, "bdns", DEEP_PASS_START, "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-01", "2026-11-09")
    source = FakeSource(alter=_block_the_probe(2))
    factory = Factory(source, _quiet_boe("2026-11-10", "2026-11-12"))
    taxonomies = Taxonomies()

    first = run_command(factory, taxonomies_=taxonomies)
    assert taxonomies.calls == 1
    assert _run(conn, first.run_id)["weekly"] is False

    row = _source(conn, first.run_id, "bdns")
    assert (row["stop_reason"], row["stopped_day"]) == ("blocked", _next_day(RESWEEP_START))
    assert _all_done(conn, "boe", "2026-11-10", "2026-11-12")
    assert first.result == "incomplete" and first.exit_code == 1

    requested = len(source.requests)
    second = run_command(factory, taxonomies_=taxonomies)

    assert _source(conn, second.run_id, "bdns")["skipped"] == "blocked today"
    assert len(source.requests) == requested
    # The weekly is still to be done, and even so the taxonomies do not go to a BDNS that blocked
    # today.
    assert taxonomies.calls == 1
    assert _run(conn, second.run_id)["weekly"] is False


def test_a_block_loading_taxonomies_blocks_bdns_for_the_run(conn, run_command):
    """BDNS counts as blocked: it is not filled and its row says `blocked`, so that the next run of
    the day skips it. BOE goes on."""
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-01", "2026-11-09")
    source = FakeSource()
    factory = Factory(source, _quiet_boe("2026-11-10", "2026-11-12"),
                      block_the_first_of_bdns=True)
    taxonomies = TaxonomiesThatRequest()

    report = run_command(factory, taxonomies_=taxonomies)

    assert taxonomies.calls == 1
    row = _source(conn, report.run_id, "bdns")
    assert (row["stop_reason"], row["passes"], row["requests"]) == ("blocked", 0, 0)
    assert source.requests == []
    assert factory.built.count("bdns") == 1
    assert _all_done(conn, "boe", "2026-11-10", "2026-11-12")
    assert "taxonomies:WAFBlock" in {a.key for a in report.alerts}
    assert report.result == "incomplete"
    assert _run(conn, report.run_id)["weekly"] is False
    assert "bdns" in runs.blocked_today(conn, today=FRIDAY.date())
    conn.rollback()


def test_a_pass_hitting_the_cap_after_closing_days_repeats(conn, run_command):
    """A pass that reached its cap after closing some day repeats with a new client; one that closed
    none does not."""
    _seed_queue(conn, "bdns", "2026-11-08", "2026-11-09")
    source = FakeSource()
    factory = Factory(source, FakeBoe(), cap=3, row_limit=5)

    report = run_command(factory)

    row = _source(conn, report.run_id, "bdns")
    assert row["passes"] >= 2
    assert row["stop_reason"] is None
    queue = _queue(conn, "bdns")
    assert all(queue[v]["state"] == "done" for v in _iso_days("2026-11-08", "2026-11-12"))

    # A day with records: the probe spends the cap of 1, the page is refused and the day goes back
    # without the pass closing any.
    source.put(_d("2026-11-08"), records(_d("2026-11-08"), 3))
    another = Factory(source, FakeBoe(), cap=1, row_limit=5)

    report = run_command(another, now=SATURDAY)

    row = _source(conn, report.run_id, "bdns")
    assert (row["passes"], row["stop_reason"], row["stopped_day"]) == (1, "cap", "2026-11-08")


def test_three_failed_days_in_a_row_stop_the_source(conn, run_command):
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")

    def cut(recorded_request, body):
        raise httpx.ConnectError("")

    report = run_command(Factory(FakeSource(alter=cut), FakeBoe()))

    row = _source(conn, report.run_id, "bdns")
    assert row["stop_reason"] == "consecutive_failures"
    queue = _queue(conn, "bdns")
    assert [queue[v]["state"] for v in _iso_days("2026-11-01", "2026-11-03")] == ["failed"] * 3
    assert all(
        (queue[v]["state"], queue[v]["attempts"]) == ("pending", 0)
        for v in _iso_days("2026-11-04", "2026-11-12")
    )


def test_a_person_in_l0_stops_the_source_as_a_hard_stop(conn, run_command, monkeypatch, capsys):
    """A `HardStop` ends its source and marks the run; the other source goes on. Neither the person
    nor their identifier reaches the output or the log."""
    _seed_queue(conn, "bdns", "2026-11-08", "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-01", "2026-11-09")
    monkeypatch.setattr(bdns, "filter_natural_persons", lambda records_: (records_, 0))
    with_person = records(_d("2026-11-10"), 4)
    with_person[2] = {**with_person[2], "beneficiario": "****1234* NOMBRE INVENTADO"}
    source = FakeSource({"2026-11-10": with_person})

    with captured() as events:
        report = run_command(Factory(source, _quiet_boe("2026-11-10", "2026-11-12")))
    output = capsys.readouterr()

    assert (report.result, report.exit_code) == ("hard_stop", 1)
    assert _source(conn, report.run_id, "bdns")["hard_stop"] == "NaturalPersonInL0"
    assert _all_done(conn, "boe", "2026-11-10", "2026-11-12")
    assert "hard_stop:bdns:NaturalPersonInL0" in {a.key for a in report.alerts}
    for text in (output.out, output.err, events.text):
        assert "****1234*" not in text
        assert "NOMBRE INVENTADO" not in text


# --- The weekly phase ------------------------------------------------------


def test_sunday_reopens_a_timeout_and_loads_taxonomies_monday_does_not(conn, run_command):
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    _dead_letter(conn, "bdns", "2026-11-05", "ReadTimeout: the source did not answer")
    taxonomies = Taxonomies()

    sunday = run_command(Factory(FakeSource(), FakeBoe()), now=SUNDAY, taxonomies_=taxonomies)

    assert _queue(conn, "bdns")["2026-11-05"]["state"] == "done"
    assert taxonomies.calls == 1
    assert _run(conn, sunday.run_id)["weekly"] is True

    monday = run_command(Factory(FakeSource(), FakeBoe()), now=MONDAY, taxonomies_=taxonomies)

    assert taxonomies.calls == 1
    assert _run(conn, monday.run_id)["weekly"] is False


def test_a_missed_sunday_is_done_on_monday(conn, run_command):
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    taxonomies = Taxonomies()

    report = run_command(Factory(FakeSource(), FakeBoe()), now=MONDAY, taxonomies_=taxonomies)

    assert taxonomies.calls == 1
    assert _run(conn, report.run_id)["weekly"] is True


def test_failing_taxonomies_leave_the_weekly_to_be_done(conn, run_command):
    """With the taxonomies failed the deep pass does not run: the weekly comes back next run, and a
    range rearmed each time would be requested whole again."""
    _seed_queue(conn, "bdns", DEEP_PASS_START, "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-01", "2026-11-09")
    boe = _quiet_boe("2026-11-10", "2026-11-13")
    taxonomies = Taxonomies(RuntimeError("the taxonomy did not arrive"))
    source = FakeSource()

    report = run_command(Factory(source, boe), taxonomies_=taxonomies)

    run = _run(conn, report.run_id)
    assert run["weekly"] is False
    assert run["tallies"]["deep"]["ran"] is False
    assert not set(_iso_days(DEEP_PASS_START, END_OF_DEEP_PASS)) & set(source.probes)
    assert report.result != "up_to_date"
    assert "taxonomies:RuntimeError" in {a.key for a in report.alerts}

    run_command(Factory(FakeSource(), boe), now=SATURDAY, taxonomies_=taxonomies)

    assert taxonomies.calls == 2


def test_a_cut_short_weekly_resumes_without_rearming(conn, run_command):
    """The deep pass is blocked on its fourth day; the next day's run claims what stayed open and
    does not rearm the range, so the three days done are not probed again."""
    _seed_queue(conn, "bdns", _minus_days(END_OF_DEEP_PASS, 9), "2026-11-09")
    deep_days = _iso_days(_minus_days(END_OF_DEEP_PASS, 9), END_OF_DEEP_PASS)

    def block_the_fourth(recorded_request, body):
        if recorded_request.page_size == 1 and recorded_request.day_window == deep_days[3]:
            return httpx.Response(200, content=b"<html>Rejected</html>")
        return body

    source = FakeSource(alter=block_the_fourth)

    first = run_command(Factory(source, FakeBoe()))

    queue = _queue(conn, "bdns")
    assert [queue[v]["state"] for v in deep_days[:3]] == ["done"] * 3
    assert [queue[v]["state"] for v in deep_days[3:]] == ["pending"] * 7
    assert _source(conn, first.run_id, "bdns")["stop_reason"] == "blocked"
    assert _run(conn, first.run_id)["weekly"] is False

    source.alter = None
    probes_before = len(source.probes)

    second = run_command(Factory(source, FakeBoe()), now=SATURDAY)

    new = source.probes[probes_before:]
    assert set(deep_days[3:]) <= set(new)
    assert not set(deep_days[:3]) & set(new)
    tallies = _run(conn, second.run_id)["tallies"]
    assert tallies["deep"]["rearmed"] is False
    assert _run(conn, second.run_id)["weekly"] is True


# --- What the run finds on starting ----------------------------------------


def test_an_orphan_day_is_claimed_before_filling(conn, run_command):
    """An `in_progress` row with no owner under the lock is failed with one attempt before filling."""
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    db_queue.enqueue(conn, source="bdns", day_windows=["2026-11-05"], resweep=True)
    conn.commit()
    [orphan] = db_queue.claim(conn, source="bdns", since="2026-11-05", until="2026-11-05")
    assert orphan.attempts == 0

    report = run_command(Factory(FakeSource(), FakeBoe()))

    row = _queue(conn, "bdns")["2026-11-05"]
    assert (row["state"], row["attempts"]) in {("failed", 1), ("done", 1)}
    assert row["state"] == "done" or row["last_error"].startswith("RunInterrupted:")
    assert _run(conn, report.run_id)["tallies"]["orphans"]["bdns"] == ["2026-11-05"]


def test_the_days_second_run_repeats_neither_weekly_nor_warnings(conn, run_command):
    """The run at login and the run at 9."""
    _seed_queue(conn, "bdns", "2026-07-01", "2026-11-09")
    _seed_queue(conn, "boe", "2026-07-01", "2026-11-09")
    _dead_letter(conn, "bdns", "2026-07-01", "KeyError: a key nobody expected")
    taxonomies = Taxonomies()
    boe = _quiet_boe("2026-11-10", "2026-11-12")

    first = run_command(Factory(FakeSource(), boe), taxonomies_=taxonomies)
    second = run_command(Factory(FakeSource(), boe), taxonomies_=taxonomies)

    assert taxonomies.calls == 1
    assert _run(conn, first.run_id)["weekly"] is True
    key = "dead_letter:bdns:2026-07-01"
    assert pipeline.Alert(key, new=True) in first.alerts
    assert pipeline.Alert(key, new=False) in second.alerts
    new_in_the_first = {a.key for a in first.alerts if a.new}
    assert not {a.key for a in second.alerts if a.new} & new_in_the_first


def test_a_step_failing_at_planning_is_a_failed_step_with_its_row(conn, run_command, monkeypatch):
    """An exception while planning (here `resweep`) is a failed step of its source: the run is
    `failed` with its row and the other ledger goes on."""
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-01", "2026-11-09")

    def broken(*args, **kwargs):
        raise RuntimeError("plan-marker")

    monkeypatch.setattr(queue, "resweep", broken)

    report = run_command(Factory(FakeSource(), _quiet_boe("2026-11-10", "2026-11-12")))

    assert report.result == "failed"
    assert "failed_step:bdns:plan:RuntimeError" in _warning_keys(report)
    assert _source(conn, report.run_id, "bdns")["passes"] == 0
    assert _all_done(conn, "boe", "2026-11-10", "2026-11-12")
    assert "plan-marker" not in json.dumps(_run(conn, report.run_id), default=str)


def test_a_failing_bdns_plan_does_not_mark_the_weekly_done(conn, run_command, monkeypatch):
    """If `range_ends` fails for BDNS the deep pass has no range, and the weekly does not count as
    done even when the reopening and the taxonomies went well."""
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-01", "2026-11-09")
    real = db_queue.range_ends

    def range_ends(conn_, *, source):
        if source == "bdns":
            raise RuntimeError("ends-marker")
        return real(conn_, source=source)

    monkeypatch.setattr(db_queue, "range_ends", range_ends)
    taxonomies = Taxonomies()

    report = run_command(Factory(FakeSource(), _quiet_boe("2026-11-10", "2026-11-12")),
                         taxonomies_=taxonomies)

    assert "failed_step:bdns:plan:RuntimeError" in _warning_keys(report)
    assert taxonomies.calls == 1
    assert _run(conn, report.run_id)["weekly"] is False


# --- The projection --------------------------------------------------------


def test_the_day_l0_touched_is_projected_and_the_other_is_not(conn, run_command):
    """With no earlier projection the first run projects what it brought itself, not 2026-11-05,
    stored before it started. The second reads from the first one's cutoff and projects nothing."""
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    load_small_day_into_l0(conn, day_window="2026-11-05", count_rows=5)
    source = FakeSource({
        "2026-11-05": _organisations("2026-11-05", 0, 5),
        "2026-11-12": _organisations("2026-11-12", 5, 5),
    })

    first = run_command(Factory(source, FakeBoe()))

    row = _source(conn, first.run_id, "bdns")
    assert row["projection_cutoff"] is not None
    assert row["projection_finished"] is True
    assert row["unprojected"] == []
    assert _grants_of_the_day(conn, "2026-11-05") == 0
    assert _grants_of_the_day(conn, "2026-11-12") == 5

    with captured() as events:
        second = run_command(Factory(source, FakeBoe()), now=SATURDAY)

    assert _projected_days(events, "bdns") == []
    row = _source(conn, second.run_id, "bdns")
    assert row["projection_finished"] is True
    assert row["projection_cutoff"] > _source(conn, first.run_id, "bdns")["projection_cutoff"]


def test_a_day_in_excessive_quarantine_passes_to_the_next_run(conn, run_command, monkeypatch):
    """A day whose records all end in quarantine stays in `unprojected` and is a new warning. With
    the cause fixed, the next run projects it although L0 did not move. The unprojected day is all
    that keeps the first run from `up_to_date`."""
    _seed_queue(conn, "bdns", "2026-11-09", "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-09", "2026-11-09")
    source = FakeSource({"2026-11-12": records(_d("2026-11-12"), 3)})
    boe = _quiet_boe("2026-11-10", "2026-11-13")

    first = run_command(Factory(source, boe))

    row = _source(conn, first.run_id, "bdns")
    assert row["unprojected"] == ["2026-11-12"]
    assert row["projection_finished"] is True
    assert pipeline.Alert("unprojected:bdns:2026-11-12", new=True) in first.alerts
    assert first.result == "incomplete"

    monkeypatch.setattr(project, "QUARANTINE_THRESHOLD", 1.0)
    with captured() as events:
        second = run_command(Factory(source, boe), now=SATURDAY)

    assert _projected_days(events, "bdns") == ["2026-11-12"]
    assert _source(conn, second.run_id, "bdns")["unprojected"] == []
    assert "unprojected:bdns:2026-11-12" not in _warning_keys(second)
    assert second.result == "up_to_date"


def test_a_carried_over_day_survives_a_run_that_skips_the_source(conn, run_command, monkeypatch):
    """A source that does not project writes the previous list unchanged: through a blocked run and
    a skipped one, until a later day projects it."""
    _seed_queue(conn, "bdns", "2026-11-09", "2026-11-09")
    source = FakeSource({"2026-11-12": records(_d("2026-11-12"), 3)})

    first = run_command(Factory(source, FakeBoe()))
    assert _source(conn, first.run_id, "bdns")["unprojected"] == ["2026-11-12"]

    source.alter = _block_the_probe(1)
    second = run_command(Factory(source, FakeBoe()))
    assert _source(conn, second.run_id, "bdns")["stop_reason"] == "blocked"

    third = run_command(Factory(source, FakeBoe()))

    row = _source(conn, third.run_id, "bdns")
    assert row["skipped"] == "blocked today"
    assert row["unprojected"] == ["2026-11-12"]
    assert (row["projection_finished"], row["projection_cutoff"]) == (False, None)
    assert "unprojected:bdns:2026-11-12" in _warning_keys(third)

    source.alter = None
    monkeypatch.setattr(project, "QUARANTINE_THRESHOLD", 1.0)
    fourth = run_command(Factory(source, FakeBoe()), now=SATURDAY)

    assert _source(conn, fourth.run_id, "bdns")["unprojected"] == []


def test_a_psycopg_error_on_projection_does_not_carry_its_message(conn, run_command, monkeypatch, capsys):
    """The day stays unprojected with its class and SQLSTATE; the message reaches neither output,
    log nor row."""
    _seed_queue(conn, "bdns", "2026-11-09", "2026-11-09")
    source = FakeSource({"2026-11-12": _organisations("2026-11-12", 0, 5)})
    real = project.project_range

    def with_failure(conn_, since, until, **kwargs):
        if since == _d("2026-11-12"):
            raise psycopg.errors.CheckViolation("secret-marker-123")
        return real(conn_, since, until, **kwargs)

    monkeypatch.setattr(project, "project_range", with_failure)

    with captured() as events:
        report = run_command(Factory(source, FakeBoe()))
    output = capsys.readouterr()

    assert _source(conn, report.run_id, "bdns")["unprojected"] == ["2026-11-12"]
    assert re.search(r"bdns 2026-11-12: CheckViolation( \(sqlstate 23514\))?$", output.out, re.M)
    row = json.dumps(_run(conn, report.run_id), default=str)
    for text in (output.out, output.err, events.text, row):
        assert "secret-marker-123" not in text


def test_a_hard_stop_while_projecting_leaves_the_unreached_days(
    conn, run_command, monkeypatch, capsys
):
    """A `HardStop` on a carried over day leaves it and a new one unprojected with their reason, and
    the next run projects them."""
    _seed_queue(conn, "bdns", "2026-11-09", "2026-11-09")
    source = FakeSource({"2026-11-11": records(_d("2026-11-11"), 3)})
    first = run_command(Factory(source, FakeBoe()))
    assert _source(conn, first.run_id, "bdns")["unprojected"] == ["2026-11-11"]

    source.put(_d("2026-11-13"), _organisations("2026-11-13", 0, 5))
    real = project.project_range

    def person(conn_, since, until, **kwargs):
        if since == _d("2026-11-11"):
            raise NaturalPersonInL1("a person reached L1")
        return real(conn_, since, until, **kwargs)

    monkeypatch.setattr(project, "project_range", person)
    capsys.readouterr()
    second = run_command(Factory(source, FakeBoe()), now=SATURDAY)

    row = _source(conn, second.run_id, "bdns")
    assert row["unprojected"] == ["2026-11-11", "2026-11-13"]
    assert (row["hard_stop"], row["projection_finished"]) == ("NaturalPersonInL1", False)
    assert second.result == "hard_stop"
    output = capsys.readouterr().out.splitlines()
    assert "unprojected: bdns 2026-11-13: not reached: NaturalPersonInL1" in output

    monkeypatch.setattr(project, "project_range", real)
    monkeypatch.setattr(project, "QUARANTINE_THRESHOLD", 1.0)
    third = run_command(Factory(source, FakeBoe()), now=SUNDAY)

    assert _source(conn, third.run_id, "bdns")["unprojected"] == []
    assert _grants_of_the_day(conn, "2026-11-13") == 5


def test_without_instrument_taxonomy_projection_is_a_failed_step(conn, run_command, monkeypatch):
    """`EmptyInstrumentTaxonomy` ends the BDNS projection as a failed step, and the days it did not
    reach stay."""
    _seed_queue(conn, "bdns", "2026-11-09", "2026-11-09")
    source = FakeSource({
        "2026-11-11": _organisations("2026-11-11", 0, 5),
        "2026-11-12": _organisations("2026-11-12", 5, 5),
    })

    def without_taxonomy(conn_, since, until, **kwargs):
        raise EmptyInstrumentTaxonomy("zero instruments")

    monkeypatch.setattr(project, "project_range", without_taxonomy)

    report = run_command(Factory(source, FakeBoe()))

    assert report.result == "failed"
    assert "failed_step:bdns:projection:EmptyInstrumentTaxonomy" in _warning_keys(report)
    row = _source(conn, report.run_id, "bdns")
    assert row["unprojected"] == ["2026-11-11", "2026-11-12"]
    assert row["projection_finished"] is False


def test_a_wholly_quarantined_boe_day_counts_its_withdrawn(conn, run_command, monkeypatch):
    """The BOE day committed before `WholeDayQuarantined` fired, so what it withdrew counts for the
    gate; the day stays unprojected."""
    _seed_contracts(conn, [{}])
    conn.commit()
    _seed_queue(conn, "boe", "2026-11-11", "2026-11-11")

    def all_quarantined(conn_, since, until, **kwargs):
        conn_.execute("UPDATE contracts SET valid_to = now() WHERE valid_to IS NULL")
        conn_.commit()
        stop = project_boe.WholeDayQuarantined(
            "everything quarantined", formalizations=1, quarantined=1,
            projected=(since.isoformat(),), not_attempted=(), with_failure=(),
        )
        stop.summary = {"withdrawn": 1, "windows_with_failure": [], "failure_reasons": {}}
        raise stop

    monkeypatch.setattr(project_boe, "project_range", all_quarantined)

    report = run_command(Factory(FakeSource(), _quiet_boe("2026-11-12", "2026-11-12")))

    assert _source(conn, report.run_id, "boe")["unprojected"] == ["2026-11-12"]
    assert "unprojected:boe:2026-11-12" in _warning_keys(report)
    assert "shrunk:contracts" not in _warning_keys(report)
    assert report.result != "failed"


def test_what_a_stopped_first_run_brought_is_projected_by_the_next(
    conn, run_command, monkeypatch
):
    """With no finished projection, the run reads L0 from the start of the first run, not its own."""
    _seed_queue(conn, "bdns", "2026-11-09", "2026-11-09")
    filter_ = bdns.filter_natural_persons
    monkeypatch.setattr(bdns, "filter_natural_persons", lambda records_: (records_, 0))
    with_person = records(_d("2026-11-11"), 4)
    with_person[2] = {**with_person[2], "beneficiario": "****1234* NOMBRE INVENTADO"}
    source = FakeSource({
        "2026-11-10": _organisations("2026-11-10", 0, 5),
        "2026-11-11": with_person,
    })

    first = run_command(Factory(source, FakeBoe()))
    assert first.result == "hard_stop"
    assert _grants_of_the_day(conn, "2026-11-10") == 0

    monkeypatch.setattr(bdns, "filter_natural_persons", filter_)
    source.put(_d("2026-11-11"), [])
    second = run_command(Factory(source, FakeBoe()), now=SATURDAY)

    assert _source(conn, second.run_id, "bdns")["projection_finished"] is True
    assert _grants_of_the_day(conn, "2026-11-10") == 5


# --- The recomputations ----------------------------------------------------


def test_incoherent_buyer_stays_not_new_if_not_recomputed(conn, run_command, monkeypatch):
    """A run whose buyer recomputation did not run repeats the previous inconsistent buyer, and not
    as new."""
    _seed_queue(conn, "boe", "2026-11-09", "2026-11-09")
    real = db_buyers.project_buyers

    def with_incoherent(conn_):
        return real(conn_)._replace(inconsistent=(("S2800001A", ("E00001", "L00002")),))

    monkeypatch.setattr(db_buyers, "project_buyers", with_incoherent)
    first = run_command(Factory(FakeSource(), _quiet_boe("2026-11-10", "2026-11-12")))
    key = "inconsistent_buyer:S2800001A"
    assert pipeline.Alert(key, new=True) in first.alerts

    def broken(conn_):
        raise RuntimeError("the recomputation did not run")

    monkeypatch.setattr(db_buyers, "project_buyers", broken)
    second = run_command(Factory(FakeSource(), _quiet_boe("2026-11-10", "2026-11-13")),
                         now=SATURDAY)

    assert "failed_step:boe:buyers:RuntimeError" in _warning_keys(second)
    assert pipeline.Alert(key, new=False) in second.alerts


def test_a_hard_stop_on_recompute_is_a_hard_stop_and_does_not_go_on(conn, run_command, monkeypatch):
    """Recomputations run even if the projection wrote nothing. A `HardStop` in the first of BDNS
    stops the ones after it; BOE recomputes all the same."""
    _seed_queue(conn, "bdns", "2026-11-09", "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-09", "2026-11-09")

    def shrunk(conn_):
        raise dimension.ShrunkDimension("the dimension shrank")

    grantors: list[int] = []
    buyers: list[int] = []
    real_buyers = db_buyers.project_buyers

    def count_buyers(conn_):
        buyers.append(1)
        return real_buyers(conn_)

    monkeypatch.setattr(db_entities, "project_entities", shrunk)
    monkeypatch.setattr(db_grantors, "project_grantors", lambda conn_: grantors.append(1))
    monkeypatch.setattr(db_buyers, "project_buyers", count_buyers)

    report = run_command(Factory(FakeSource(), _quiet_boe("2026-11-10", "2026-11-12")))

    assert (report.result, report.exit_code) == ("hard_stop", 1)
    assert "hard_stop:bdns:ShrunkDimension" in _warning_keys(report)
    assert _source(conn, report.run_id, "bdns")["hard_stop"] == "ShrunkDimension"
    assert grantors == []
    assert buyers == [1]


# --- The gate --------------------------------------------------------------


def test_fewer_current_than_tombstones_allow_fails_the_gate(conn, run_command, monkeypatch):
    """A current grant is closed during the projection without its summary counting it as a
    tombstone, so the run cannot publish."""
    seeded = grants_of(F_UTE)[:3]
    seed(conn, seeded)
    conn.commit()
    _seed_queue(conn, "bdns", "2026-11-09", "2026-11-09")
    # The day is projected without writing any grant: everything goes to quarantine, with the
    # threshold open so that it is not `ExcessiveQuarantine`.
    monkeypatch.setattr(project, "QUARANTINE_THRESHOLD", 1.0)
    source = FakeSource({"2026-11-12": records(_d("2026-11-12"), 3)})
    real = project.project_range

    def and_closes_one(conn_, since, until, **kwargs):
        summary = real(conn_, since, until, **kwargs)
        conn_.execute(
            "UPDATE grants SET valid_to = now() WHERE id = %s AND valid_to IS NULL",
            (seeded[0].id,),
        )
        conn_.commit()
        return summary

    monkeypatch.setattr(project, "project_range", and_closes_one)

    report = run_command(Factory(source, FakeBoe()))

    assert report.result == "failed"
    assert "shrunk:grants" in _warning_keys(report)
    assert "shrunk:contracts" not in _warning_keys(report)


# --- The warnings ----------------------------------------------------------


def test_a_q_on_the_left_out_list_is_no_warning_another_is_once(conn, run_command):
    """Two `Q` bodies without a kind above the bar: the one in `entity_kind_left_out.csv` is no
    warning; the other is, new the first time."""
    set_aside = sorted(outside_bodies())[0]
    base = grants_of(F_UTE)[0]

    def q(i: int, nif: str):
        return _row(
            base, i, beneficiary_nif=nif,
            beneficiary_raw=f"{nif} TEST BODY (SYNTHETIC)",
            person_id=base.person_id + i * 1_000_000,
            face_amount=Decimal("2000000.00"), aid_equivalent=Decimal("2000000.00"),
            aid_exceeds_face_amount=False,
        )

    seed(conn, [q(301, set_aside), q(302, "Q2826004J")])
    db_entities.project_entities(conn)
    conn.commit()

    first = run_command(Factory(FakeSource(), FakeBoe()))
    second = run_command(Factory(FakeSource(), FakeBoe()), now=SATURDAY)

    def q_warnings(report):
        return {a for a in report.alerts if a.key.startswith("unclassified_q:")}

    assert q_warnings(first) == {pipeline.Alert("unclassified_q:Q2826004J", new=True)}
    assert q_warnings(second) == {pipeline.Alert("unclassified_q:Q2826004J", new=False)}


def test_two_days_failing_alike_are_serial_failures(conn, run_command):
    """Two days of a pass failing with the same class are one warning, not two loose lines."""
    _seed_queue(conn, "bdns", "2026-11-11", "2026-11-11")

    def cut(recorded_request, body):
        raise httpx.ConnectError("")

    report = run_command(Factory(FakeSource(alter=cut), FakeBoe()))

    bdns_queue = _queue(conn, "bdns")
    assert [bdns_queue[v]["state"] for v in ("2026-11-11", "2026-11-12")] == ["failed"] * 2
    assert "serial_failures:bdns:ConnectError" in _warning_keys(report)


def test_the_same_day_stopped_three_runs_is_a_repeated_stop(conn, run_command):
    """This run and the two before it stopped BDNS on the same day."""
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")

    def block_the_tenth(recorded_request, body):
        if recorded_request.page_size == 1 and recorded_request.day_window == "2026-11-10":
            return httpx.Response(200, content=b"<html>Rejected</html>")
        return body

    source = FakeSource(alter=block_the_tenth)

    reports = [run_command(Factory(source, FakeBoe()), now=now)
               for now in (FRIDAY, SATURDAY, SUNDAY)]

    for report in reports:
        assert _source(conn, report.run_id, "bdns")["stopped_day"] == "2026-11-10"
    key = "repeated_stop:bdns:2026-11-10"
    assert key not in _warning_keys(reports[1])
    assert pipeline.Alert(key, new=True) in reports[2].alerts


# --- Backup, repair and publication ----------------------------------------


def _seed_up_to_date(conn) -> Factory:
    """Both queues done up to the 9th and quiet sources: Friday's run ends `up_to_date`."""
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-01", "2026-11-09")
    return Factory(FakeSource(), _quiet_boe("2026-11-10", "2026-11-12"))


YESTERDAYS_DUMP = b"yesterday's dump"


def _yesterdays_dump(data: Path) -> Path:
    """An already published dump, to see whether a run replaces it."""
    published = data / run_backups.DUMP_FILE
    published.write_bytes(YESTERDAYS_DUMP)
    return published


def _publications(conn, run_id: int) -> dict[str, dict]:
    rows = _query(
        conn, "SELECT destination, sha256, bytes FROM publications WHERE run_id = %s", (run_id,)
    )
    return {row["destination"]: row for row in rows}


def _runs_in(container_dsn: str, base: str) -> list[int]:
    """The `runs` ids in database `base` of the container."""
    another = psycopg.connect(database_dsn(container_dsn, base))
    try:
        return [row[0] for row in another.execute("SELECT id FROM runs ORDER BY id").fetchall()]
    finally:
        another.close()


def _with_bad_password(tools: dumps.Tools, container_id: str,
                       key: str) -> dumps.Tools:
    """The container tools with `key` in the DSN they see. They connect through the container's
    network address: from 127.0.0.1 the image's server accepts any password (`trust`)."""
    host = _address_on_its_network(container_id)
    return dumps.Tools(
        prefix=tools.prefix,
        translate_dsn=lambda dsn: make_conninfo(tools.translate_dsn(dsn), host=host,
                                                password=key),
    )


def test_a_gate_that_does_not_pass_leaves_the_dump_alone(conn, run_command, monkeypatch, tmp_path):
    factory = _seed_up_to_date(conn)
    published_dump = _yesterdays_dump(tmp_path)

    def broken(*args, **kwargs):
        raise RuntimeError("plan-marker")

    monkeypatch.setattr(queue, "resweep", broken)

    report = run_command(factory)

    assert (report.result, report.published) == ("failed", False)
    assert published_dump.read_bytes() == YESTERDAYS_DUMP
    assert not (tmp_path / run_backups.NEW_DUMP_FILE).exists()
    assert _publications(conn, report.run_id) == {}


def test_a_failing_backup_leaves_the_orphan_as_it_was(
    conn, run_command, tools, container_id, tmp_path, capsys
):
    """A failing backup ends the run `failed` with its row and no source rows, before charging an
    orphan an attempt and before requesting anything."""
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    db_queue.enqueue(conn, source="bdns", day_windows=["2026-11-05"], resweep=True)
    conn.commit()
    db_queue.claim(conn, source="bdns", since="2026-11-05", until="2026-11-05")
    before = _queue(conn, "bdns")["2026-11-05"]
    key = "wrong-password-3141"
    source, boe = FakeSource(), FakeBoe()

    report = run_command(Factory(source, boe, row_limit=0),
                         tools_=_with_bad_password(tools, container_id, key))

    assert (report.result, report.exit_code) == ("failed", 1)
    assert _warning_keys(report) == {"backup:UnreadableDump", "local_copy_stopped"}
    row = _run(conn, report.run_id)
    assert (row["backup"], row["alerts"]) == (
        None, ["backup:UnreadableDump", "local_copy_stopped"])
    assert _query(conn, "SELECT * FROM run_sources") == []
    after = _queue(conn, "bdns")["2026-11-05"]
    assert (after["state"], after["attempts"]) == ("in_progress", before["attempts"])
    assert source.requests == [] and boe.requests == []
    assert list((tmp_path / run_backups.BACKUP_DIRECTORY).iterdir()) == []
    text = (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")
    assert "backup:UnreadableDump" in text
    assert key not in text + capsys.readouterr().out


def test_an_up_to_date_run_publishes_the_dump_and_rebuilds_the_copy(
    conn, run_command, copy, migrated_template, container_dsn, tools, tmp_path
):
    """The dump carries its own run's row, the local copy becomes it and each destination leaves its
    row. The backup is whole and keeps privileges; the demo dump has no `chunk` data and none."""
    factory = _seed_up_to_date(conn)
    copy_dsn, base = copy
    _serve_an_earlier_copy(container_dsn, migrated_template, base)
    conn.execute("CREATE TABLE chunk (id int PRIMARY KEY)")
    conn.execute("INSERT INTO chunk VALUES (1)")
    conn.execute("GRANT SELECT ON work_queue TO PUBLIC")
    conn.commit()

    with captured() as events:
        report = run_command(factory, copy=copy)

    assert (report.result, report.exit_code, report.published) == ("up_to_date", 0, True)
    published_dump = tmp_path / run_backups.DUMP_FILE
    dumps.run_check(published_dump, tools=tools)
    content = published_dump.read_bytes()
    expected = {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}
    assert _publications(conn, report.run_id) == {
        destination: {"destination": destination, **expected} for destination in ("dump", "local_copy")
    }
    assert _databases(container_dsn, base) == {base: True}
    assert _runs_in(container_dsn, base) == [report.run_id]
    assert _rows(container_dsn, base) == [
        (f["source"], f["day_window"]) for f in _whole_queue(conn)
    ]
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        pipeline.ALERT_FILE, run_backups.DUMP_FILE, run_backups.BACKUP_DIRECTORY,
    ]
    [step] = [e for e in events.named("pipeline.step") if e["step"] == "publish"]
    assert (step["local_copy"], step["byte_count"]) == (True, len(content))
    assert events.named("pipeline.end")[0]["published"] is True
    assert copy_dsn not in events.text
    dsn = database_dsn(container_dsn, conn.info.dbname)
    demo_listing = _list_databases(published_dump, dsn, tools)
    assert " ACL " not in demo_listing and "TABLE DATA public chunk" not in demo_listing
    [backup] = (tmp_path / run_backups.BACKUP_DIRECTORY).iterdir()
    backup_listing = _list_databases(backup, dsn, tools)
    assert " ACL " in backup_listing and "TABLE DATA public chunk" in backup_listing


def test_with_5434_stopped_only_the_dump_is_published(conn, run_command, tools, tmp_path, capsys):
    """Without a local copy the dump is published after being read whole, and the report says so."""
    factory = _seed_up_to_date(conn)

    with captured() as events:
        report = run_command(factory)

    assert (report.result, report.exit_code, report.published) == ("up_to_date", 0, True)
    assert set(_publications(conn, report.run_id)) == {"dump"}
    assert run_backups.NO_LOCAL_COPY_LINE in capsys.readouterr().out.splitlines()
    dumps.run_check(tmp_path / run_backups.DUMP_FILE, tools=tools)
    [step] = [e for e in events.named("pipeline.step") if e["step"] == "publish"]
    assert step["local_copy"] is False


def test_a_stopped_copy_warns_once_per_stop(conn, run_command, tmp_path, capsys):
    """`local_copy_stopped` is new only when the previous run did not have it, so a stop warns once.
    Exit code and result do not change because of it."""
    alert_file = tmp_path / pipeline.ALERT_FILE
    key = "local_copy_stopped"

    first = run_command(_seed_up_to_date(conn))

    assert (first.result, first.exit_code, first.published) == ("up_to_date", 0, True)
    assert pipeline.Alert(key, new=True) in first.alerts
    assert key in _run(conn, first.run_id)["alerts"]
    assert key in alert_file.read_text(encoding="utf-8")
    assert run_backups.NO_LOCAL_COPY_LINE in capsys.readouterr().out.splitlines()

    second = run_command(_seed_up_to_date(conn))

    assert (second.result, second.exit_code) == ("up_to_date", 0)
    assert pipeline.Alert(key, new=False) in second.alerts
    assert key in _run(conn, second.run_id)["alerts"]
    assert alert_file.read_text(encoding="utf-8") == ""
    assert run_backups.NO_LOCAL_COPY_LINE in capsys.readouterr().out.splitlines()


def test_a_copy_that_returns_stops_warning_about_its_stop(
    conn, run_command, copy, migrated_template, container_dsn, tmp_path
):
    key = "local_copy_stopped"
    _serve_an_earlier_copy(container_dsn, migrated_template, copy[1])

    stopped = run_command(_seed_up_to_date(conn))
    back_again = run_command(_seed_up_to_date(conn), copy=copy)
    stopped_again = run_command(_seed_up_to_date(conn))

    assert pipeline.Alert(key, new=True) in stopped.alerts
    assert key not in {a.key for a in back_again.alerts}
    assert key not in _run(conn, back_again.run_id)["alerts"]
    assert (back_again.result, back_again.exit_code, back_again.published) == ("up_to_date", 0, True)
    assert pipeline.Alert(key, new=True) in stopped_again.alerts
    assert key in (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")


def test_a_stopped_copy_warns_even_if_the_backup_fails(
    conn, run_command, tools, container_id, tmp_path
):
    """The repair step goes before the backup, so a run that ends there warns about the copy too."""
    report = run_command(Factory(FakeSource(), FakeBoe(), row_limit=0),
                         tools_=_with_bad_password(tools, container_id, "another-password"))

    assert report.result == "failed"
    assert pipeline.Alert("local_copy_stopped", new=True) in report.alerts
    assert "local_copy_stopped" in _run(conn, report.run_id)["alerts"]
    assert "local_copy_stopped" in (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")


def test_a_failing_copy_does_not_touch_the_published_dump(
    conn, run_command, copy, migrated_template, container_dsn, monkeypatch, tmp_path
):
    """The local copy fails its comparison: the dump stays, `<base>` keeps serving and the failure
    is a new warning with exit code 1, although the run is `up_to_date`."""
    factory = _seed_up_to_date(conn)
    _, base = copy
    _serve_an_earlier_copy(container_dsn, migrated_template, base)
    published_dump = _yesterdays_dump(tmp_path)

    def different(source_conn, new_conn, directory):
        raise dumps.DifferentCopy("runs: 1 in the source and 0 in the copy")

    monkeypatch.setattr(dumps, "check_copy", different)

    report = run_command(factory, copy=copy)

    key = "publish:local_copy:DifferentCopy"
    assert (report.result, report.exit_code, report.published) == ("up_to_date", 1, False)
    assert published_dump.read_bytes() == YESTERDAYS_DUMP
    assert not (tmp_path / run_backups.NEW_DUMP_FILE).exists()
    assert pipeline.Alert(key, new=True) in report.alerts
    assert key in (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")
    assert key not in _run(conn, report.run_id)["alerts"]
    assert _publications(conn, report.run_id) == {}
    assert _rows(container_dsn, base) == OLD_ONES
    assert _databases(container_dsn, base)[base] is True


def test_an_old_one_not_deleted_does_not_undo_the_publication(
    conn, run_command, copy, migrated_template, container_dsn, monkeypatch, tmp_path, capsys
):
    """The copy already serves when dropping `<base>_old` fails: the dump is published all the same,
    the report says so without a publication warning and `repair` drops it next time."""
    factory = _seed_up_to_date(conn)
    _, base = copy
    _serve_an_earlier_copy(container_dsn, migrated_template, base)
    published_dump = _yesterdays_dump(tmp_path)
    real = dumps._execute
    drop_the_old = dumps._delete(f"{base}_old").as_string()

    def without_deleting_the_old_one(admin, statement):
        if statement.as_string(admin) == drop_the_old:
            raise psycopg.errors.ObjectInUse("injected failure dropping the old one")
        real(admin, statement)

    monkeypatch.setattr(dumps, "_execute", without_deleting_the_old_one)

    with captured() as events:
        report = run_command(factory, copy=copy)

    assert (report.result, report.exit_code, report.published) == ("up_to_date", 0, True)
    assert not {a.key for a in report.alerts if a.key.startswith("publish:")}
    assert published_dump.read_bytes() != YESTERDAYS_DUMP
    assert set(_publications(conn, report.run_id)) == {"dump", "local_copy"}
    assert not (tmp_path / run_backups.NEW_DUMP_FILE).exists()
    [step] = [e for e in events.named("pipeline.step") if e["step"] == "publish"]
    assert step["local_copy"] is True
    assert run_backups.OLD_NOT_DELETED_LINE in capsys.readouterr().out.splitlines()
    assert _rows(container_dsn, base) == [(f["source"], f["day_window"]) for f in _whole_queue(conn)]
    assert set(_databases(container_dsn, base)) == {base, f"{base}_old"}
    monkeypatch.setattr(dumps, "_execute", real)
    dumps.repair(container_dsn, base=base)
    assert _databases(container_dsn, base) == {base: True}


def test_a_failing_local_copy_row_does_not_leave_the_dump_behind(
    conn, run_command, copy, migrated_template, container_dsn, monkeypatch, tmp_path
):
    """With the copy already swapped, a failing `local_copy` row is a new warning and the
    publication goes on, so that the dump is what 5434 serves."""
    factory = _seed_up_to_date(conn)
    _, base = copy
    _serve_an_earlier_copy(container_dsn, migrated_template, base)
    published_dump = _yesterdays_dump(tmp_path)
    real = runs.record_publication

    def without_copy_row(conn_, *, destination, **fields):
        if destination == runs.LOCAL_COPY_DESTINATION:
            raise psycopg.errors.CheckViolation("copy-row-marker-91")
        real(conn_, destination=destination, **fields)

    monkeypatch.setattr(runs, "record_publication", without_copy_row)

    with captured() as events:
        report = run_command(factory, copy=copy)

    key = "publish:local_copy:CheckViolation"
    assert (report.result, report.exit_code, report.published) == ("up_to_date", 1, True)
    assert pipeline.Alert(key, new=True) in report.alerts
    assert published_dump.read_bytes() != YESTERDAYS_DUMP
    assert set(_publications(conn, report.run_id)) == {"dump"}
    assert not (tmp_path / run_backups.NEW_DUMP_FILE).exists()
    [step] = [e for e in events.named("pipeline.step") if e["step"] == "publish"]
    assert step["local_copy"] is True
    assert events.named("pipeline.end")[0]["published"] is True
    text = (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")
    assert key in text and "copy-row-marker-91" not in text + events.text
    assert _rows(container_dsn, base) == [(f["source"], f["day_window"]) for f in _whole_queue(conn)]


def test_a_failing_dump_rename_leaves_the_previous_dump(
    conn, run_command, copy, migrated_template, container_dsn, monkeypatch, tmp_path
):
    """The copy already serves when `os.replace` over the dump fails: the earlier dump stays, the
    new file is deleted and only the local copy leaves its row."""
    factory = _seed_up_to_date(conn)
    _, base = copy
    _serve_an_earlier_copy(container_dsn, migrated_template, base)
    published_dump = _yesterdays_dump(tmp_path)
    real = os.replace

    def unpublished(origin, destination):
        if Path(destination).name == run_backups.DUMP_FILE:
            raise OSError("injected failure renaming")
        real(origin, destination)

    monkeypatch.setattr(os, "replace", unpublished)

    with captured() as events:
        report = run_command(factory, copy=copy)

    assert (report.result, report.exit_code, report.published) == ("up_to_date", 1, False)
    assert pipeline.Alert("publish:dump:OSError", new=True) in report.alerts
    assert published_dump.read_bytes() == YESTERDAYS_DUMP
    assert not (tmp_path / run_backups.NEW_DUMP_FILE).exists()
    assert set(_publications(conn, report.run_id)) == {"local_copy"}
    [step] = [e for e in events.named("pipeline.step") if e["step"] == "publish"]
    assert step["local_copy"] is True
    assert events.named("pipeline.end")[0]["published"] is False
    assert _rows(container_dsn, base) == [(f["source"], f["day_window"]) for f in _whole_queue(conn)]


def test_a_run_that_does_not_publish_repairs_the_copy(
    conn, run_command, copy, migrated_template, container_dsn, tools, container_id, capsys
):
    """A swap stopped between its two renames left no `<base>`. A run that fails at its backup, and
    does not publish, brings it back all the same."""
    _, base = copy
    _serve_an_earlier_copy(container_dsn, migrated_template, base)
    _close_connections(container_dsn, base)
    _rename(container_dsn, base, f"{base}_old")

    with captured() as events:
        report = run_command(Factory(FakeSource(), FakeBoe(), row_limit=0), copy=copy,
                             tools_=_with_bad_password(tools, container_id, "another-password"))

    assert (report.result, report.published) == ("failed", False)
    assert _databases(container_dsn, base) == {base: True}
    assert _rows(container_dsn, base) == OLD_ONES
    lines = capsys.readouterr().out.splitlines()
    assert f"local copy repaired: {base}_old is called {base} again" in lines
    assert f"local copy repaired: {base} accepts connections again" in lines
    [step] = [e for e in events.named("pipeline.step") if e["step"] == "repair"]
    assert step["undone"] == 2


def test_a_failure_while_repairing_warns_and_the_run_goes_on(
    conn, run_command, copy, migrated_template, container_dsn, monkeypatch, tmp_path
):
    """The work on 5433 does not depend on the local copy. Only the repair at the start fails, not
    the one `restore_alongside` repeats."""
    factory = _seed_up_to_date(conn)
    _serve_an_earlier_copy(container_dsn, migrated_template, copy[1])
    real = dumps.repair
    calls: list[str] = []

    def first_broken(admin_dsn, *, base="boe"):
        calls.append(base)
        if len(calls) == 1:
            raise RuntimeError("repair-marker")
        return real(admin_dsn, base=base)

    monkeypatch.setattr(dumps, "repair", first_broken)

    with captured() as events:
        report = run_command(factory, copy=copy)

    [step] = [e for e in events.named("pipeline.step") if e["step"] == "repair"]
    assert step["undone"] is None
    assert (report.result, report.exit_code) == ("up_to_date", 1)
    assert pipeline.Alert("repair:RuntimeError", new=True) in report.alerts
    assert "repair:RuntimeError" in _run(conn, report.run_id)["alerts"]
    text = (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")
    assert "repair:RuntimeError" in text and "repair-marker" not in text
    assert _all_done(conn, "boe", "2026-11-10", "2026-11-12")
    assert _source(conn, report.run_id, "bdns")["projection_finished"] is True
    assert report.published is True
    assert len(calls) == 2


def _copy_with_bad_password(container_dsn: str, key: str) -> str:
    """The DSN of the local copy with a password the server refuses: something listens on its port
    and the connection fails."""
    return make_conninfo(database_dsn(container_dsn, "postgres"), password=key)


def test_a_copy_rejecting_the_password_does_not_publish_and_warns(
    conn, run_command, copy, container_dsn, tmp_path, capsys
):
    """A 5434 that answers and refuses the password is not a stopped copy: repair and publication
    fail, the earlier dump stays and the warnings are new."""
    factory = _seed_up_to_date(conn)
    key = "bad-password-5434"
    published_dump = _yesterdays_dump(tmp_path)

    report = run_command(factory, copy=(_copy_with_bad_password(container_dsn, key), copy[1]))

    assert (report.result, report.exit_code, report.published) == ("up_to_date", 1, False)
    assert pipeline.Alert("publish:local_copy:OperationalError", new=True) in report.alerts
    assert pipeline.Alert("repair:OperationalError", new=True) in report.alerts
    assert "repair:OperationalError" in _run(conn, report.run_id)["alerts"]
    assert published_dump.read_bytes() == YESTERDAYS_DUMP
    assert not (tmp_path / run_backups.NEW_DUMP_FILE).exists()
    text = (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")
    output = capsys.readouterr().out
    assert "publish:local_copy:OperationalError" in text
    assert "repair:OperationalError" in text
    assert run_backups.NO_LOCAL_COPY_LINE not in output.splitlines()
    assert key not in text + output


def test_a_copy_with_a_missing_host_does_not_publish_and_warns(conn, run_command, tmp_path):
    """A mistyped host (here under the reserved `.invalid`) is not a stopped 5434."""
    factory = _seed_up_to_date(conn)
    published_dump = _yesterdays_dump(tmp_path)

    report = run_command(factory, copy=("postgresql://nobody@local-copy.invalid:5434/postgres", "boe"))

    assert (report.result, report.exit_code, report.published) == ("up_to_date", 1, False)
    assert pipeline.Alert("publish:local_copy:gaierror", new=True) in report.alerts
    assert pipeline.Alert("repair:gaierror", new=True) in report.alerts
    assert published_dump.read_bytes() == YESTERDAYS_DUMP
    text = (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")
    assert "publish:local_copy:gaierror" in text


def test_a_socket_copy_is_not_probed_and_its_failure_warns(conn, run_command, tmp_path):
    """A copy DSN without a TCP host is not probed: it does not count as stopped, and failing to
    connect is a failure of the repair and the publication."""
    factory = _seed_up_to_date(conn)

    report = run_command(factory, copy=("host=/does/not/exist dbname=postgres user=nobody", "boe"))

    assert (report.result, report.exit_code, report.published) == ("up_to_date", 1, False)
    assert {"repair:OperationalError", "publish:local_copy:OperationalError"} <= {
        a.key for a in report.alerts if a.new
    }


def test_a_malformed_copy_dsn_is_a_demo_failure(conn, run_command, tmp_path, capsys):
    """An unreadable `BOE_PIPELINE_COPY_DSN` is not a stopped 5434, and the run goes on."""
    factory = _seed_up_to_date(conn)
    broken = "this is not a dsn"

    report = run_command(factory, copy=(broken, "boe"))

    assert (report.result, report.exit_code, report.published) == ("up_to_date", 1, False)
    assert {"repair:ProgrammingError", "publish:local_copy:ProgrammingError"} <= {
        a.key for a in report.alerts if a.new
    }
    assert not (tmp_path / run_backups.DUMP_FILE).exists()
    assert broken not in capsys.readouterr().out
    assert broken not in (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")


def test_a_failure_writing_the_dump_row_says_it_is_already_published(
    conn, run_command, monkeypatch, tmp_path
):
    """The dump was renamed before its row failed: it is published, and the warning says the row is
    missing without the psycopg message."""
    factory = _seed_up_to_date(conn)
    real = runs.record_publication

    def without_dump_row(conn_, *, destination, **fields):
        if destination == runs.DUMP_DESTINATION:
            raise psycopg.errors.CheckViolation("row-marker-77")
        real(conn_, destination=destination, **fields)

    monkeypatch.setattr(runs, "record_publication", without_dump_row)

    with captured() as events:
        report = run_command(factory)

    assert (report.result, report.exit_code, report.published) == ("up_to_date", 1, True)
    assert (tmp_path / run_backups.DUMP_FILE).exists()
    assert pipeline.Alert("publish:dump:CheckViolation", new=True) in report.alerts
    text = (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")
    assert "publish:dump:CheckViolation" in text and "row-marker-77" not in text
    assert events.named("pipeline.end")[0]["published"] is True
    assert "row-marker-77" not in events.text


def test_rotation_runs_after_the_new_copy(conn, run_command, tmp_path):
    """Seven backups stay, the run's one among them."""
    copies = tmp_path / run_backups.BACKUP_DIRECTORY
    copies.mkdir()
    older = [copies / f"boe-5433-2020010{day}T030000Z.dump" for day in range(1, 9)]
    for old in older:
        old.write_bytes(b"an old backup")

    with captured() as events:
        report = run_command(Factory(FakeSource(), FakeBoe()))

    own = _run(conn, report.run_id)["backup"]
    assert re.fullmatch(r"boe-5433-\d{8}T\d{6}Z\.dump", own)
    [step] = [e for e in events.named("pipeline.step") if e["step"] == "copy"]
    assert step["byte_count"] == (copies / own).stat().st_size
    assert sorted(path.name for path in copies.iterdir()) == sorted(
        [old.name for old in older[2:]] + [own]
    )


def test_rotation_keeps_the_freshly_written_copy_with_a_slow_clock(conn, run_command, tmp_path):
    """The backup name carries the clock of 5433: behind seven earlier ones the new one sorts first
    and must not be deleted for it."""
    copies = tmp_path / run_backups.BACKUP_DIRECTORY
    copies.mkdir()
    ahead = [copies / f"boe-5433-2099010{day}T030000Z.dump" for day in range(1, 8)]
    for path in ahead:
        path.write_bytes(b"a backup with a fast clock")

    report = run_command(Factory(FakeSource(), FakeBoe()))

    own = _run(conn, report.run_id)["backup"]
    assert sorted(path.name for path in copies.iterdir()) == sorted(
        [path.name for path in ahead[1:]] + [own]
    )


def test_a_partial_copy_left_by_a_dead_run_is_deleted(conn, run_command, tmp_path):
    """A partial backup carries the instant of the run that died, so nothing overwrites it: the next
    backup deletes it and leaves what is not its own."""
    copies = tmp_path / run_backups.BACKUP_DIRECTORY
    copies.mkdir()
    partial = copies / f"boe-5433-20261112T030000Z.dump{dumps.PARTIAL_SUFFIX}"
    partial.write_bytes(b"leftover of a dead run")
    by_hand = copies / f"boe-5433-before-x.dump{dumps.PARTIAL_SUFFIX}"
    by_hand.write_bytes(b"by hand")

    report = run_command(Factory(FakeSource(), FakeBoe()))

    own = _run(conn, report.run_id)["backup"]
    assert sorted(path.name for path in copies.iterdir()) == sorted([own, by_hand.name])


def test_repaginated_days_counts_the_bdns_windows(conn, run_command):
    """BDNS `repaginated_days` are the windows of its L0 the run touched, not BOE's. A BDNS day
    without grants stores no page."""
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-01", "2026-11-09")
    source = FakeSource({
        "2026-11-05": _organisations("2026-11-05", 0, 5),
        "2026-11-12": _organisations("2026-11-12", 5, 5),
    })

    report = run_command(Factory(source, _quiet_boe("2026-11-10", "2026-11-12")))

    started = _run(conn, report.run_id)["started_at"]
    bdns_touched = redacted_pages.touched_windows(conn, since=started)
    boe_touched = verbatim_documents.touched_windows(conn, since=started)
    conn.rollback()
    assert bdns_touched == ["2026-11-05", "2026-11-12"]
    assert boe_touched == _iso_days("2026-11-10", "2026-11-12")
    assert _source(conn, report.run_id, "bdns")["repaginated_days"] == len(bdns_touched)
    assert _source(conn, report.run_id, "boe")["repaginated_days"] is None


# --- alert.txt -------------------------------------------------------------


def test_an_up_to_date_run_leaves_the_alert_empty_and_exits_0(conn, run_command, tmp_path):
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-01", "2026-11-09")
    alert_file = tmp_path / pipeline.ALERT_FILE
    # The first run warns about the stopped local copy; the second does not, and is up to date.
    run_command(Factory(FakeSource(), _quiet_boe("2026-11-10", "2026-11-12")))
    alert_file.write_text("yesterday's alert", encoding="utf-8")

    report = run_command(Factory(FakeSource(), _quiet_boe("2026-11-10", "2026-11-12")))

    assert (report.result, report.exit_code) == ("up_to_date", 0)
    assert alert_file.read_text(encoding="utf-8") == ""


def test_an_incomplete_run_writes_the_alert(conn, run_command, tmp_path):
    _seed_queue(conn, "bdns", "2026-11-01", "2026-11-09")
    _seed_queue(conn, "boe", "2026-11-01", "2026-11-09")
    source = FakeSource(alter=_block_the_probe(2))

    report = run_command(Factory(source, _quiet_boe("2026-11-10", "2026-11-12")))

    text = (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")
    assert (report.result, report.exit_code) == ("incomplete", 1)
    assert text.startswith(f"boe-agent: run {report.run_id} incomplete")
    assert len(text) <= 400


def test_the_report_ends_with_warnings_and_unprojected_days(conn, run_command, capsys):
    _seed_queue(conn, "bdns", "2026-11-09", "2026-11-09")
    source = FakeSource({"2026-11-12": records(_d("2026-11-12"), 3)})

    report = run_command(Factory(source, FakeBoe()))

    lines = capsys.readouterr().out.splitlines()
    new_entries = sum(1 for a in report.alerts if a.new)
    header = lines.index(f"alerts ({len(report.alerts)}, {new_entries} new):")
    assert "  * new: unprojected:bdns:2026-11-12" in lines[header + 1:]
    assert lines[-1] == "unprojected: bdns 2026-11-12: ExcessiveQuarantine"


# --- The entry point -------------------------------------------------------


@pytest.mark.parametrize(
    "missing",
    ["BOE_AGENT_DSN", pipeline.IMAGE_VARIABLE, pipeline.DATA_VARIABLE, pipeline.COPY_VARIABLE],
)
def test_main_without_variables_exits_2_without_connecting(missing, monkeypatch, tmp_path, capsys):
    """Any of the four variables missing is the refusal with exit code 2, before connecting."""
    monkeypatch.setenv("BOE_AGENT_DSN", "postgresql://nobody@127.0.0.1:1/nothing")
    monkeypatch.setenv(pipeline.IMAGE_VARIABLE, "abc1234")
    monkeypatch.setenv(pipeline.DATA_VARIABLE, str(tmp_path))
    monkeypatch.setenv(pipeline.COPY_VARIABLE, STOPPED_COPY_DSN)
    monkeypatch.delenv(missing)
    monkeypatch.setattr(pipeline, "connect_db", does_not_open("must not connect"))
    monkeypatch.setattr(sys, "argv", ["pipeline"])

    with pytest.raises(SystemExit) as exit_info:
        pipeline._main()

    assert exit_info.value.code == 2
    assert missing in capsys.readouterr().err


def test_main_with_the_lock_taken_exits_3(db_connection, container_dsn, monkeypatch, tmp_path):
    """Another session holds the run lock: `RunInProgress` reaches `event_log.run_command`, which
    exits with 3 without the run touching the database."""
    lock.take(db_connection)
    monkeypatch.setenv("BOE_AGENT_DSN", database_dsn(container_dsn, db_connection.info.dbname))
    monkeypatch.setenv(pipeline.IMAGE_VARIABLE, "abc1234")
    monkeypatch.setenv(pipeline.DATA_VARIABLE, str(tmp_path))
    monkeypatch.setenv(pipeline.COPY_VARIABLE, STOPPED_COPY_DSN)
    monkeypatch.setattr(sys, "argv", ["pipeline"])
    monkeypatch.setattr(event_log.signal, "signal", lambda *a: None)
    monkeypatch.setattr(pipeline, "run_command", lambda *a, **k: pytest.fail("ran without the lock"))

    # `run_command` configures logging to stderr: here `captured` does it.
    with captured() as events, monkeypatch.context() as patch_it:
        patch_it.setattr(event_log, "configure", lambda component: "test-run")
        with pytest.raises(SystemExit) as exit_info:
            event_log.run_command("pipeline", pipeline._main, usage=None, arguments=[])

    assert exit_info.value.code == event_log.EXIT_RUN_IN_PROGRESS
    assert events.named("command.end")[0]["exit_code"] == event_log.EXIT_RUN_IN_PROGRESS


def test_main_when_the_run_blows_up_leaves_the_alert_with_the_class(
    db_connection, container_dsn, monkeypatch, tmp_path
):
    """What is not a step ends the run. The alert file says so all the same, with the class and
    without the message, so that the wrapper does not post yesterday's alert."""
    monkeypatch.setenv("BOE_AGENT_DSN", database_dsn(container_dsn, db_connection.info.dbname))
    monkeypatch.setenv(pipeline.IMAGE_VARIABLE, "abc1234")
    monkeypatch.setenv(pipeline.DATA_VARIABLE, str(tmp_path))
    monkeypatch.setenv(pipeline.COPY_VARIABLE, STOPPED_COPY_DSN)
    monkeypatch.setattr(sys, "argv", ["pipeline"])
    (tmp_path / pipeline.ALERT_FILE).write_text("", encoding="utf-8")

    def fail(*args, **kwargs):
        raise psycopg.errors.CheckViolation("secret-marker-456")

    monkeypatch.setattr(pipeline, "run_command", fail)

    with pytest.raises(psycopg.errors.CheckViolation):
        pipeline._main()

    text = (tmp_path / pipeline.ALERT_FILE).read_text(encoding="utf-8")
    assert text.startswith("boe-agent: a run did not finish")
    assert "CheckViolation" in text
    assert "secret-marker-456" not in text


def test_main_with_an_argument_shows_usage_and_exits_2(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["pipeline", "2026-11-01"])
    monkeypatch.setattr(pipeline, "connect_db", does_not_open("must not connect"))

    with pytest.raises(SystemExit) as exit_info:
        pipeline._main()

    assert exit_info.value.code == 2
    assert "usage:" in capsys.readouterr().err


def test_sunday_of():
    assert pipeline.sunday_of(_d("2026-11-15")) == _d("2026-11-15")
    assert pipeline.sunday_of(_d("2026-11-16")) == _d("2026-11-15")
    assert pipeline.sunday_of(_d("2026-11-14")) == _d("2026-11-08")


def test_configuration_rejects_a_missing_data_directory(tmp_path):
    environment = {
        "BOE_AGENT_DSN": "postgresql://x:password-of-5433@127.0.0.1:1/x",
        pipeline.IMAGE_VARIABLE: "abc1234",
        pipeline.DATA_VARIABLE: str(tmp_path / "does_not_exist"),
        pipeline.COPY_VARIABLE: "postgresql://y:password-of-5434@127.0.0.1:2/postgres",
    }
    with pytest.raises(pipeline.IncompleteSettings, match=pipeline.DATA_VARIABLE):
        pipeline.settings(environment)
    environment[pipeline.DATA_VARIABLE] = str(tmp_path)
    config = pipeline.settings(environment)
    assert (config.image, config.data, config.machine) == ("abc1234", tmp_path, runs.MAC_MACHINE)
    # Each DSN comes out with the session timeouts (`test_pipeline_configuration.py`).
    for resolved, original in (
        (config.dsn, "postgresql://x:password-of-5433@127.0.0.1:1/x"),
        (config.copy_dsn, "postgresql://y:password-of-5434@127.0.0.1:2/postgres"),
    ):
        assert conninfo_to_dict(resolved) == conninfo_to_dict(make_conninfo(
            original,
            connect_timeout=pipeline.CONNECT_TIMEOUT,
            options=(
                f"-c lock_timeout={pipeline.LOCK_TIMEOUT} "
                f"-c client_connection_check_interval={pipeline.CHECK_INTERVAL}"
            ),
        ))
    assert "password-of-5433" not in repr(config) and "password-of-5434" not in repr(config)
    with pytest.raises(pipeline.IncompleteSettings, match="BOE_AGENT_DSN"):
        pipeline.settings({**environment, "BOE_AGENT_DSN": "  "})


def test_a_run_connection_starts_with_its_timeouts_and_without_jit(container_dsn, tmp_path):
    # `connect_db` opens the DSN `settings` returns, as every session of the run does: the `options`
    # of both reach the server together.
    config = pipeline.settings({
        "BOE_AGENT_DSN": container_dsn,
        pipeline.IMAGE_VARIABLE: "abc1234",
        pipeline.DATA_VARIABLE: str(tmp_path),
        pipeline.COPY_VARIABLE: container_dsn,
    })

    for dsn in (config.dsn, config.copy_dsn):
        conn = connect_db(dsn)
        try:
            assert conn.execute("SHOW lock_timeout").fetchone() == ("5min",)
            assert conn.execute("SHOW client_connection_check_interval").fetchone() == ("10s",)
            assert conn.execute("SHOW jit").fetchone() == ("off",)
        finally:
            conn.close()


def test_report_output():
    assert pipeline.Report(1, "up_to_date", ()).exit_code == 0
    assert pipeline.Report(1, "up_to_date", (), demo_failure=True).exit_code == 1
    assert pipeline.Report(None, "refused", ()).exit_code == 2
    for result in ("incomplete", "failed", "hard_stop"):
        assert pipeline.Report(1, result, ()).exit_code == 1
