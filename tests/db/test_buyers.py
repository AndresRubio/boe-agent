"""The buyer projection: current `contracts` into `buyers` and `buyer_spellings`.

Each test seeds its own rows. The buyers are those of the BOE notice fixtures. Two
forms have no natural instance and are synthetic: two `department_code`s under one
NIF, and a buyer NIF that is not a CIF.
"""

import inspect
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from boe_agent.db import buyers
from boe_agent.db.dimension import ShrunkDimension, EmptyDimension
from boe_agent.db.buyers import (
    LOCK_KEY,
    BUYERS_POPULATION,
    BUYERS_SHRINKAGE_THRESHOLD,
    project_buyers,
)
from boe_agent.domain.share import Share
from boe_agent.domain.policy_domain import UNMAPPED_DOMAIN
from tests.db.test_views import _seed_contracts as _seed_custom_contracts
from tests.support.grants import tombstone_where

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/buyers"
PARSER_VERSION = "test-buyers"

#: A department the published CSV maps (`4335`, health, to 9).
MAPPED_DEPARTMENT = "4335"
#: A department the published CSV leaves unmapped on purpose (`5140`).
UNMAPPED_DEPARTMENT = "5140"

#: `(nif, name, nuts, department_code, department_raw)`: two names under one NIF, two
#: NUTS under another and one row without a buyer.
MEASURED_BUYERS = [
    ("Q2801660H", "ADIF - Presidencia", "ES300", UNMAPPED_DEPARTMENT, "Adif"),
    (
        "Q2801660H",
        "ADIF -Consejo de Administración",
        "ES300",
        UNMAPPED_DEPARTMENT,
        "Adif",
    ),
    (
        "Q2826000H",
        "Dirección del Servicio de Gestión Económica de la AEAT",
        "ES300",
        UNMAPPED_DEPARTMENT,
        "Hacienda",
    ),
    (
        "Q2826000H",
        "Delegación Especial de la AEAT en Cataluña",
        "ES511",
        UNMAPPED_DEPARTMENT,
        "Hacienda",
    ),
    ("S2817015G", "Dirección General de Salud Pública", "ES300", MAPPED_DEPARTMENT,
     "Ministerio de Sanidad"),
    (None, None, None, None, None),
]


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


def _seed_contracts(
    conn, purchasers, occurrences=1, face_amount="100.00", shift=0
) -> None:
    """Writes `occurrences` current contracts per buyer. `shift` moves the `document_id`s
    so a second call does not collide with `contracts_single_current`."""
    rows = []
    for sort_order, buyer in enumerate(purchasers):
        nif, name, nuts, dept_code, dept_raw = buyer
        for repetition in range(occurrences):
            identifier = shift + sort_order * 1000 + repetition + 1
            rows.append(
                {
                    "document_id": f"BOE-B-2025-{identifier}",
                    "lot": None,
                    "awardee_raw": "AWARDEE COMPANY SL",
                    "awardee_nif": "B12345678",
                    "award_amount": Decimal(face_amount),
                    "buyer_nif": nif,
                    "buyer_raw": name,
                    "buyer_nuts": nuts,
                    "department_code": dept_code,
                    "department_raw": dept_raw,
                    "row_hash": f"{identifier:064x}",
                    "source_url": SOURCE_URL,
                    "parser_version": PARSER_VERSION,
                }
            )
    columns = list(rows[0].keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO contracts ({', '.join(columns)}) VALUES ({placeholders})",
            rows,
        )


def _document(sort_order: int, repetition: int) -> str:
    """The `document_id` that `_seed_contracts` gives that repetition of that buyer."""
    return f"BOE-B-2025-{sort_order * 1000 + repetition + 1}"


def _one(conn, query: str, parameters=()):
    with conn.cursor() as cur:
        cur.execute(query, parameters)
        return cur.fetchone()[0]


