"""Behaviour of the serving views: rows a wrong JOIN would lose or invent, the three states of
`policy_domain`, each figure of `v_coverage` with its numerator and denominator, the two grains of
`day_window` and the companions that are absent on purpose.

Each test seeds its own rows with direct INSERTs, so it measures the views and not the writers. The
dimensions are recomputed with `project_grantors` / `project_buyers`, tested in their own files.
"""

import hashlib
import re
from datetime import date, timedelta
from decimal import Decimal

import pytest

from boe_agent.db import contracts as db_contracts
from boe_agent.db.grantors import project_grantors
from boe_agent.db.buyers import project_buyers
from boe_agent.db.redacted_pages import IrreconcilableCoverage, coverage
from boe_agent.sources.bdns import GRANTS_ENDPOINT
from boe_agent.parsing import notices
from boe_agent.parsing.notices import Contract, QuarantinedContract

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/views"
PARSER_VERSION = "test-views"


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


def _one(conn, query: str, parameters=()):
    with conn.cursor() as cur:
        cur.execute(query, parameters)
        return cur.fetchone()[0]


def _row(conn, query: str, parameters=()):
    with conn.cursor() as cur:
        cur.execute(query, parameters)
        return cur.fetchone()


def _everything(conn, query: str, parameters=()):
    with conn.cursor() as cur:
        cur.execute(query, parameters)
        return cur.fetchall()


def _seed_grants(conn, rows: list[dict]) -> None:
    """Inserts current rows of `grants`. Each dict overrides the minimal base the CHECKs accept."""
    inserted = []
    for index, changes in enumerate(rows):
        base = {
            "id": 900_000 + index,
            "grant_code": f"V{900_000 + index}",
            "grant_date": "2025-01-15",
            "registration_date": "2025-01-16",
            "beneficiary_nif": "Q2866001G",
            "beneficiary_raw": "ENTIDAD BENEFICIARIA",
            "person_id": 5_543_201,
            "face_amount": Decimal("100.00"),
            "aid_equivalent": Decimal("100.00"),
            "aid_exceeds_face_amount": False,
            "instrument": 1,
            "instrument_raw": "SUBVENCION",
            "call_id": 1,
            "call_number": "NC1",
            "call_title": "CONVOCATORIA",
            "co_official_description": None,
            "level1": "ESTADO",
            "level2": "MINISTERIO DE X",
            "level3": "DIRECCION GENERAL DE Y",
            "invente_code": None,
            "url_br": None,
            "has_project": False,
            "content_hash": f"{900_000 + index:064x}",
            "row_hash": f"{900_000 + index:064x}",
            "source_url": SOURCE_URL,
            "parser_version": PARSER_VERSION,
        }
        base.update(changes)
        inserted.append(base)
    columns = list(inserted[0].keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO grants ({', '.join(columns)}) VALUES ({placeholders})",
            inserted,
        )


def _seed_contracts(conn, rows: list[dict]) -> None:
    """Inserts current rows of `contracts`, one dict per row over a minimal base."""
    inserted = []
    for index, changes in enumerate(rows):
        base = {
            "document_id": f"BOE-B-2025-{9_000 + index}",
            "lot": None,
            "awardee_raw": "Suministros de Prueba, S.A.",
            "awardee_nif": "A08435356",
            "award_amount": Decimal("1000.00"),
            "buyer_nif": "Q2826000H",
            "buyer_raw": "ORGANO DE PRUEBA",
            "buyer_nuts": "ES300",
            "department_code": "E05108",
            "department_raw": "MINISTERIO DE PRUEBA",
            "row_hash": f"{9_000 + index:064x}",
            "source_url": SOURCE_URL,
            "parser_version": PARSER_VERSION,
        }
        base.update(changes)
        inserted.append(base)
    columns = list(inserted[0].keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO contracts ({', '.join(columns)}) VALUES ({placeholders})",
            inserted,
        )


def _seed_l0_pages(
    conn, day_window: str, records: int, discarded_records: int, *, page: int = 0
):
    """Inserts an L0 page and returns `(page_size, page, fetched_at)`, the coordinates `quarantine`
    anchors to (FK `quarantine_l0_pages_fk`)."""
    page_size = max(100, records + discarded_records)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_pages (source, endpoint, day_window, page_size,"
            " total_elements, page, content, content_hash, records,"
            " discarded_records, source_url, parser_version) VALUES"
            " ('bdns', 'grants', %s, %s, %s, %s, '{}', %s, %s, %s, %s, %s)"
            " RETURNING fetched_at",
            (
                day_window,
                page_size,
                records + discarded_records,
                page,
                f"{abs(hash((day_window, page))):064x}",
                records,
                discarded_records,
                SOURCE_URL,
                PARSER_VERSION,
            ),
        )
        (fetched_at,) = cur.fetchone()
    return page_size, page, fetched_at


def _seed_quarantine(conn, n: int, *, day_window: str = "2025-01-15") -> None:
    """Leaves `n` open `quarantine` rows, each on its own L0 page: the FK requires it."""
    for i in range(n):
        page_size, page, fetched_at = _seed_l0_pages(
            conn, day_window, 0, 1, page=1000 + i
        )
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO quarantine (source, endpoint, day_window, page_size,"
                " page, fetched_at, position, invariant, detail,"
                " parser_version) VALUES"
                " ('bdns', 'grants', %s, %s, %s, %s, %s,"
                " 'missing_required_field', 'no amount', %s)",
                (day_window, page_size, page, fetched_at, i, PARSER_VERSION),
            )


def _seed_contract_quarantine(conn, n: int, *, day_window: str = "2025-01-15") -> None:
    """Leaves `n` open `contract_quarantine` rows, each on its own L0 document: the FK requires
    it, and `notice` is the only endpoint a `BOE-B-` id accepts."""
    for i in range(n):
        document_id = f"BOE-B-2025-{8_000 + i}"
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO l0_documents (source, endpoint, day_window,"
                " document_id, content, content_hash, source_url,"
                " parser_version) VALUES ('boe', 'notice', %s, %s,"
                " '<xml/>', %s, %s, %s) RETURNING fetched_at",
                (
                    day_window,
                    document_id,
                    f"{8_000 + i:064x}",
                    SOURCE_URL,
                    PARSER_VERSION,
                ),
            )
            (fetched_at,) = cur.fetchone()
            cur.execute(
                "INSERT INTO contract_quarantine (source, endpoint, day_window,"
                " document_id, fetched_at, invariant, detail,"
                " parser_version) VALUES ('boe', 'notice', %s, %s, %s,"
                " 'unreadable_xml', 'could not read', %s)",
                (day_window, document_id, fetched_at, PARSER_VERSION),
            )


def _seed_boe_observation(
    conn,
    day_window: str,
    *,
    declared: int | None = None,
    stored: int | None = None,
    outcome: str | None = None,
    error: str | None = None,
    summary_id: str | None = None,
    observed_at: str | None = None,
) -> None:
    """`observed_at` is explicit because `(day_window, observed_at)` is unique.

    `outcome` follows from the figures when not named. `failure` and `no_edition` carry no
    `declared` and must be asked for by name."""
    if outcome is None:
        outcome = "complete" if stored == declared else "incomplete"
    if outcome == "failure" and error is None:
        error = "UnreadableSummary"
    if outcome == "no_edition":
        summary_id = None
    elif summary_id is None:
        summary_id = f"BOE-S-{day_window[:4]}-1"
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO boe_observations (day_window, observed_at, outcome,"
            " summary_id, declared, stored, error) VALUES"
            " (%s, coalesce(%s, now()), %s, %s, %s, %s, %s)",
            (
                day_window,
                observed_at,
                outcome,
                summary_id,
                declared,
                stored,
                error,
            ),
        )


class TestTheRollupNeitherLosesNorMultipliesRows:
    def test_one_current_row_is_one_row_of_the_view(self, conn):
        # `face_amount` and `aid_equivalent` differ: the view serves the second, and with equal
        # values serving the face amount under that name would pass.
        _seed_grants(
            conn, [{"face_amount": Decimal("1000.00"), "aid_equivalent": Decimal("100.00")}]
        )
        assert _one(conn, "SELECT count(*) FROM v_grant_rollup") == 1
        assert _one(conn, "SELECT aid_equivalent FROM v_grant_rollup") == Decimal(
            "100.00"
        )

    def test_a_tombstone_does_not_come_out(self, conn):
        _seed_grants(conn, [{}])
        with conn.cursor() as cur:
            cur.execute("UPDATE grants SET valid_to = now()")
        assert _one(conn, "SELECT count(*) FROM v_grant_rollup") == 0

    def test_without_projected_dimension_the_money_stays_whole(self, conn):
        # With `grantor_spellings` empty the view keeps the N rows with a NULL `grantor_id`.
        _seed_grants(conn, [{}, {}, {}])
        rows = _everything(conn, "SELECT grantor_id FROM v_grant_rollup")
        assert len(rows) == 3
        assert all(grantor_id is None for (grantor_id,) in rows)

    def test_the_join_is_not_opened_by_level1_alone(self, conn):
        # Joining by `level1` alone loses no row, it invents them: two grantors under one
        # `level1` would each match every grant.
        _seed_grants(
            conn,
            [
                {"level2": "MINISTERIO DE X", "level3": "DIRECCION GENERAL DE Y"},
                {"level2": "MINISTERIO DE X", "level3": "DIRECCION GENERAL DE Z"},
            ],
        )
        project_grantors(conn)
        assert _one(conn, "SELECT count(*) FROM grantors") == 2
        assert _one(conn, "SELECT count(*) FROM v_grant_rollup") == 2

    def test_a_null_level3_finds_its_grantor(self, conn):
        # 251 of 41,170 January rows of the development database have a NULL `level3`.
        _seed_grants(conn, [{"level3": None}])
        project_grantors(conn)
        row = _row(conn, "SELECT grantor_id FROM v_grant_rollup")
        assert row[0] is not None


class TestTheAwardViewServesNoTombstones:
    """The mirror, for contracts, of `test_a_tombstone_does_not_come_out`: without the
    `valid_to IS NULL` of `v_award` every other test stayed green."""

    def test_a_tombstone_does_not_come_out(self, conn):
        _seed_contracts(conn, [{}])
        with conn.cursor() as cur:
            cur.execute("UPDATE contracts SET valid_to = now()")
        assert _one(conn, "SELECT count(*) FROM v_award") == 0

    def test_a_tombstone_does_not_enter_the_two_contract_figures(self, conn):
        # The tombstone has a masked NIF and 1,000 euros: if `v_award` served it, both the key
        # count and the two money figures would move.
        _seed_contracts(
            conn,
            [
                {"awardee_nif": "A08435356", "award_amount": Decimal("500.00")},
                {"awardee_nif": "****6603*", "award_amount": Decimal("1000.00")},
            ],
        )
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE contracts SET valid_to = now()"
                " WHERE awardee_nif = '****6603*'"
            )
        keys = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'contracts' AND figure = 'awardee without a key'"
            "   AND day_window IS NULL",
        )
        money = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'contracts' AND figure = 'money without a key'"
            "   AND day_window IS NULL",
        )
        assert keys == (Decimal("0"), Decimal("1"))
        assert money == (Decimal("0"), Decimal("500.00"))


class TestTheAwardViewDiscardsNoAwards:
    # Synthetic NULL (no row of the BOE fixture has one; the view must not drop it) and a mask,
    # as in 4 of its 30.
    @pytest.mark.parametrize(
        "nif, without_key", [(None, True), ("****6603*", True), ("A08435356", False)],
        ids=["null", "masked", "good"],
    )
    def test_every_award_comes_out_marked_by_its_key(self, conn, nif, without_key):
        _seed_contracts(conn, [{"awardee_nif": nif}])
        assert _row(conn, "SELECT awardee_nif, awardee_without_key FROM v_award") == (nif, without_key)


class TestTheDomainHasThreeStates:
    def test_without_a_row_in_buyers_it_is_null(self, conn):
        # `buyers` stays empty: `project_buyers` is never called.
        _seed_contracts(conn, [{"buyer_nif": "Q9999999X"}])
        row = _row(conn, "SELECT policy_domain FROM v_award")
        assert row[0] is None

    def test_unmapped_is_zero_and_not_null(self, conn):
        # A `department_code` outside `policy_domain.csv` enters as `0`, never NULL.
        _seed_contracts(conn, [{"department_code": "ZZZZZ"}])
        project_buyers(conn)
        row = _row(conn, "SELECT policy_domain FROM v_award")
        assert row[0] == 0

    def test_null_and_zero_are_not_the_same_row(self, conn):
        _seed_contracts(
            conn,
            [
                {"buyer_nif": "Q1111111A", "department_code": "E05108"},
                {"buyer_nif": None, "department_code": None},
            ],
        )
        project_buyers(conn)
        domains = {v for (v,) in _everything(conn, "SELECT policy_domain FROM v_award")}
        assert None in domains
        assert domains != {None}


