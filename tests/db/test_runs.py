"""`db/runs.py`: writing a run and reading what the next one needs. Rows are built with two
helpers whose defaults are an `up_to_date` run of today with both sources clean."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest
from psycopg import errors

from boe_agent.commands.run_sources_state import SOURCES
from boe_agent.db import runs
from boe_agent.db.connection import connect_db
from boe_agent.db.runs import Run, RunSource
from tests.support.connections import database_dsn

pytestmark = pytest.mark.db

TODAY = date(2026, 11, 13)
STARTED = datetime(2026, 11, 13, 4, 0, tzinfo=timezone.utc) - timedelta(days=1)


def _run(**changes) -> Run:
    base = Run(
        machine=runs.MAC_MACHINE,
        image="abc1234",
        started_at=STARTED,
        today=TODAY,
        weekly=False,
        result=runs.UP_TO_DATE,
        backup=None,
        alerts=(),
        tallies={},
    )
    return replace(base, **changes)


def _source(source: str, **changes) -> RunSource:
    base = RunSource(
        source=source,
        since="2026-11-01",
        until="2026-11-12",
        skipped=None,
        passes=1,
        requests=10,
        stop_reason=None,
        stopped_day=None,
        closed_days=12,
        completed_days=12,
        repaginated_days=None,
        hard_stop=None,
        projection_cutoff=None,
        projection_finished=True,
        unprojected=(),
    )
    return replace(base, **changes)


def _log(conn, run: Run, *sources: RunSource) -> int:
    return runs.register(conn, run, sources or (_source("bdns"), _source("boe")))


def test_recording_writes_a_run_and_its_sources_and_commits(migrated_connection, container_dsn):
    conn = migrated_connection
    new_id = _log(
        conn,
        _run(alerts=("dead_letter:bdns:2026-10-03",), tallies={"seconds": {"bdns": 3}}),
    )
    other = connect_db(database_dsn(container_dsn, conn.info.dbname))
    try:
        rows = other.execute("SELECT id, alerts, tallies FROM runs").fetchall()
        sources = other.execute("SELECT source FROM run_sources ORDER BY source").fetchall()
    finally:
        other.close()
    assert rows == [(new_id, ["dead_letter:bdns:2026-10-03"], {"seconds": {"bdns": 3}})]
    assert sources == [("bdns",), ("boe",)]


def test_if_a_source_does_not_go_in_no_row_remains(migrated_connection):
    conn = migrated_connection
    with pytest.raises(errors.CheckViolation):
        runs.register(conn, _run(), (_source("bdns"), _source("boe", stop_reason="limit")))
    assert conn.execute("SELECT count(*) FROM runs").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM run_sources").fetchone() == (0,)


def test_recording_requires_an_explicit_transaction(migrated_connection):
    migrated_connection.autocommit = True
    with pytest.raises(ValueError, match="autocommit"):
        _log(migrated_connection, _run())


def test_blocked_today_sees_todays_block_and_not_yesterdays(migrated_connection):
    conn = migrated_connection
    _log(
        conn, _run(today=date(2026, 11, 13)),
        _source("bdns", stop_reason=runs.STOP_BLOCK), _source("boe"),
    )
    _log(
        conn, _run(today=date(2026, 11, 12)),
        _source("bdns"), _source("boe", stop_reason=runs.STOP_BLOCK),
    )
    assert runs.blocked_today(conn, today=date(2026, 11, 13)) == frozenset({"bdns"})


def test_last_finished_projection_skips_the_unfinished_one(migrated_connection):
    conn = migrated_connection
    t1 = datetime(2026, 11, 10, 5, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 11, 11, 5, 0, tzinfo=timezone.utc)
    assert runs.last_finished_projection(conn, source="bdns") is None
    _log(conn, _run(), _source("bdns", projection_cutoff=t1, projection_finished=True))
    _log(conn, _run(), _source("bdns", projection_cutoff=t2, projection_finished=False))
    assert runs.last_finished_projection(conn, source="bdns") == t1
    assert runs.last_finished_projection(conn, source="boe") is None


def test_first_started_at_is_the_oldest_whatever_its_result(migrated_connection):
    conn = migrated_connection
    assert runs.first_started_at(conn) is None
    _log(conn, _run(started_at=STARTED))
    _log(conn, _run(started_at=STARTED - timedelta(hours=2),
                    result=runs.REJECTED))
    _log(conn, _run(started_at=STARTED + timedelta(hours=2)))
    assert runs.first_started_at(conn) == STARTED - timedelta(hours=2)


def test_unprojected_is_that_of_the_newest_row(migrated_connection):
    conn = migrated_connection
    _log(conn, _run(), _source("bdns", unprojected=("2026-11-01",)))
    _log(conn, _run(), _source("bdns", unprojected=()))
    assert runs.unprojected(conn, source="bdns") == ()
    assert runs.unprojected(conn, source="boe") == ()
    _log(conn, _run(), _source("bdns", unprojected=("2026-11-05", "2026-11-06")))
    assert runs.unprojected(conn, source="bdns") == ("2026-11-05", "2026-11-06")


def test_previous_alerts_skips_the_refused_ones(migrated_connection):
    conn = migrated_connection
    assert runs.previous_alerts(conn) == frozenset()
    _log(conn, _run(result=runs.INCOMPLETE, alerts=("dead_letter:bdns:2026-10-03",)))
    _log(conn, _run(result=runs.REJECTED, alerts=()), )
    assert runs.previous_alerts(conn) == frozenset({"dead_letter:bdns:2026-10-03"})


def test_previous_alerts_skips_a_run_without_sources(migrated_connection):
    """A run whose backup failed did not look at the sources, so its alerts do not erase the
    earlier ones."""
    conn = migrated_connection
    _log(conn, _run(result=runs.INCOMPLETE, alerts=("dead_letter:bdns:2026-10-03",)))
    runs.register(conn, _run(result=runs.FAILED, alerts=("backup:UnreadableDump",)), ())
    assert runs.previous_alerts(conn) == frozenset({"dead_letter:bdns:2026-10-03"})


def test_recording_a_publication_writes_and_commits(migrated_connection, container_dsn):
    conn = migrated_connection
    run_id = _log(conn, _run())
    checksum = "ab" * 32

    runs.record_publication(
        conn, run_id=run_id, destination=runs.DUMP_DESTINATION, sha256=checksum, byte_count=4096
    )

    other = connect_db(database_dsn(container_dsn, conn.info.dbname))
    try:
        rows = other.execute("SELECT run_id, destination, sha256, bytes FROM publications").fetchall()
    finally:
        other.close()
    assert rows == [(run_id, "dump", checksum, 4096)]


def test_recording_a_publication_that_fails_leaves_nothing_open(migrated_connection):
    conn = migrated_connection
    run_id = _log(conn, _run())
    with pytest.raises(errors.CheckViolation):
        runs.record_publication(
            conn, run_id=run_id, destination="aws", sha256="ab" * 32, byte_count=1
        )
    assert conn.execute("SELECT count(*) FROM publications").fetchone() == (0,)


def test_recent_stops_from_newest_to_oldest(migrated_connection):
    conn = migrated_connection
    for day in ("2026-11-01", None, "2026-11-03"):
        _log(conn, _run(), _source("bdns", stopped_day=day))
    assert runs.recent_stops(conn, source="bdns", n=2) == ["2026-11-03", None]
    assert runs.recent_stops(conn, source="boe", n=2) == []


def test_weekly_done_since_sunday(migrated_connection):
    conn = migrated_connection
    sunday = date(2026, 11, 15)
    assert runs.weekly_done_since(conn, sunday=sunday) is False
    _log(conn, _run(today=date(2026, 11, 14), weekly=True))
    assert runs.weekly_done_since(conn, sunday=sunday) is False
    _log(conn, _run(today=date(2026, 11, 15), weekly=True))
    assert runs.weekly_done_since(conn, sunday=sunday) is True


def test_the_constants_are_the_checks_of_the_run_tables(migrated_connection):
    def definition(constraint_name: str) -> str:
        row = migrated_connection.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = %s",
            (constraint_name,),
        ).fetchone()
        assert row is not None, constraint_name
        return row[0]

    def literals(text: str) -> set[str]:
        return set(re.findall(r"'([a-z_]+)'::text", text))

    assert literals(definition("runs_result_in_set")) == set(runs.RESULTS)
    stops = {
        runs.STOP_BLOCK, runs.STOP_CAP, runs.CONSECUTIVE_FAILURES_STOP,
    }
    assert literals(definition("run_sources_stop_in_set")) == stops
    assert runs.RESULTS == (
        runs.UP_TO_DATE, runs.INCOMPLETE, runs.FAILED,
        runs.HARD_STOP, runs.REJECTED,
    )
    assert literals(definition("run_sources_source_in_set")) == set(SOURCES)
    assert literals(definition("publications_destination_in_set")) == set(runs.DESTINATIONS)
    assert runs.DESTINATIONS == (runs.DUMP_DESTINATION, runs.LOCAL_COPY_DESTINATION)
    # The pipeline here writes `mac`; `aws` is also allowed.
    assert runs.MAC_MACHINE in literals(definition("runs_machine_in_set"))


# --- the readers of the web ----------------------------------------------------------


def test_last_run_without_table(db_connection):
    assert runs.last_run(db_connection) == runs.NoRuns(runs.NO_TABLE)
    assert runs.stamp(db_connection).run is None


def test_last_run_without_rows(migrated_connection):
    assert runs.last_run(migrated_connection) == runs.NoRuns(runs.EMPTY)


def test_last_run_is_the_highest_id_and_up_to_date_comes_from_the_newest_one(
    migrated_connection,
):
    conn = migrated_connection
    _log(conn, _run(today=date(2026, 11, 12)))
    _log(conn, _run(today=date(2026, 11, 13)))
    _log(conn, _run(today=date(2026, 11, 14), result=runs.INCOMPLETE))
    (finished_at,) = conn.execute(
        "SELECT finished_at FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    (now,) = conn.execute("SELECT now()").fetchone()
    last = runs.last_run(conn)
    assert last == runs.LastRun(
        finished_at=finished_at, result=runs.INCOMPLETE, up_to_date_until=date(2026, 11, 12),
        read_at=now)
    assert last.read_at != last.finished_at      # the clock of now, not the row's


def test_last_run_with_none_up_to_date(migrated_connection):
    _log(migrated_connection, _run(result=runs.INCOMPLETE))
    last = runs.last_run(migrated_connection)
    assert isinstance(last, runs.LastRun) and last.up_to_date_until is None


@contextmanager
def _role_with_columns(conn, name: str, columns: tuple[str, ...]) -> Iterator[None]:
    """A role with no login, `USAGE` on `public` and `SELECT` only on `columns` of `runs`, dropped
    on exit even if the test fails.

    It is committed first: a role belongs to the cluster, and rolled back with the test's
    transaction the drop in `finally` would fail and hide the error."""
    conn.execute(f"DROP ROLE IF EXISTS {name}")
    conn.execute(f"CREATE ROLE {name} NOLOGIN")
    conn.execute(f"GRANT USAGE ON SCHEMA public TO {name}")
    if columns:
        conn.execute(f"GRANT SELECT ({', '.join(columns)}) ON public.runs TO {name}")
    conn.commit()
    try:
        yield
    finally:
        conn.rollback()
        conn.execute(f"DROP OWNED BY {name}")
        conn.execute(f"DROP ROLE {name}")
        conn.commit()


@pytest.mark.parametrize("columns", (
    (),
    ("id",),
    # All but one: `bool_and` and not `bool_or`.
    runs.WEB_COLUMNS[:-1],
), ids=("none", "one", "all_but_one"))
def test_without_column_permission_it_does_not_raise(migrated_connection, columns):
    conn = migrated_connection
    _log(conn, _run())
    with _role_with_columns(conn, "runs_without_permission", columns):
        conn.execute("SET LOCAL ROLE runs_without_permission")
        assert runs.last_run(conn) == runs.NoRuns(runs.NO_PERMISSION)
        assert runs.stamp(conn).run is None


def test_with_the_grant_by_columns_the_role_reads(migrated_connection):
    conn = migrated_connection
    new_id = _log(conn, _run())
    with _role_with_columns(conn, "runs_with_permission", runs.WEB_COLUMNS):
        conn.execute("SET LOCAL ROLE runs_with_permission")
        assert runs.stamp(conn).run == new_id
        assert isinstance(runs.last_run(conn), runs.LastRun)


def test_stamp_follows_the_last_run(migrated_connection):
    before = runs.stamp(migrated_connection)
    assert before.run is None
    new_id = _log(migrated_connection, _run())
    after = runs.stamp(migrated_connection)
    assert after.run == new_id
    assert (after.startup, after.base) == (before.startup, before.base)


def test_stamp_tells_apart_two_databases_of_the_cluster(migrated_connection, container_dsn):
    other = connect_db(database_dsn(container_dsn, "postgres"))
    try:
        assert runs.stamp(other).base != runs.stamp(migrated_connection).base
        assert runs.stamp(other).startup == runs.stamp(migrated_connection).startup
    finally:
        other.close()
