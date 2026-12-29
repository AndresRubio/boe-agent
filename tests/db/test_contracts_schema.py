"""Every CHECK of `contracts` fires by its name, and every one is classified."""

from __future__ import annotations

import psycopg
import pytest

from boe_agent.db import contracts
from tests.parsing.test_notices import L1_FIELDS

#: The five columns `0013` adds, in the order of the ALTER.
BUYER_COLUMNS = (
    "buyer_nif",
    "buyer_raw",
    "buyer_nuts",
    "department_code",
    "department_raw",
)

#: The four columns `0026` adds, in the order of the ALTER.
PROCEDURE_COLUMNS = (
    "procedure_code",
    "procedure_raw",
    "contract_type_code",
    "contract_type_raw",
)

#: The three columns `0034` adds, in the order of the ALTER.
CPV_SME_BUYER_PROCEDURE_COLUMNS = (
    "cpv_codes",
    "cpv_raw",
    "is_sme",
)

pytestmark = pytest.mark.db

HASH_OK = "b" * 64


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _row(conn, **changes):
    row = {
        "document_id": "BOE-B-2025-8960",
        "lot": None,
        "awardee_raw": "Suministros Fabricados Uno, S.A.",
        "awardee_nif": "A08435356",
        "award_amount": "4526.60",
        "row_hash": HASH_OK,
        "source_url": "https://www.boe.es/x",
        "parser_version": "anuncios_l1/2",
        # The optional columns default to NULL.
        "buyer_nif": None,
        "buyer_raw": None,
        "buyer_nuts": None,
        "department_code": None,
        "department_raw": None,
        "procedure_code": None,
        "procedure_raw": None,
        "contract_type_code": None,
        "contract_type_raw": None,
        "cpv_codes": None,
        "cpv_raw": None,
        "is_sme": None,
    }
    row.update(changes)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO contracts (document_id, lot, awardee_raw,"
            " awardee_nif, award_amount,"
            " row_hash, source_url, parser_version,"
            " buyer_nif, buyer_raw, buyer_nuts, department_code,"
            " department_raw, procedure_code, procedure_raw,"
            " contract_type_code, contract_type_raw,"
            " cpv_codes, cpv_raw, is_sme) VALUES"
            " (%(document_id)s, %(lot)s, %(awardee_raw)s,"
            " %(awardee_nif)s, %(award_amount)s,"
            " %(row_hash)s, %(source_url)s,"
            " %(parser_version)s, %(buyer_nif)s, %(buyer_raw)s,"
            " %(buyer_nuts)s, %(department_code)s, %(department_raw)s,"
            " %(procedure_code)s, %(procedure_raw)s,"
            " %(contract_type_code)s, %(contract_type_raw)s,"
            " %(cpv_codes)s::text[], %(cpv_raw)s, %(is_sme)s)",
            row,
        )


class TestValidRowGetsIn:
    """Positive control: without it everything here passes because nothing gets in."""

    def test_a_row_without_a_lot_gets_in(self, conn):
        _row(conn)

    def test_a_row_with_a_lot_gets_in(self, conn):
        _row(conn, lot="001")


class TestTableHasNoColumnForTheBid:
    """Bids are not stored (`docs/status.md`). The parser tests cannot see a migration that
    adds a column "just in case", so the table is checked too."""

    def _columns(self, conn, table_name: str) -> list[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = %s ORDER BY ordinal_position",
                (table_name,),
            )
            return [f[0] for f in cur.fetchall()]

    def test_the_set_of_columns_is_closed(self, conn):
        # `ADD COLUMN` appends, so the physical order is not that of `L1_FIELDS`, but it is
        # derived from it: the original fields, the audit columns and then each migration's.
        audit = ["valid_from", "valid_to", "ingested_at", "source_url", "parser_version"]
        added = BUYER_COLUMNS + PROCEDURE_COLUMNS + CPV_SME_BUYER_PROCEDURE_COLUMNS
        originals = [c for c in L1_FIELDS if c not in added]
        assert set(added) <= set(L1_FIELDS)
        assert self._columns(conn, "contracts") == [
            "version_id",
            *originals,
            *audit,
            *BUYER_COLUMNS,
            *PROCEDURE_COLUMNS,
            *CPV_SME_BUYER_PROCEDURE_COLUMNS,
        ]

    def test_quarantine_has_no_column_for_the_bid_either(self, conn):
        """`partial` is free `jsonb`: it holds counts of what was not understood, never bid
        values, which a list of columns cannot enforce."""
        assert self._columns(conn, "contract_quarantine") == [
            "id",
            "source",
            "endpoint",
            "day_window",
            "document_id",
            "fetched_at",
            "invariant",
            "detail",
            "partial",
            "parser_version",
            "detected_at",
            "resolved_at",
        ]


