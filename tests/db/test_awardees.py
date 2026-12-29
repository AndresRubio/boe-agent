"""The search of `0024`: a BOE awardee is found by name.

The synthetic words `ZORZALERA` and `ALCORNOQUE` appear nowhere else, so no count can
add up by chance. What is said of the BOE fixture is computed from the stored rows.
"""

import glob
from datetime import datetime, timezone

import pytest

from boe_agent.db import contracts
from boe_agent.parsing import notices
from boe_agent.parsing.notices import QuarantinedContract
from tests.db.test_search import _index_scans
from tests.db.test_views import _seed_contracts

pytestmark = pytest.mark.db


def _search(conn, text: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM search_awardees(%s)", (text,))
        columns = [d.name for d in cur.description]
        rows = [dict(zip(columns, f, strict=True)) for f in cur.fetchall()]
    conn.rollback()
    return rows


def _contract(i: int, **changes) -> dict:
    """A current contract with its own document and hash: `_seed_contracts` numbers from 0
    on each call."""
    base = {"document_id": f"BOE-B-2025-{93_000 + i}", "row_hash": f"{93_000 + i:064x}"}
    base.update(changes)
    return base


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


class TestShapeOfTheRow:
    def test_the_columns_in_their_order(self, conn):
        _seed_contracts(conn, [_contract(0, awardee_raw="ZORZALERA, S.L.",
                                         awardee_nif="B84840685")])
        conn.commit()
        (row,) = _search(conn, "zorzalera")
        # A closed list, so the search carries no money.
        assert list(row) == [
            "key", "nif", "name", "matching_spellings", "awards",
            "with_dossier", "document_id", "lot",
        ]
        assert row == {
            "key": "nif:B84840685", "nif": "B84840685", "name": "ZORZALERA, S.L.",
            "matching_spellings": 1, "awards": 1, "with_dossier": True,
            "document_id": None, "lot": None,
        }


class TestOneNifIsOneRow:
    # Grouping by the raw `awardee_nif` would give two rows.
    def test_lowercase_and_uppercase_are_the_same_nif(self, conn):
        _seed_contracts(conn, [
            _contract(0, awardee_raw="ZORZALERA, S.L.", awardee_nif="B84840685"),
            _contract(1, awardee_raw="Zorzalera SL", awardee_nif="b84840685"),
        ])
        conn.commit()
        (row,) = _search(conn, "zorzalera")
        assert (row["key"], row["nif"]) == ("nif:B84840685", "B84840685")
        assert (row["matching_spellings"], row["awards"]) == (2, 2)


class TestMaskedValuesAreNotGrouped:
    # Grouping masked rows by `(name, nif)` would give one row.
    def test_same_mask_and_same_name_are_two_rows(self, conn):
        _seed_contracts(conn, [
            _contract(0, awardee_raw="Alcornoque Garcia", awardee_nif="****0891*"),
            _contract(1, awardee_raw="Alcornoque Garcia", awardee_nif="****0891*",
                      lot="2"),
        ])
        conn.commit()
        rows = _search(conn, "alcornoque")
        assert [(f["document_id"], f["lot"]) for f in rows] == [
            ("BOE-B-2025-93000", None), ("BOE-B-2025-93001", "2"),
        ]
        for f in rows:
            assert (f["key"], f["with_dossier"], f["nif"]) == (None, False, "****0891*")
            assert (f["matching_spellings"], f["awards"]) == (1, 1)
            assert f["name"] == "Alcornoque Garcia"

    def test_without_nif_it_is_a_row_without_a_dossier(self, conn):
        _seed_contracts(conn, [
            _contract(0, awardee_raw="Alcornoque Perez", awardee_nif=None),
        ])
        conn.commit()
        (row,) = _search(conn, "alcornoque")
        assert (row["key"], row["nif"], row["with_dossier"]) == (None, None, False)
        assert row["document_id"] == "BOE-B-2025-93000"

    def test_full_nif_ones_come_first_at_equal_count(self, conn):
        _seed_contracts(conn, [
            _contract(0, awardee_raw="Alcornoque Garcia", awardee_nif="****0891*"),
            _contract(1, awardee_raw="ALCORNOQUE, S.A.", awardee_nif="A08435356"),
        ])
        conn.commit()
        assert [f["with_dossier"] for f in _search(conn, "alcornoque")] == [True, False]


class TestCurrentOnly:
    # A buried version does not match.
    def test_a_buried_version_does_not_match(self, conn):
        _seed_contracts(conn, [
            _contract(0, awardee_raw="ZORZALERA, S.L.", awardee_nif="B84840685"),
            _contract(1, awardee_raw="ZORZALERA OLD, S.L.",
                      awardee_nif="A08435356"),
        ])
        conn.execute(
            "UPDATE contracts SET valid_to = now() WHERE document_id = 'BOE-B-2025-93001'"
        )
        conn.commit()
        assert [f["key"] for f in _search(conn, "zorzalera")] == ["nif:B84840685"]


class TestItUsesTheIndex:
    # Without decoys and `ANALYZE` the planner picks a cheap partial index on
    # `valid_to IS NULL` and never reaches the GIN.
    def test_it_goes_through_contracts_search_idx(self, conn):
        _seed_contracts(conn, [
            _contract(0, awardee_raw="ZORZALERA, S.L."),
            *[_contract(i, awardee_raw=f"DECOY {i} SL", awardee_nif=f"B{i:08d}")
              for i in range(1, 101)],
        ])
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("ANALYZE contracts")
        conn.commit()
        assert "contracts_search_idx" in _index_scans(
            conn, "SELECT * FROM search_awardees('zorzalera')"
        )


class TestTheEmptyQuery:
    # Matching with `ILIKE` would make '' return everything.
    @pytest.mark.parametrize("query", ["", "de la"])
    def test_zero_rows(self, conn, query):
        _seed_contracts(conn, [
            _contract(0, awardee_raw="SERVICIOS DE LA ZORZALERA, S.L."),
        ])
        conn.commit()
        assert _search(conn, query) == []


class TestTheName:
    # The name is chosen among the matching spellings only.
    def test_the_spelling_matching_most_not_the_one_seen_most(self, conn):
        _seed_contracts(conn, [
            _contract(0, awardee_raw="ACME ZORZALERA SL", awardee_nif="B84840685"),
            _contract(1, awardee_raw="ACME SL", awardee_nif="B84840685"),
            _contract(2, awardee_raw="ACME SL", awardee_nif="B84840685"),
            _contract(3, awardee_raw="ACME SL", awardee_nif="B84840685"),
        ])
        conn.commit()
        (row,) = _search(conn, "zorzalera")
        assert row["name"] == "ACME ZORZALERA SL"
        # Only matching rows count.
        assert (row["matching_spellings"], row["awards"]) == (1, 1)

    # The test container already sorts byte by byte, so this shows a deterministic tie
    # break; `test_live_definitions.py` pins `COLLATE "C"`.
    def test_ties_between_equally_frequent_spellings_resolve_the_same_way(self, conn):
        _seed_contracts(conn, [
            _contract(0, awardee_raw="ZORZALERA SL", awardee_nif="B84840685"),
            _contract(1, awardee_raw="ZORZALERA SL", awardee_nif="B84840685"),
            _contract(2, awardee_raw="ZORZALERA BETA SL", awardee_nif="B84840685"),
            _contract(3, awardee_raw="ZORZALERA ALFA SL", awardee_nif="B84840685"),
            _contract(4, awardee_raw="ZORZALERA ALFA SL", awardee_nif="B84840685"),
        ])
        conn.commit()
        (row,) = _search(conn, "zorzalera")
        assert row["name"] == "ZORZALERA ALFA SL"
        assert (row["matching_spellings"], row["awards"]) == (3, 5)


class TestBoeFixture:
    # Without the masked branch the fixture's masked rows would not be found.
    @pytest.fixture
    def fixture_contracts(self, conn):
        saved = 0
        for path in sorted(glob.glob("tests/fixtures/boe/notices/*.xml")):
            identifier = path.split("/")[-1][:-4]
            text = open(path, encoding="utf-8").read()
            try:
                output = notices.parse(text, identifier)
            except notices.NotAFormalization:
                continue
            assert not isinstance(output, QuarantinedContract), identifier
            for contract in output:
                contracts.save_contract(
                    conn, contract, source_url="https://www.boe.es/x",
                    fetched_at=datetime(2025, 3, 12, tzinfo=timezone.utc),
                )
                saved += 1
        conn.commit()
        # 30 of the first capture + 35 + 3 + 2; none overwrites another.
        assert saved == 70
        return conn

    def test_each_contract_is_found_by_its_name(self, fixture_contracts):
        with fixture_contracts.cursor() as cur:
            cur.execute(
                "SELECT document_id, lot, awardee_raw, awardee_nif"
                " FROM contracts WHERE valid_to IS NULL ORDER BY document_id, lot"
            )
            saved_rows = cur.fetchall()
        fixture_contracts.rollback()
        masked = [g for g in saved_rows if g[3] is None or "*" in g[3]]
        # Without masked NIFs half of this would test nothing.
        assert masked, "the fixture has no masked NIF"

        for document_id, lot, name, nif in saved_rows:
            rows = _search(fixture_contracts, name)
            if nif is None or "*" in nif:
                own = [f for f in rows
                       if (f["document_id"], f["lot"]) == (document_id, lot)]
                assert len(own) == 1, (document_id, name)
                assert own[0]["with_dossier"] is False and own[0]["key"] is None
            else:
                keys = {f["key"] for f in rows}
                assert f"nif:{nif.upper()}" in keys, (document_id, name)
