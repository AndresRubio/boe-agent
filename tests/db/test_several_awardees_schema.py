"""The grain of `contracts` since `0029`: `awardee_key(nif, name)` is the name when the
NIF is missing or masked and `upper(nif)` otherwise, so two awardees of a lot coexist
and the same one is not duplicated.

Raw INSERTs with the helper of `test_contracts_schema.py`.
"""

from __future__ import annotations

import psycopg
import pytest

from tests.db.test_contracts_schema import _row

pytestmark = pytest.mark.db


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _key(conn, nif, name):
    return conn.execute(
        "SELECT awardee_key(%s::text, %s::text)", (nif, name)
    ).fetchone()[0]


def _current(conn) -> int:
    return conn.execute(
        "SELECT count(*) FROM contracts WHERE valid_to IS NULL"
    ).fetchone()[0]


class TestTheAwardeeKey:
    def test_without_nif_the_key_is_the_name(self, conn):
        assert _key(conn, None, "Suministros Uno, S.A.") == "Suministros Uno, S.A."

    @pytest.mark.parametrize("mask", ["****1234*", "A0843*356", "*"])
    def test_a_masked_nif_is_not_a_nif_and_the_key_is_the_name(self, conn, mask):
        # 87 awardees of January and February 2025 carry a mask. Two people can share one, so
        # it does not identify.
        assert _key(conn, mask, "Ana Pérez") == "Ana Pérez"

    def test_a_nif_is_the_key_in_uppercase(self, conn):
        # `upper` because the source varies the case.
        assert _key(conn, "a08435356", "Whatever") == "A08435356"
        assert _key(conn, "A08435356", "Another name") == "A08435356"

    def test_it_is_immutable(self, conn):
        # Without `IMMUTABLE` it cannot be in an index expression.
        (volatility,) = conn.execute(
            "SELECT provolatile FROM pg_proc WHERE proname = 'awardee_key'"
        ).fetchone()
        assert volatility == "i"


class TestOneCurrentContractPerNoticeLotAndAwardee:
    def test_two_awardees_of_a_lot_coexist_as_current(self, conn):
        _row(conn, lot="1", awardee_nif="A08435356")
        _row(conn, lot="1", awardee_nif="B46066361",
             awardee_raw="Another Company, S.L.")
        assert _current(conn) == 2

    @pytest.mark.parametrize(
        "changes",
        [
            {"awardee_nif": "a08435356"},
            {"awardee_raw": "SUMINISTROS FABRICADOS UNO SA"},
        ],
        ids=["another_case", "another_name"],
    )
    def test_the_same_nif_collides_even_if_case_or_name_changes(self, conn, changes):
        _row(conn, lot="1")
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _row(conn, lot="1", **changes)
        assert exc.value.diag.constraint_name == "contracts_single_current"

    def test_two_different_masks_with_different_names_coexist(self, conn):
        _row(conn, lot="1", awardee_nif="****1234*", awardee_raw="Ana Pérez")
        _row(conn, lot="1", awardee_nif="****5678*", awardee_raw="Luis Gómez")
        assert _current(conn) == 2

    def test_the_same_mask_with_two_names_also_coexists(self, conn):
        # A mask is not a NIF: the key is the name, and there are two.
        _row(conn, lot="1", awardee_nif="****1234*", awardee_raw="Ana Pérez")
        _row(conn, lot="1", awardee_nif="****1234*", awardee_raw="Luis Gómez")
        assert _current(conn) == 2

    def test_without_nif_the_same_name_collides(self, conn):
        _row(conn, awardee_nif=None, awardee_raw="Ana Pérez")
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _row(conn, awardee_nif=None, awardee_raw="Ana Pérez")
        assert exc.value.diag.constraint_name == "contracts_single_current"

    def test_the_same_awardee_in_two_lots_coexists(self, conn):
        _row(conn, lot="1")
        _row(conn, lot="2")
        assert _current(conn) == 2
