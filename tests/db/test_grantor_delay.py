"""The publication delay by grantor of `0038`.

Synthetic. The `seeded` docstring gives the spread and the quantiles derived from it
by hand with the definition of `percentile_disc`.
"""

import pytest

from tests.db.test_views import (
    _grants_with_delays,
    _seed_grants,
    _seed_swept_window,
)

pytestmark = pytest.mark.db

#: The two seeded grantors, by the raw triple of their grants.
ONE = ("ESTADO", "MINISTERIO UNO", "DIRECCION GENERAL UNO")
TWO = ("AUTONOMICA", "COMUNIDAD DOS", "CONSEJERIA DOS")
#: A triple no spelling knows: its grant has no grantor.
WITHOUT_SPELLING = ("LOCAL", "AYUNTAMIENTO SIN FILA", None)


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _grantor(conn, triple: tuple) -> int:
    """A grantor with one spelling equal to `triple`: `v_grant_rollup` joins on the raw
    triple."""
    level1, level2, level3 = triple
    grantor_id = conn.execute(
        "INSERT INTO grantors (level1, level2, level3, current_grants,"
        " current_aid_equivalent, spellings) VALUES (%s, %s, %s, 0, 0, 1) RETURNING id",
        (level1.lower(), level2.lower(), level3.lower() if level3 else None),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO grantor_spellings (grantor_id, level1_raw, level2_raw, level3_raw,"
        " occurrences) VALUES (%s, %s, %s, %s, 1)",
        (grantor_id, level1, level2, level3),
    )
    return grantor_id


def _of(triple: tuple, rows: list[dict]) -> list[dict]:
    level1, level2, level3 = triple
    for row in rows:
        row.update(level1=level1, level2=level2, level3=level3)
    return rows


@pytest.fixture
def seeded(conn):
    """January 2025 with a 30-day horizon; February with no swept window.

    ONE, January: `{1, 10}`, p50 1, p90 10 < 30, not censored; plus a CLOSED version with
    500 days that does not count. TWO, January: `{5, 40, 40}`, p50 and p90 40 >= 30,
    censored. January also has a 7-day grant without grantor. ONE, February: `{3}`, no
    horizon and no mark.
"""
    one, two = _grantor(conn, ONE), _grantor(conn, TWO)
    _seed_swept_window(conn, "2025-01-31", "2025-03-02T12:00:00Z")
    _seed_swept_window(conn, "2025-01-01", "2026-09-14T12:00:00Z")
    grants_of_one = _of(ONE, _grants_with_delays([("2025-01-10", [1, 10])]))
    closed = dict(grants_of_one[1], registration_date="2026-05-25", valid_from="2026-01-01T00:00:00Z",
                  valid_to="2026-02-01T00:00:00Z", row_hash=f"{999_001:064x}")
    # Seeded apart: `_seed_grants` takes the columns from its first row and the others do
    # not name `valid_to`.
    _seed_grants(conn, [closed])
    _seed_grants(conn, [
        *grants_of_one,
        *_of(TWO, _grants_with_delays([("2025-01-20", [5, 40, 40])], since=10)),
        *_of(WITHOUT_SPELLING, _grants_with_delays([("2025-01-12", [7])], since=20)),
        *_of(ONE, _grants_with_delays([("2025-02-05", [3])], since=30)),
    ])
    return conn, one, two


def _rows(conn) -> list[tuple]:
    return conn.execute(
        "SELECT month, grantor_id, grants, min_delay, delay_p50, delay_p90,"
        " max_delay, horizon_days, p90_censored FROM v_grantor_delay"
        " ORDER BY month, grantor_id"
    ).fetchall()


class TestDelayByGrantor:
    def test_one_row_per_month_and_grantor_with_its_quantiles(self, seeded):
        conn, one, two = seeded
        assert _rows(conn) == [
            ("2025-01", one, 2, 1, 1, 10, 10, 30, False),
            ("2025-01", two, 3, 5, 40, 40, 40, 30, True),
            ("2025-02", one, 1, 3, 3, 3, 3, None, None),
        ]

    def test_the_quantiles_are_observed_values(self, seeded):
        # `{1, 10}`: `percentile_disc(0.5)` gives 1, `percentile_cont` would give 5.5.
        conn, one, _ = seeded
        p50 = conn.execute(
            "SELECT delay_p50 FROM v_grantor_delay WHERE month = '2025-01'"
            " AND grantor_id = %s", (one,),
        ).fetchone()[0]
        assert p50 == 1

    def test_a_closed_version_does_not_count(self, seeded):
        # Joined by `id` alone, the closed 500-day version would enter ONE's group.
        conn, one, _ = seeded
        assert conn.execute(
            "SELECT grants, max_delay FROM v_grantor_delay"
            " WHERE month = '2025-01' AND grantor_id = %s", (one,),
        ).fetchone() == (2, 10)

    def test_a_grant_without_grantor_does_not_go_in_and_the_companion_counts_it(self, seeded):
        conn, _, _ = seeded
        assert conn.execute(
            "SELECT count(*) FROM v_grantor_delay WHERE grantor_id IS NULL"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = 'grantor missing from grantors'"
        ).fetchone() == (1, 7)

    def test_the_horizon_and_the_mark_are_those_of_the_month(self, seeded):
        # By hand from the seed, not from the view's rule: only TWO (p90 40) is past the 30
        # of January.
        conn, one, two = seeded
        assert dict(conn.execute(
            "SELECT month, horizon_days FROM v_publication_delay").fetchall()
        ) == {"2025-01": 30, "2025-02": None}
        assert conn.execute(
            "SELECT month, grantor_id, horizon_days, p90_censored"
            "  FROM v_grantor_delay ORDER BY month, grantor_id"
        ).fetchall() == [
            ("2025-01", one, 30, False),
            ("2025-01", two, 30, True),
            ("2025-02", one, None, None),
        ]

    def test_a_p90_equal_to_the_horizon_comes_out_censored(self, conn):
        # A delay equal to the horizon may be the first one unseen, so `>=`, as in `0017`.
        three = _grantor(conn, ("LOCAL", "AYUNTAMIENTO TRES", None))
        _seed_swept_window(conn, "2025-03-31", "2025-04-30T12:00:00Z")  # horizon 30
        _seed_grants(conn, _of(("LOCAL", "AYUNTAMIENTO TRES", None),
                               _grants_with_delays([("2025-03-05", [30])])))
        assert conn.execute(
            "SELECT delay_p90, horizon_days, p90_censored FROM v_grantor_delay"
            " WHERE grantor_id = %s", (three,),
        ).fetchone() == (30, 30, True)

    def test_a_month_without_swept_window_has_no_mark(self, seeded):
        conn, _, _ = seeded
        assert conn.execute(
            "SELECT horizon_days, p90_censored FROM v_grantor_delay"
            " WHERE month = '2025-02'"
        ).fetchall() == [(None, None)]

    def test_the_grantors_and_those_without_one_add_up_to_the_month(self, seeded):
        conn, _, _ = seeded
        assert conn.execute(
            "SELECT m.month, m.grants,"
            "       (SELECT sum(grants) FROM v_grantor_delay c WHERE c.month = m.month),"
            "       (SELECT count(*) FROM v_grant_rollup r"
            "         WHERE r.grantor_id IS NULL"
            "           AND to_char(r.grant_date, 'YYYY-MM') = m.month)"
            "  FROM v_publication_delay m ORDER BY m.month"
        ).fetchall() == [("2025-01", 6, 5, 1), ("2025-02", 1, 1, 0)]