class TestEveryCheckTrips:
    @pytest.mark.parametrize(
        "changes, constraint_name",
        [
            ({"row_hash": "shortened"}, "contracts_row_hash_is_sha256_hex"),
            # Zero is accepted: see `test_zero_amount_schema.py`.
            ({"award_amount": "-1"}, "contracts_amount_not_negative"),
            ({"document_id": "BDNS-1"}, "contracts_document_is_a_notice"),
            ({"lot": "one"}, "contracts_lot_is_numeric"),
            ({"awardee_raw": ""}, "contracts_awardee_not_empty"),
        ],
    )
    def test_the_named_constraint_is_the_one_that_trips(self, conn, changes, constraint_name):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, **changes)
        assert exc.value.diag.constraint_name == constraint_name


class TestAmountIsANumberNotJustPositive:
    """`numeric` admits NaN and Infinity and orders NaN above every finite value, so a bare
    `> 0` lets both in and one NaN row turns every `sum()` into NaN."""

    @pytest.mark.parametrize("value", ["NaN", "Infinity"])
    def test_neither_nan_nor_infinity_get_in(self, conn, value):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, award_amount=value)
        assert exc.value.diag.constraint_name == "contracts_amount_not_negative"


def _anchor(
    conn,
    *,
    document_id: str = "BOE-B-2025-8960",
    day_window: str = "2025-01-02",
    source: str = "boe",
    endpoint: str = "notice",
    fetched_at: str = "1999-01-01",
) -> str:
    """The L0 document a quarantine hangs from. Returns `fetched_at`."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_documents (source, endpoint, day_window,"
            " document_id, fetched_at, content, content_hash, source_url,"
            " parser_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (source, endpoint, day_window, document_id, fetched_at,
             "<x/>", "a" * 64, "https://www.boe.es/x", "boe_l0/1"),
        )
    return fetched_at


def _quarantine_row_insert(conn, **changes):
    row = {
        "source": "boe",
        "endpoint": "notice",
        "day_window": "2025-01-02",
        "document_id": "BOE-B-2025-8960",
        "fetched_at": "1999-01-01",
        "invariant": "unreadable_xml",
        "detail": "not understood",
        "parser_version": "anuncios_l1/2",
    }
    row.update(changes)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO contract_quarantine (source, endpoint, day_window,"
            " document_id, fetched_at, invariant, detail, parser_version)"
            " VALUES (%(source)s, %(endpoint)s, %(day_window)s, %(document_id)s,"
            " %(fetched_at)s, %(invariant)s, %(detail)s, %(parser_version)s)",
            row,
        )


class TestBuyerColumns:
    """NULL means the source did not publish it; `''` means nothing."""

    @pytest.mark.parametrize(
        "column_name, constraint_name",
        [
            ("buyer_nif", "contracts_buyer_nif_not_empty"),
            ("buyer_raw", "contracts_buyer_raw_not_empty"),
            ("buyer_nuts", "contracts_buyer_nuts_not_empty"),
            ("department_code", "contracts_department_code_not_empty"),
            ("department_raw", "contracts_department_raw_not_empty"),
        ],
    )
    def test_the_empty_column_is_refused_by_name(self, conn, column_name, constraint_name):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, **{column_name: ""})
        assert exc.value.diag.constraint_name == constraint_name


class TestProcedureColumns:
    """NULL or a value, never `''`. No CHECK on which codes exist: the vocabulary is not
    known yet."""

    @pytest.mark.parametrize("column_name", PROCEDURE_COLUMNS)
    def test_the_empty_column_is_refused_by_name(self, conn, column_name):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, **{column_name: ""})
        assert exc.value.diag.constraint_name == f"contracts_{column_name}_not_empty"

    def test_a_code_nobody_has_seen_gets_in(self, conn):
        # The set of codes stays open, since a migration freezes it.
        _row(
            conn,
            procedure_code="99", procedure_raw="A new procedure",
            contract_type_code="99", contract_type_raw="A new type",
        )


class TestCpvAndSmeColumns:
    """NULL means "the notice does not say it", or a row written before `anuncios_l1/7`."""

    @pytest.mark.parametrize(
        "changes, constraint_name",
        [
            # An empty string is not data.
            ({"cpv_raw": ""}, "contracts_cpv_raw_not_empty"),
            # An empty list says nothing: the parser yields `None`.
            ({"cpv_codes": []}, "contracts_cpv_codes_not_empty"),
            # `true` or NULL, never `false`: the source never publishes a no.
            ({"is_sme": False}, "contracts_is_sme_only_if"),
        ],
    )
    def test_the_named_constraint_is_the_one_that_trips(self, conn, changes, constraint_name):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, **changes)
        assert exc.value.diag.constraint_name == constraint_name

    def test_a_row_with_all_three_gets_in_as_is(self, conn):
        _row(
            conn,
            cpv_codes=["45000000", "71000000", "45000000"],
            cpv_raw="45000000 Construction work\n71000000 Architecture\n45000000 Construction work",
            is_sme=True,
        )
        with conn.cursor() as cur:
            cur.execute("SELECT cpv_codes, cpv_raw, is_sme FROM contracts")
            assert cur.fetchall() == [(
                ["45000000", "71000000", "45000000"],
                "45000000 Construction work\n71000000 Architecture\n45000000 Construction work",
                True,
            )]

    def test_a_code_nobody_has_seen_gets_in(self, conn):
        # No CHECK on which codes exist nor on their shape.
        _row(conn, cpv_codes=["99999999", "not a code"], cpv_raw="99999999 New")


class TestVersionDoesNotEndBeforeItStarts:
    """Our code sets `valid_from` and `valid_to`, so an inverted interval is our bug."""

    def test_valid_to_before_valid_from_is_refused(self, conn):
        with conn.cursor() as cur, pytest.raises(psycopg.errors.CheckViolation) as exc:
            cur.execute(
                "INSERT INTO contracts (document_id, awardee_raw,"
                " award_amount, row_hash, source_url, parser_version,"
                " valid_from, valid_to) VALUES ('BOE-B-2025-1', 'X, S.L.', 1,"
                " %s, 'u', 'p', '2026-01-01', '2020-01-01')",
                ("a" * 64,),
            )
        assert exc.value.diag.constraint_name == "contracts_validity_coherent"


class TestNoTextColumnStoresTheEmptyString:
    """`awardee_nif` may be NULL (some notices have none) but not `''`. The asterisk stays
    legal here."""

    @pytest.mark.parametrize(
        "changes, constraint_name",
        [
            ({"awardee_nif": ""}, "contracts_awardee_nif_not_empty"),
            ({"source_url": ""}, "contracts_source_url_not_empty"),
            ({"parser_version": ""}, "contracts_parser_version_not_empty"),
        ],
    )
    def test_the_named_constraint_is_the_one_that_trips(self, conn, changes, constraint_name):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, **changes)
        assert exc.value.diag.constraint_name == constraint_name

    def test_but_a_truly_absent_nif_still_gets_in(self, conn):
        _row(conn, awardee_nif=None)

    def test_and_the_masked_nif_still_gets_in(self, conn):
        # Unlike BDNS, where a mask means a natural person, the BOE's awardees are all kept
        # and 4 of 30 measured NIFs are masked.
        _row(conn, awardee_nif="****6603*")


class TestQuarantineHangsFromAnExistingDocument:
    """A quarantine can be reprocessed from the exact bytes that produced it, without
    network. A dangling pointer would lose them."""

    def test_without_a_row_in_l0_the_quarantine_does_not_get_in(self, conn):
        with pytest.raises(psycopg.errors.ForeignKeyViolation) as exc:
            _quarantine_row_insert(conn, document_id="NOT-IN-L0")
        assert (
            exc.value.diag.constraint_name == "contract_quarantine_l0_documents_fk"
        )

    def test_with_its_document_in_l0_it_gets_in(self, conn):
        _anchor(conn)
        _quarantine_row_insert(conn)

    def test_the_five_coordinates_count_not_only_the_document(self, conn):
        """The FK is over five columns, so the document in another window does not count."""
        _anchor(conn, day_window="2025-01-02")
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _quarantine_row_insert(conn, day_window="2025-01-03")


class TestReprojectingDoesNotDuplicateQuarantine:
    """The quarantine rates are counted over this table and stop the sweep, so without this
    UNIQUE every replay would inflate them."""

    def test_the_same_parser_on_the_same_observation_does_not_duplicate(self, conn):
        _anchor(conn)
        _quarantine_row_insert(conn)
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _quarantine_row_insert(conn)
        assert exc.value.diag.constraint_name == "contract_quarantine_grain"

    def test_but_ANOTHER_parser_does_add_a_row(self, conn):
        """That another version rejected it too is information this book keeps."""
        _anchor(conn)
        _quarantine_row_insert(conn, parser_version="anuncios_l1/2")
        _quarantine_row_insert(conn, parser_version="anuncios_l1/3")
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contract_quarantine")
            assert cur.fetchone()[0] == 2


class TestQuarantineAlsoRequiresMeaningfulText:
    @pytest.mark.parametrize(
        "changes, constraint_name",
        [
            ({"source": ""}, "contract_quarantine_source_not_empty"),
            ({"endpoint": ""}, "contract_quarantine_endpoint_not_empty"),
            ({"detail": ""}, "contract_quarantine_detail_not_empty"),
            ({"parser_version": ""},
             "contract_quarantine_parser_version_not_empty"),
        ],
    )
    def test_the_named_constraint_is_the_one_that_trips(self, conn, changes, constraint_name):
        # CHECKs run before the FK, so no anchor is needed.
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _quarantine_row_insert(conn, **changes)
        assert exc.value.diag.constraint_name == constraint_name

    def test_nothing_is_resolved_before_being_detected(self, conn):
        _anchor(conn)
        with conn.cursor() as cur, pytest.raises(psycopg.errors.CheckViolation) as exc:
            cur.execute(
                "INSERT INTO contract_quarantine (source, endpoint, day_window,"
                " document_id, fetched_at, invariant, detail,"
                " parser_version, detected_at, resolved_at) VALUES"
                " ('boe', 'notice', '2025-01-02', 'BOE-B-2025-8960',"
                " '1999-01-01', 'unreadable_xml', 'x', 'p', '2026-01-01',"
                " '2020-01-01')"
            )
        assert (
            exc.value.diag.constraint_name == "contract_quarantine_resolved_after"
        )


class TestOneCurrentContractPerLotAndAwardee:
    """`contracts_single_current`, here always with the same awardee;
    `test_several_awardees_schema.py` covers several."""

    def test_two_live_rows_of_the_same_lot_and_awardee_are_refused(self, conn):
        _row(conn)
        with pytest.raises(psycopg.errors.UniqueViolation):
            _row(conn)

    def test_but_a_closed_one_and_a_live_one_coexist(self, conn):
        _row(conn)
        with conn.cursor() as cur:
            cur.execute("UPDATE contracts SET valid_to = now()")
        _row(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts")
            assert cur.fetchone()[0] == 2

    def test_different_lots_of_the_same_document_coexist(self, conn):
        _row(conn, lot="1")
        _row(conn, lot="2")
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 2


class TestConstraintsAreClassified:
    def test_none_is_left_unclassified(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint c JOIN pg_class t"
                " ON t.oid = c.conrelid WHERE t.relname = 'contracts'"
                " AND c.contype = 'c'"
            )
            in_the_database = {f[0] for f in cur.fetchall()}
        classified = contracts._SOURCE_CHECKS | contracts._CHECKS_OF_THIS_CODE
        assert in_the_database == classified

    def test_the_two_families_are_disjoint(self):
        assert not (contracts._SOURCE_CHECKS & contracts._CHECKS_OF_THIS_CODE)


class TestThereIsNoMaskCheck:
    def test_no_constraint_forbids_the_asterisk(self, conn):
        """The CHECK of `grants` copied here would reject every masked NIF the BOE publishes."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " JOIN pg_class t ON t.oid = c.conrelid"
                " WHERE t.relname = 'contracts' AND c.contype = 'c'"
            )
            definitions = [f[0] for f in cur.fetchall()]
        with_mask = [d for d in definitions if "*" in d and "LIKE" in d.upper()]
        assert with_mask == [], with_mask
