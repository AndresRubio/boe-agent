"""Every CHECK of `boe_observations` fires and is classified, with a positive control first so that the
refusals cannot pass because nothing gets in."""

from __future__ import annotations

import re

import psycopg
import pytest

from boe_agent.db import boe_observations as obs

pytestmark = pytest.mark.db

TABLE_NAME = "boe_observations"


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _row(conn, **changes):
    """A raw INSERT without the module: the database is what must refuse."""
    row = {
        "day_window": "2025-01-08",
        "outcome": "complete",
        "summary_id": "BOE-S-2025-7",
        "declared": 42,
        "stored": 42,
        "error": None,
    }
    row.update(changes)
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO {TABLE_NAME}"
            " (day_window, outcome, summary_id, declared, stored, error)"
            " VALUES (%(day_window)s, %(outcome)s, %(summary_id)s,"
            " %(declared)s, %(stored)s, %(error)s)",
            row,
        )


class TestPositiveControl:
    """The default row of `_row` and the failure that keeps its figures. The other outcomes go in through
    `test_boe_observations.py`."""

    def test_a_complete_day_goes_in(self, conn):
        # 24 of the 27 publication days carried section 5A.
        _row(conn)

    def test_a_failure_keeps_what_it_got_to_know(self, conn):
        """The summary arrived and the walk failed later: that day keeps what it learnt."""
        _row(
            conn, outcome="failure", summary_id="BOE-S-2025-7",
            declared=42, stored=17, error="TransportError",
        )


class TestEveryCheckFires:
    @pytest.mark.parametrize(
        "changes, constraint_name",
        [
            # On a `no_edition` day on purpose: with a `summary_id`, the year CHECK would also fire and would be
            # the one named, since Postgres evaluates the CHECKs of a table in name order.
            ({"day_window": "08/01/2025", "outcome": "no_edition",
              "summary_id": None, "declared": None, "stored": None},
             "boe_observations_window_is_iso_date"),
            ({"day_window": "2025-1-8", "outcome": "no_edition",
              "summary_id": None, "declared": None, "stored": None},
             "boe_observations_window_is_iso_date"),
            # The summary id, as the source declares it.
            ({"summary_id": "BOE-B-2025-7"},
             "boe_observations_summary_id_well_formed"),
            ({"summary_id": "BOE-S-2025-"},
             "boe_observations_summary_id_well_formed"),
            ({"summary_id": "BOE-S-2024-7"},
             "boe_observations_summary_year_matches_window"),
            # Zero is legitimate, and a negative can only slip in through `failure`, the one branch left free.
            ({"outcome": "failure", "declared": -1, "error": "x"},
             "boe_observations_declared_not_negative"),
            ({"outcome": "failure", "stored": -1, "error": "x"},
             "boe_observations_stored_not_negative"),
            # An empty diagnosis tells nothing apart.
            ({"outcome": "failure", "summary_id": None, "declared": None,
              "stored": None, "error": ""},
             "boe_observations_error_not_empty"),
        ],
    )
    def test_the_named_constraint_is_the_one_that_fires(self, conn, changes, constraint_name):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, **changes)
        assert exc.value.diag.constraint_name == constraint_name


class TestCoherenceIsTotalOverTheFiveOutcomes:
    """`boe_observations_outcome_coherent`, branch by branch: the missing column and the spare one."""

    @pytest.mark.parametrize(
        "changes",
        [
            # No edition: no summary and nobody declared anything. A 0 here would be `no_5a`.
            pytest.param(
                {"outcome": "no_edition", "summary_id": "BOE-S-2025-7",
                 "declared": None, "stored": None},
                id="no edition with summary",
            ),
            pytest.param(
                {"outcome": "no_edition", "summary_id": None,
                 "declared": 0, "stored": 0},
                id="no edition declaring zero",
            ),
            # There was an edition, so there is an id, and it declared zero.
            pytest.param(
                {"outcome": "no_5a", "summary_id": None,
                 "declared": 0, "stored": 0},
                id="no 5A without summary",
            ),
            pytest.param(
                {"outcome": "no_5a", "declared": None, "stored": None},
                id="no 5A without figures",
            ),
            pytest.param(
                {"outcome": "no_5a", "declared": 1, "stored": 1},
                id="no 5A declaring some",
            ),
            # What is stored is what was declared, and not zero.
            pytest.param(
                {"outcome": "complete", "stored": 41},
                id="complete missing one",
            ),
            pytest.param(
                {"outcome": "complete", "declared": 0, "stored": 0},
                id="complete declaring zero",
            ),
            pytest.param(
                {"outcome": "complete", "summary_id": None},
                id="complete without summary",
            ),
            pytest.param(
                {"outcome": "complete", "error": "something"},
                id="complete with error",
            ),
            # something is really missing
            pytest.param(
                {"outcome": "incomplete", "declared": 42, "stored": 42},
                id="incomplete that is complete",
            ),
            pytest.param(
                {"outcome": "incomplete", "declared": 0, "stored": 0},
                id="incomplete declaring zero",
            ),
            # without a diagnosis it is no recorded failure
            pytest.param(
                {"outcome": "failure", "error": None},
                id="failure without diagnosis",
            ),
            # `ELSE false`: without it an unknown outcome would give NULL and pass.
            pytest.param({"outcome": "empty"}, id="unknown outcome"),
        ],
    )
    def test_the_incoherent_combination_is_refused(self, conn, changes):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, **changes)
        assert exc.value.diag.constraint_name == "boe_observations_outcome_coherent"

    @pytest.mark.parametrize("column_name", ["declared", "stored"])
    @pytest.mark.parametrize(
        "outcome, declared, stored",
        [("no_5a", 0, 0), ("complete", 42, 42), ("incomplete", 42, 41)],
    )
    def test_a_null_figure_does_not_slip_through_the_null_of_the_check(
        self, conn, outcome, declared, stored, column_name
    ):
        """A CHECK that evaluates to NULL passes, so each branch needs its explicit `IS NOT NULL`, or a `no_5a`
        day without its zero would look like a day without edition."""
        changes = {"outcome": outcome, "declared": declared,
                   "stored": stored, column_name: None}
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, **changes)
        assert exc.value.diag.constraint_name == "boe_observations_outcome_coherent"


