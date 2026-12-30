"""The search of `0018`: the normaliser, the four `search_*` functions and their indexes.
`test_live_definitions.py` checks that the normaliser is on both sides.

Red Cross is the 1,925 records of `grants_nif_Q2866001G.json` under 133 spellings,
projected as in `test_entities.py`; figures about it are computed from the file. A
synthetic decoy shares `ROJA` with it, so "exactly one row" can fail.
"""

import json
import re

import pytest

from boe_agent.db import entities
from boe_agent.db.grantors import project_grantors
from boe_agent.db.buyers import project_buyers
from tests.db.test_entities import FIXTURES
from tests.db.test_views import _seed_grants, _seed_contracts
from tests.support.grants import F_RED_CROSS, F_UTE, grants_of, seed

pytestmark = pytest.mark.db

RED_CROSS_NIF = "Q2866001G"

#: The six mojibake families, each as the word `ESPAÑOLA` as BDNS publishes it in the
#: fixture.
CORRUPTED_SPANISH = (
    "ESPA¿OLA",  # U+00BF
    "ESPAÃ¿OLA",  # U+00C3 U+00BF
    "ESPAÐOLA",  # U+00D0
    "ESPAÃ‘OLA",  # U+00C3 U+2018
    "ESPAÃ?OLA",  # U+00C3 + '?'
    "ESPA&XD1OLA",  # a mangled `&#XD1;`: 14 records of the fixture
)

#: `ESPAÑOLA` as a whole word, clean or in any of the six families. The search works by
#: lexemes and `ESPAÑOLACUENCA`, a real spelling of the fixture, is not that word.
_SPANISH_WORD = re.compile(
    r"(?<!\w)ESPA(?:Ñ|¿|Ã¿|Ð|Ã‘|Ã\?|&XD1)OLA(?!\w)"
)


def _fixture_beneficiaries() -> set[str]:
    data = json.loads((FIXTURES / F_RED_CROSS).read_text(encoding="utf-8"))
    return {r["beneficiario"] for r in data["registros"]}


def _one(conn, query: str, parameters=()):
    with conn.cursor() as cur:
        cur.execute(query, parameters)
        return cur.fetchone()[0]


def _rows(conn, query: str, parameters=()) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(query, parameters)
        columns = [d.name for d in cur.description]
        return [dict(zip(columns, f, strict=True)) for f in cur.fetchall()]


def _search_entities(conn, text: str) -> list[dict]:
    return _rows(conn, "SELECT * FROM search_entities(%s)", (text,))


def _seed_decoy(conn) -> None:
    """A second entity that shares only the word `ROJA` with Red Cross, built from a UTE
    fixture record with another NIF, `person_id` and name."""
    base = grants_of(F_UTE)[0]
    seed(
        conn,
        [
            base._replace(
                id=base.id + 80_000_000,
                grant_code=f"{base.grant_code}-DECOY",
                beneficiary_nif="B12345674",
                beneficiary_raw="B12345674 FUNDACION CASA ROJA",
                person_id=base.person_id + 80_000_000,
            )
        ],
    )


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


@pytest.fixture
def red_cross(conn):
    """The Red Cross fixture plus the decoy, projected and committed (the deferred FK of
    `0008` is checked at COMMIT)."""
    seed(conn, grants_of(F_RED_CROSS))
    _seed_decoy(conn)
    entities.project_entities(conn)
    conn.commit()
    return conn


# --- the normaliser -----------------------------------------------------------


class TestTheNormalizer:
    @pytest.mark.parametrize("corrupted", CORRUPTED_SPANISH)
    def test_each_family_is_spanish_again(self, conn, corrupted):
        assert _one(conn, "SELECT normalize_search(%s)", (corrupted,)) == _one(
            conn, "SELECT normalize_search('ESPAÑOLA')"
        )

    def test_the_corrupted_accented_e_too(self, conn):
        # `COMITÃ‰` is the fifth family on its other letter (U+00C3 U+2030).
        assert _one(conn, "SELECT normalize_search('COMITÃ‰')") == "COMITE"

    def test_it_strips_the_accent_and_keeps_the_enye(self, conn):
        assert _one(conn, "SELECT normalize_search('Coruña')") == "CORUÑA"
        assert _one(conn, "SELECT normalize_search('Política')") == "POLITICA"

    def test_it_is_strict(self, conn):
        assert _one(conn, "SELECT normalize_search(NULL)") is None

    def test_a_question_does_not_lose_its_first_word(self, conn):
        # `¿` is mojibake only between two letters; opening a question it is punctuation.
        assert _one(conn, "SELECT normalize_search('¿cruz roja?')") == "¿CRUZ ROJA?"
        assert _one(conn, "SELECT normalize_search('ESPA¿OLA')") == "ESPAÑOLA"
        assert _one(conn, "SELECT normalize_search('¿ESPA¿OLA?')") == "¿ESPAÑOLA?"

    def test_a_question_finds_the_same_as_its_text(self, red_cross):
        assert _search_entities(red_cross, "¿española?") == _search_entities(
            red_cross, "ESPAÑOLA"
        )

    def test_lowercase_is_uppercased_without_depending_on_lc_ctype(self, conn):
        # `translate` carries the accented lower case, whatever `upper()` knows.
        assert _one(conn, "SELECT normalize_search('española')") == "ESPAÑOLA"
        assert _one(conn, "SELECT normalize_search('áéíóúü')") == "AEIOUU"