class TestEveryFigureBringsItsDenominator:
    def test_no_denominator_comes_from_the_sum_of_the_numerator(self, conn):
        # The test runs its own query for each side instead of reusing the view's.
        _seed_grants(
            conn,
            [
                {"beneficiary_nif": None},
                {"beneficiary_nif": "Q2866001G"},
                {"beneficiary_nif": "Q2866001G"},
            ],
        )
        row = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = 'unattributed grants'"
            "   AND day_window IS NULL",
        )
        expected_numerator = _one(
            conn,
            "SELECT count(*) FROM grants"
            " WHERE valid_to IS NULL AND beneficiary_nif IS NULL",
        )
        expected_denominator = _one(
            conn, "SELECT count(*) FROM grants WHERE valid_to IS NULL"
        )
        assert row == (expected_numerator, expected_denominator)
        assert row == (1, 3)

    def test_quarantine_is_divided_by_what_was_attempted(self, conn):
        # 1 quarantined and 9 stored give 1/10, never 1/9: the denominator is what was attempted.
        _seed_grants(conn, [{} for _ in range(9)])
        _seed_quarantine(conn, 1)
        row = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = 'quarantine'"
            "   AND day_window IS NULL",
        )
        assert row == (Decimal("1"), Decimal("10"))

    def test_no_row_brings_a_percentage(self, conn):
        _seed_grants(conn, [{}])
        for numerator, denominator in _everything(
            conn, "SELECT numerator, denominator FROM v_coverage"
        ):
            assert denominator == 0 or 0 <= numerator <= denominator

    def test_awardee_without_key_counts_null_and_masked(self, conn):
        # The predicate lives twice, in `v_award` and `v_coverage`: a copy missing the
        # `LIKE '%*%'` half moves this numerator.
        _seed_contracts(
            conn,
            [
                {"awardee_nif": None},
                {"awardee_nif": "****6603*"},
                {"awardee_nif": "A08435356"},
            ],
        )
        row = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'contracts' AND figure = 'awardee without a key'"
            "   AND day_window IS NULL",
        )
        assert row == (Decimal("2"), Decimal("3"))

    def test_contract_quarantine_counts_notices_and_not_lots(self, conn):
        # The population is "BOE notices attempted": `contracts` is one row per award and
        # `contract_quarantine` one per notice. Three lots of one notice plus one quarantined
        # notice are two notices; `count(*)` would give 1/4.
        _seed_contracts(
            conn,
            [
                {"document_id": "BOE-B-2025-7001", "lot": "1"},
                {"document_id": "BOE-B-2025-7001", "lot": "2"},
                {"document_id": "BOE-B-2025-7001", "lot": "3"},
            ],
        )
        _seed_contract_quarantine(conn, 1)
        row = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'contracts' AND figure = 'quarantine'"
            "   AND day_window IS NULL",
        )
        assert row == (Decimal("1"), Decimal("2"))

    def test_a_buyer_without_domain_does_not_count_buyers_retained_at_zero(self, conn):
        # A buyer with no current contracts is retained with `current_contracts = 0`: it is not a
        # current buyer and must not enter either side of this figure.
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO buyers (buyer_nif, department_code,"
                " policy_domain, current_contracts,"
                " current_award_amount, spellings)"
                " VALUES (%s, %s, %s, %s, 0, 1)",
                [
                    ("Q1111111A", "E05108", 3, 5),
                    ("Q2222222B", "ZZZZZ", 0, 0),
                ],
            )
        row = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'contracts'"
            "   AND figure = 'buyer without a policy domain'"
            "   AND day_window IS NULL",
        )
        assert row == (Decimal("0"), Decimal("1"))

    def test_a_grant_without_grantor_has_its_own_companion(self, conn):
        # Companion of a served NULL: `v_grant_rollup.grantor_id` is NULL while the dimension is
        # not projected for the row.
        _seed_grants(conn, [{}, {}])
        project_grantors(conn)
        _seed_grants(conn, [{"id": 950_000, "grant_code": "V950000",
                             "level3": "DIRECCION GENERAL HUERFANA",
                             "content_hash": f"{950_000:064x}",
                             "row_hash": f"{950_000:064x}"}])
        row = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'grants'"
            "   AND figure = 'grantor missing from grantors'"
            "   AND day_window IS NULL",
        )
        assert row == (Decimal("1"), Decimal("3"))

    def test_a_contract_without_buyer_has_its_own_companion(self, conn):
        # A contract with no `buyer_nif` counts neither as "buyer missing from buyers" nor in any
        # metric by buyer.
        _seed_contracts(
            conn,
            [
                {"document_id": "BOE-B-2025-7201", "buyer_nif": "Q3333333C"},
                {"document_id": "BOE-B-2025-7202", "buyer_nif": None,
                 "department_code": None, "department_raw": None},
                {"document_id": "BOE-B-2025-7203", "buyer_nif": None,
                 "department_code": None, "department_raw": None},
            ],
        )
        row = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'contracts'"
            "   AND figure = 'contract without a buyer'"
            "   AND day_window IS NULL",
        )
        assert row == (Decimal("2"), Decimal("3"))

    def test_a_buyer_without_a_row_in_buyers_has_its_own_companion(self, conn):
        # A NULL `v_award.policy_domain` with a `buyer_nif` means a buyer the dimension does not
        # know yet, which is not "contract without a buyer".
        _seed_contracts(
            conn,
            [
                {"document_id": "BOE-B-2025-7101", "buyer_nif": "Q3333333C"},
                {"document_id": "BOE-B-2025-7102", "buyer_nif": None,
                 "department_code": None, "department_raw": None},
            ],
        )
        row = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'contracts'"
            "   AND figure = 'buyer missing from buyers'"
            "   AND day_window IS NULL",
        )
        assert row == (Decimal("1"), Decimal("2"))

    def test_a_lot_without_procedure_has_its_own_companion(self, conn):
        # Companion of the NULL row of `v_metric_procedure`. It counts lots, and here each notice
        # is one lot of one row.
        _seed_contracts(
            conn,
            [
                {"document_id": f"BOE-B-2025-{n}", "procedure_code": code,
                 "procedure_raw": text}
                for n, code, text in (
                    (7301, "1", "Abierto"), (7302, None, None),
                    (7303, None, None), (7304, None, None),
                )
            ],
        )
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE contracts SET valid_to = now()"
                " WHERE document_id = 'BOE-B-2025-7304'"
            )
        row = _row(
            conn,
            "SELECT numerator, denominator, population FROM v_coverage"
            " WHERE ledger = 'contracts'"
            "   AND figure = 'lot without a procedure'"
            "   AND day_window IS NULL",
        )
        assert row == (Decimal("2"), Decimal("3"), "current lots")

    def test_an_empty_population_gives_denominator_zero_and_not_a_row_less(self, conn):
        # Nothing seeded: `grants`, `quarantine` and `l0_pages` are empty.
        row = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = 'unattributed grants'"
            "   AND day_window IS NULL",
        )
        assert row == (Decimal("0"), Decimal("0"))


def _seed_entity(conn, nif: str, name: str, entity_kind: str) -> None:
    """An `entities` row with its observed spelling, which a deferred FK requires at COMMIT. A
    direct INSERT, so the kind is named here and not derived from the CSVs."""
    conn.execute(
        "INSERT INTO entities (nif, preferred_name, preferred_name_source,"
        "                     entity_kind)"
        " VALUES (%s, %s, 'bdns', %s)",
        (nif, name, entity_kind),
    )
    conn.execute(
        "INSERT INTO entity_names (entity_key, name_raw, source, occurrences)"
        " VALUES (%s, %s, 'bdns', 1)",
        ("nif:" + nif, name),
    )


class TestTheUnclassifiedKindIsCounted:
    """One entity `unclassified` and one `company`, a current grant of each, a third grant whose
    NIF has no entity, and tombstones that must count nowhere. The amounts differ so that a wrong
    sum cannot match by accident."""

    @pytest.fixture
    def seeded(self, conn):
        _seed_entity(conn, "N0085425G", "ENTIDAD SIN TIPO", "unclassified")
        _seed_entity(conn, "B96863766", "EMPRESA CON TIPO", "company")
        _seed_grants(
            conn,
            [
                {"beneficiary_nif": "N0085425G", "face_amount": Decimal("10.00"), "aid_equivalent": Decimal("10.00")},
                {"beneficiary_nif": "B96863766", "face_amount": Decimal("200.00"), "aid_equivalent": Decimal("200.00")},
                # No row in `entities`: the dimension has not seen it yet.
                {"beneficiary_nif": "A08435356", "face_amount": Decimal("3000.00"), "aid_equivalent": Decimal("3000.00")},
                # Tombstones, one for the NIF without a row and one for the untyped entity.
                {"beneficiary_nif": "A08435356", "face_amount": Decimal("40000.00"), "aid_equivalent": Decimal("40000.00")},
                {"beneficiary_nif": "N0085425G", "face_amount": Decimal("500000.00"), "aid_equivalent": Decimal("500000.00")},
            ],
        )
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE grants SET valid_to = now() WHERE id IN (900003, 900004)"
            )
        conn.commit()
        return conn

    def _row(self, conn, figure: str):
        rows = _everything(
            conn,
            "SELECT numerator, denominator, population FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = %s AND day_window IS NULL",
            (figure,),
        )
        assert len(rows) == 1, rows
        return rows[0]

    def test_beneficiary_without_kind_counts_entities_with_nif(self, seeded):
        assert self._row(seeded, "beneficiary without an entity kind") == (
            Decimal("1"),
            Decimal("2"),
            "entities with a NIF",
        )

    def test_an_entity_without_nif_does_not_enter_the_denominator(self, seeded):
        # The population is `entities with a NIF`: an entity known only by `person_id` stays out.
        seeded.execute(
            "INSERT INTO entities (person_id, preferred_name,"
            "                     preferred_name_source)"
            " VALUES (6276670, 'RYANAIR LTD', 'bdns')"
        )
        seeded.execute(
            "INSERT INTO entity_names (entity_key, name_raw, source, occurrences)"
            " VALUES ('idp:6276670', 'RYANAIR LTD', 'bdns', 1)"
        )
        numerator, denominator, _ = self._row(
            seeded, "beneficiary without an entity kind"
        )
        assert (numerator, denominator) == (Decimal("1"), Decimal("2"))

    def test_orphan_money_is_on_neither_side(self, seeded):
        numerator, denominator, population = self._row(
            seeded, "money of beneficiaries without a kind"
        )
        assert (numerator, denominator) == (Decimal("10.00"), Decimal("210.00"))
        # A `LEFT JOIN` would put the orphan in the denominator, and forgetting the tombstone
        # would put it in the numerator.
        assert denominator != Decimal("3210.00")
        assert numerator != Decimal("500010.00")
        assert population == "current aid_equivalent euros with a row in entities"

    def test_the_companion_counts_the_grant_without_a_row_in_entities(self, seeded):
        assert self._row(seeded, "beneficiary missing from entities") == (
            Decimal("1"),
            Decimal("3"),
            "current grants with a NIF",
        )

    def test_a_grant_without_nif_does_not_enter_the_companion(self, seeded):
        # The grant without a NIF has its own row, 'unattributed grants'.
        _seed_grants(
            seeded,
            [{"id": 900_010, "grant_code": "V900010", "beneficiary_nif": None,
              "content_hash": f"{900_010:064x}", "row_hash": f"{900_010:064x}"}],
        )
        numerator, denominator, _ = self._row(
            seeded, "beneficiary missing from entities"
        )
        assert (numerator, denominator) == (Decimal("1"), Decimal("3"))


def _seed_swept_window(
    conn, day_window: str, fetched_at: str, *, endpoint: str = GRANTS_ENDPOINT
) -> None:
    """A BDNS L0 page with a named `fetched_at`: the horizon of `v_publication_delay` is measured
    against the last fetch of each window. `v_swept_windows` counts only the sweep's endpoint."""
    conn.execute(
        "INSERT INTO l0_pages (source, endpoint, day_window, page_size,"
        " total_elements, page, fetched_at, content, content_hash, records,"
        " discarded_records, source_url, parser_version) VALUES"
        " ('bdns', %s, %s, 100, 1, 0, %s, '{}', %s, 1, 0, %s, %s)",
        (endpoint, day_window, fetched_at,
         f"{abs(hash((endpoint, day_window, fetched_at))):064x}",
         SOURCE_URL, PARSER_VERSION),
    )


def _grants_with_delays(month_and_delays, *, since: int = 0) -> list[dict]:
    """One grant per delay: `[("2025-03-10", [5, 30])]` is two grants of 10 March registered 5 and
    30 days later."""
    rows: list[dict] = []
    for day, delays in month_and_delays:
        granted = date.fromisoformat(day)
        for delay in delays:
            key = 910_000 + since + len(rows)
            rows.append(
                {
                    "id": key,
                    "grant_code": f"V{key}",
                    "grant_date": granted,
                    "registration_date": granted + timedelta(days=delay),
                    "content_hash": f"{key:064x}",
                    "row_hash": f"{key:064x}",
                }
            )
    return rows


