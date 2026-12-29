"""The run tables: insert only, with `CHECK`s closing their sets."""

from __future__ import annotations

import psycopg
import pytest
from psycopg import errors

pytestmark = pytest.mark.db

#: The SQL expression of each column of a valid run.
_BASE = {
    "machine": "'mac'",
    "image": "'abc1234'",
    "started_at": "now() - interval '1 minute'",
    "today": "current_date",
    "weekly": "false",
    "result": "'up_to_date'",
    "alerts": "'{}'",
    "tallies": "'{}'",
}


def _run(conn: psycopg.Connection, **changes: str) -> int:
    """Inserts a valid run, with `changes` overriding columns, and returns its `id`."""
    field_values = {**_BASE, **changes}
    columns = ", ".join(field_values)
    expressions = ", ".join(field_values.values())
    row = conn.execute(
        f"INSERT INTO runs ({columns}) VALUES ({expressions}) RETURNING id"
    ).fetchone()
    assert row is not None
    return row[0]


def _source(
    conn: psycopg.Connection, run_id: int, source: str, stop_reason: str | None = None
) -> None:
    conn.execute(
        "INSERT INTO run_sources (run_id, source, since, until, skipped, passes,"
        " requests, stop_reason, stopped_day, closed_days, completed_days, repaginated_days,"
        " hard_stop, projection_cutoff, projection_finished, unprojected)"
        " VALUES (%s, %s, '2026-11-01', '2026-11-03', NULL, 1, 10, %s, NULL, 3, 3, NULL, NULL,"
        " now(), true, '{2026-11-03}')",
        (run_id, source, stop_reason),
    )


def test_a_run_with_its_two_sources_and_a_publication_go_in(migrated_connection):
    conn = migrated_connection
    cid = _run(conn)
    _source(conn, cid, "bdns")
    _source(conn, cid, "boe")
    conn.execute(
        "INSERT INTO publications (run_id, destination, sha256, bytes)"
        " VALUES (%s, 'dump', 'x', 1)",
        (cid,),
    )
    tallies = [
        conn.execute(f"SELECT count(*) FROM {table_name}").fetchone()[0]
        for table_name in ("runs", "run_sources", "publications")
    ]
    assert tallies == [1, 2, 1]


def test_a_result_outside_the_five_is_refused(migrated_connection):
    with pytest.raises(errors.CheckViolation):
        _run(migrated_connection, result="'published'")


def test_finishing_before_starting_is_refused(migrated_connection):
    with pytest.raises(errors.CheckViolation):
        _run(migrated_connection, started_at="now() + interval '1 hour'")


def test_a_stop_outside_the_set_is_refused(migrated_connection):
    cid = _run(migrated_connection)
    with pytest.raises(errors.CheckViolation):
        _source(migrated_connection, cid, "bdns", stop_reason="limit")


def test_one_source_per_run(migrated_connection):
    cid = _run(migrated_connection)
    _source(migrated_connection, cid, "bdns")
    with pytest.raises(errors.UniqueViolation):
        _source(migrated_connection, cid, "bdns")


def test_an_empty_publication_is_refused(migrated_connection):
    cid = _run(migrated_connection)
    with pytest.raises(errors.CheckViolation):
        migrated_connection.execute(
            "INSERT INTO publications (run_id, destination, sha256, bytes)"
            " VALUES (%s, 'dump', 'x', 0)",
            (cid,),
        )


def test_an_unknown_machine_is_refused(migrated_connection):
    with pytest.raises(errors.CheckViolation):
        _run(migrated_connection, machine="'pc'")