# --- every spelling finds its entity ------------------------------------------


class TestEverySpellingFindsItsEntity:
    @pytest.mark.parametrize(
        "query", ["CREU ROJA", "CRUZ VERMELLA", "CRUZ ROJA ESPAÃ‘OLA"]
    )
    def test_each_query_resolves_to_red_cross_and_nobody_else(
        self, red_cross, query
    ):
        rows = _search_entities(red_cross, query)
        assert [f["nif"] for f in rows] == [RED_CROSS_NIF], rows

    def test_the_decoy_exists_and_is_found(self, red_cross):
        # "Nobody else" must not pass because the decoy was never projected.
        nifs = {f["nif"] for f in _search_entities(red_cross, "roja")}
        assert nifs == {RED_CROSS_NIF, "B12345674"}

    def test_the_corrupted_query_finds_the_same_as_the_clean_one(
        self, red_cross
    ):
        # A corrupted query that only matched the equally corrupted spelling would still return
        # one row, with ONE matching spelling.
        (cleaned,) = _search_entities(red_cross, "CRUZ ROJA ESPAÑOLA")
        (corrupted,) = _search_entities(red_cross, "CRUZ ROJA ESPAÃ‘OLA")
        assert corrupted == cleaned
        assert cleaned["matching_spellings"] > 1

    def test_the_shape_of_the_row(self, red_cross):
        (row,) = _search_entities(red_cross, "CREU ROJA")
        assert list(row) == [
            "key",
            "nif",
            "preferred_name",
            "matching_spellings",
            "matching_occurrences",
        ]
        assert row["key"] == f"nif:{RED_CROSS_NIF}"
        assert row["matching_occurrences"] >= row["matching_spellings"] > 0


# --- corrupted spellings count ------------------------------------------------


class TestCorruptedSpellingsCount:
    def test_spanish_counts_the_five_families(self, red_cross):
        beneficiaries = _fixture_beneficiaries()
        expected = {b for b in beneficiaries if _SPANISH_WORD.search(b)}
        # The population must carry the families, or the test proves less than it says.
        for corrupted in CORRUPTED_SPANISH:
            assert any(corrupted in b for b in expected), corrupted

        (row,) = _search_entities(red_cross, "ESPAÑOLA")
        assert row["nif"] == RED_CROSS_NIF
        assert row["matching_spellings"] >= len(expected)

    def test_each_corrupted_spelling_is_among_the_matches(self, red_cross):
        # The same claim spelling by spelling: the `>=` above could add up with others.
        matching = {
            f["name_raw"]
            for f in _rows(
                red_cross,
                "SELECT name_raw FROM entity_names"
                " WHERE to_tsvector('spanish', normalize_search(name_raw))"
                "    @@ plainto_tsquery('spanish', normalize_search('ESPAÑOLA'))",
            )
        }
        for corrupted in CORRUPTED_SPANISH:
            assert any(corrupted in c for c in matching), corrupted

    def test_a_corrupted_query_finds_the_clean_ones(self, red_cross):
        # The query side: unnormalised, `ESPA¿OLA` splits into `espa` and `ola`.
        (cleaned,) = _search_entities(red_cross, "ESPAÑOLA")
        (corrupted,) = _search_entities(red_cross, "ESPA¿OLA")
        assert corrupted == cleaned


# --- an empty query is empty ---------------------------------------------------


class TestEmptyQueryReturnsNothing:
    @pytest.mark.parametrize("query", ["", "de la", "ZZZQXJ"])
    def test_zero_rows(self, red_cross, query):
        assert _search_entities(red_cross, query) == []

    @pytest.mark.parametrize("query", ["", "de la"])
    def test_the_tsquery_is_really_empty(self, conn, query):
        # The assumption the zero rows rest on, measured.
        assert (
            _one(
                conn,
                "SELECT plainto_tsquery('spanish', normalize_search(%s))::text",
                (query,),
            )
            == ""
        )


# --- the search uses the index -------------------------------------------------


def _nodes(plan: dict):
    yield plan
    for child in plan.get("Plans", []):
        yield from _nodes(child)


