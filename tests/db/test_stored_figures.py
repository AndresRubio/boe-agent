"""The materialized views that store the figures and the module that names them."""

from decimal import Decimal

import pytest
from psycopg import sql

from boe_agent.commands import metrics
from boe_agent.db.stored_figures import STORED_RELATIONS, STORED_VIEWS, stored_name
from boe_agent.db.grantors import project_grantors
from boe_agent.db.buyers import project_buyers
from tests.support.stored_figures import recompute
from tests.db.test_metrics import _grant
from tests.db.test_views import (
    _seed_grants, _seed_contracts, _seed_entity, _seed_swept_window,
)


def test_stored_name_drops_v_and_adds_mv():
    assert stored_name("v_metric_sme") == "mv_metric_sme"


def test_stored_views_are_the_metrics_ones_and_the_two_coverage_ones():
    assert STORED_VIEWS == ("v_coverage", "v_coverage_pages", *metrics.VIEWS)


@pytest.mark.db
def test_the_migration_creates_a_materialized_view_per_relation(migrated_connection):
    created_views = dict(migrated_connection.execute(
        "SELECT matviewname, ispopulated FROM pg_matviews WHERE schemaname = 'public'"
    ).fetchall())
    assert created_views == dict.fromkeys(STORED_RELATIONS, True)


def _columns(conn, relation: str) -> list[tuple[str, str]]:
    # From `pg_attribute`: `information_schema.columns` lists no materialized views.
    return conn.execute(
        "SELECT attname, format_type(atttypid, atttypmod) FROM pg_attribute"
        " WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped ORDER BY attnum",
        (relation,),
    ).fetchall()


@pytest.mark.db
def test_each_stored_one_has_the_columns_of_its_view(migrated_connection):
    for view_name in STORED_VIEWS:
        assert _columns(migrated_connection, stored_name(view_name)) == _columns(
            migrated_connection, view_name), view_name


@pytest.fixture
def seeded(migrated_connection):
    """What the `demo` fixture of `tests/web/conftest.py` seeds, without roles or app."""
    conn = migrated_connection
    _seed_entity(conn, "Q2866001G", "CRUZ ROJA ESPAÑOLA", "unclassified")
    _seed_grants(conn, [_grant(1), _grant(2, aid_equivalent=Decimal("50.00"))])
    _seed_contracts(conn, [
        {},
        {"document_id": "BOE-B-2025-9001", "awardee_nif": "12345678Z",
         "awardee_raw": "PERSONA FISICA DE PRUEBA"},
    ])
    _seed_swept_window(conn, "2025-01-15", "2025-01-20 06:00:00+00")
    _seed_entity(conn, "G28197564", "CRUZ BLANCA DE PRUEBA", "unclassified")
    project_buyers(conn)
    project_grantors(conn)
    conn.commit()
    return conn


@pytest.mark.db
def test_each_stored_one_gives_the_rows_of_its_view(seeded):
    recompute(seeded)
    for view_name in STORED_VIEWS:
        live, stored = sql.Identifier(view_name), sql.Identifier(stored_name(view_name))
        for left, right in ((live, stored), (stored, live)):
            extra = seeded.execute(sql.SQL(
                "SELECT * FROM {} EXCEPT ALL SELECT * FROM {}").format(left, right)).fetchall()
            assert extra == [], view_name
    # With no rows both differences would be empty while comparing nothing.
    for relation in ("mv_coverage", "mv_metric_grantor_concentration"):
        assert seeded.execute(sql.SQL("SELECT count(*) FROM {}").format(
            sql.Identifier(relation))).fetchone()[0] > 0, relation