def _everything(conn, query: str, parameters=()):
    with conn.cursor() as cur:
        cur.execute(query, parameters)
        return cur.fetchall()


def _lock_is_free(conn, container_dsn) -> bool:
    """Whether a second connection to the same database can take the lock."""
    fragments = urlsplit(container_dsn)
    url = urlunsplit(fragments._replace(path=f"/{conn.info.dbname}"))
    with psycopg.connect(url) as another:
        row = another.execute(
            "SELECT pg_try_advisory_xact_lock(%s)", (LOCK_KEY,)
        ).fetchone()
        another.rollback()
    return row == (True,)


class TestEveryContractWithABuyerHasARow:
    def test_coverage_of_one_hundred_percent_by_construction(self, conn):
        # The denominator comes from its own query.
        _seed_contracts(conn, MEASURED_BUYERS)
        project_buyers(conn)
        orphans = _one(
            conn,
            """
            SELECT count(*) FROM contracts c
            WHERE c.valid_to IS NULL AND c.buyer_nif IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM buyers o WHERE o.buyer_nif = c.buyer_nif)
            """,
        )
        assert orphans == 0

    def test_the_two_coverage_shares_are_two(self, conn):
        # One row has no `buyer_nif`, or both shares would coincide.
        _seed_contracts(conn, MEASURED_BUYERS)
        result = project_buyers(conn)

        coverage = result.coverage_share
        assert (coverage.numerator, coverage.denominator) == (5, 5)
        assert "buyer_nif IS NOT NULL" in coverage.population

        with_buyer = result.contracts_with_buyer_share
        assert (with_buyer.numerator, with_buyer.denominator) == (5, 6)
        assert "buyer_nif IS NOT NULL" not in with_buyer.population

        # Merged, the second share would publish 5/5.
        assert coverage.denominator != with_buyer.denominator
        assert coverage.population != with_buyer.population


class TestTheKeyIsTheNifTheSourcePublishes:
    def test_two_names_under_one_nif_are_one_buyer_with_two_spellings(self, conn):
        # One NIF, two published names.
        _seed_contracts(conn, MEASURED_BUYERS[:2])
        result = project_buyers(conn)
        assert _one(conn, "SELECT count(*) FROM buyers") == 1
        assert _one(conn, "SELECT buyer_nif FROM buyers") == "Q2801660H"
        assert _one(conn, "SELECT spellings FROM buyers") == 2
        assert _one(conn, "SELECT count(*) FROM buyer_spellings") == 2
        # Each name is stored as the source writes it.
        assert sorted(n for (n,) in _everything(conn, "SELECT buyer_raw FROM buyer_spellings")) == [
            "ADIF - Presidencia",
            "ADIF -Consejo de Administración",
        ]
        assert _one(conn, "SELECT current_contracts FROM buyers") == 2
        assert result.buyers_new == 1

    def test_two_different_nifs_are_not_merged_for_having_similar_names(self, conn):
        _seed_contracts(
            conn,
            [
                ("Q2820002J", "Dirección General del CIEMAT", "ES300", "9586", "X"),
                ("Q2820002K", "Dirección General del CIEMAT", "ES300", "9586", "X"),
            ],
        )
        project_buyers(conn)
        assert _one(conn, "SELECT count(*) FROM buyers") == 2
        assert sorted(n for (n,) in _everything(conn, "SELECT buyer_nif FROM buyers")) == [
            "Q2820002J",
            "Q2820002K",
        ]

    def test_the_name_and_the_nuts_are_not_buyer_columns(self, conn):
        # Q2826000H has two names and two NUTS (ES300, ES511).
        _seed_contracts(conn, MEASURED_BUYERS[2:4])
        project_buyers(conn)
        columns = {
            c for (c,) in _everything(
                conn,
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'buyers'",
            )
        }
        # A scalar column would have to arbitrate between two equally real values.
        assert {"buyer_raw", "name", "buyer_nuts", "nuts"}.isdisjoint(columns), columns
        assert sorted(n for (n,) in _everything(conn, "SELECT nuts_raw FROM buyer_spellings")) \
            == ["ES300", "ES511"]
        assert _one(conn, "SELECT spellings FROM buyers") == 2


