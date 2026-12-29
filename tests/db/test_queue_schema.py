"""The schema of `work_queue`: each CHECK trips under its name, the primary key refuses a day
queued twice, and `in_progress` holds if and only if `claimed_at` is set.

A positive control comes first, or the rejections would pass because nothing gets in. The
constraints classified here are compared with `pg_constraint`, so an added one cannot go unnoticed.
The INSERTs are raw: the database must refuse, whatever the module remembers to check.
"""

from __future__ import annotations

import psycopg
import pytest


pytestmark = pytest.mark.db

TABLE_NAME = "work_queue"

#: (column, type, nullable), in the table's order.
COLUMNS = [
    ("source", "text", "NO"),
    ("day_window", "text", "NO"),
    ("state", "text", "NO"),
    ("attempts", "integer", "NO"),
    ("last_error", "text", "YES"),
    ("available_at", "timestamp with time zone", "NO"),
    ("claimed_at", "timestamp with time zone", "YES"),
    ("updated_at", "timestamp with time zone", "NO"),
]

#: The six CHECKs, each tripped alone by a test below.
CHECKS = {
    "work_queue_source_in_closed_set",
    "work_queue_state_in_closed_set",
    "work_queue_window_is_iso",
    "work_queue_attempts_not_negative",
    "work_queue_error_not_empty",
    "work_queue_in_progress_has_claimed_at",
}

#: The closed set, not one more.
STATUSES = ("pending", "in_progress", "done", "failed", "dead_letter")


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _row(conn, **changes):
    """A raw INSERT of a pending BDNS day, with `changes` on top.

    Pending with no `claimed_at` cannot break the claim rule, so each rejection breaks one
    constraint and that one is named (PostgreSQL checks them in name order)."""
    row = {
        "source": "bdns",
        "day_window": "2025-01-15",
        "state": "pending",
        "attempts": 0,
        "last_error": None,
        "claimed_at": None,
    }
    row.update(changes)
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO {TABLE_NAME}"
            " (source, day_window, state, attempts, last_error, claimed_at)"
            " VALUES (%(source)s, %(day_window)s, %(state)s, %(attempts)s,"
            " %(last_error)s, %(claimed_at)s)",
            row,
        )


class TestTheColumns:
    def test_they_have_the_expected_order_and_nullability(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name, data_type, is_nullable"
                " FROM information_schema.columns WHERE table_name = %s"
                " ORDER BY ordinal_position",
                (TABLE_NAME,),
            )
            assert cur.fetchall() == COLUMNS
        # No `last_page`: resumption is derived from L0.

    def test_the_defaults_leave_a_pending_and_available_row(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO {TABLE_NAME} (source, day_window) VALUES ('boe', '2025-01-15')"
                " RETURNING state, attempts, last_error, claimed_at,"
                "           available_at <= now(), updated_at IS NOT NULL"
            )
            assert cur.fetchone() == ("pending", 0, None, None, True, True)

    def test_the_claimable_index_is_partial(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT indexdef FROM pg_indexes"
                " WHERE tablename = %s AND indexname = 'work_queue_claimable_idx'",
                (TABLE_NAME,),
            )
            (definition,) = cur.fetchone()
        assert "(source, available_at)" in definition
        # The three states `claim` can take; `done` and `dead_letter` stay out of the index.
        for state in ("pending", "failed", "in_progress"):
            assert f"'{state}'" in definition, definition
        for state in ("done", "dead_letter"):
            assert f"'{state}'" not in definition, definition


class TestPositiveControl:
    """The default row of `_row` gets in for both sources on the same day: the key is
    `(source, day_window)`."""

    def test_both_sources_get_in_on_the_same_day(self, conn):
        _row(conn, source="bdns")
        _row(conn, source="boe")


class TestEveryCheckTrips:
    @pytest.mark.parametrize(
        "changes, constraint_name",
        [
            # A third source needs a migration.
            ({"source": "bdns_convocatorias"},
             "work_queue_source_in_closed_set"),
            ({"source": "BDNS"}, "work_queue_source_in_closed_set"),
            # No sixth state.
            ({"state": "cancelled"}, "work_queue_state_in_closed_set"),
            ({"state": "failure"}, "work_queue_state_in_closed_set"),
            # The same ISO label as elsewhere.
            ({"day_window": "15/01/2025"}, "work_queue_window_is_iso"),
            ({"day_window": "2025-1-15"}, "work_queue_window_is_iso"),
            ({"day_window": "2025-01"}, "work_queue_window_is_iso"),
            ({"attempts": -1}, "work_queue_attempts_not_negative"),
            # An empty diagnosis says nothing.
            ({"state": "failed", "attempts": 1, "last_error": ""},
             "work_queue_error_not_empty"),
        ],
    )
    def test_the_named_constraint_is_the_one_that_trips(self, conn, changes, constraint_name):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, **changes)
        assert exc.value.diag.constraint_name == constraint_name


class TestInProgressIfAndOnlyIfClaimedAt:
    """`in_progress` if and only if `claimed_at`, both ways."""

    def test_a_claim_without_a_time_is_refused(self, conn):
        # With no time the lease would never expire.
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, state="in_progress", claimed_at=None)
        assert exc.value.diag.constraint_name == "work_queue_in_progress_has_claimed_at"

    @pytest.mark.parametrize("state", [e for e in STATUSES if e != "in_progress"])
    def test_a_time_without_a_claim_is_refused(self, conn, state):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, state=state, claimed_at="2026-09-23T10:00:00Z")
        assert exc.value.diag.constraint_name == "work_queue_in_progress_has_claimed_at"


class TestSameDayIsNotEnqueuedTwice:
    def test_the_primary_key_rejects_the_duplicate(self, conn):
        _row(conn)
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _row(conn, state="done")
        assert exc.value.diag.constraint_name == "work_queue_pkey"


class TestConstraintsAreClassified:
    def test_no_check_is_left_unclassified(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint c JOIN pg_class t"
                " ON t.oid = c.conrelid WHERE t.relname = %s AND c.contype = 'c'",
                (TABLE_NAME,),
            )
            assert {f[0] for f in cur.fetchall()} == CHECKS