def _month(conn, month: str) -> dict:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM v_publication_delay WHERE month = %s", (month,))
        rows = cur.fetchall()
        names = [d.name for d in cur.description]
    assert len(rows) == 1, rows
    return dict(zip(names, rows[0]))


class TestTheDelayIsServedByGrantMonth:
    """All synthetic: a young month and a partial sweep do not exist in the loaded data."""

    def test_the_quantiles_are_observed_values(self, conn):
        # With `{1, 10}` `percentile_disc(0.5)` gives 1 and `percentile_cont` 5.5.
        _seed_grants(conn, _grants_with_delays([("2025-02-10", [1, 10])]))
        row = _month(conn, "2025-02")
        assert row["delay_p50"] == 1
        assert row["delay_p90"] == 10
        assert (row["min_delay"], row["max_delay"]) == (1, 10)
        assert row["grants"] == 2

    def test_tombstones_enter_neither_the_tally_nor_the_quantiles(self, conn):
        _seed_grants(
            conn,
            _grants_with_delays(
                [("2025-02-10", [1, 10, 500]), ("2025-05-10", [7])]
            ),
        )
        with conn.cursor() as cur:
            # The 500-day grant and the only one of May become tombstones.
            cur.execute(
                "UPDATE grants SET valid_to = now() WHERE id IN (910002, 910003)"
            )
        row = _month(conn, "2025-02")
        assert row["grants"] == 2
        assert (row["max_delay"], row["delay_p90"]) == (10, 10)
        assert _everything(
            conn, "SELECT month FROM v_publication_delay WHERE month = '2025-05'"
        ) == []

    def test_the_horizon_is_that_of_the_worst_fetched_window(self, conn):
        # The window of day 1 was last fetched on 30 April (60 days), the window of day 31 on 5
        # and 20 April (the last one counts: 20 days). The month's horizon is the worst, 20.
        _seed_swept_window(conn, "2025-03-01", "2025-04-30T12:00:00Z")
        _seed_swept_window(conn, "2025-03-31", "2025-04-05T12:00:00Z")
        _seed_swept_window(conn, "2025-03-31", "2025-04-20T12:00:00Z")
        _seed_grants(conn, _grants_with_delays([("2025-03-10", [5, 10])]))
        row = _month(conn, "2025-03")
        assert row["horizon_days"] == 20
        assert (row["swept_windows"], row["days_in_month"]) == (2, 31)
        # p90 = 10 < 20: a real quantile.
        assert row["p90_censored"] is False

    def test_a_p90_that_reaches_the_horizon_is_marked(self, conn):
        _seed_swept_window(conn, "2025-03-01", "2025-04-30T12:00:00Z")
        _seed_swept_window(conn, "2025-03-31", "2025-04-20T12:00:00Z")
        _seed_grants(conn, _grants_with_delays([("2025-03-10", [5, 30])]))
        row = _month(conn, "2025-03")
        assert (row["delay_p90"], row["horizon_days"]) == (30, 20)
        assert row["p90_censored"] is True

    def test_a_p90_equal_to_the_horizon_is_also_marked(self, conn):
        _seed_swept_window(conn, "2025-03-31", "2025-04-20T12:00:00Z")
        _seed_grants(conn, _grants_with_delays([("2025-03-10", [5, 20])]))
        row = _month(conn, "2025-03")
        assert (row["delay_p90"], row["horizon_days"]) == (20, 20)
        assert row["p90_censored"] is True

    def test_a_month_without_swept_window_has_no_horizon_or_mark(self, conn):
        # With no window nothing is known: NULL, never `false`, hence `is None`.
        _seed_swept_window(conn, "2025-03-31", "2025-04-20T12:00:00Z")
        _seed_grants(conn, _grants_with_delays([("2025-02-10", [1, 10])]))
        row = _month(conn, "2025-02")
        assert row["horizon_days"] is None
        assert row["p90_censored"] is None
        assert (row["swept_windows"], row["days_in_month"]) == (0, 28)
        assert _one(
            conn,
            "SELECT count(*) FROM v_publication_delay"
            " WHERE month = '2025-02' AND horizon_days IS NULL"
            "   AND p90_censored IS NULL",
        ) == 1

    def test_the_negative_delay_is_counted_over_current_ones(self, conn):
        # One current negative, two current positives, and a negative tombstone that counts nowhere.
        _seed_grants(
            conn, _grants_with_delays([("2025-01-10", [-3, 4, 9, -8])])
        )
        with conn.cursor() as cur:
            cur.execute("UPDATE grants SET valid_to = now() WHERE id = 910003")
        rows = _everything(
            conn,
            "SELECT numerator, denominator, population FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = 'negative delay'"
            "   AND day_window IS NULL",
        )
        assert rows == [(Decimal("1"), Decimal("3"), "current grants")]

    def test_the_windows_of_the_month_go_to_month_grain(self, conn):
        # Two swept windows of January over 31 days; the one fetched twice is still one.
        _seed_swept_window(conn, "2025-01-01", "2025-02-01T12:00:00Z")
        _seed_swept_window(conn, "2025-01-01", "2025-02-02T12:00:00Z")
        _seed_swept_window(conn, "2025-01-15", "2025-02-01T12:00:00Z")
        _seed_grants(conn, _grants_with_delays([("2025-01-10", [3])]))
        rows = _everything(
            conn,
            "SELECT day_window, numerator, denominator, population FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = 'windows of the month swept'",
        )
        assert rows == [
            ("2025-01", Decimal("2"), Decimal("31"), "days of the award month")
        ]


    def test_the_horizon_does_not_depend_on_the_session_time_zone(self, conn):
        # 23:30 UTC on 14 September is already the 15th in Madrid. The horizon is a property of
        # the data: a bare `::date` over the `timestamptz` would give 15 there.
        _seed_swept_window(conn, "2026-08-31", "2026-09-14 23:30:00+00")
        _seed_grants(conn, _grants_with_delays([("2026-08-10", [3])]))
        horizons = {}
        try:
            for zone in ("Europe/Madrid", "UTC"):
                conn.execute(f"SET TimeZone = '{zone}'")
                horizons[zone] = _month(conn, "2026-08")["horizon_days"]
        finally:
            conn.execute("RESET TimeZone")
        assert horizons == {"Europe/Madrid": 14, "UTC": 14}

    def test_a_window_of_another_endpoint_is_not_a_sweep(self, conn):
        # A page of another BDNS endpoint says nothing about the grants of March. Fetched after 5
        # days, it would pull the horizon down to 5 and count 2 windows.
        _seed_swept_window(
            conn, "2025-03-26", "2025-03-31T12:00:00Z",
            endpoint="grandesbeneficiarios/busqueda",
        )
        _seed_swept_window(conn, "2025-03-31", "2025-04-20T12:00:00Z")
        _seed_grants(conn, _grants_with_delays([("2025-03-10", [5])]))
        row = _month(conn, "2025-03")
        assert (row["swept_windows"], row["horizon_days"]) == (1, 20)
        assert _everything(
            conn,
            "SELECT month, swept_windows FROM v_swept_windows",
        ) == [("2025-03", 1)]

    def test_a_window_of_a_day_that_has_not_arrived_is_not_a_sweep(self, conn):
        # A window of 2035 fetched today was last fetched before its day: not a sweep, and
        # counting it would give a negative horizon.
        conn.execute(
            "INSERT INTO l0_pages (source, endpoint, day_window, page_size,"
            " total_elements, page, content, content_hash, records,"
            " discarded_records, source_url, parser_version) VALUES"
            " ('bdns', %s, '2035-01-15', 100, 1, 0, '{}', %s, 1, 0, %s, %s)",
            (GRANTS_ENDPOINT, f"{2035:064x}", SOURCE_URL, PARSER_VERSION),
        )
        _seed_grants(conn, _grants_with_delays([("2035-01-10", [3])]))
        row = _month(conn, "2035-01")
        assert row["horizon_days"] is None
        assert row["swept_windows"] == 0
        assert row["p90_censored"] is None

    def test_a_swept_month_without_grants_comes_out_in_coverage(self, conn):
        # `v_coverage` reads `v_swept_windows` and not `v_publication_delay`: a swept month that
        # brought no grant still comes out.
        _seed_swept_window(conn, "2025-05-01", "2025-06-01T12:00:00Z")
        _seed_swept_window(conn, "2025-05-02", "2025-06-01T12:00:00Z")
        rows = _everything(
            conn,
            "SELECT day_window, numerator, denominator, population FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = 'windows of the month swept'",
        )
        assert rows == [
            ("2025-05", Decimal("2"), Decimal("31"), "days of the award month")
        ]
        assert _everything(
            conn, "SELECT month FROM v_publication_delay WHERE month = '2025-05'"
        ) == []


class TestTheTwoGrains:
    def test_the_windows_add_up_to_the_windowless_row(self, conn):
        # The windowless row and the sum of the per-window rows are one fact at two grains.
        _seed_l0_pages(conn, "2025-01-01", 100, 5)
        _seed_l0_pages(conn, "2025-01-02", 50, 3)
        total = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = 'L0 discards'"
            "   AND day_window IS NULL",
        )
        per_window = _row(
            conn,
            "SELECT sum(numerator), sum(denominator) FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = 'L0 discards'"
            "   AND day_window IS NOT NULL",
        )
        assert total == per_window
        assert total == (Decimal("8"), Decimal("158"))

    def test_the_view_does_not_convert_the_window_to_a_date(self, conn):
        # The view treats `day_window` as text: converting it would fail on any other shape.
        definition = _row(conn, "SELECT pg_get_viewdef('v_coverage'::regclass)")[0]
        # The only literals it casts to date are the bounds of an unset period.
        converted = set(re.findall(r"('[^']*'|[\w.]+\)?)::date\b", definition))
        assert converted <= {"'-infinity'", "'infinity'"}, converted
        # `v_swept_windows` does cast `day_window::date`, hidden from the definition above. It is
        # safe because of this CHECK, which holds the shape and not the calendar.
        assert _everything(
            conn,
            "SELECT conname FROM pg_constraint"
            " WHERE conrelid = 'l0_pages'::regclass"
            "   AND conname = 'l0_pages_window_is_iso_date'",
        ) == [("l0_pages_window_is_iso_date",)]

    def test_summary_completeness_takes_the_last_observation(self, conn):
        # The last observation is the incomplete one, with two different figures so that swapping
        # numerator and denominator shows.
        _seed_boe_observation(
            conn, "2025-03-12", declared=10, stored=10,
            observed_at="2025-03-12T10:00:00Z",
        )
        _seed_boe_observation(
            conn, "2025-03-12", declared=10, stored=7,
            observed_at="2025-03-12T18:00:00Z",
        )
        row = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'contracts' AND figure = 'summary completeness'"
            "   AND day_window = '2025-03-12'",
        )
        assert row == (Decimal("7"), Decimal("10"))


class TestADarkDayIsSeenAndCounted:
    """`failure` and `no_edition` carry no `declared`, so the completeness figure cannot serve
    them. A day whose latest observation failed is counted in its own figure instead."""

    def test_a_window_with_only_a_failure_does_not_come_out_in_completeness(self, conn):
        _seed_boe_observation(
            conn, "2025-03-13", outcome="failure",
            observed_at="2025-03-13T10:00:00Z",
        )
        rows = _everything(
            conn,
            "SELECT 1 FROM v_coverage WHERE ledger = 'contracts'"
            "   AND figure = 'summary completeness'"
            "   AND day_window = '2025-03-13'",
        )
        assert rows == []

    def test_a_window_with_only_a_failure_is_counted_in_its_figure(self, conn):
        _seed_boe_observation(
            conn, "2025-03-13", outcome="failure",
            observed_at="2025-03-13T10:00:00Z",
        )
        _seed_boe_observation(
            conn, "2025-03-14", declared=5, stored=5,
            observed_at="2025-03-14T10:00:00Z",
        )
        row = _row(
            conn,
            "SELECT numerator, denominator, population FROM v_coverage"
            " WHERE ledger = 'contracts'"
            "   AND figure = 'windows whose latest observation failed'"
            "   AND day_window IS NULL",
        )
        assert row == (Decimal("1"), Decimal("2"), "observed BOE windows")

    def test_an_old_success_does_not_hide_a_new_failure(self, conn):
        # Filtering `declared IS NOT NULL` inside the `DISTINCT ON` would keep serving the
        # morning's 3/5 and hide the evening's failure.
        _seed_boe_observation(
            conn, "2025-03-13", declared=5, stored=3,
            observed_at="2025-03-13T10:00:00Z",
        )
        _seed_boe_observation(
            conn, "2025-03-13", outcome="failure",
            observed_at="2025-03-13T18:00:00Z",
        )
        completeness = _everything(
            conn,
            "SELECT 1 FROM v_coverage WHERE ledger = 'contracts'"
            "   AND figure = 'summary completeness'"
            "   AND day_window = '2025-03-13'",
        )
        failures = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'contracts'"
            "   AND figure = 'windows whose latest observation failed'"
            "   AND day_window IS NULL",
        )
        assert completeness == []
        assert failures == (Decimal("1"), Decimal("1"))

    def test_a_day_without_edition_does_not_come_out_in_completeness_either(self, conn):
        # A day without edition has no denominator, and is not a failure either.
        _seed_boe_observation(
            conn, "2025-01-05", outcome="no_edition",
            observed_at="2025-01-05T10:00:00Z",
        )
        completeness = _everything(
            conn,
            "SELECT 1 FROM v_coverage WHERE ledger = 'contracts'"
            "   AND figure = 'summary completeness'"
            "   AND day_window = '2025-01-05'",
        )
        failures = _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = 'contracts'"
            "   AND figure = 'windows whose latest observation failed'"
            "   AND day_window IS NULL",
        )
        assert completeness == []
        assert failures == (Decimal("0"), Decimal("1"))


