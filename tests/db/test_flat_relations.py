"""The flat relations of `demo_roles.sql` say the same as the relations they are read from.

What the mask does to them is in `test_mask_in_the_database.py`, and who reads them in
`test_demo_roles.py`."""

from datetime import date
from decimal import Decimal

import pytest

from boe_agent.chat import instructions, schema
from boe_agent.db.buyers import project_buyers
from boe_agent.db.grantors import project_grantors
from boe_agent.domain import route_classifier
from tests.db.test_metrics import _grant
from tests.db.test_period import _add_notice
from tests.db.test_views import _seed_contracts, _seed_entity, _seed_grants
from tests.support.demo_database import apply_roles, query_as, role_dsn

pytestmark = pytest.mark.db

#: The awardee `_seed_contracts` gives a row that names none.
AWARDEE = "A08435356"
SHARED = "BOE-B-2025-9100"
ALONE = "BOE-B-2025-9200"


@pytest.fixture
def conn_of(migrated_connection):
    """The owner's connection, to add rows after `ask` has applied the roles."""
    return migrated_connection


@pytest.fixture
def ask(migrated_connection, container_dsn):
    """Runs a query as the chat over three grants and two notices: one lot shared by two awardees
    and published twice, and one lot won alone."""
    conn = migrated_connection
    _seed_entity(conn, "Q2866001G", "CRUZ ROJA ESPAÑOLA", "nonprofit")
    _seed_grants(conn, [
        _grant(1, beneficiary_nif="Q2866001G", beneficiary_raw="Q2866001G CRUZ ROJA",
               aid_equivalent=Decimal("50.00")),
        _grant(2, beneficiary_nif="Q2866001G", beneficiary_raw="Q2866001G CRUZ ROJA",
               aid_equivalent=Decimal("30.00")),
        # Another beneficiary, without a NIF.
        _grant(3, beneficiary_nif=None, person_id=3003, beneficiary_raw="SIN NIF",
               aid_equivalent=Decimal("7.00")),
    ])
    money = {"award_amount": Decimal("100.00")}
    _seed_contracts(conn, [
        {"document_id": SHARED, "awardee_raw": "UNO, S.A.", **money},
        {"document_id": SHARED, "awardee_raw": "DOS, S.L.", "awardee_nif": "B96863766", **money},
        {"document_id": ALONE, "awardee_raw": "UNO, S.A.", "award_amount": Decimal("40.00"),
         "buyer_raw": "Órgano de prueba"},
    ])
    project_grantors(conn)
    project_buyers(conn)
    _add_notice(conn, SHARED, "2025-02-03", downloads=2)
    _add_notice(conn, ALONE, "2025-02-04")
    conn.commit()
    apply_roles(conn)
    dsn = role_dsn(container_dsn, conn.info.dbname, schema.CHAT_ROLE)
    return lambda query: query_as(dsn, query)


@pytest.mark.parametrize("flat, source", (
    ("current_grants", "v_grant_rollup"),
    ("contract_awards", "v_award"),
    ("contract_lots", "v_award WHERE represents_lot"),
    ("grantor_totals", "v_metric_grantor_concentration"),
    ("beneficiary_totals", "v_metric_beneficiary_dependency"),
    ("buyer_totals", "v_metric_buyer_concentration"),
))
def test_a_join_neither_repeats_nor_drops_a_row(ask, flat, source):
    ((rows,),) = ask(f"SELECT count(*) FROM {flat}")
    assert rows and ask(f"SELECT count(*) FROM {source}") == [(rows,)]


def test_the_grants_and_their_totals_agree_on_each_beneficiary_kind(ask):
    kinds = [("nonprofit", 2, Decimal("80.00")), ("unclassified", 1, Decimal("7.00"))]
    assert ask("SELECT beneficiary_kind, count(*), sum(aid_equivalent) FROM current_grants"
               " GROUP BY 1 ORDER BY 1") == kinds
    assert ask("SELECT beneficiary, grants, aid_equivalent FROM beneficiary_totals"
               " WHERE beneficiary_nif = 'Q2866001G'") == [
        ("CRUZ ROJA ESPAÑOLA", 2, Decimal("80.00"))]


def test_the_grantor_levels_read_as_in_the_grants(ask):
    levels = "administration_level, administration, granting_body"
    assert ask(f"SELECT {levels} FROM grantor_totals") == ask(
        f"SELECT DISTINCT {levels} FROM current_grants")


def test_the_money_of_a_shared_lot_counts_once(ask):
    assert ask("SELECT count(*), sum(lot_amount), max(awardees) FROM contract_lots") == [
        (2, Decimal("140.00"), 2)]
    # Each awardee has its row, and only the lot won alone has its own money.
    assert ask("SELECT count(*), sum(own_amount), count(*) FILTER (WHERE lot_is_shared)"
               " FROM contract_awards") == [(3, Decimal("40.00"), 2)]


