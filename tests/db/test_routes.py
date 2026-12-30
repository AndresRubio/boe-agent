"""`db/routes.py`: one row per call with current grants and version, classified from its
title.

Seeded with `_seed_grants`, which takes the columns from its first row, so `_grant`
always sets `valid_from` and `valid_to`.
"""

import psycopg
import pytest

from boe_agent.domain.share import Share
from boe_agent.db.routes import RoutesResult, classify_routes
from boe_agent.domain.route_classifier import METHOD, VERSION, Classification, classify
from tests.db.test_views import _seed_grants, _everything

pytestmark = pytest.mark.db

#: Titles whose class under `regex-v1` is checked: R2, R5, R7 and none.
DIRECT = "RESOLUCION DE CONCESION DIRECTA DE UNA SUBVENCION AL CONSORCIO X"
GROUPS = "ASIGNACION A LOS GRUPOS POLITICOS MUNICIPALES 2025"
OPEN_CALL = "CONVOCATORIA DE AYUDAS PARA LA MODERNIZACION DEL COMERCIO"
ICO = "LINEA ICO EMPRESAS Y EMPRENDEDORES 2025"

POPULATION = "calls with current grants"


def _grant(i: int, call_id: int, title: str, *,
           valid_from: str = "2025-01-16 00:00:00+00", valid_to: str | None = None,
           **changes) -> dict:
    """A grant with its own identity derived from `i`."""
    base = {
        "id": 940_000 + i,
        "grant_code": f"R{940_000 + i}",
        "content_hash": f"{940_000 + i:064x}",
        "row_hash": f"{940_000 + i:064x}",
        "call_id": call_id,
        "call_title": title,
        "valid_from": valid_from,
        "valid_to": valid_to,
    }
    base.update(changes)
    return base


def _rows(conn) -> list[tuple]:
    return sorted(_everything(
        conn, "SELECT call_id, version, route_class, rule, method FROM call_routes"
    ))


def _markers(conn) -> dict[int, tuple]:
    """`call_id -> (xmin, classified_at)` of the rows of `VERSION`: a rewritten row changes
    `xmin` even with equal values."""
    return {
        i: (xmin, at)
        for i, xmin, at in _everything(
            conn,
            "SELECT call_id, xmin::text, classified_at FROM call_routes"
            " WHERE version = %s",
            (VERSION,),
        )
    }


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


@pytest.fixture
def seeded(conn):
    _seed_grants(conn, [
        _grant(0, 1, DIRECT),
        _grant(1, 1, DIRECT),
        _grant(2, 2, GROUPS),
        _grant(3, 3, OPEN_CALL),
        # A call whose only grant is no longer current.
        _grant(4, 4, ICO, valid_to="2025-01-20 00:00:00+00"),
    ])
    conn.commit()
    return conn


class TestOneRowPerCurrentCall:
    def test_the_row_is_that_of_classifying_the_title(self, seeded):
        result = classify_routes(seeded)
        expected = sorted(
            (i, VERSION, classify(t).route_class, classify(t).rule, METHOD)
            for i, t in ((1, DIRECT), (2, GROUPS), (3, OPEN_CALL))
        )
        assert _rows(seeded) == expected
        assert [f[3] for f in expected] == ["R2", "R5", "R7"]
        assert result == RoutesResult(VERSION, 3, 3, 0, 0, 0, Share(0, 3, POPULATION))


class TestASecondPassDoesNotWrite:
    def test_neither_xmin_nor_classified_at_move(self, seeded):
        classify_routes(seeded)
        seeded.commit()
        before = _markers(seeded)
        seeded.rollback()
        result = classify_routes(seeded)
        seeded.commit()
        assert _markers(seeded) == before
        assert (result.new, result.changed, result.unchanged) == (0, 0, 3)