class TestTheNifWithoutNameIsProjected:
    """`buyer_raw` is nullable: the parser publishes the NIF and the name independently."""

    def test_a_buyer_with_nif_and_without_name_is_projected_with_null_raw_spelling(
        self, conn
    ):
        _seed_contracts(
            conn,
            [("S2817015G", None, None, None, None)],
        )
        project_buyers(conn)
        assert _one(conn, "SELECT count(*) FROM buyers") == 1
        assert _one(conn, "SELECT buyer_nif FROM buyers") == "S2817015G"
        assert _one(conn, "SELECT count(*) FROM buyer_spellings") == 1
        assert _one(conn, "SELECT buyer_raw FROM buyer_spellings") is None


class TestAControlCharacterDoesNotStopTheDimension:
    """XML allows tabs and newlines inside a text and `contracts` stores what was
    published. No buyer carries one yet, so these are synthetic."""

    @pytest.mark.parametrize("field_name", range(5), ids=["nif", "name", "nuts", "code", "department"])
    @pytest.mark.parametrize("character", ["\t", "\n", "\r"], ids=["tab", "lf", "cr"])
    def test_it_is_written_as_is_and_its_contract_finds_its_buyer(
        self, conn, field_name, character
    ):
        buyer = ["Q2801660H", "ADIF", "ES300", UNMAPPED_DEPARTMENT, "Adif"]
        buyer[field_name] = f"{buyer[field_name][:2]}{character}{buyer[field_name][2:]}"
        _seed_contracts(conn, [tuple(buyer)])

        result = project_buyers(conn)

        assert _everything(
            conn,
            "SELECT buyer_nif, buyer_raw, nuts_raw, department_code_raw, "
            "department_raw FROM buyer_spellings",
        ) == [tuple(buyer)]
        assert result.coverage_share.percentage == 100
        assert _one(
            conn,
            "SELECT count(*) FROM v_award WHERE policy_domain IS NULL",
        ) == 0

    def test_two_names_that_differ_only_in_whitespace_are_two_spellings(self, conn):
        _seed_contracts(
            conn,
            [
                ("Q2801660H", "ADIF\tPresidencia", "ES300", None, None),
                ("Q2801660H", "ADIF Presidencia", "ES300", None, None),
            ],
        )
        project_buyers(conn)
        assert _one(conn, "SELECT spellings FROM buyers") == 2
        assert _one(conn, "SELECT count(*) FROM buyer_spellings") == 2


