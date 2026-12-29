"""What `0028` changes: a lot at 0.00 euros gets in, as the BOE publishes it (42 of
1,648 contracts of January and February 2025), `inconsistent_contract` joins the
closed set of quarantine invariants and `v_coverage` counts current lots at zero.

Raw INSERTs with the helpers of `test_contracts_schema.py`.
"""

from __future__ import annotations

import re
from decimal import Decimal

import psycopg
import pytest

from tests.db.test_contracts_schema import _anchor, _quarantine_row_insert, _row
from tests.db.test_views import _seed_contracts

pytestmark = pytest.mark.db


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


class TestTheAmount:
    def test_what_is_not_a_non_negative_amount_does_not_go_in(self, conn):
        """A negative cent, the boundary of `>= 0`."""
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, award_amount="-0.01")
        assert exc.value.diag.constraint_name == "contracts_amount_not_negative"


class TestTheInvariant:
    def test_an_incoherent_contract_goes_in(self, conn):
        _anchor(conn)
        _quarantine_row_insert(conn, invariant="inconsistent_contract")
        with conn.cursor() as cur:
            cur.execute("SELECT invariant FROM contract_quarantine")
            assert cur.fetchall() == [("inconsistent_contract",)]

    @pytest.mark.parametrize(
        "invariant", ["unreadable_xml", "no_awardees", "no_amount"]
    )
    def test_the_three_from_before_still_go_in(self, conn, invariant):
        _anchor(conn)
        _quarantine_row_insert(conn, invariant=invariant)

    def test_the_set_stays_closed(self, conn):
        _anchor(conn)
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _quarantine_row_insert(conn, invariant="something_else")
        assert (
            exc.value.diag.constraint_name == "contract_quarantine_invariant_known"
        )

    def test_the_set_is_exactly_the_four_the_parser_writes(self, conn):
        # Refusing one value does not show there is no fifth, so the current CHECK is read from
        # the catalogue. The four are those `parsing/notices.py` writes.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
                " WHERE conname = 'contract_quarantine_invariant_known'"
            )
            (definition,) = cur.fetchone()
        assert set(re.findall(r"'([^']*)'", definition)) == {
            "unreadable_xml",
            "no_awardees",
            "no_amount",
            "inconsistent_contract",
        }, definition


class TestTheZeroCompanion:
    def _pair(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT numerator, denominator, population FROM v_coverage"
                " WHERE ledger = 'contracts'"
                "   AND figure = 'lot awarded at 0.00 euros'"
                "   AND day_window IS NULL"
            )
            return cur.fetchall()

    def test_it_counts_current_lots_at_zero_over_the_current_ones(self, conn):
        # One at zero and two above, current; a fourth at zero with its version closed counts
        # neither above nor below.
        _seed_contracts(
            conn,
            [
                {"document_id": "BOE-B-2025-7401", "award_amount": Decimal("0.00")},
                {"document_id": "BOE-B-2025-7402", "award_amount": Decimal("0.01")},
                {"document_id": "BOE-B-2025-7403", "award_amount": Decimal("4526.60")},
                {"document_id": "BOE-B-2025-7404", "award_amount": Decimal("0.00")},
            ],
        )
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE contracts SET valid_to = now() WHERE document_id = 'BOE-B-2025-7404'"
            )
        assert self._pair(conn) == [
            (Decimal("1"), Decimal("3"), "current lots"),
        ]

    def test_without_contracts_the_row_is_there_and_gives_zero_over_zero(self, conn):
        assert self._pair(conn) == [
            (Decimal("0"), Decimal("0"), "current lots"),
        ]