class TestAChangedTitle:
    def test_it_rewrites_only_that_row(self, seeded):
        classify_routes(seeded)
        seeded.commit()
        before = _markers(seeded)
        with seeded.cursor() as cur:
            cur.execute(
                "UPDATE grants SET valid_to = '2025-02-01 00:00:00+00'"
                " WHERE id = %s AND valid_to IS NULL",
                (940_003,),
            )
        _seed_grants(seeded, [_grant(10, 3, ICO, valid_from="2025-02-01 00:00:00+00")])
        seeded.commit()
        result = classify_routes(seeded)
        seeded.commit()
        after = _markers(seeded)
        assert (result.new, result.changed, result.unchanged) == (0, 1, 2)
        assert after[1] == before[1] and after[2] == before[2]
        assert after[3] != before[3]
        assert (3, VERSION, "undetermined", "none", METHOD) in _rows(seeded)

    def test_a_title_that_classifies_the_same_does_not_touch_it(self, seeded):
        # A row is rewritten when the class changes, not when the title does.
        other = "RESOLUCION DE CONCESION DIRECTA DE UNA SUBVENCION AL CONSORCIO Z"
        assert other != DIRECT and classify(other) == classify(DIRECT)
        classify_routes(seeded)
        seeded.commit()
        before = _markers(seeded)
        with seeded.cursor() as cur:
            cur.execute(
                "UPDATE grants SET valid_to = '2025-02-01 00:00:00+00'"
                " WHERE call_id = 1 AND valid_to IS NULL"
            )
        _seed_grants(seeded, [_grant(11, 1, other, valid_from="2025-02-01 00:00:00+00")])
        seeded.commit()
        assert _everything(
            seeded,
            "SELECT DISTINCT call_title FROM grants"
            " WHERE call_id = 1 AND valid_to IS NULL",
        ) == [(other,)]
        result = classify_routes(seeded)
        seeded.commit()
        assert _markers(seeded) == before
        assert (result.new, result.changed, result.unchanged) == (0, 0, 3)


class TestSeveralCurrentTitles:
    def test_it_takes_that_of_the_latest_version_and_counts_it(self, seeded):
        _seed_grants(seeded, [
            _grant(20, 5, ICO, valid_from="2025-01-10 00:00:00+00"),
            _grant(21, 5, GROUPS, valid_from="2025-01-30 00:00:00+00"),
        ])
        seeded.commit()
        result = classify_routes(seeded)
        assert (5, VERSION, "direct_award", "R5", METHOD) in _rows(seeded)
        assert result.with_several_titles == Share(1, 4, POPULATION)

    def test_with_the_same_valid_from_the_higher_version_id_wins(self, seeded):
        # `version_id` is identity, so GROUPS gets the higher one. ICO goes first: without the
        # tie break the insertion order would win.
        _seed_grants(seeded, [_grant(30, 6, ICO, valid_from="2025-01-30 00:00:00+00")])
        _seed_grants(seeded, [_grant(31, 6, GROUPS, valid_from="2025-01-30 00:00:00+00")])
        seeded.commit()
        version_id = dict(_everything(
            seeded,
            "SELECT call_title, version_id FROM grants WHERE call_id = 6",
        ))
        assert version_id[ICO] < version_id[GROUPS]
        result = classify_routes(seeded)
        assert (6, VERSION, "direct_award", "R5", METHOD) in _rows(seeded)
        assert result.with_several_titles == Share(1, 4, POPULATION)


class TestWithoutCurrentGrants:
    def test_the_row_stays_and_is_counted_as_retained(self, seeded):
        classify_routes(seeded)
        seeded.commit()
        with seeded.cursor() as cur:
            cur.execute(
                "UPDATE grants SET valid_to = '2025-02-01 00:00:00+00'"
                " WHERE call_id = 2 AND valid_to IS NULL"
            )
        seeded.commit()
        result = classify_routes(seeded)
        assert (2, VERSION, "direct_award", "R5", METHOD) in _rows(seeded)
        assert (result.current_calls, result.retained) == (2, 1)


class TestTheVersionsCoexist:
    def test_two_versions_of_each_call(self, seeded):
        classify_routes(seeded)
        classify_routes(
            seeded,
            classify=lambda title: Classification("undetermined", "none"),
            version="regex-test",
            method="test",
        )
        rows = _rows(seeded)
        assert len(rows) == 6
        assert [f for f in rows if f[1] == "regex-test"] == [
            (i, "regex-test", "undetermined", "none", "test") for i in (1, 2, 3)
        ]
        assert [f[0] for f in rows if f[1] == VERSION] == [1, 2, 3]


_INSERT = (
    "INSERT INTO call_routes (call_id, version, route_class, rule, method)"
    " VALUES (%(id)s, %(version)s, %(route_class)s, %(rule)s, %(method)s)"
)
_VALID = {"id": 1, "version": "v", "route_class": "agreement", "rule": "R1", "method": "regex"}


class TestTheTable:
    def test_the_check_refuses_a_fifth_class(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(_INSERT, {**_VALID, "route_class": "another"})
        conn.rollback()

    def test_the_key_refuses_two_rows_of_one_version(self, conn):
        conn.execute(_INSERT, _VALID)
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(_INSERT, _VALID)
        conn.rollback()

    @pytest.mark.parametrize("column_name", ["version", "rule", "method"])
    def test_no_empty_string(self, conn, column_name):
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(_INSERT, {**_VALID, column_name: ""})
        conn.rollback()

    def test_classified_at_sets_itself(self, conn):
        conn.execute(_INSERT, _VALID)
        assert _everything(conn, "SELECT classified_at IS NOT NULL FROM call_routes") == [(True,)]
        conn.rollback()