class TestTheDepartmentIsNotArbitrated:
    def test_a_buyer_of_two_domains_is_written_unmapped_and_the_others_with_theirs(
        self, conn
    ):
        # Synthetic. `9586` is transport (16) and `4335` health (9): the money would have two
        # areas, so the buyer is written unmapped and the rest are not held back.
        _seed_contracts(
            conn,
            [
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9586", "Adif"),
                ("Q2801660H", "ADIF - Presidencia", "ES300", "4335", "Adif"),
                ("S2817015G", "Salud Pública", "ES300", "4335", "Sanidad"),
            ],
        )
        result = project_buyers(conn)
        conn.commit()
        assert _everything(
            conn,
            "SELECT buyer_nif, policy_domain, department_code "
            "FROM buyers ORDER BY buyer_nif",
        ) == [
            ("Q2801660H", UNMAPPED_DOMAIN, None),
            ("S2817015G", 9, "4335"),
        ]
        # Both codes are still in `buyer_spellings`.
        assert _one(
            conn,
            "SELECT array_agg(department_code_raw ORDER BY department_code_raw) "
            "FROM buyer_spellings WHERE buyer_nif = 'Q2801660H'",
        ) == ["4335", "9586"]
        assert result.inconsistent == (("Q2801660H", ("4335", "9586")),)
        assert result.inconsistent_share == Share(1, 2, BUYERS_POPULATION)
        # That list still means several codes of one domain.
        assert result.buyers_with_several_departments == ()
        assert result.several_departments_share.numerator == 0
        # The shares count what was written: the inconsistent buyer's 0 is one more value.
        assert result.with_domain_share.numerator == 1
        assert result.distinct_domains_share.numerator == 2

    def test_a_buyer_of_a_single_domain_is_not_incoherent(self, conn):
        _seed_contracts(
            conn,
            [
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9575", "One"),
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9586", "Other"),
            ],
        )
        result = project_buyers(conn)
        assert _one(conn, "SELECT policy_domain FROM buyers") == 16
        assert _one(conn, "SELECT department_code FROM buyers") is None
        assert result.inconsistent == ()
        assert result.inconsistent_share == Share(0, 1, BUYERS_POPULATION)
        assert len(result.buyers_with_several_departments) == 1

    def test_an_absent_department_does_not_contradict_the_published_one(self, conn):
        _seed_contracts(
            conn,
            [
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9586", "Adif"),
                ("Q2801660H", "ADIF - Presidencia", "ES300", None, None),
            ],
        )
        project_buyers(conn)
        assert _one(conn, "SELECT department_code FROM buyers") == "9586"


#: A synthetic code no ministry has: a second one without a row in the CSV that cannot
#: gain one later.
SYNTHETIC_UNMAPPED_DEPARTMENT = "0000"


class TestSeveralDepartmentsOfTheSameDomain:
    """Seen on 5433: `S2800568D` publishes `9589` and `9595`, neither mapped in the CSV,
    so the domain is 0 with either and no money can be misattributed."""

    def test_two_unmapped_codes_leave_the_department_empty(self, conn):
        _seed_contracts(
            conn,
            [
                ("S2800568D", "Junta de Contratación", "ES300",
                 UNMAPPED_DEPARTMENT, "One"),
                ("S2800568D", "Secretaría General", "ES300",
                 SYNTHETIC_UNMAPPED_DEPARTMENT, "Other"),
            ],
        )
        result = project_buyers(conn)
        assert _one(conn, "SELECT department_code FROM buyers") is None
        assert _one(conn, "SELECT policy_domain FROM buyers") == 0
        # Both codes stay, each in its spelling.
        assert _one(
            conn,
            "SELECT array_agg(department_code_raw ORDER BY department_code_raw) "
            "FROM buyer_spellings",
        ) == sorted([UNMAPPED_DEPARTMENT, SYNTHETIC_UNMAPPED_DEPARTMENT])
        assert result.buyers_with_several_departments == (
            ("S2800568D",
             tuple(sorted([UNMAPPED_DEPARTMENT, SYNTHETIC_UNMAPPED_DEPARTMENT])),
             0),
        )
        share = result.several_departments_share
        assert (share.numerator, share.denominator) == (1, 1)
        assert "current buyers" in share.population

    def test_two_mapped_codes_of_the_same_domain_keep_the_domain(self, conn):
        # `9575` and `9586` both map to 16. The domain comes from the set of codes:
        # `domain_of(None)` would give 0.
        _seed_contracts(
            conn,
            [
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9575", "One"),
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9586", "Other"),
            ],
        )
        result = project_buyers(conn)
        assert _one(conn, "SELECT department_code FROM buyers") is None
        assert _one(conn, "SELECT policy_domain FROM buyers") == 16
        assert result.with_domain_share.numerator == 1

    def test_a_single_department_does_not_enter_the_list(self, conn):
        _seed_contracts(conn, MEASURED_BUYERS)
        result = project_buyers(conn)
        assert result.buyers_with_several_departments == ()
        assert result.several_departments_share.numerator == 0