def _enqueue(conn, source: str, states: list[str]) -> None:
    """One `work_queue` row per state, on consecutive days of January 2025, by raw INSERT."""
    with conn.cursor() as cur:
        for day, state in enumerate(states, start=1):
            cur.execute(
                "INSERT INTO work_queue"
                " (source, day_window, state, attempts, last_error, claimed_at)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    source,
                    f"2025-01-{day:02d}",
                    state,
                    5 if state == "dead_letter" else 0,
                    "TransportError" if state == "dead_letter" else None,
                    "2026-09-23T10:00:00Z" if state == "in_progress" else None,
                ),
            )


def _dead_letter(conn, ledger: str):
    return _everything(
        conn,
        "SELECT numerator, denominator, population FROM v_coverage"
        " WHERE ledger = %s AND figure = 'days in dead_letter'",
        (ledger,),
    )


class TestADeadDayIsCountedAndNotDeleted:
    """Days that exhausted their attempts are a companion of their ledger in `v_coverage`:
    `dead_letter` rows over every row of that source."""

    def test_the_denominator_is_all_states(self, conn):
        # Two `failed` and one `dead_letter`: counting the wrong state gives 2/6.
        _enqueue(
            conn, "bdns",
            ["pending", "in_progress", "done", "failed", "failed", "dead_letter"],
        )
        assert _dead_letter(conn, "grants") == [
            (Decimal("1"), Decimal("6"), "queued BDNS days")
        ]

    def test_the_empty_queue_gives_zero_of_zero_and_not_a_row_less(self, conn):
        assert _dead_letter(conn, "grants") == [
            (Decimal("0"), Decimal("0"), "queued BDNS days")
        ]
        assert _dead_letter(conn, "contracts") == [
            (Decimal("0"), Decimal("0"), "queued BOE days")
        ]

    def test_each_ledger_counts_only_its_source(self, conn):
        # The two ledgers are never added: a dead BDNS day is not a BOE one.
        _enqueue(conn, "bdns", ["dead_letter", "done", "done"])
        _enqueue(conn, "boe", ["dead_letter", "dead_letter", "failed", "done"])
        assert _dead_letter(conn, "grants") == [
            (Decimal("1"), Decimal("3"), "queued BDNS days")
        ]
        assert _dead_letter(conn, "contracts") == [
            (Decimal("2"), Decimal("4"), "queued BOE days")
        ]

    def test_it_goes_without_window(self, conn):
        _enqueue(conn, "boe", ["dead_letter"])
        rows = _everything(
            conn,
            "SELECT ledger, day_window FROM v_coverage"
            " WHERE figure = 'days in dead_letter' ORDER BY ledger",
        )
        assert rows == [("contracts", None), ("grants", None)]


class TestTheCompanions:
    def test_grants_brings_all_its_companions(self, conn):
        figures = {
            figure
            for (figure,) in _everything(
                conn,
                "SELECT DISTINCT figure FROM v_coverage WHERE ledger = 'grants'"
                "   AND day_window IS NULL",
            )
        }
        assert figures == {
            "quarantine",
            # Companion of quarantine: records that still have a current version in `grants`.
            "quarantine with a current grant",
            # L0 windows that L1 does not reflect.
            "L0 windows not reflected in L1",
            "unattributed grants",
            "unattributed money",
            "aid above face amount",
            "L0 discards",
            "grantor missing from grantors",
            # The unknown kind, its money and the companion of the JOIN the money does.
            "beneficiary without an entity kind",
            "money of beneficiaries without a kind",
            "beneficiary missing from entities",
            # 'windows of the month swept' is at month grain, so it is not in this set.
            "negative delay",
            # What the source withdrew after publishing it.
            "withdrawn records",
            "withdrawn money",
            # BDNS days that exhausted their attempts.
            "days in dead_letter",
            # Calls with no route and their money: what `v_metric_route` leaves out.
            "call without a classified route",
            "money of calls without a route",
        }

    @pytest.mark.parametrize(
        "figure", ["quarantine", "L0 formalizations with neither contract nor quarantine"]
    )
    def test_contracts_brings(self, conn, figure):
        rows = _everything(
            conn,
            "SELECT 1 FROM v_coverage WHERE ledger = 'contracts'"
            "   AND figure = %s AND day_window IS NULL",
            (figure,),
        )
        assert rows == [(1,)]

    def test_contracts_brings_no_soft_flag(self, conn):
        # There is no second amount to compare with: a 0/30 would claim the check was made.
        rows = _everything(
            conn,
            "SELECT 1 FROM v_coverage WHERE ledger = 'contracts'"
            "   AND figure = 'aid above face amount'",
        )
        assert rows == []

    def test_each_served_view_has_a_ledger_in_coverage(self, conn):
        # A materialized view would not appear in `information_schema.views`, so this also holds
        # that no serving view is materialized.
        views = {
            name
            for (name,) in _everything(
                conn,
                "SELECT table_name FROM information_schema.views"
                " WHERE left(table_name, 2) = 'v_'",
            )
        }
        assert views == {
            "v_grant_rollup",
            "v_award",
            "v_coverage",
            # Its ledger in `v_coverage` is 'windows of the month swept' and 'negative delay'.
            "v_publication_delay",
            # The window aggregate; same ledger as above.
            "v_swept_windows",
            # The metrics. Their ledger is their first column, and `test_metrics_schema.py`
            # requires rows in `v_coverage` for each ledger served.
            "v_metric_grantor_concentration",
            "v_metric_beneficiary_dependency",
            "v_metric_repeated_pairs",
            "v_metric_composition",
            "v_metric_month_end",
            "v_metric_buyer_concentration",
            "v_metric_overlap",
            # Procedure mix (contracts); its NULL has 'lot without a procedure'.
            "v_metric_procedure",
            # Route per call (grants); what has no route is counted by
            # 'call without a classified route' and its money.
            "v_call_route",
            "v_metric_route",
            # The two pieces of the metrics' period. They serve no figure and carry no `ledger`.
            "v_period",
            "v_published_notice",
            # Contract top 3, dependency and pairs; 'awardee without a key' and
            # 'money without a key' count what they leave out.
            "v_metric_buyer_concentration_top3",
            "v_metric_awardee_dependency",
            "v_metric_buyer_awardee_pairs",
            # Delay per grantor (grants); 'grantor missing from grantors' counts what it leaves out.
            "v_grantor_delay",
            # CPV and SME mark. Their companions are in `v_coverage_pages`, outside `v_coverage`
            # so that the chat's figures do not move.
            "v_notice_cpv",
            "v_sme_award",
            "v_coverage_pages",
            "v_metric_cpv",
            "v_metric_sme",
            # The current L0 snapshot of each window, read by `v_coverage` and `v_swept_windows`.
            "v_l0_snapshot",
            # Each current grant with its recipient's key, read by the grant metrics.
            "v_grant_key",
        }, (
            "a serving view outside this set is missing its ledger in `v_coverage`: add its name "
            "here and give it the companions its served NULLs need"
        )


# --------------------------------------------- what was withdrawn


class TestWhatIsWithdrawnIsCountedAndDoesNotDisappear:
    """A tombstone with no current version behind it is a withdrawn record, and its money is that
    of its last version. With an empty table it is 0/0 and not an absence."""

    def _pair(self, conn, ledger, figure):
        return _row(
            conn,
            "SELECT numerator, denominator FROM v_coverage"
            " WHERE ledger = %s AND figure = %s AND day_window IS NULL",
            (ledger, figure),
        )

    def test_a_tombstone_without_current_counts_as_withdrawn_with_its_money(self, conn):
        _seed_grants(
            conn,
            [
                {"valid_from": "2026-09-14", "valid_to": None},
                {"valid_from": "2026-09-14", "valid_to": None},
                {"grant_code": "V777", "face_amount": Decimal("300.00"),
                 "aid_equivalent": Decimal("300.00"),
                 "valid_from": "2026-09-14", "valid_to": "2026-09-23"},
            ],
        )
        assert self._pair(conn, "grants", "withdrawn records") == (Decimal("1"), Decimal("3"))
        assert self._pair(conn, "grants", "withdrawn money") == (Decimal("300.00"), Decimal("500.00"))

    def test_a_tombstone_followed_by_a_current_version_is_not_a_withdrawal(self, conn):
        # A code that came back with another amount: the money of the last version counts.
        _seed_grants(
            conn,
            [
                {"grant_code": "V777", "face_amount": Decimal("300.00"),
                 "aid_equivalent": Decimal("300.00"),
                 "valid_from": "2026-09-14", "valid_to": "2026-09-23"},
                {"grant_code": "V777", "face_amount": Decimal("140.00"),
                 "aid_equivalent": Decimal("140.00"),
                 "valid_from": "2026-09-24", "valid_to": None},
            ],
        )
        assert self._pair(conn, "grants", "withdrawn records") == (Decimal("0"), Decimal("1"))
        assert self._pair(conn, "grants", "withdrawn money") == (Decimal("0"), Decimal("140.00"))

    def test_contracts_by_document_and_lot(self, conn):
        _seed_contracts(
            conn,
            [
                {"document_id": "BOE-B-2025-1", "lot": "1",
                 "valid_from": "2026-09-14", "valid_to": None},
                {"document_id": "BOE-B-2025-1", "lot": "2",
                 "award_amount": Decimal("250.00"),
                 "valid_from": "2026-09-14", "valid_to": "2026-09-23"},
                {"document_id": "BOE-B-2025-2", "valid_from": "2026-09-14", "valid_to": None},
            ],
        )
        assert self._pair(conn, "contracts", "withdrawn records") == (Decimal("1"), Decimal("3"))
        assert self._pair(conn, "contracts", "withdrawn money") == (Decimal("250.00"), Decimal("2250.00"))

    def test_with_empty_tables_it_gives_zero_of_zero_and_not_an_absence(self, conn):
        for ledger in ("grants", "contracts"):
            assert self._pair(conn, ledger, "withdrawn records") == (Decimal("0"), Decimal("0"))
            assert self._pair(conn, ledger, "withdrawn money") == (Decimal("0"), Decimal("0"))


# ------------------------------- each page counts once


def _seed_fetch(
    conn,
    day_window: str,
    *,
    fetched_at: str,
    records: int,
    discarded: int,
    total_elements: int,
    page: int = 0,
    page_size: int = 100,
    endpoint: str = GRANTS_ENDPOINT,
) -> None:
    """One fetch of an L0 page with a named `fetched_at`: here the time of the fetch is the data,
    and `_seed_l0_pages` leaves `now()`, constant within a transaction. `content_hash` only has to
    look like a sha256."""
    fingerprint = hashlib.sha256(
        repr((endpoint, day_window, page_size, page, fetched_at)).encode()
    ).hexdigest()
    conn.execute(
        "INSERT INTO l0_pages (source, endpoint, day_window, page_size,"
        " total_elements, page, fetched_at, content, content_hash, records,"
        " discarded_records, source_url, parser_version) VALUES"
        " ('bdns', %s, %s, %s, %s, %s, %s, '{}', %s, %s, %s, %s, %s)",
        (endpoint, day_window, page_size, total_elements, page, fetched_at,
         fingerprint, records, discarded, SOURCE_URL, PARSER_VERSION),
    )


def _l0_discards(conn) -> dict:
    """The 'L0 discards' rows of `v_coverage`, `day_window -> (numerator, denominator)`; the row of
    the whole population goes under `None`."""
    return {
        day_window: (numerator, denominator)
        for day_window, numerator, denominator in _everything(
            conn,
            "SELECT day_window, numerator, denominator FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = 'L0 discards'",
        )
    }