class TestThereIsNoCeilingForTheDeclaredCount:
    def test_a_large_day_goes_in(self, conn):
        """A measured month (January 2025: 905 declared, maximum 89) gives no basis for a ceiling, and a frozen
        one would refuse a real day."""
        _row(conn, declared=89, stored=89)
        _row(conn, day_window="2025-01-09", declared=8900, stored=8900)

    def test_no_constraint_sets_an_upper_limit(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " JOIN pg_class t ON t.oid = c.conrelid"
                " WHERE t.relname = %s AND c.contype = 'c'",
                (TABLE_NAME,),
            )
            definitions = [f[0] for f in cur.fetchall()]
        # `declared` may only be compared with `stored`, never with a constant.
        with_ceiling = [
            d for d in definitions
            if ("declared <" in d or "declared <=" in d)
            and "stored" not in d
        ]
        assert with_ceiling == [], with_ceiling


class TestTheGrain:
    def test_two_observations_of_the_same_instant_are_the_same_row(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO {TABLE_NAME} (day_window, observed_at, outcome,"
                " summary_id, declared, stored) VALUES"
                " ('2025-01-08', '2026-09-17 10:00+00', 'complete',"
                "  'BOE-S-2025-7', 42, 42)"
            )
            with pytest.raises(psycopg.errors.UniqueViolation):
                cur.execute(
                    f"INSERT INTO {TABLE_NAME} (day_window, observed_at, outcome,"
                    " summary_id, declared, stored) VALUES"
                    " ('2025-01-08', '2026-09-17 10:00+00', 'incomplete',"
                    "  'BOE-S-2025-7', 42, 41)"
                )

    def test_two_observations_of_the_same_day_at_different_instants_coexist(self, conn):
        """Both instants are explicit because `now()` is the transaction's, and two rows written in one
        transaction would collide on the grain."""
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO {TABLE_NAME} (day_window, observed_at, outcome,"
                " summary_id, declared, stored) VALUES"
                " ('2025-01-08', '2026-09-17 10:00+00', 'incomplete',"
                "  'BOE-S-2025-7', 42, 41),"
                " ('2025-01-08', '2026-09-17 11:00+00', 'complete',"
                "  'BOE-S-2025-7', 42, 42)"
            )
            cur.execute(
                f"SELECT outcome FROM {TABLE_NAME} ORDER BY observed_at"
            )
            assert [f[0] for f in cur.fetchall()] == ["incomplete", "complete"]


class TestConstraintsAreClassified:
    def test_none_is_left_unclassified(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint c JOIN pg_class t"
                " ON t.oid = c.conrelid WHERE t.relname = %s"
                " AND c.contype = 'c'",
                (TABLE_NAME,),
            )
            in_the_database = {f[0] for f in cur.fetchall()}
        classified = obs._SOURCE_CHECKS | obs._CHECKS_OF_THIS_CODE
        assert in_the_database == classified

    def test_the_two_families_are_disjoint(self):
        assert not (obs._SOURCE_CHECKS & obs._CHECKS_OF_THIS_CODE)


class TestTheOutcomesInPythonMatchTheDatabase:
    def test_valid_outcome_accepts_exactly_the_outcomes_constant(self, conn):
        """The module's constant against the definition Postgres keeps."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " JOIN pg_class t ON t.oid = c.conrelid"
                " WHERE t.relname = %s AND c.conname ="
                " 'boe_observations_outcome_valid'",
                (TABLE_NAME,),
            )
            definition = cur.fetchone()[0]
        in_the_database = set(re.findall(r"'([a-z_0-9]+)'", definition))
        assert in_the_database == set(obs.OUTCOMES)