class TestTheUnknownDomainIsCounted:
    def test_a_department_without_a_row_in_the_csv_gives_the_sentinel(self, conn):
        _seed_contracts(conn, MEASURED_BUYERS)
        project_buyers(conn)
        assert _one(
            conn,
            "SELECT policy_domain FROM buyers WHERE buyer_nif = 'Q2801660H'",
        ) == 0
        assert _one(
            conn,
            "SELECT policy_domain FROM buyers WHERE buyer_nif = 'S2817015G'",
        ) == 9
        # No buyer is left out for being unmapped.
        assert _one(conn, "SELECT count(*) FROM buyers") == 3

    def test_the_mapped_share_is_over_buyers_and_not_over_contracts(self, conn):
        _seed_contracts(conn, MEASURED_BUYERS, occurrences=2)
        result = project_buyers(conn)
        share = result.with_domain_share
        # 1 of the 3 buyers is mapped; over contracts it would be 2 of 10.
        assert (share.numerator, share.denominator) == (1, 3)
        assert "current buyers" in share.population
        assert "current contracts" not in share.population
        assert share.denominator != result.current_contracts

    def test_the_distinct_domain_values_are_published(self, conn):
        # Instead of an upper bound in a frozen CHECK: an area 22 shows in the output.
        _seed_contracts(conn, MEASURED_BUYERS)
        result = project_buyers(conn)
        share = result.distinct_domains_share
        assert (share.numerator, share.denominator) == (2, 3)
        assert "current buyers" in share.population


class TestTheBuyerNifIsMeasuredNotRequired:
    def test_a_nif_that_does_not_meet_cif_is_kept_and_counted(self, conn):
        # Synthetic: the column has no format CHECK on purpose, only a count.
        _seed_contracts(
            conn,
            [
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9586", "Adif"),
                ("12345678Z", "A buyer shaped like a DNI", None, "9586", "X"),
            ],
        )
        result = project_buyers(conn)
        assert _one(conn, "SELECT count(*) FROM buyers") == 2
        share = result.valid_nif_share
        assert (share.numerator, share.denominator) == (1, 2)
        assert "current buyers" in share.population


class TestNeverDeletes:
    def test_a_buyer_that_stops_appearing_keeps_row_and_spellings(self, conn):
        _seed_contracts(conn, MEASURED_BUYERS, occurrences=10)
        project_buyers(conn)
        conn.commit()
        spellings_before = _one(conn, "SELECT count(*) FROM buyer_spellings")

        # 10 of 50 rows with a buyer: 80% survives, right at the threshold, so this tests
        # retention and not the guard.
        assert tombstone_where(conn, "contracts", "buyer_nif = %s", ("S2817015G",)) == 10
        project_buyers(conn)

        assert _one(conn, "SELECT count(*) FROM buyers") == 3
        assert _one(
            conn,
            "SELECT current_contracts FROM buyers WHERE buyer_nif = 'S2817015G'",
        ) == 0
        assert _one(
            conn,
            "SELECT current_award_amount FROM buyers "
            "WHERE buyer_nif = 'S2817015G'",
        ) == Decimal("0")
        assert _one(conn, "SELECT count(*) FROM buyer_spellings") == spellings_before
        assert _one(
            conn,
            "SELECT occurrences FROM buyer_spellings WHERE buyer_nif = 'S2817015G'",
        ) == 0

    def test_the_spellings_of_a_live_buyer_are_also_retained(self, conn):
        _seed_contracts(conn, MEASURED_BUYERS, occurrences=10)
        project_buyers(conn)
        conn.commit()

        # Only one of the two spellings of Q2801660H stops appearing.
        assert tombstone_where(
            conn, "contracts", "buyer_raw = %s", ("ADIF -Consejo de Administración",)
        ) == 10
        project_buyers(conn)

        assert _one(
            conn,
            "SELECT occurrences FROM buyer_spellings "
            "WHERE buyer_raw = 'ADIF -Consejo de Administración'",
        ) == 0
        assert _one(
            conn, "SELECT spellings FROM buyers WHERE buyer_nif = 'Q2801660H'"
        ) == 1
        assert _one(
            conn,
            "SELECT current_contracts FROM buyers WHERE buyer_nif = 'Q2801660H'",
        ) == 10