def test_a_level_with_non_breaking_spaces_is_found_with_the_ones_a_visitor_types(ask, conn_of):
    _seed_grants(conn_of, [_grant(9, level1="ESTADO", level2="MINISTERIO\u00a0DE\u00a0PRUEBA",
                                  level3="ORGANISMO\u00a0DE PRUEBA")])
    project_grantors(conn_of)
    conn_of.commit()
    for relation in ("current_grants", "grantor_totals"):
        assert ask(f"SELECT administration, granting_body FROM {relation}"
                   " WHERE administration ILIKE '%ministerio de prueba%'") == [
            ("MINISTERIO DE PRUEBA", "ORGANISMO DE PRUEBA")], relation


def test_the_delay_counts_the_days_from_the_grant_to_its_registration(ask, conn_of):
    _seed_grants(conn_of, [_grant(9, grant_date=date(2025, 1, 10),
                                  registration_date=date(2025, 1, 25))])
    conn_of.commit()
    assert ask("SELECT publication_delay_days FROM current_grants"
               " WHERE grant_date = '2025-01-10' AND registration_date = '2025-01-25'") == [(15,)]


def test_a_call_carries_the_route_of_the_classifier_in_use_once(ask, conn_of):
    ((call_id,),) = conn_of.execute("SELECT DISTINCT call_id FROM grants").fetchall()
    for version, route in ((route_classifier.VERSION, "direct_award"), ("other-v9", "competitive")):
        conn_of.execute(
            "INSERT INTO call_routes (call_id, version, route_class, rule, method)"
            " VALUES (%s, %s, %s, 'test', 'regex')", (call_id, version, route))
    conn_of.commit()
    assert ask("SELECT award_route, count(*) FROM current_grants GROUP BY 1") == [
        ("direct_award", 3)]


def test_the_largest_beneficiaries_of_a_grantor(ask):
    # 80 euros to one and 7 to the other: the largest alone, and the three largest together.
    assert ask("SELECT largest_beneficiary_euros, top3_beneficiaries_euros FROM grantor_totals"
               ) == [(Decimal("80.00"), Decimal("87.00"))]


@pytest.mark.parametrize("relation", ("contract_lots", "contract_awards"))
def test_a_contract_published_on_two_days_keeps_one_row_and_the_first(ask, conn_of, relation):
    _add_notice(conn_of, ALONE, "2025-02-20")
    conn_of.commit()
    assert ask(f"SELECT publication_date FROM {relation} WHERE notice_id = '{ALONE}'") == [
        (date(2025, 2, 4),)]


@pytest.mark.parametrize("relation", ("contract_lots", "contract_awards"))
def test_a_contract_carries_the_day_of_its_notice(ask, relation):
    assert ask(f"SELECT DISTINCT notice_id, publication_date FROM {relation} ORDER BY notice_id"
               ) == [(SHARED, date(2025, 2, 3)), (ALONE, date(2025, 2, 4))]


def test_the_totals_of_an_awardee(ask):
    assert ask("SELECT awardee_nif, awardee, contracts, own_amount, shared_lots"
               " FROM awardee_totals ORDER BY awardee_nif") == [
        (AWARDEE, "UNO, S.A.", 2, Decimal("40.00"), 1),
        ("B96863766", "DOS, S.L.", 1, Decimal("0"), 1)]


def test_a_nif_in_lower_case_is_the_same_awardee(ask, conn_of):
    _seed_contracts(conn_of, [{"document_id": "BOE-B-2025-9400", "row_hash": "e" * 64,
                               "awardee_nif": AWARDEE.lower(), "awardee_raw": "UNO, S.A.",
                               "award_amount": Decimal("5.00")}])
    conn_of.commit()
    assert ask("SELECT count(*), sum(own_amount) FROM contract_awards"
               f" WHERE awardee_nif = '{AWARDEE}'") == [(3, Decimal("45.00"))]
    assert ask("SELECT contracts, own_amount FROM awardee_totals"
               f" WHERE awardee_nif = '{AWARDEE}'") == [(3, Decimal("45.00"))]


def test_an_award_without_a_usable_nif_has_a_row_and_no_totals(ask, conn_of):
    before = ask("SELECT count(*) FROM awardee_totals")
    _seed_contracts(conn_of, [{"document_id": "BOE-B-2025-9401", "row_hash": "f" * 64,
                               "awardee_nif": None, "awardee_raw": "UTE DE PRUEBA"}])
    conn_of.commit()
    assert ask("SELECT awardee_nif, awardee_without_key FROM contract_awards"
               " WHERE awardee = 'UTE DE PRUEBA'") == [(None, True)]
    assert ask("SELECT count(*) FROM awardee_totals") == before
    # The search the prompt gives finds it all the same, whatever the case and the accents.
    search = instructions.HOW_TO_SEARCH["awardee"].replace("'text'", "'ute dé prueba'")
    assert ask(f"SELECT count(*) FROM contract_awards WHERE {search}") == [(1,)]


def test_a_buyer_has_its_most_used_spelling(ask):
    assert ask("SELECT buyer_nif, buyer, contracts FROM buyer_totals") == [
        ("Q2826000H", "ORGANO DE PRUEBA", 3)]