class TestEveryPageCountsOnce:
    """`l0_pages` is append-only, so 'L0 discards' counts the last fetch of each page of the
    current snapshot of its window: the rule of `redacted_pages._current_snapshot`, checked here
    in both its copies.

    The `id DESC` that picks the last fetch of a page cannot be seen by a test: the grain of
    `l0_pages` forbids two fetches of one page at the same time."""

    def test_a_page_saved_twice_counts_one(self, conn):
        # Page 0 of 2025-02-03 was fetched twice. Adding every fetch, the window would read
        # 21 / 206 and the total 23 / 248.
        _seed_fetch(conn, "2025-02-03", fetched_at="2026-09-14T10:00:00Z",
                    page_size=200,
                    records=90, discarded=10, total_elements=100)
        _seed_fetch(conn, "2025-02-03", fetched_at="2026-09-23T11:00:00Z",
                    page_size=200,
                    records=95, discarded=11, total_elements=106)
        _seed_fetch(conn, "2025-02-04", fetched_at="2026-09-14T10:00:00Z",
                    records=40, discarded=2, total_elements=42)
        rows = _l0_discards(conn)
        assert rows["2025-02-03"] == (Decimal("11"), Decimal("106"))
        assert rows["2025-02-04"] == (Decimal("2"), Decimal("42"))
        assert rows[None] == (Decimal("13"), Decimal("148"))
        assert len(rows) == 3
        # The other copy of the rule, on the same double fetch.
        python = coverage(conn, day_window="2025-02-03")
        assert (python["discarded"], python["received"]) == (11, 106)

    def test_the_fetch_that_counts_is_the_last_and_not_the_last_inserted(self, conn):
        # The newest fetch is inserted first (lowest `id`), so ordering by `id` alone or by
        # `fetched_at ASC` would serve the old one.
        _seed_fetch(conn, "2025-02-03", fetched_at="2026-09-23T11:00:00Z",
                    page_size=200,
                    records=95, discarded=11, total_elements=106)
        _seed_fetch(conn, "2025-02-03", fetched_at="2026-09-14T10:00:00Z",
                    page_size=200,
                    records=90, discarded=10, total_elements=100)
        rows = _l0_discards(conn)
        assert rows["2025-02-03"] == (Decimal("11"), Decimal("106"))
        assert rows[None] == (Decimal("11"), Decimal("106"))
        # Ordering step 2 of `_current_snapshot` by `id` alone turns only this assertion red.
        python = coverage(conn, day_window="2025-02-03")
        assert (python["discarded"], python["received"]) == (11, 106)

    def test_only_the_current_snapshot_counts(self, conn):
        # Fetched with `page_size` 100 (pages 0 and 1) and then 200: only the 200 snapshot counts.
        # Keeping page 1 of the old one gives 17 / 202, adding everything 27 / 402.
        _seed_fetch(conn, "2025-02-05", fetched_at="2026-09-14T10:00:00Z",
                    page=0, page_size=100,
                    records=90, discarded=10, total_elements=150)
        _seed_fetch(conn, "2025-02-05", fetched_at="2026-09-14T10:00:05Z",
                    page=1, page_size=100,
                    records=45, discarded=5, total_elements=150)
        _seed_fetch(conn, "2025-02-05", fetched_at="2026-09-23T11:00:00Z",
                    page=0, page_size=200,
                    records=140, discarded=12, total_elements=152)
        rows = _l0_discards(conn)
        assert rows["2025-02-05"] == (Decimal("12"), Decimal("152"))
        assert rows[None] == (Decimal("12"), Decimal("152"))

    def test_each_window_is_the_coverage_of_redacted_pages(self, conn):
        # Four windows, each adding up to its `total_elements` so that `coverage()` does not
        # raise: repaginated with another total, one page saved twice with the same figures,
        # re-cut from 100 to 200, and a single fetch.
        for fetched_at, pages, total in (
            ("2026-09-14T10:00:00Z", ((95, 5), (48, 2)), 150),
            ("2026-09-23T11:00:00Z", ((94, 6), (49, 2)), 151),
        ):
            for page, (records, discarded) in enumerate(pages):
                _seed_fetch(conn, "2025-03-03", fetched_at=fetched_at,
                            page=page, records=records,
                            discarded=discarded, total_elements=total)
        for fetched_at in ("2026-09-12T09:09:18Z", "2026-09-12T09:09:37Z"):
            _seed_fetch(conn, "2025-03-04", fetched_at=fetched_at,
                        records=58, discarded=42, total_elements=100)
        _seed_fetch(conn, "2025-03-05", fetched_at="2026-09-14T10:00:00Z",
                    page=0, page_size=100,
                    records=90, discarded=10, total_elements=150)
        _seed_fetch(conn, "2025-03-05", fetched_at="2026-09-14T10:00:05Z",
                    page=1, page_size=100,
                    records=40, discarded=10, total_elements=150)
        _seed_fetch(conn, "2025-03-05", fetched_at="2026-09-23T11:00:00Z",
                    page=0, page_size=200,
                    records=140, discarded=11, total_elements=151)
        _seed_fetch(conn, "2025-03-06", fetched_at="2026-09-14T10:00:00Z",
                    records=30, discarded=3, total_elements=33)

        rows = _l0_discards(conn)
        day_windows = ("2025-03-03", "2025-03-04", "2025-03-05", "2025-03-06")
        assert set(rows) == {None, *day_windows}
        expected = {}
        for day_window in day_windows:
            python = coverage(conn, day_window=day_window)
            expected[day_window] = (
                Decimal(python["discarded"]),
                Decimal(python["received"]),
            )
            assert rows[day_window] == expected[day_window], day_window
        assert rows[None] == (
            sum(numerator for numerator, _ in expected.values()),
            sum(denominator for _, denominator in expected.values()),
        )
        # The figures written out, so a change of rule in `coverage()` cannot keep this green.
        assert expected == {
            "2025-03-03": (Decimal("8"), Decimal("151")),
            "2025-03-04": (Decimal("42"), Decimal("100")),
            "2025-03-05": (Decimal("11"), Decimal("151")),
            "2025-03-06": (Decimal("3"), Decimal("33")),
        }

    def test_deduplication_does_not_cross_endpoints(self, conn):
        # Same `(day_window, page_size, page)` under two endpoints: two pages, both count.
        _seed_fetch(conn, "2025-02-06", fetched_at="2026-09-14T10:00:00Z",
                    records=20, discarded=2, total_elements=22)
        _seed_fetch(conn, "2025-02-06", fetched_at="2026-09-14T10:00:00Z",
                    endpoint="grants",
                    records=30, discarded=3, total_elements=33)
        rows = _l0_discards(conn)
        assert rows["2025-02-06"] == (Decimal("5"), Decimal("55"))
        assert rows[None] == (Decimal("5"), Decimal("55"))

    def test_the_windows_add_up_to_the_windowless_row_with_rerequested_pages(self, conn):
        # With repeated fetches the two grains are still one fact.
        _seed_fetch(conn, "2025-02-03", fetched_at="2026-09-14T10:00:00Z",
                    page_size=200,
                    records=90, discarded=10, total_elements=100)
        _seed_fetch(conn, "2025-02-03", fetched_at="2026-09-23T11:00:00Z",
                    page_size=200,
                    records=95, discarded=11, total_elements=106)
        _seed_fetch(conn, "2025-02-05", fetched_at="2026-09-14T10:00:00Z",
                    page=1, page_size=100,
                    records=45, discarded=5, total_elements=150)
        _seed_fetch(conn, "2025-02-05", fetched_at="2026-09-23T11:00:00Z",
                    page=0, page_size=200,
                    records=140, discarded=12, total_elements=152)
        _seed_fetch(conn, "2025-02-04", fetched_at="2026-09-14T10:00:00Z",
                    records=40, discarded=2, total_elements=42)
        rows = _l0_discards(conn)
        total = rows.pop(None)
        assert total == (
            sum(numerator for numerator, _ in rows.values()),
            sum(denominator for _, denominator in rows.values()),
        )
        assert total == (Decimal("25"), Decimal("300"))

    def test_with_an_empty_table_it_gives_zero_of_zero_and_no_window(self, conn):
        # The total row keeps its shape.
        assert _l0_discards(conn) == {None: (Decimal("0"), Decimal("0"))}

    def test_two_snapshots_at_the_same_time_break_the_tie_by_id(self, conn):
        # Two snapshots with the same `fetched_at` and different `page_size`: the one inserted
        # later is current in both copies. With `id ASC` the 100 one would serve (10 / 100).
        for page_size, records, discarded, total in ((100, 90, 10, 100),
                                                     (200, 95, 11, 106)):
            _seed_fetch(conn, "2025-02-07", fetched_at="2026-09-23T11:00:00Z",
                        page_size=page_size, records=records,
                        discarded=discarded, total_elements=total)
        python = coverage(conn, day_window="2025-02-07")
        assert (python["page_size"], python["discarded"], python["received"]) == (
            200, 11, 106,
        )
        rows = _l0_discards(conn)
        assert rows["2025-02-07"] == (Decimal("11"), Decimal("106"))
        # The total row has its own copy of the subquery; only this assertion sees it.
        assert rows[None] == (Decimal("11"), Decimal("106"))

    def test_a_snapshot_that_does_not_add_up_is_served_as_is_and_python_refuses(self, conn):
        # Pinned as it is today: `coverage()` refuses a snapshot that does not add up to
        # `total_elements`, a view cannot refuse and adds what it has.
        _seed_fetch(conn, "2025-02-08", fetched_at="2026-09-23T11:00:00Z",
                    records=90, discarded=10, total_elements=150)
        with pytest.raises(IrreconcilableCoverage):
            coverage(conn, day_window="2025-02-08")
        assert _l0_discards(conn)["2025-02-08"] == (Decimal("10"), Decimal("100"))


# ------------------------- several awardees in one lot

#: Two synthetic buyers: that of the `_seed_contracts` base and another.
BUYER_ONE = "Q2826000H"
BUYER_TWO = "S2801213F"

#: `(document, lot, NIF, name, amount, buyer, procedure)`, one of each case. The money, lot by
#: lot, is in the docstring of `_seed_every_case`.
EVERY_CASE = (
    # one awardee with a key, in a notice without lots
    ("BOE-B-2025-8101", None, "A08435356", "ALFA, S.A.", "1000.00", BUYER_ONE, "1"),
    # one without a key: null NIF, and another masked
    ("BOE-B-2025-8102", "1", None, "PERSONA SIN NIF", "70.00", BUYER_ONE, "1"),
    ("BOE-B-2025-8102", "2", "****6603*", "PERSONA ENMASCARADA", "30.00", BUYER_ONE, "1"),
    # shared by two with a key and one mask, the same ceiling for all three
    ("BOE-B-2025-8103", "1", "B96863766", "BETA, S.L.", "500.00", BUYER_ONE, "3"),
    ("BOE-B-2025-8103", "1", "A08435356", "ALFA, S.A.", "500.00", BUYER_ONE, "3"),
    ("BOE-B-2025-8103", "1", "****1234*", "PERSONA TRES", "500.00", BUYER_ONE, "3"),
    # shared with two different amounts
    ("BOE-B-2025-8103", "2", "B96863766", "BETA, S.L.", "200.00", BUYER_ONE, "3"),
    ("BOE-B-2025-8103", "2", "A08435356", "ALFA, S.A.", "250.00", BUYER_ONE, "3"),
    # shared with no key at all, no procedure
    ("BOE-B-2025-8104", "1", None, "PERSONA UNO", "40.00", BUYER_ONE, None),
    ("BOE-B-2025-8104", "1", "****0001*", "PERSONA DOS", "40.00", BUYER_ONE, None),
    # at 0.00: one alone and one shared
    ("BOE-B-2025-8105", "1", "A08435356", "ALFA, S.A.", "0.00", BUYER_ONE, "1"),
    ("BOE-B-2025-8105", "2", "B96863766", "BETA, S.L.", "0.00", BUYER_ONE, "1"),
    ("BOE-B-2025-8105", "2", "A08435356", "ALFA, S.A.", "0.00", BUYER_ONE, "1"),
    # the other buyer: one with a key without lots, and one shared with a mask whose name sorts
    # before the NIF in `COLLATE "C"`: the representative has no key and the lot is still keyed
    ("BOE-B-2025-8106", None, "B96863766", "BETA, S.L.", "300.00", BUYER_TWO, "1"),
    ("BOE-B-2025-8107", "1", "B96863766", "BETA, S.L.", "800.00", BUYER_TWO, "3"),
    ("BOE-B-2025-8107", "1", "****9999*", "ACEITES CUATRO", "800.00", BUYER_TWO, "3"),
)

#: An awardee withdrawn from a lot that is still alive: its version is closed with no successor.
WITHDRAWN_FROM_A_LIVE_LOT = (
    "BOE-B-2025-8103", "1", "B84840685", "GAMMA, S.L.", "9999.00", BUYER_ONE, "3",
)