class TestTheGuards:
    def test_a_shrunk_dimension_is_not_written(self, conn):
        _seed_contracts(conn, MEASURED_BUYERS, occurrences=10)
        project_buyers(conn)
        conn.commit()

        # 40 of 50 buried: 20% is left, below the 80% threshold.
        survivors = 50 - tombstone_where(conn, "contracts", "buyer_nif <> %s", ("S2817015G",))
        assert survivors == 10

        with pytest.raises(ShrunkDimension) as excinfo:
            project_buyers(conn)
        message = str(excinfo.value)
        assert "10" in message and "50" in message
        assert "current buyers" in message
        assert f"{BUYERS_SHRINKAGE_THRESHOLD:.0%}" in message
        assert _one(conn, "SELECT sum(current_contracts) FROM buyers") == 50

    def test_a_shrinkage_above_the_threshold_is_applied(self, conn):
        _seed_contracts(conn, MEASURED_BUYERS, occurrences=10)
        project_buyers(conn)
        conn.commit()

        assert tombstone_where(
            conn,
            "contracts",
            "document_id = ANY(%s)",
            ([_document(4, r) for r in range(5)],),
        ) == 5
        project_buyers(conn)
        assert _one(conn, "SELECT sum(current_contracts) FROM buyers") == 45

    def test_an_empty_dimension_over_current_contracts_raises(self, conn):
        _seed_contracts(conn, MEASURED_BUYERS, occurrences=10)
        project_buyers(conn)
        conn.commit()

        assert tombstone_where(conn, "contracts", "buyer_nif IS NOT NULL") == 50
        with pytest.raises(EmptyDimension) as excinfo:
            project_buyers(conn)
        message = str(excinfo.value)
        assert "50" in message
        assert "current buyers" in message
        assert _one(conn, "SELECT sum(current_contracts) FROM buyers") == 50

    def test_there_is_no_flag_to_skip_the_guard(self):
        # The whole parameter list, since a flag could have any name.
        assert list(inspect.signature(project_buyers).parameters) == ["conn"]

    def test_two_consecutive_passes_move_no_row(self, conn):
        _seed_contracts(conn, MEASURED_BUYERS, occurrences=3)
        project_buyers(conn)
        conn.commit()
        rows = (
            "SELECT buyer_nif, department_code, policy_domain, "
            "current_contracts, current_award_amount, spellings "
            "FROM buyers ORDER BY buyer_nif"
        )
        spellings = (
            "SELECT buyer_nif, spelling_key, occurrences FROM buyer_spellings "
            "ORDER BY buyer_nif, spelling_key"
        )
        rows_before = _everything(conn, rows)
        spellings_before = _everything(conn, spellings)

        second = project_buyers(conn)

        assert _everything(conn, rows) == rows_before
        assert _everything(conn, spellings) == spellings_before
        assert second.buyers_new == 0
        assert second.spellings_new == 0


