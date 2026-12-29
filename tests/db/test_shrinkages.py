"""`db/shrinkages.py`: the anchor of a day's shrinkage (`projected_snapshots`) and what a person accepts
(`accepted_shrinkages`). All need Docker except the text guard at the end."""

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from psycopg import errors

from boe_agent.db import counts, shrinkages, redacted_pages
from boe_agent.db.shrinkages import AcceptedShrinkage, ProjectedSnapshot
from boe_agent.sources import bdns

DAY_WINDOW = "2026-09-04"
T1 = datetime(2026, 9, 4, 8, tzinfo=timezone.utc)
T2 = datetime(2026, 9, 5, 8, tzinfo=timezone.utc)


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _rows(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM projected_snapshots")
        (count,) = cur.fetchone()
    return count


@pytest.mark.db
def test_a_window_without_rows_has_no_snapshot(conn):
    assert shrinkages.last_projected_snapshot(conn, day_window=DAY_WINDOW) is None


@pytest.mark.db
def test_it_returns_the_newest_row_of_its_window(conn):
    shrinkages.record_projected_snapshot(conn, day_window=DAY_WINDOW, snapshot=ProjectedSnapshot(10, T1))
    shrinkages.record_projected_snapshot(conn, day_window=DAY_WINDOW, snapshot=ProjectedSnapshot(1, T2))
    shrinkages.record_projected_snapshot(
        conn, day_window="2026-09-05", snapshot=ProjectedSnapshot(7, T2)
    )
    conn.commit()

    assert shrinkages.last_projected_snapshot(conn, day_window=DAY_WINDOW) == ProjectedSnapshot(1, T2)


@pytest.mark.db
def test_the_same_snapshot_is_not_noted_twice(conn):
    assert shrinkages.record_projected_snapshot(
        conn, day_window=DAY_WINDOW, snapshot=ProjectedSnapshot(10, T1)
    )
    assert not shrinkages.record_projected_snapshot(
        conn, day_window=DAY_WINDOW, snapshot=ProjectedSnapshot(10, T1)
    )
    conn.commit()

    assert _rows(conn) == 1


@pytest.mark.db
def test_the_same_total_at_another_instant_is_noted(conn):
    """A new walk with the same total is another observation: the anchor says which one L1 read."""
    shrinkages.record_projected_snapshot(conn, day_window=DAY_WINDOW, snapshot=ProjectedSnapshot(10, T1))
    assert shrinkages.record_projected_snapshot(
        conn, day_window=DAY_WINDOW, snapshot=ProjectedSnapshot(10, T2)
    )
    conn.commit()

    assert _rows(conn) == 2


@pytest.mark.db
def test_it_compares_only_with_the_newest_row(conn):
    """The third repeats the first, but the newest row is the other one, so it is noted."""
    shrinkages.record_projected_snapshot(conn, day_window=DAY_WINDOW, snapshot=ProjectedSnapshot(10, T1))
    shrinkages.record_projected_snapshot(conn, day_window=DAY_WINDOW, snapshot=ProjectedSnapshot(1, T2))
    assert shrinkages.record_projected_snapshot(
        conn, day_window=DAY_WINDOW, snapshot=ProjectedSnapshot(10, T1)
    )
    conn.commit()

    assert _rows(conn) == 3


@pytest.mark.db
def test_with_autocommit_it_is_refused(conn):
    conn.commit()
    conn.autocommit = True
    try:
        with pytest.raises(ValueError, match="autocommit"):
            shrinkages.record_projected_snapshot(
                conn, day_window=DAY_WINDOW, snapshot=ProjectedSnapshot(10, T1)
            )
    finally:
        conn.autocommit = False
    assert _rows(conn) == 0


@pytest.mark.db
@pytest.mark.parametrize(
    "column_name, value",
    (("day_window", "04/09/2026"), ("total_elements", -1), ("source", ""), ("endpoint", "")),
)
def test_the_checks_refuse_an_impossible_row(conn, column_name, value):
    rows = {"source": "bdns", "endpoint": "x", "day_window": DAY_WINDOW, "total_elements": 1}
    rows[column_name] = value
    with pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO projected_snapshots (source, endpoint, day_window, total_elements,"
            " observed_at) VALUES (%(source)s, %(endpoint)s, %(day_window)s,"
            " %(total_elements)s, now())",
            rows,
        )


@pytest.mark.db
def test_every_constraint_and_index_of_the_tables_is_classified(conn):
    """The catalog against the module's two lists, so that whoever adds a constraint picks a side."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid IN "
            "(to_regclass('projected_snapshots'), to_regclass('accepted_shrinkages'))"
        )
        constraints = {row[0] for row in cur.fetchall()}
        cur.execute(
            "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid"
            " WHERE i.indrelid IN (to_regclass('projected_snapshots'),"
            " to_regclass('accepted_shrinkages'))"
        )
        indexes = {row[0] for row in cur.fetchall()}

    classified = shrinkages.CONSTRAINTS_OF_THIS_CODE | shrinkages.NON_CONSTRAINING_INDEXES
    assert constraints | indexes == classified
    assert not (shrinkages.CONSTRAINTS_OF_THIS_CODE & shrinkages.NON_CONSTRAINING_INDEXES)


def _acceptances(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM accepted_shrinkages")
        (count,) = cur.fetchone()
    return count


def _one_l0_page(conn, *, day_window: str = DAY_WINDOW, page_size: int = 10) -> None:
    redacted_pages.save_page(
        conn,
        source=redacted_pages.SOURCE_BDNS,
        endpoint=bdns.GRANTS_ENDPOINT,
        day_window=day_window,
        page_size=page_size,
        page=0,
        total_elements=2,
        records=[],
        discarded=2,
        source_url="https://fixture/page",
    )


@pytest.mark.db
def test_a_window_without_acceptances_has_none(conn):
    assert shrinkages.last_accepted_shrinkage(conn, day_window=DAY_WINDOW) is None
    assert shrinkages.current_acceptance(conn, day_window=DAY_WINDOW) is None


@pytest.mark.db
def test_accepting_a_shrinkage_leaves_a_row_with_its_total_instant_and_reason(conn):
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=0, reason="seen on the website")
    shrinkages.accept_shrinkage(conn, day_window="2026-09-05", total_elements=7, reason="another day")
    conn.commit()

    acceptance = shrinkages.last_accepted_shrinkage(conn, day_window=DAY_WINDOW)

    assert isinstance(acceptance, AcceptedShrinkage)
    assert (acceptance.total_elements, acceptance.reason) == (0, "seen on the website")
    assert acceptance.accepted_at.tzinfo is not None
    assert _acceptances(conn) == 2


@pytest.mark.db
def test_the_acceptance_that_rules_is_the_newest_of_its_window(conn):
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=5, reason="first")
    conn.commit()
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=0, reason="second")
    shrinkages.accept_shrinkage(conn, day_window="2026-09-05", total_elements=9, reason="of another day")
    conn.commit()

    acceptance = shrinkages.last_accepted_shrinkage(conn, day_window=DAY_WINDOW)

    assert (acceptance.total_elements, acceptance.reason) == (0, "second")


@pytest.mark.db
def test_an_acceptance_over_a_window_without_l0_is_valid(conn):
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=0, reason="empty")
    conn.commit()

    assert shrinkages.current_acceptance(conn, day_window=DAY_WINDOW) is not None


@pytest.mark.db
def test_an_acceptance_newer_than_the_last_page_is_valid(conn):
    _one_l0_page(conn)
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=2, reason="seen")
    conn.commit()

    current = shrinkages.current_acceptance(conn, day_window=DAY_WINDOW)

    assert current is not None and current.total_elements == 2


@pytest.mark.db
def test_an_acceptance_older_than_the_last_page_is_no_longer_valid(conn):
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=0, reason="seen")
    conn.commit()
    _one_l0_page(conn)

    assert shrinkages.last_accepted_shrinkage(conn, day_window=DAY_WINDOW) is not None
    assert shrinkages.current_acceptance(conn, day_window=DAY_WINDOW) is None


@pytest.mark.db
def test_a_page_of_another_page_size_also_disproves_the_acceptance(conn):
    """The last page counts whatever its `page_size`: it is the latest L0 received of the day."""
    _one_l0_page(conn, page_size=10)
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=2, reason="seen")
    conn.commit()
    _one_l0_page(conn, page_size=20)

    assert shrinkages.current_acceptance(conn, day_window=DAY_WINDOW) is None


@pytest.mark.db
def test_a_page_of_another_window_does_not_disprove_the_acceptance(conn):
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=0, reason="seen")
    conn.commit()
    _one_l0_page(conn, day_window="2026-09-05")

    assert shrinkages.current_acceptance(conn, day_window=DAY_WINDOW) is not None


def _the_ledger_says(conn, *, action: str, total: int | None = None, error: str | None = None,
                     error_action: str | None = None, hours: int = 1) -> None:
    """A row of the count ledger observed `hours` hours from now (positive: after an acceptance just written)."""
    counts.record_observation(
        conn,
        day_window=DAY_WINDOW,
        action=action,
        total_elements=total,
        error=error,
        error_action=error_action,
        observed_at=datetime.now(timezone.utc) + timedelta(hours=hours),
    )
    conn.commit()


@pytest.mark.db
@pytest.mark.parametrize(
    "action", sorted(counts.COMPLETE_ACTIONS), ids=sorted(counts.COMPLETE_ACTIONS)
)
def test_an_accepted_zero_expires_when_the_source_gives_records_again(conn, action):
    """The person saw a 0. A later complete observation with records voids it, even with L0 unmoved, since a
    probe that matches writes no page."""
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=0, reason="the website shows it empty")
    conn.commit()
    assert shrinkages.current_acceptance(conn, day_window=DAY_WINDOW) is not None

    _the_ledger_says(conn, action=action, total=10)

    assert shrinkages.last_accepted_shrinkage(conn, day_window=DAY_WINDOW) is not None
    assert shrinkages.current_acceptance(conn, day_window=DAY_WINDOW) is None


@pytest.mark.db
def test_an_accepted_zero_stays_valid_with_what_brings_no_records(conn):
    """An empty probe or a failure, with or without a total, is not a complete observation of the day."""
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=0, reason="empty")
    conn.commit()

    _the_ledger_says(conn, action=counts.ACTION_EMPTY, error="EmptyWindow: 0", hours=1)
    _the_ledger_says(conn, action=counts.ACTION_FAILED, error="EmptyWindow: 0", hours=2)
    _the_ledger_says(
        conn, action=counts.ACTION_FAILED, total=10, error_action="Timeout: x", hours=3
    )

    assert shrinkages.current_acceptance(conn, day_window=DAY_WINDOW) is not None


@pytest.mark.db
def test_a_complete_observation_before_the_acceptance_does_not_expire_it(conn):
    _the_ledger_says(conn, action=counts.ACTION_UNCHANGED, total=10, hours=-1)
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=0, reason="empty")
    conn.commit()

    assert shrinkages.current_acceptance(conn, day_window=DAY_WINDOW) is not None


@pytest.mark.db
def test_a_complete_observation_of_another_window_does_not_expire_the_acceptance(conn):
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=0, reason="empty")
    conn.commit()
    counts.record_observation(
        conn,
        day_window="2026-09-05",
        action=counts.ACTION_UNCHANGED,
        total_elements=10,
        observed_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    conn.commit()

    assert shrinkages.current_acceptance(conn, day_window=DAY_WINDOW) is not None


@pytest.mark.db
def test_an_acceptance_of_a_positive_total_does_not_expire_because_of_the_ledger(conn):
    """Only the 0 expires this way: a later observation of the same total is what the person saw."""
    shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=4, reason="seen")
    conn.commit()

    _the_ledger_says(conn, action=counts.ACTION_UNCHANGED, total=4)

    assert shrinkages.current_acceptance(conn, day_window=DAY_WINDOW) is not None


@pytest.mark.db
def test_accepting_with_autocommit_is_refused(conn):
    conn.commit()
    conn.autocommit = True
    try:
        with pytest.raises(ValueError, match="autocommit"):
            shrinkages.accept_shrinkage(conn, day_window=DAY_WINDOW, total_elements=0, reason="seen")
    finally:
        conn.autocommit = False
    assert _acceptances(conn) == 0


@pytest.mark.db
@pytest.mark.parametrize(
    "column_name, value",
    (
        ("day_window", "04/09/2026"),
        ("total_elements", -1),
        ("source", ""),
        ("endpoint", ""),
        ("reason", "   "),
    ),
)
def test_the_checks_of_the_acceptance_refuse_an_impossible_row(conn, column_name, value):
    rows = {
        "source": "bdns", "endpoint": "x", "day_window": DAY_WINDOW, "total_elements": 1,
        "reason": "seen",
    }
    rows[column_name] = value
    with pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO accepted_shrinkages (source, endpoint, day_window, total_elements,"
            " reason) VALUES (%(source)s, %(endpoint)s, %(day_window)s,"
            " %(total_elements)s, %(reason)s)",
            rows,
        )


def test_the_module_only_inserts_and_reads():
    """Both tables are insert only: an old row is never corrected or removed. It searches the whole file,
    comments included."""
    text = Path(shrinkages.__file__).read_text(encoding="utf-8")
    assert re.findall(r"\b(UPDATE|DELETE)\b", text, re.IGNORECASE) == []