def _award(i: int, case: tuple, **changes) -> dict:
    """A `contracts` row with every column, because `_seed_contracts` takes the column list from
    the first row and would drop `valid_to` from a later one."""
    document_id, lot, nif, name, face_amount, buyer, procedure = case
    row = {
        "document_id": document_id, "lot": lot,
        "awardee_nif": nif, "awardee_raw": name,
        "award_amount": Decimal(face_amount), "buyer_nif": buyer,
        "department_code": "4335" if buyer == BUYER_ONE else "ZZZZZ",
        "procedure_code": procedure,
        "procedure_raw": {"1": "Abierto", "3": "Negociado sin publicidad"}.get(
            procedure
        ),
        "row_hash": f"{81_000 + i:064x}",
        "valid_from": "2026-09-14",
        "valid_to": None,
    }
    row.update(changes)
    return row


def _seed_every_case(conn) -> None:
    """The 16 current contracts of `EVERY_CASE` and the closed version of
    `WITHDRAWN_FROM_A_LIVE_LOT`. Ten lots, their money once per lot:

    ========  =====  =========================  ==========  =========
    notice    lot    awardees                   amount      part
    ========  =====  =========================  ==========  =========
    8101      -      A                          1,000       own
    8102      1      null NIF                   70          no key
    8102      2      mask                       30          no key
    8103      1      B, A, mask                 500         shared
    8103      2      B (200), A (250)           250         shared
    8104      1      null NIF, mask             40          no key
    8105      1      A                          0           own
    8105      2      B, A                       0           shared
    8106      -      B                          300         own
    8107      1      B, mask                    800         shared
    ========  =====  =========================  ==========  =========

    Buyer one (8101 to 8105): own 1,000, no key 140, shared 750, total 1,890. Buyer two (8106 and
    8107): own 300, shared 800, total 1,100. All: own 1,300 + no key 140 + shared 1,550 = 2,990."""
    _seed_contracts(
        conn,
        [_award(i, case) for i, case in enumerate(EVERY_CASE)]
        + [_award(len(EVERY_CASE), WITHDRAWN_FROM_A_LIVE_LOT,
                  valid_from="2026-09-14", valid_to="2026-09-23")],
    )


def _coverage_pair(conn, figure: str, ledger: str = "contracts"):
    """`(numerator, denominator, population)` of a windowless row: a figure of `v_coverage` is
    only read with its population."""
    return _row(
        conn,
        "SELECT numerator, denominator, population FROM v_coverage"
        " WHERE ledger = %s AND figure = %s AND day_window IS NULL",
        (ledger, figure),
    )


class TestVAwardNamesTheLot:
    """The five lot columns of `v_award`."""

    def test_the_five_columns_in_every_row(self, conn):
        _seed_every_case(conn)
        rows = _everything(
            conn,
            "SELECT document_id, coalesce(lot, '-'), awardee_raw,"
            "       lot_awardees, lot_amount, represents_lot,"
            "       unkeyed_lot, own_amount"
            "  FROM v_award"
            " ORDER BY document_id, coalesce(lot, '-'), awardee_raw COLLATE \"C\"",
        )
        d = Decimal
        assert rows == [
            ("BOE-B-2025-8101", "-", "ALFA, S.A.", 1, d("1000.00"), True, False, d("1000.00")),
            ("BOE-B-2025-8102", "1", "PERSONA SIN NIF", 1, d("70.00"), True, True, d("70.00")),
            ("BOE-B-2025-8102", "2", "PERSONA ENMASCARADA", 1, d("30.00"), True, True, d("30.00")),
            # The representative is the lowest key. The closed version of GAMMA (9,999) enters
            # neither the count nor the lot's amount.
            ("BOE-B-2025-8103", "1", "ALFA, S.A.", 3, d("500.00"), True, False, None),
            ("BOE-B-2025-8103", "1", "BETA, S.L.", 3, d("500.00"), False, False, None),
            ("BOE-B-2025-8103", "1", "PERSONA TRES", 3, d("500.00"), False, False, None),
            # The lot's amount is the highest of its current rows.
            ("BOE-B-2025-8103", "2", "ALFA, S.A.", 2, d("250.00"), True, False, None),
            ("BOE-B-2025-8103", "2", "BETA, S.L.", 2, d("250.00"), False, False, None),
            # With no key, the key is the name.
            ("BOE-B-2025-8104", "1", "PERSONA DOS", 2, d("40.00"), True, True, None),
            ("BOE-B-2025-8104", "1", "PERSONA UNO", 2, d("40.00"), False, True, None),
            ("BOE-B-2025-8105", "1", "ALFA, S.A.", 1, d("0.00"), True, False, d("0.00")),
            ("BOE-B-2025-8105", "2", "ALFA, S.A.", 2, d("0.00"), True, False, None),
            ("BOE-B-2025-8105", "2", "BETA, S.L.", 2, d("0.00"), False, False, None),
            ("BOE-B-2025-8106", "-", "BETA, S.L.", 1, d("300.00"), True, False, d("300.00")),
            # The mask represents the lot (its key is its name), and the lot is not without a key.
            ("BOE-B-2025-8107", "1", "ACEITES CUATRO", 2, d("800.00"), True, False, None),
            ("BOE-B-2025-8107", "1", "BETA, S.L.", 2, d("800.00"), False, False, None),
        ]

    def test_a_reader_filtering_by_awardee_sees_the_whole_lot(self, conn):
        # The windows are computed before the reader's `WHERE`.
        _seed_every_case(conn)
        assert _everything(
            conn,
            "SELECT lot_awardees, lot_amount, represents_lot"
            "  FROM v_award"
            " WHERE awardee_nif = 'B96863766' AND document_id = 'BOE-B-2025-8103'"
            " ORDER BY lot",
        ) == [(3, Decimal("500.00"), False), (2, Decimal("250.00"), False)]

    def test_one_representative_per_lot(self, conn):
        _seed_every_case(conn)
        assert _everything(
            conn,
            "SELECT count(*) FILTER (WHERE represents_lot),"
            "       count(DISTINCT (document_id, coalesce(lot, '-')))"
            "  FROM v_award",
        ) == [(10, 10)]


class TestTheMoneyOfALotCountsOnce:
    """The lot rows of `v_coverage` over the ten lots of `_seed_every_case`."""

    def test_money_without_key_once_per_lot(self, conn):
        # 8102 (70 + 30) and 8104 (40, once) = 140. Not 8107, whose representative is a mask but
        # which has a NIF. The total is 2,990, not the sum per row (5,030).
        _seed_every_case(conn)
        assert _coverage_pair(conn, "money without a key") == (
            Decimal("140.00"), Decimal("2990.00"),
            "current awarded euros, once per lot",
        )

    def test_money_in_shared_lots(self, conn):
        # 8103 (500 + 250), 8105 lot 2 (0) and 8107 (800); 8104 has no key at all.
        _seed_every_case(conn)
        assert _coverage_pair(conn, "money in shared lots") == (
            Decimal("1550.00"), Decimal("2990.00"),
            "current awarded euros, once per lot (a shared lot with no key"
            " at all counts under money without a key)",
        )

    def test_lot_with_several_awardees(self, conn):
        # 8103 (two lots), 8104, 8105 lot 2 and 8107: five of ten.
        _seed_every_case(conn)
        assert _coverage_pair(conn, "lot with several awardees") == (
            Decimal("5"), Decimal("10"), "current lots",
        )

    def test_lot_without_procedure_counts_lots(self, conn):
        # 8104, a lot of two awardees, is one lot.
        _seed_every_case(conn)
        assert _coverage_pair(conn, "lot without a procedure") == (
            Decimal("1"), Decimal("10"), "current lots",
        )

    def test_lot_at_zero_counts_lots(self, conn):
        # Both lots of 8105: two lots, not three rows.
        _seed_every_case(conn)
        assert _coverage_pair(conn, "lot awarded at 0.00 euros") == (
            Decimal("2"), Decimal("10"), "current lots",
        )

    def test_current_contract_rows_still_count_rows(self, conn):
        # Each awardee of a lot is its own contract: 16 current rows, six without a key.
        _seed_every_case(conn)
        assert _coverage_pair(conn, "awardee without a key") == (
            Decimal("6"), Decimal("16"), "current contracts",
        )
        assert _coverage_pair(conn, "contract without a buyer")[:2] == (
            Decimal("0"), Decimal("16"),
        )


class TestWhatIsWithdrawnFromALot:
    """'withdrawn records' is at key grain, 'withdrawn money' at lot grain."""

    def test_withdrawing_an_awardee_from_a_live_lot_does_not_withdraw_money(self, conn):
        # GAMMA left 8103 lot 1 and the other three stay: one withdrawn key of 17, no euro.
        _seed_every_case(conn)
        assert _coverage_pair(conn, "withdrawn records") == (
            Decimal("1"), Decimal("17"),
            "BOE awards ever seen (document, lot and awardee)",
        )
        assert _coverage_pair(conn, "withdrawn money")[:2] == (
            Decimal("0"), Decimal("2990.00"),
        )

    def test_a_lot_without_any_current_key_counts_once_by_its_highest_last_version(
        self, conn
    ):
        # Lot 1 of 8201: A had 500 and then 100, B 300, both closed. The withdrawn lot is worth
        # 300, the highest of the last versions: not 500, not 400.
        withdrawn = ("BOE-B-2025-8201", "1")
        _seed_contracts(
            conn,
            [
                _award(0, (*withdrawn, "A08435356", "ALFA, S.A.", "500.00", BUYER_ONE, "1"),
                       valid_from="2026-09-10", valid_to="2026-09-12"),
                _award(1, (*withdrawn, "A08435356", "ALFA, S.A.", "100.00", BUYER_ONE, "1"),
                       valid_from="2026-09-12", valid_to="2026-09-20"),
                _award(2, (*withdrawn, "B96863766", "BETA, S.L.", "300.00", BUYER_ONE, "1"),
                       valid_from="2026-09-12", valid_to="2026-09-20"),
                _award(3, ("BOE-B-2025-8202", None, "A08435356", "ALFA, S.A.",
                           "1000.00", BUYER_ONE, "1")),
            ],
        )
        assert _coverage_pair(conn, "withdrawn records")[:2] == (Decimal("2"), Decimal("3"))
        assert _coverage_pair(conn, "withdrawn money") == (
            Decimal("300.00"), Decimal("1300.00"),
            "current awarded euros counted once per lot, plus those of the last version of"
            " each withdrawn lot",
        )


# ------------------------- the quarantine share counts notices

WINDOW_S9E = "2025-01-15"

#: The six notices of `_seed_the_six_notices`. Synthetic.
NOTICE_A = "BOE-B-2025-7101"   # open quarantine, no contract
NOTICE_B = "BOE-B-2025-7102"   # a current contract and an open quarantine
NOTICE_C = "BOE-B-2025-7103"   # clean: contracts only, two lots
NOTICE_D = "BOE-B-2025-7104"   # contract from an earlier pass and a parser quarantine
NOTICE_E = "BOE-B-2025-7105"   # resolved quarantine, no contract
NOTICE_F = "BOE-B-2025-7106"   # current contract and resolved quarantine