class TestTheUpsertUpdatesWhatChanged:
    def test_the_second_pass_moves_spellings_contracts_amount_and_domain(self, conn):
        _seed_contracts(
            conn,
            [("Q2801660H", "ADIF - Presidencia", "ES300", UNMAPPED_DEPARTMENT,
              "Adif")],
            occurrences=20,
        )
        project_buyers(conn)
        conn.commit()
        assert _one(conn, "SELECT policy_domain FROM buyers") == 0

        # The department becomes a mapped one and a second spelling appears.
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE contracts SET department_code = %s WHERE valid_to IS NULL",
                (MAPPED_DEPARTMENT,),
            )
        _seed_contracts(
            conn,
            [(
                "Q2801660H",
                "ADIF -Consejo de Administración",
                "ES300",
                MAPPED_DEPARTMENT,
                "Adif",
            )],
            occurrences=5,
            shift=100_000,
        )

        project_buyers(conn)

        assert _one(conn, "SELECT policy_domain FROM buyers") == 9
        assert _one(conn, "SELECT spellings FROM buyers") == 2
        assert _one(conn, "SELECT current_contracts FROM buyers") == 25
        assert _one(conn, "SELECT current_award_amount FROM buyers") == Decimal(
            "2500.00"
        )
        assert _one(conn, "SELECT department_code FROM buyers") == \
            MAPPED_DEPARTMENT
        # `occurrences` is the count of this pass, not a presence mark.
        assert _one(
            conn,
            "SELECT occurrences FROM buyer_spellings WHERE buyer_raw = 'ADIF - Presidencia'",
        ) == 20


class TestTheLockAndTheTransaction:
    def test_the_projection_takes_a_transaction_lock(self, conn, container_dsn):
        _seed_contracts(conn, MEASURED_BUYERS)
        project_buyers(conn)
        assert not _lock_is_free(conn, container_dsn), "another projection could run"

    def test_the_lock_is_released_on_rollback(self, conn, container_dsn):
        """Positive control: a lock that was never released would be worse than
        none."""
        _seed_contracts(conn, MEASURED_BUYERS)
        project_buyers(conn)
        conn.rollback()
        assert _lock_is_free(conn, container_dsn)

    def test_the_lock_key_is_a_literal_and_does_not_depend_on_the_process(self, conn):
        # `hash()` depends on `PYTHONHASHSEED`: two processes would take different locks.
        assert isinstance(LOCK_KEY, int)
        assert LOCK_KEY != hash(buyers.__name__)

    def test_without_a_caller_transaction_it_does_not_project(self, conn):
        conn.autocommit = True
        with pytest.raises(ValueError) as excinfo:
            project_buyers(conn)
        assert "autocommit" in str(excinfo.value)


class TestTheSurvivor:
    def test_all_buyers_present_but_slumped_is_a_shrinkage(self, conn):
        # All 3 buyers keep a live row but lose 9 in 10.
        _seed_contracts(conn, MEASURED_BUYERS, occurrences=10)
        project_buyers(conn)
        conn.commit()

        live = [_document(sort_order, 0) for sort_order in range(5)]
        tombstoned = tombstone_where(
            conn,
            "contracts",
            "buyer_nif IS NOT NULL AND NOT (document_id = ANY(%s))",
            (live,),
        )
        assert tombstoned == 45

        with pytest.raises(ShrunkDimension) as excinfo:
            project_buyers(conn)
        assert "5" in str(excinfo.value) and "50" in str(excinfo.value)
        assert _one(conn, "SELECT sum(current_contracts) FROM buyers") == 50


class TestMoneyIsDecimal:
    def test_a_thousand_cents_drag_no_floating_point_error(self, conn):
        # 1,000 distinct names so SQL's `GROUP BY` does not add them before the Python fold
        # does. In `float` the sum is 9.999999999999831.
        _seed_contracts(
            conn,
            [
                ("Q2801660H", f"ADIF{' ' * (k + 1)}Presidencia", "ES300", "9586", "X")
                for k in range(1000)
            ],
            face_amount="0.01",
        )
        project_buyers(conn)
        assert _one(conn, "SELECT count(*) FROM buyers") == 1
        assert _one(
            conn, "SELECT current_award_amount FROM buyers"
        ) == Decimal("10.00")