def _index_scans(conn, query: str, parameters=()) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("SET LOCAL enable_seqscan = off")
        cur.execute(f"EXPLAIN (FORMAT JSON) {query}", parameters)
        (plan,) = cur.fetchone()[0]
    conn.rollback()
    return {
        node["Index Name"]
        for node in _nodes(plan["Plan"])
        if node["Node Type"] == "Bitmap Index Scan"
    }


class TestSearchUsesTheIndex:
    def test_the_query_over_the_spellings(self, red_cross):
        assert "entity_names_search_idx" in _index_scans(
            red_cross,
            "SELECT * FROM entity_names"
            " WHERE to_tsvector('spanish', normalize_search(name_raw))"
            "    @@ plainto_tsquery('spanish', normalize_search('CREU ROJA'))",
        )

    def test_search_entities_goes_through_both_indexes(self, red_cross):
        # The function is SQL and `STABLE`, so the planner inlines it.
        assert _index_scans(
            red_cross, "SELECT * FROM search_entities('CREU ROJA')"
        ) >= {"entity_names_search_idx", "entities_search_idx"}


# --- the other three functions -------------------------------------------------


class TestSearchGrantors:
    def test_it_finds_its_own_and_not_the_other(self, conn):
        # Synthetic: two third levels under one ministry.
        _seed_grants(
            conn,
            [
                {"level3": "DIRECCION GENERAL DE POLITICA FORESTAL"},
                {"level3": "SERVICIO DE SALUD"},
                {"level3": "DIRECCION GENERAL DE POLITICA FORESTAL"},
            ],
        )
        project_grantors(conn)
        rows = _rows(conn, "SELECT * FROM search_grantors(%s)", ("política forestal",))
        # `grantors.level3` is the normalised lower case form; the raw spelling is what matches.
        assert [(f["level3"].upper(), f["matching_spellings"]) for f in rows] == [
            ("DIRECCION GENERAL DE POLITICA FORESTAL", 1)
        ]
        assert list(rows[0]) == ["id", "level1", "level2", "level3", "matching_spellings"]
        assert _rows(conn, "SELECT * FROM search_grantors('ZZZQXJ')") == []


class TestSearchBuyers:
    def test_it_finds_its_own_and_not_the_other(self, conn):
        # Synthetic: the query carries an accent the spelling lacks.
        _seed_contracts(
            conn,
            [
                {"buyer_nif": "P1503000J",
                 "buyer_raw": "JUNTA DE GOBIERNO DEL AYUNTAMIENTO DE A CORUÑA"},
                {"document_id": "BOE-B-2025-9100", "buyer_nif": "S2833002E",
                 "buyer_raw": "JEFATURA DE ASUNTOS ECONOMICOS DEL EJERCITO"},
            ],
        )
        project_buyers(conn)
        assert _rows(conn, "SELECT * FROM search_buyers(%s)", ("Ayuntamiento Coruña",)) == [
            {"buyer_nif": "P1503000J", "matching_spellings": 1}
        ]
        assert _rows(conn, "SELECT * FROM search_buyers(%s)", ("económicos",)) == [
            {"buyer_nif": "S2833002E", "matching_spellings": 1}
        ]
        assert _rows(conn, "SELECT * FROM search_buyers('ZZZQXJ')") == []


class TestSearchCalls:
    def test_by_title_and_co_official_description_current_only(self, conn):
        # Synthetic: call 1 has two current grants and a tombstoned version that does not
        # count; call 2 only matches by its co-official description.
        _seed_grants(
            conn,
            [
                {"call_id": 1,
                 "call_title": "AYUDAS A LA CONTRATACIÓN DE JÓVENES"},
                {"call_id": 1,
                 "call_title": "AYUDAS A LA CONTRATACIÓN DE JÓVENES"},
                {"call_id": 2,
                 "call_title": "SUBVENCIONES PARA EL FOMENTO DEL EUSKERA",
                 "co_official_description": "EUSKARA SUSTATZEKO DIRULAGUNTZAK"},
            ],
        )
        # Apart, because `_seed_grants` takes its columns from its first row.
        _seed_grants(
            conn,
            [
                {"id": 900_000, "call_id": 1,
                 "call_title": "AYUDAS A LA CONTRATACIÓN DE JÓVENES",
                 "content_hash": "e" * 64, "row_hash": "e" * 64,
                 "valid_from": "2025-01-01", "valid_to": "2025-02-01"},
            ],
        )
        assert _rows(conn, "SELECT * FROM search_calls(%s)", ("contratacion jovenes",)) == [
            {"call_id": 1,
             "call_title": "AYUDAS A LA CONTRATACIÓN DE JÓVENES",
             "grants": 2}
        ]
        assert _rows(conn, "SELECT * FROM search_calls(%s)", ("euskara",)) == [
            {"call_id": 2,
             "call_title": "SUBVENCIONES PARA EL FOMENTO DEL EUSKERA",
             "grants": 1}
        ]
        assert _rows(conn, "SELECT * FROM search_calls('ZZZQXJ')") == []