def _anchor_notice(conn, document_id: str):
    """Leaves the document in L0, which the FK of `contract_quarantine` requires, and returns its
    `fetched_at`."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_documents (source, endpoint, day_window, document_id,"
            " content, content_hash, source_url, parser_version)"
            " VALUES ('boe', 'notice', %s, %s, '<xml/>', %s, %s, %s)"
            " RETURNING fetched_at",
            (WINDOW_S9E, document_id, hashlib.sha256(document_id.encode()).hexdigest(), SOURCE_URL,
             PARSER_VERSION),
        )
        (fetched_at,) = cur.fetchone()
    conn.commit()
    return fetched_at


def _save_batch(conn, document_id: str, lot: str | None, fetched_at) -> None:
    outcome = db_contracts.save_contract(
        conn,
        Contract(
            document_id=document_id, lot=lot,
            awardee_raw="Suministros de Prueba, S.A.", awardee_nif="A08435356",
            award_amount=Decimal("1000.00"), buyer_nif="Q2826000H",
            buyer_raw="ORGANO DE PRUEBA", buyer_nuts="ES300",
            department_code="E05108", department_raw="MINISTERIO DE PRUEBA",
            procedure_code="1", procedure_raw="Abierto",
            contract_type_code="1", contract_type_raw="Suministros",
            cpv_codes=None, cpv_raw=None, is_sme=None,
            row_hash=hashlib.sha256(f"{document_id}/{lot}".encode()).hexdigest(),
        ),
        source_url=SOURCE_URL, fetched_at=fetched_at,
    )
    assert outcome == db_contracts.CONTRACT_NEW


def _quarantine_notice(conn, document_id: str, invariant: str, fetched_at) -> None:
    db_contracts.put_in_quarantine(
        conn,
        QuarantinedContract(document_id, invariant, "synthetic", None),
        source="boe", endpoint="notice", day_window=WINDOW_S9E, fetched_at=fetched_at,
    )


def _seed_the_six_notices(conn) -> None:
    """The six notices `NOTICE_A` to `NOTICE_F`, through the real writers of `db/contracts.py`."""
    loaded = {
        d: _anchor_notice(conn, d)
        for d in (NOTICE_A, NOTICE_B, NOTICE_C, NOTICE_D, NOTICE_E, NOTICE_F)
    }
    _quarantine_notice(conn, NOTICE_A, "no_amount", loaded[NOTICE_A])
    _save_batch(conn, NOTICE_B, "1", loaded[NOTICE_B])
    _quarantine_notice(conn, NOTICE_B, "inconsistent_contract", loaded[NOTICE_B])
    _save_batch(conn, NOTICE_C, "1", loaded[NOTICE_C])
    _save_batch(conn, NOTICE_C, "2", loaded[NOTICE_C])
    _save_batch(conn, NOTICE_D, None, loaded[NOTICE_D])
    _quarantine_notice(conn, NOTICE_D, "no_awardees", loaded[NOTICE_D])
    _quarantine_notice(conn, NOTICE_E, "unreadable_xml", loaded[NOTICE_E])
    assert db_contracts.mark_quarantine_resolved(
        conn, day_window=WINDOW_S9E, document_id=NOTICE_E
    ) == 1
    _save_batch(conn, NOTICE_F, None, loaded[NOTICE_F])
    _quarantine_notice(conn, NOTICE_F, "no_amount", loaded[NOTICE_F])
    assert db_contracts.mark_quarantine_resolved(
        conn, day_window=WINDOW_S9E, document_id=NOTICE_F
    ) == 1


class TestContractQuarantineCountsEachNoticeOnce:
    """'quarantine' is a share of notices, each counted once, and its companion names those that
    still have a current contract."""

    def test_quarantine_counts_each_notice_once(self, conn):
        # With a current contract: B, C, D, F (4). Open quarantine: A, B, D (3), the numerator.
        # Attempted, the union: A, B, C, D, F (5). Adding instead of uniting gives 7.
        _seed_the_six_notices(conn)
        assert _coverage_pair(conn, "quarantine") == (
            Decimal("3"), Decimal("5"),
            "BOE notices attempted (with a current contract or an open quarantine, each"
            " counted once)",
        )

    def test_the_companion_names_those_still_with_a_current_contract(self, conn):
        # Of the three open ones, B and D have a current contract. F's quarantine is resolved.
        _seed_the_six_notices(conn)
        assert _coverage_pair(conn, "quarantine with a current contract") == (
            Decimal("2"), Decimal("3"),
            "notices in open quarantine (with a current contract: lots written in this or"
            " another pass, or earlier versions still current)",
        )

    def test_without_open_quarantine_the_companion_is_zero_over_zero(self, conn):
        # With A, B and D resolved, nothing is open: the attempted are those with a current
        # contract, B, C, D and F, and the companion is 0 / 0.
        _seed_the_six_notices(conn)
        # Closed by the pipeline's own function and not by an `UPDATE`.
        for notice in (NOTICE_A, NOTICE_B, NOTICE_D):
            assert db_contracts.mark_quarantine_resolved(
                conn, day_window=WINDOW_S9E, document_id=notice
            ) == 1
        assert _coverage_pair(conn, "quarantine")[:2] == (Decimal("0"), Decimal("4"))
        assert _coverage_pair(conn, "quarantine with a current contract")[:2] == (
            Decimal("0"), Decimal("0"),
        )

    def test_a_resolved_quarantine_without_contract_enters_no_term(self, conn):
        # Only E: neither attempted nor open.
        e = _anchor_notice(conn, NOTICE_E)
        _quarantine_notice(conn, NOTICE_E, "unreadable_xml", e)
        db_contracts.mark_quarantine_resolved(conn, day_window=WINDOW_S9E, document_id=NOTICE_E)
        assert _coverage_pair(conn, "quarantine")[:2] == (Decimal("0"), Decimal("0"))
        assert _coverage_pair(conn, "quarantine with a current contract")[:2] == (
            Decimal("0"), Decimal("0"),
        )


# ----------------- withdrawn money breaks ties between last versions

#: `(amount of the first version, amount of the second, which one has zero length)`. The second
#: has the higher `version_id`, and its amount is sometimes higher and sometimes lower.
TIE_BREAKS = [
    pytest.param(Decimal("500.00"), Decimal("100.00"), "second", id="second-is-lower"),
    pytest.param(Decimal("100.00"), Decimal("500.00"), "second", id="second-is-higher"),
    pytest.param(Decimal("500.00"), Decimal("100.00"), "first", id="first-has-zero-length"),
    pytest.param(Decimal("100.00"), Decimal("500.00"), "first", id="lower-first-has-zero-length"),
]

#: Shared by both versions of the key, so only `version_id` can decide between them.
VALID_FROM_TIE = "2026-09-14"


def _two_versions_with_the_same_valid_from(first, second, of_length_zero):
    """`(valid_from, valid_to)` of two closed versions: one of zero length, which the CHECK
    admits, and one of two days."""
    zero = (VALID_FROM_TIE, VALID_FROM_TIE)
    two_days = (VALID_FROM_TIE, "2026-09-16")
    return (zero, two_days) if of_length_zero == "first" else (two_days, zero)


class TestWithdrawnMoneyBreaksTiesOnTheLastVersionByVersionId:
    """Two closed versions of a key sharing `valid_from`, one of zero length, and none current:
    the last is the one with the higher `version_id`.

    Direct INSERTs because no writer produces a zero-length version."""

    @pytest.mark.parametrize("first, second, of_length_zero", TIE_BREAKS)
    def test_grants_the_later_inserted_version_wins(
        self, conn, first, second, of_length_zero
    ):
        (since1, until1), (since2, until2) = _two_versions_with_the_same_valid_from(
            first, second, of_length_zero
        )
        _seed_grants(
            conn,
            [
                {"grant_code": "V31", "face_amount": first, "aid_equivalent": first,
                 "valid_from": since1, "valid_to": until1},
                {"grant_code": "V31", "face_amount": second, "aid_equivalent": second,
                 "valid_from": since2, "valid_to": until2},
            ],
        )
        ids = _everything(conn, "SELECT version_id FROM grants ORDER BY version_id")
        assert ids[0][0] < ids[1][0]
        assert _coverage_pair(conn, "withdrawn money", "grants")[:2] == (
            second, second,
        )

    @pytest.mark.parametrize("first, second, of_length_zero", TIE_BREAKS)
    def test_contracts_the_later_inserted_version_wins(
        self, conn, first, second, of_length_zero
    ):
        (since1, until1), (since2, until2) = _two_versions_with_the_same_valid_from(
            first, second, of_length_zero
        )
        case = ("BOE-B-2025-8301", "1", "A08435356", "ALFA, S.A.", "0", BUYER_ONE, "1")
        _seed_contracts(
            conn,
            [
                _award(0, case, award_amount=first,
                       valid_from=since1, valid_to=until1),
                _award(1, case, award_amount=second,
                       valid_from=since2, valid_to=until2),
            ],
        )
        ids = _everything(conn, "SELECT version_id FROM contracts ORDER BY version_id")
        assert ids[0][0] < ids[1][0]
        assert _coverage_pair(conn, "withdrawn money")[:2] == (second, second)

    # `version_id` only breaks ties: `valid_from` decides. Here the version inserted later is the
    # older one.
    RECENT, OLD = ("2026-09-14", "2026-09-16"), ("2026-09-10", "2026-09-12")

    def test_grants_valid_from_decides_before_version_id(self, conn):
        _seed_grants(
            conn,
            [
                {"grant_code": "V31", "face_amount": Decimal("500.00"),
                 "aid_equivalent": Decimal("500.00"),
                 "valid_from": self.RECENT[0], "valid_to": self.RECENT[1]},
                {"grant_code": "V31", "face_amount": Decimal("100.00"),
                 "aid_equivalent": Decimal("100.00"),
                 "valid_from": self.OLD[0], "valid_to": self.OLD[1]},
            ],
        )
        assert _coverage_pair(conn, "withdrawn money", "grants")[:2] == (
            Decimal("500.00"), Decimal("500.00"),
        )

    def test_contracts_valid_from_decides_before_version_id(self, conn):
        case = ("BOE-B-2025-8301", "1", "A08435356", "ALFA, S.A.", "0", BUYER_ONE, "1")
        _seed_contracts(
            conn,
            [
                _award(0, case, award_amount=Decimal("500.00"),
                       valid_from=self.RECENT[0], valid_to=self.RECENT[1]),
                _award(1, case, award_amount=Decimal("100.00"),
                       valid_from=self.OLD[0], valid_to=self.OLD[1]),
            ],
        )
        assert _coverage_pair(conn, "withdrawn money")[:2] == (
            Decimal("500.00"), Decimal("500.00"),
        )


# ------------- each BDNS record counts once, and how L0 is reflected

WINDOW_B3 = "2025-01-15"

#: Two observations of one page, before and after repagination.
OLD_OBSERVATION = "2026-09-14T10:00:00Z"
NEW_OBSERVATION = "2026-09-23T11:00:00Z"


def _quarantine_record(
    conn,
    *,
    origin_id: int | None,
    fetched_at: str,
    day_window: str = WINDOW_B3,
    page_size: int = 100,
    page: int = 0,
    position: int = 0,
    parser_version: str = PARSER_VERSION,
    resolved: bool = False,
) -> None:
    """A `quarantine` row over a page already in L0, open or resolved. A direct INSERT: what is
    tested is the view."""
    conn.execute(
        "INSERT INTO quarantine (source, endpoint, day_window, page_size, page,"
        " fetched_at, position, origin_id, invariant, detail, parser_version,"
        " resolved_at) VALUES ('bdns', %s, %s, %s, %s, %s, %s, %s,"
        " 'value_out_of_range', 'synthetic', %s,"
        " CASE WHEN %s THEN now() + interval '1 day' END)",
        (GRANTS_ENDPOINT, day_window, page_size, page, fetched_at, position,
         origin_id, parser_version, resolved),
    )


def _bdns_records(conn) -> tuple[set, set, set]:
    """What the view has to count, counted in Python: `(with_current, open_entries,
    current_ids)`. A record is `(day_window, id)` or, with no `id`, its L0 coordinates; the parser
    is not part of it."""
    current_rows = _everything(conn, "SELECT id, grant_date FROM grants WHERE valid_to IS NULL")
    with_current = {(date_value.isoformat(), ("id", id_)) for id_, date_value in current_rows}
    open_entries = {
        (day_window, ("id", origin_id) if origin_id is not None
         else ("l0", page_size, page, fetched_at, position))
        for day_window, origin_id, page_size, page, fetched_at, position in _everything(
            conn,
            "SELECT day_window, origin_id, page_size, page, fetched_at, position"
            " FROM quarantine WHERE resolved_at IS NULL",
        )
    }
    return with_current, open_entries, {id_ for id_, _ in current_rows}


def _expected_quarantine(conn) -> tuple[Decimal, Decimal]:
    with_current, open_entries, _ = _bdns_records(conn)
    return Decimal(len(open_entries)), Decimal(len(with_current | open_entries))


def _expected_companion(conn) -> tuple[Decimal, Decimal]:
    _, open_entries, current_ids = _bdns_records(conn)
    with_version = {r for r in open_entries if r[1][0] == "id" and r[1][1] in current_ids}
    return Decimal(len(with_version)), Decimal(len(open_entries))


class TestEveryBdnsRecordCountsOnce:
    """'quarantine' for grants counts records, not rows. A record that stays broken has one row per
    observation and parser, and one with an earlier version still current would otherwise enter
    the denominator twice."""

    def test_a_record_with_two_open_rows_counts_once(self, conn):
        # 900000 and 900001 current; 777 broken in both observations; 778 resolved.
        _seed_grants(conn, [{"id": 900_000}, {"id": 900_001}])
        for fetched_at in (OLD_OBSERVATION, NEW_OBSERVATION):
            _seed_fetch(conn, WINDOW_B3, fetched_at=fetched_at, records=3,
                        discarded=0, total_elements=3)
            _quarantine_record(conn, origin_id=777, fetched_at=fetched_at)
        _quarantine_record(conn, origin_id=778, fetched_at=NEW_OBSERVATION,
                           position=1, resolved=True)

        row = _coverage_pair(conn, "quarantine", "grants")
        assert row[:2] == _expected_quarantine(conn)
        assert row == (
            Decimal("1"), Decimal("3"),
            "BDNS records attempted (with a current grant or an open quarantine, each"
            " counted once)",
        )
        # The companion counts the same open records: 777 once.
        assert _coverage_pair(conn, "quarantine with a current grant", "grants")[:2] == (
            _expected_companion(conn)
        ) == (Decimal("0"), Decimal("1"))

    def test_a_current_version_and_its_quarantine_are_a_single_record(self, conn):
        # The earlier version stays current and both later observations of the record are
        # quarantined: one record attempted.
        _seed_grants(conn, [{"id": 900_000}])
        for fetched_at in (OLD_OBSERVATION, NEW_OBSERVATION):
            _seed_fetch(conn, WINDOW_B3, fetched_at=fetched_at, records=1,
                        discarded=0, total_elements=1)
            _quarantine_record(conn, origin_id=900_000, fetched_at=fetched_at)

        assert _coverage_pair(conn, "quarantine", "grants")[:2] == (
            _expected_quarantine(conn)
        ) == (Decimal("1"), Decimal("1"))
        assert _coverage_pair(conn, "quarantine with a current grant", "grants")[:2] == (
            _expected_companion(conn)
        ) == (Decimal("1"), Decimal("1"))

    def test_a_record_without_id_is_its_coordinates_and_not_its_parser(self, conn):
        # Two records with no readable `id` (positions 0 and 1); position 0 has a row per parser.
        _seed_fetch(conn, WINDOW_B3, fetched_at=NEW_OBSERVATION, records=2,
                    discarded=0, total_elements=2)
        _quarantine_record(conn, origin_id=None, fetched_at=NEW_OBSERVATION,
                           parser_version="grants_l1/old")
        _quarantine_record(conn, origin_id=None, fetched_at=NEW_OBSERVATION)
        _quarantine_record(conn, origin_id=None, fetched_at=NEW_OBSERVATION, position=1)

        assert _coverage_pair(conn, "quarantine", "grants")[:2] == (
            _expected_quarantine(conn)
        ) == (Decimal("2"), Decimal("2"))

    def test_the_companion_names_those_with_a_current_grant(self, conn):
        # Open: 900000 (current), 900001 (closed version only) and 555 (never written).
        _seed_grants(conn, [{"id": 900_000}, {"id": 900_001}])
        conn.execute("UPDATE grants SET valid_to = valid_from WHERE id = 900001")
        _seed_fetch(conn, WINDOW_B3, fetched_at=NEW_OBSERVATION, records=3,
                    discarded=0, total_elements=3)
        for position, origin_id in enumerate((900_000, 900_001, 555)):
            _quarantine_record(conn, origin_id=origin_id, fetched_at=NEW_OBSERVATION,
                               position=position)

        assert _coverage_pair(conn, "quarantine with a current grant", "grants") == (
            *_expected_companion(conn),
            "BDNS records in open quarantine (with a current grant: an earlier version of"
            " the record still in L1)",
        )
        assert _expected_companion(conn) == (Decimal("1"), Decimal("3"))
        assert _coverage_pair(conn, "quarantine", "grants")[:2] == (
            _expected_quarantine(conn)
        ) == (Decimal("3"), Decimal("3"))

    def test_without_open_quarantine_the_companion_is_zero_over_zero(self, conn):
        _seed_grants(conn, [{"id": 900_000}])
        assert _coverage_pair(conn, "quarantine with a current grant", "grants")[:2] == (
            Decimal("0"), Decimal("0"),
        )
        assert _coverage_pair(conn, "quarantine", "grants")[:2] == (
            Decimal("0"), Decimal("1"),
        )


def _expected_reflection(conn) -> tuple[Decimal, Decimal]:
    """'L0 windows not reflected in L1' counted without the view's SQL: what L0 holds is
    `redacted_pages.coverage`, what L1 holds are the records of `_bdns_records`."""
    with_current, open_entries, _ = _bdns_records(conn)
    in_l1: dict[str, int] = {}
    for day_window, _key in with_current | open_entries:
        in_l1[day_window] = in_l1.get(day_window, 0) + 1
    day_windows = [v for (v,) in _everything(conn, "SELECT DISTINCT day_window FROM l0_pages")]
    without_reflection = [
        v for v in day_windows if coverage(conn, day_window=v)["records"] != in_l1.get(v, 0)
    ]
    return Decimal(len(without_reflection)), Decimal(len(day_windows))


class TestAnL0WindowWithoutReflectionInL1:
    """Windows whose current snapshot has another number of records in L1: fetched and never
    projected, or projected from an earlier observation. A comparison of counts, so two errors
    that offset pass."""

    def _seed_the_seven(self, conn) -> None:
        """Seven windows, one per reason (L0 against L1):

        - 01-15: 2 = grant + quarantine of another record             -> reflected
        - 01-16: 3 against nothing (fetched, never projected)         -> not reflected
        - 01-17: 1 = current grant and its quarantine, one record     -> reflected
        - 01-18: 1 (last fetch; the old one had 2) against 2          -> not reflected
        - 01-19: in L1 only, no L0 pages                              -> out
        - 01-20: re-cut from `page_size` 100 to 200: 2 = 2            -> reflected
        - 01-21: 2 = grant + quarantined record without `id`          -> reflected
        """
        _seed_grants(conn, [
            {"id": 900_000, "grant_date": "2025-01-15"},
            {"id": 900_001, "grant_date": "2025-01-17"},
            {"id": 900_002, "grant_date": "2025-01-18"},
            {"id": 900_003, "grant_date": "2025-01-18"},
            {"id": 900_004, "grant_date": "2025-01-19"},
            {"id": 900_005, "grant_date": "2025-01-20"},
            {"id": 900_006, "grant_date": "2025-01-20"},
            {"id": 900_007, "grant_date": "2025-01-21"},
        ])
        for day_window, records in (("2025-01-15", 2), ("2025-01-16", 3),
                                    ("2025-01-17", 1), ("2025-01-21", 2)):
            _seed_fetch(conn, day_window, fetched_at=NEW_OBSERVATION,
                        records=records, discarded=1,
                        total_elements=records + 1)
        _quarantine_record(conn, day_window="2025-01-15", origin_id=777,
                           fetched_at=NEW_OBSERVATION, position=1)
        _quarantine_record(conn, day_window="2025-01-17", origin_id=900_001,
                           fetched_at=NEW_OBSERVATION)
        _quarantine_record(conn, day_window="2025-01-21", origin_id=None,
                           fetched_at=NEW_OBSERVATION, position=1)
        _seed_fetch(conn, "2025-01-18", fetched_at=OLD_OBSERVATION,
                    records=2, discarded=0, total_elements=2)
        _seed_fetch(conn, "2025-01-18", fetched_at=NEW_OBSERVATION,
                    records=1, discarded=0, total_elements=1)
        for page in (0, 1):
            _seed_fetch(conn, "2025-01-20", fetched_at=OLD_OBSERVATION,
                        page=page, page_size=100, records=1,
                        discarded=0, total_elements=2)
        _seed_fetch(conn, "2025-01-20", fetched_at=NEW_OBSERVATION,
                    page_size=200, records=2, discarded=0, total_elements=2)

    def test_each_window_counts_its_current_snapshot_against_l1(self, conn):
        self._seed_the_seven(conn)
        row = _coverage_pair(conn, "L0 windows not reflected in L1", "grants")
        assert row[:2] == _expected_reflection(conn)
        assert row == (
            Decimal("2"), Decimal("6"),
            "BDNS windows with pages in L0 (compares how many records the current snapshot "
            "has with how many L1 has, current grant or open quarantine: two errors that "
            "cancel out stay unseen, and a window whose snapshot does not add up counts as "
            "unreflected)",
        )

    def test_it_goes_without_window_and_with_empty_l0_is_zero_over_zero(self, conn):
        _seed_grants(conn, [{"id": 900_000}])
        rows = _everything(
            conn,
            "SELECT day_window, numerator, denominator FROM v_coverage"
            " WHERE figure = 'L0 windows not reflected in L1'",
        )
        assert rows == [(None, Decimal("0"), Decimal("0"))]


#: Synthetic notices: the row only looks at the kind, which `notices.parse` classifies as it does
#: a real one.
def _notice(notice_mode: str, code: str = "F") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<documento><metadatos>'
        f'<modalidad codigo="{code}">{notice_mode}</modalidad></metadatos></documento>'
    )


FORMALIZATION = _notice("Formalización contrato")
TENDER = _notice("Licitación", "L")


def _save_notice(conn, document_id: str, content: str, fetched_at: str,
                 endpoint: str = "notice") -> None:
    conn.execute(
        "INSERT INTO l0_documents (source, endpoint, day_window, document_id, fetched_at,"
        " content, content_hash, source_url, parser_version)"
        " VALUES ('boe', %s, %s, %s, %s, %s, %s, %s, %s)",
        (endpoint, WINDOW_B3, document_id, fetched_at, content,
         hashlib.sha256(f"{document_id}/{fetched_at}".encode()).hexdigest(),
         SOURCE_URL, PARSER_VERSION),
    )


def _quarantine_document(conn, document_id: str, fetched_at: str, *, resolved: bool) -> None:
    conn.execute(
        "INSERT INTO contract_quarantine (source, endpoint, day_window, document_id,"
        " fetched_at, invariant, detail, parser_version, resolved_at)"
        " VALUES ('boe', 'notice', %s, %s, %s, 'no_amount', 'synthetic', %s,"
        " CASE WHEN %s THEN now() + interval '1 day' END)",
        (WINDOW_B3, document_id, fetched_at, PARSER_VERSION, resolved),
    )


def _expected_formalizations(conn) -> tuple[Decimal, Decimal]:
    """The row counted without its SQL: the latest observation of each notice, classified by
    `notices.parse`, against L1."""
    latest: dict[str, tuple] = {}
    for document_id, fetched_at, content in _everything(
        conn,
        "SELECT document_id, fetched_at, content FROM l0_documents"
        " WHERE endpoint = 'notice'",
    ):
        if document_id not in latest or fetched_at > latest[document_id][0]:
            latest[document_id] = (fetched_at, content)
    formalizations = set()
    for document_id, (_, content) in latest.items():
        try:
            notices.parse(content, document_id)
        except notices.NotAFormalization:
            continue
        formalizations.add(document_id)
    in_l1 = {d for (d,) in _everything(conn, "SELECT document_id FROM contracts WHERE valid_to IS NULL")}
    in_l1 |= {d for (d,) in _everything(
        conn, "SELECT document_id FROM contract_quarantine WHERE resolved_at IS NULL"
    )}
    return Decimal(len(formalizations - in_l1)), Decimal(len(formalizations))


class TestAnL0FormalizationWithNeitherContractNorQuarantine:
    """Of the notices whose latest L0 observation is a formalization, how many have neither a
    current contract nor an open quarantine. Every formalization yields one or the other."""

    def _seed_the_ten(self, conn) -> None:
        """- 6001: formalization with a current contract                 -> covered
        - 6002: formalization with an open quarantine                  -> covered
        - 6003: formalization with nothing in L1                       -> not covered
        - 6004: tender                                                 -> out
        - 6005: formalization with only a resolved quarantine          -> not covered
        - 6006: formalization first, tender in its latest observation  -> out
        - 6007: tender first, formalization latest, with contract      -> covered
        - 6008: formalization with blanks around the kind              -> not covered
        - 6009: formalization whose only contract is closed            -> not covered
        - BOE-S: a summary, whatever its text says                     -> out"""
        for number, content in ((6001, FORMALIZATION), (6002, FORMALIZATION),
                                (6003, FORMALIZATION), (6004, TENDER),
                                (6005, FORMALIZATION), (6009, FORMALIZATION),
                                (6008, _notice("\n   Formalización contrato \r\n"))):
            _save_notice(conn, f"BOE-B-2025-{number}", content, NEW_OBSERVATION)
        for number, old, new in ((6006, FORMALIZATION, TENDER),
                                 (6007, TENDER, FORMALIZATION)):
            _save_notice(conn, f"BOE-B-2025-{number}", old, OLD_OBSERVATION)
            _save_notice(conn, f"BOE-B-2025-{number}", new, NEW_OBSERVATION)
        _save_notice(conn, "BOE-S-2025-15", FORMALIZATION, NEW_OBSERVATION,
                     endpoint="summary")
        # 6006 and 6007 are crossed: reading the oldest observation would give another pair.
        _seed_contracts(conn, [{"document_id": "BOE-B-2025-6001"},
                               {"document_id": "BOE-B-2025-6007"},
                               {"document_id": "BOE-B-2025-6009"}])
        conn.execute("UPDATE contracts SET valid_to = now() WHERE document_id = 'BOE-B-2025-6009'")
        _quarantine_document(conn, "BOE-B-2025-6002", NEW_OBSERVATION, resolved=False)
        _quarantine_document(conn, "BOE-B-2025-6005", NEW_OBSERVATION, resolved=True)

    def test_it_counts_the_formalizations_that_l1_does_not_hold(self, conn):
        self._seed_the_ten(conn)
        row = _coverage_pair(conn, "L0 formalizations with neither contract nor quarantine")
        assert row[:2] == _expected_formalizations(conn)
        assert row == (
            Decimal("4"), Decimal("7"),
            "BOE notices in L0 whose latest observation is a formalization (the kind the"
            " parser reads)",
        )

    def test_it_goes_without_window_and_with_empty_l0_is_zero_over_zero(self, conn):
        _seed_contracts(conn, [{}])
        rows = _everything(
            conn,
            "SELECT day_window, numerator, denominator FROM v_coverage"
            " WHERE figure = 'L0 formalizations with neither contract nor quarantine'",
        )
        assert rows == [(None, Decimal("0"), Decimal("0"))]
