"""Schema tests of the metric views.

They are enumerated from `information_schema.views` by their `v_metric_` prefix, so that a new view
that forgets `ledger` turns this red without anyone adding it to a list. `COLUMNS` fixes the closed
set and its order. The fixture seeds both ledgers and classifies a route, so that every view serves
a row and "each served ledger has companion figures" does not pass empty.
"""

import pytest

from boe_agent.db.grantors import project_grantors
from boe_agent.db.buyers import project_buyers
from boe_agent.db.routes import classify_routes
from tests.db.test_views import (
    _seed_grants,
    _seed_contracts,
    _seed_entity,
    _everything,
)

pytestmark = pytest.mark.db

#: Columns in order, `ledger` first.
COLUMNS = {
    "v_metric_grantor_concentration": [
        "ledger", "grantor_id", "grants", "beneficiaries", "euros",
        "top1_euros", "top3_euros", "hhi",
    ],
    "v_metric_beneficiary_dependency": [
        "ledger", "key", "grants", "grantors", "euros",
        "main_grantor_euros", "main_grantor",
    ],
    "v_metric_repeated_pairs": [
        "ledger", "grantor_id", "key", "grants", "distinct_months", "euros",
    ],
    "v_metric_composition": ["ledger", "axis", "value", "rows", "euros"],
    "v_metric_month_end": [
        "ledger", "month", "grants", "euros", "last_day_euros",
        "last_3_days_euros",
    ],
    # `shared_euros` last: the money of lots with several awardees, once per lot.
    "v_metric_buyer_concentration": [
        "ledger", "buyer_nif", "contracts", "awardees", "euros",
        "unkeyed_euros", "top1_euros", "hhi", "shared_euros",
    ],
    "v_metric_overlap": [
        "ledger", "nif", "contracts", "contracts_euros", "grants",
        "grants_euros", "shared_euros",
    ],
    "v_metric_procedure": [
        "ledger", "procedure_code", "procedures_raw", "notices", "lots",
        "euros", "unkeyed_euros",
    ],
    # The three contract views the chat does not see.
    "v_metric_buyer_concentration_top3": [
        "ledger", "buyer_nif", "awardees", "euros", "top3_euros",
    ],
    "v_metric_awardee_dependency": [
        "ledger", "nif", "contracts", "buyers", "euros", "main_buyer_euros",
        "main_buyer", "shared_euros",
    ],
    "v_metric_buyer_awardee_pairs": [
        "ledger", "buyer_nif", "nif", "contracts", "notices", "distinct_months", "euros",
        "shared_euros",
    ],
    # CPV and SME mark, which the chat does not see.
    "v_metric_cpv": [
        "ledger", "cpv_code", "cpv_labels", "notices", "lots", "euros",
    ],
    "v_metric_sme": [
        "ledger", "buyer_nif", "contracts", "sme_contracts", "lots", "sme_lots",
        "euros", "sme_lots_euros", "mixed_lots_euros",
    ],
    "v_metric_route": [
        "ledger", "version", "level1", "calls", "euros",
        "direct_award_calls", "direct_award_euros",
        "r5_calls", "r5_euros", "r6_calls", "r6_euros",
        "competitive_calls", "competitive_euros",
        "agreement_calls", "agreement_euros",
        "undetermined_calls", "undetermined_euros",
    ],
}

@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


@pytest.fixture
def seeded(conn):
    """One NIF in both ledgers, enough for every view. `classify_routes` gives the default title a
    route, so that `v_metric_route` serves a row."""
    _seed_entity(conn, "A08435356", "EMPRESA EN LOS DOS LIBROS", "company")
    _seed_grants(conn, [{"beneficiary_nif": "A08435356"}])
    _seed_contracts(conn, [{"awardee_nif": "A08435356"}])
    project_grantors(conn)
    project_buyers(conn)
    classify_routes(conn)
    conn.commit()
    return conn


def _views(conn) -> list[str]:
    """The `v_metric_*` views. Never empty: a loop over none would pass without looking."""
    views = [
        v
        for (v,) in _everything(
            conn,
            "SELECT table_name FROM information_schema.views"
            " WHERE table_name LIKE 'v\\_metric\\_%%' ORDER BY table_name",
        )
    ]
    assert views, "there is no v_metric_* view in the schema"
    return views


def _columns(conn, view_name: str) -> list[tuple[str, str]]:
    return _everything(
        conn,
        "SELECT column_name, data_type FROM information_schema.columns"
        " WHERE table_name = %s ORDER BY ordinal_position",
        (view_name,),
    )


class TestTheEnumeration:
    def test_they_are_exactly_those_of_the_design(self, conn):
        assert _views(conn) == sorted(COLUMNS)

    def test_columns_in_the_design_order(self, conn):
        # No comparison of names or values would see a `ledger` typed `varchar`.
        for view_name in _views(conn):
            columns = _columns(conn, view_name)
            assert [c for c, _ in columns] == COLUMNS[view_name], view_name
            assert columns[0] == ("ledger", "text"), f"{view_name}: {columns[0]}"

    def test_hhi_is_numeric(self, conn):
        for view_name in ("v_metric_grantor_concentration", "v_metric_buyer_concentration"):
            assert dict(_columns(conn, view_name))["hhi"] == "numeric"


class TestEachLedgerHasCompanions:
    def test_every_served_ledger_is_in_v_coverage(self, seeded):
        covered = {
            ledger
            for (ledger,) in _everything(
                seeded, "SELECT DISTINCT ledger FROM v_coverage WHERE day_window IS NULL"
            )
        }
        for view_name in _views(seeded):
            served = {ledger for (ledger,) in _everything(seeded, f"SELECT DISTINCT ledger FROM {view_name}")}
            assert served, view_name
            assert served <= covered, f"{view_name}: {served - covered}"


class TestTheyArePlainViews:
    def test_none_is_materialized(self, conn):
        assert _everything(
            conn, "SELECT count(*) FROM pg_matviews WHERE matviewname LIKE 'v\\_metric\\_%%'"
        ) == [(0,)]