class TestTheCoverageDenominatorIsIndependent:
    def test_orphan_aggregate_rows_lower_the_share_below_one_hundred(
        self, conn, monkeypatch
    ):
        # A denominator summed from the aggregate would still give 100% here.
        _seed_contracts(conn, MEASURED_BUYERS, occurrences=2)
        original = buyers._l1_aggregate

        def aggregate_without_one_nif(conn):
            return [row for row in original(conn) if row[0] != "S2817015G"]

        monkeypatch.setattr(buyers, "_l1_aggregate", aggregate_without_one_nif)

        result = project_buyers(conn)
        share = result.coverage_share
        assert share.numerator < share.denominator
        assert share.denominator == 10


class TestTheSharesCarryADenominator:
    def test_every_share_names_its_population(self, conn):
        _seed_contracts(conn, MEASURED_BUYERS, occurrences=2)
        result = project_buyers(conn)

        several = result.with_several_spellings_share
        assert (several.numerator, several.denominator) == (2, 3)
        assert "current buyers" in several.population

        retained = result.retained_at_zero_share
        assert (retained.numerator, retained.denominator) == (0, 3)
        assert "known buyers" in retained.population

        contracts = result.contracts_with_buyer_share
        assert (contracts.numerator, contracts.denominator) == (10, 12)
        assert "current contracts" in contracts.population


class TestTheRetainedShareIsOverKnownBuyers:
    """A retained buyer is never among the current ones, so over those the share could
    pass 100%."""

    def test_one_retained_among_four_known_gives_one_of_four(self, conn):
        # Three large buyers (27 contracts each) and a small one (9): burying it keeps 90%,
        # so the guard does not fire.
        large = [
            ("Q2801660H", "ADIF - Presidencia", "ES300", UNMAPPED_DEPARTMENT, "Adif"),
            ("Q2826000H", "AEAT", "ES300", UNMAPPED_DEPARTMENT, "Hacienda"),
            ("S2817015G", "Salud Pública", "ES300", MAPPED_DEPARTMENT, "Sanidad"),
        ]
        small = [("Q2820002J", "CIEMAT", "ES300", UNMAPPED_DEPARTMENT, "X")]
        _seed_contracts(conn, large, occurrences=27)
        _seed_contracts(conn, small, occurrences=9, shift=100_000)
        project_buyers(conn)
        conn.commit()

        tombstone_where(conn, "contracts", "buyer_nif = %s", ("Q2820002J",))
        result = project_buyers(conn)

        retained = result.retained_at_zero_share
        # 1 of 4, current (3) plus retained (1), not 1 of 3.
        assert (retained.numerator, retained.denominator) == (1, 4)
        assert "known buyers" in retained.population
        assert retained.percentage == 25.0


class TestASharedLotCountsItsMoneyOnce:
    """A lot with three awardees publishes one amount on three rows. The buyer counts the
    money once per lot and one contract per awardee. By row it would be 3250.00, not
    1250.00."""

    def test_three_winners_of_a_lot_add_its_amount_once(self, conn):
        buyer = {
            "buyer_nif": "Q2801660H", "buyer_raw": "ADIF - Presidencia",
            "department_code": UNMAPPED_DEPARTMENT, "department_raw": "Adif",
        }
        _seed_custom_contracts(
            conn,
            [
                {**buyer, "document_id": "BOE-B-2025-70001", "lot": "1",
                 "awardee_nif": nif, "awardee_raw": f"WINNER {nif}",
                 "award_amount": Decimal("1000.00"),
                 "row_hash": f"{70_000 + i:064x}"}
                for i, nif in enumerate(("A08435356", "B12345674", "A78053147"))
            ]
            + [
                {**buyer, "document_id": "BOE-B-2025-70002", "lot": None,
                 "awardee_nif": "A08435356", "awardee_raw": "WINNER A",
                 "award_amount": Decimal("250.00"),
                 "row_hash": f"{70_010:064x}"}
            ],
        )

        project_buyers(conn)

        assert _one(conn, "SELECT current_award_amount FROM buyers") == Decimal("1250.00")
        assert _one(conn, "SELECT current_contracts FROM buyers") == 4
