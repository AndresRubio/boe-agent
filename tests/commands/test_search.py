"""`python -m boe_agent.commands.search`: its read-only discipline and the shape of its report.

The Red Cross population is the fixture of `tests/db/test_search.py`, and what is asserted about it is computed
with a `SELECT` of the test's own. The other rows are synthetic and inserted directly. Every seed is committed
before `_main`, which reads in its own transaction.
"""

import re
from pathlib import Path

import pytest

from boe_agent.commands import search
from boe_agent.db import entities, migrations
from boe_agent.db.grantors import project_grantors
from boe_agent.db.buyers import project_buyers
from tests.support.network_scanner import imported_network_names
from tests.db.test_search import RED_CROSS_NIF, _seed_decoy
from tests.db.test_views import _seed_grants, _seed_contracts
from tests.support.connections import UnclosableConnection
from tests.support.grants import F_RED_CROSS, grants_of, seed

pytestmark = pytest.mark.db

CORPUS = ("entities", "grantors", "buyers", "calls", "awardees")
#: The row cap per corpus, written here and not read from `search.MAX_ROWS`.
EXPECTED_MAX_ROWS = 20

FUNCTION = {
    "entities": "search_entities",
    "grantors": "search_grantors",
    "buyers": "search_buyers",
    "calls": "search_calls",
    "awardees": "search_awardees",
}


def _one(conn, query: str, parameters=()):
    with conn.cursor() as cur:
        cur.execute(query, parameters)
        return cur.fetchone()


def _count(conn, corpus: str, text: str) -> int:
    """The count the summary must give, read from the function and not from the output."""
    return _one(conn, f"SELECT count(*) FROM {FUNCTION[corpus]}(%s)", (text,))[0]


def _execute(monkeypatch, capsys, *arguments: str) -> list[str]:
    monkeypatch.setattr("sys.argv", ["search", *arguments])
    search._main()
    return capsys.readouterr().out.splitlines()


def _section(lines: list[str], corpus: str) -> list[str]:
    """The header of `corpus` and its rows, up to the next header."""
    start = next(i for i, l in enumerate(lines) if l.startswith(f"{corpus}:"))
    end_at = start + 1
    while end_at < len(lines) and lines[end_at].startswith("  "):
        end_at += 1
    return lines[start:end_at]


@pytest.fixture
def conn(migrated_connection, monkeypatch):
    """Fully migrated connection that `search` reads."""
    monkeypatch.setattr(search, "connect_db", lambda: UnclosableConnection(migrated_connection))
    return migrated_connection


@pytest.fixture
def red_cross(conn):
    """The Red Cross fixture plus the decoy, projected and committed."""
    seed(conn, grants_of(F_RED_CROSS))
    _seed_decoy(conn)
    entities.project_entities(conn)
    conn.commit()
    return conn


def _seed_zorzaleras(conn, count: int) -> None:
    """`count` entities without a NIF, each with one spelling containing `ZORZALERA`."""
    with conn.cursor() as cur:
        for n in range(1, count + 1):
            person_id = 7_700_000 + n
            name = f"ASOCIACION ZORZALERA NUMERO {n}"
            cur.execute(
                "INSERT INTO entities (person_id, preferred_name, preferred_name_source)"
                " VALUES (%s, %s, 'bdns')",
                (person_id, name),
            )
            cur.execute(
                "INSERT INTO entity_names (entity_key, name_raw, source, occurrences)"
                " VALUES (%s, %s, 'bdns', %s)",
                (f"idp:{person_id}", name, n),
            )
    conn.commit()


class TestReport:
    def test_the_creu_roja_summary(self, red_cross, monkeypatch, capsys):
        lines = _execute(monkeypatch, capsys, "CREU", "ROJA")

        # Calls are counted with an own `SELECT`: distinct current pairs whose title or co-official
        # description says `CREU ROJA`. The fixture has Catalan ones, so the count is not zero.
        (calls,) = _one(
            red_cross,
            "SELECT count(*) FROM (SELECT DISTINCT call_id, call_title"
            " FROM grants WHERE valid_to IS NULL"
            "   AND to_tsvector('spanish', normalize_search("
            "         call_title || ' ' || coalesce(co_official_description, '')))"
            "       @@ plainto_tsquery('spanish', normalize_search('CREU ROJA'))) AS d",
        )
        assert calls > EXPECTED_MAX_ROWS
        # The fixture projects no grantors or buyers.
        assert _count(red_cross, "grantors", "CREU ROJA") == 0
        assert _count(red_cross, "buyers", "CREU ROJA") == 0
        assert _count(red_cross, "awardees", "CREU ROJA") == 0
        assert lines[0] == (
            f'"CREU ROJA": 1 entities · 0 grantors · 0 buyers'
            f" · {calls} calls · 0 awardees"
        )
        # The summary counts every match even if twenty rows are printed.
        assert len(_section(lines, "calls")) == 1 + EXPECTED_MAX_ROWS

    def test_the_entity_row_has_key_name_and_spelling_occurrences(
        self, red_cross, monkeypatch, capsys
    ):
        lines = _execute(monkeypatch, capsys, "CREU ROJA")

        # An own `SELECT` over `entity_names`, not over `search_entities`.
        name, spellings, occurrences = _one(
            red_cross,
            "SELECT e.preferred_name, count(n.*), sum(n.occurrences)"
            " FROM entities e JOIN entity_names n ON n.entity_key = e.key"
            " WHERE e.key = %s"
            "   AND to_tsvector('spanish', normalize_search(n.name_raw))"
            "       @@ plainto_tsquery('spanish', normalize_search('CREU ROJA'))"
            " GROUP BY e.preferred_name",
            (f"nif:{RED_CROSS_NIF}",),
        )
        assert spellings > 1
        assert _section(lines, "entities") == [
            "entities:",
            f"  nif:{RED_CROSS_NIF}  {name}  ({spellings}/{occurrences})",
        ]

    def test_at_most_twenty_rows_and_the_true_count_in_the_summary(
        self, conn, monkeypatch, capsys
    ):
        _seed_zorzaleras(conn, 25)

        lines = _execute(monkeypatch, capsys, "zorzalera")

        assert _count(conn, "entities", "zorzalera") == 25
        assert lines[0].startswith('"zorzalera": 25 entities · ')
        rows = _section(lines, "entities")[1:]
        assert len(rows) == EXPECTED_MAX_ROWS
        # The first twenty in the function's order: most occurrences first.
        assert rows[0] == "  idp:7700025  ASOCIACION ZORZALERA NUMERO 25  (1/25)"
        assert rows[-1] == "  idp:7700006  ASOCIACION ZORZALERA NUMERO 6  (1/6)"

    def test_an_empty_corpus_says_none_and_nothing_else(self, red_cross, monkeypatch, capsys):
        lines = _execute(monkeypatch, capsys, "CREU ROJA")

        for corpus in ("grantors", "buyers"):
            assert _count(red_cross, corpus, "CREU ROJA") == 0
            assert _section(lines, corpus) == [f"{corpus}: (none)"]
        assert [l for l in lines if not l.startswith("  ")] == [
            lines[0], "entities:", "grantors: (none)",
            "buyers: (none)", "calls:", "awardees: (none)",
        ]

    def test_the_rows_of_grantors_buyers_and_calls(
        self, conn, monkeypatch, capsys
    ):
        # A grantor without a third level (printed `-`), a buyer and a call with two current grants.
        _seed_grants(
            conn,
            [
                {"call_title": "AYUDAS AL ALCORNOQUE", "call_id": 77,
                 "level2": "CONSEJERIA DEL ALCORNOQUE", "level3": None},
                {"call_title": "AYUDAS AL ALCORNOQUE", "call_id": 77,
                 "level2": "CONSEJERIA DEL ALCORNOQUE", "level3": None},
            ],
        )
        _seed_contracts(
            conn, [{"buyer_nif": "P1503000J", "buyer_raw": "PATRONATO DEL ALCORNOQUE"}]
        )
        project_grantors(conn)
        project_buyers(conn)
        conn.commit()

        lines = _execute(monkeypatch, capsys, "alcornoque")

        grantor_id, level1, level2 = _one(
            conn, "SELECT id, level1, level2 FROM grantors WHERE level3 IS NULL"
        )
        assert _section(lines, "grantors") == [
            "grantors:", f"  {grantor_id}  {level1} / {level2} / -  (1)"
        ]
        assert _section(lines, "buyers") == ["buyers:", "  P1503000J  (1)"]
        assert _section(lines, "calls") == [
            "calls:", "  77  AYUDAS AL ALCORNOQUE  (2)"
        ]
        assert lines[0] == (
            '"alcornoque": 0 entities · 1 grantors · 1 buyers'
            ' · 1 calls · 0 awardees'
        )

    def test_no_percentage_in_the_output(self, red_cross, monkeypatch, capsys):
        lines = _execute(monkeypatch, capsys, "CRUZ ROJA")

        output = "\n".join(lines)
        assert re.search(r"\d+ entities", output)
        assert "%" not in output

    def test_the_three_shapes_of_awardee_row(self, conn, monkeypatch, capsys):
        # A full NIF with two spellings, a masked one with a lot and one without a NIF.
        _seed_contracts(conn, [
            {"document_id": "BOE-B-2025-94000", "row_hash": f"{94_000:064x}",
             "awardee_raw": "ALCORNOCAL, S.L.", "awardee_nif": "B84840685"},
            {"document_id": "BOE-B-2025-94001", "row_hash": f"{94_001:064x}",
             "awardee_raw": "Alcornocal SL", "awardee_nif": "b84840685"},
            {"document_id": "BOE-B-2025-94002", "row_hash": f"{94_002:064x}",
             "awardee_raw": "Alcornocal Garcia", "awardee_nif": "****0891*",
             "lot": "2"},
            {"document_id": "BOE-B-2025-94003", "row_hash": f"{94_003:064x}",
             "awardee_raw": "Alcornocal Perez", "awardee_nif": None},
        ])
        conn.commit()

        lines = _execute(monkeypatch, capsys, "alcornocal")

        assert lines[0].endswith(" · 3 awardees")
        assert _section(lines, "awardees") == [
            "awardees:",
            "  nif:B84840685  ALCORNOCAL, S.L.  (2/2)",
            "  —  Alcornocal Garcia  ****0891*  BOE-B-2025-94002 lot 2  no dossier: masked NIF",
            "  —  Alcornocal Perez  BOE-B-2025-94003  no dossier: no NIF",
        ]

    def test_twenty_five_masked_print_twenty_and_count_twenty_five(
        self, conn, monkeypatch, capsys
    ):
        # The cap: the count is taken before cutting.
        _seed_contracts(conn, [
            {"document_id": f"BOE-B-2025-{95_000 + i}", "row_hash": f"{95_000 + i:064x}",
             "awardee_raw": "Alcornocal Garcia", "awardee_nif": "****0891*"}
            for i in range(25)
        ])
        conn.commit()

        lines = _execute(monkeypatch, capsys, "alcornocal")

        assert lines[0].endswith(" · 25 awardees")
        assert len(_section(lines, "awardees")) == 1 + EXPECTED_MAX_ROWS


class TestReadsOnly:
    def test_without_an_argument_it_exits_2_and_prints_usage(self, monkeypatch, capsys):
        # A real `connect_db` would try the configured database unnoticed, so it is replaced.
        def _do_not_connect():
            raise AssertionError("without an argument nothing is connected to")

        monkeypatch.setattr(search, "connect_db", _do_not_connect)
        monkeypatch.setattr("sys.argv", ["search"])

        with pytest.raises(SystemExit) as info:
            search._main()

        assert info.value.code == 2
        output = capsys.readouterr()
        assert "usage:" in output.err
        assert "boe_agent.commands.search" in output.err
        assert output.out == ""

    def test_it_applies_no_migrations_and_exits_zero(self, conn, monkeypatch, capsys):
        def _broken(*args, **kwargs):
            raise AssertionError("search._main must not apply migrations")

        monkeypatch.setattr(migrations, "apply", _broken)
        monkeypatch.setattr(search, "apply", _broken, raising=False)

        _execute(monkeypatch, capsys, "cruz roja")  # returns normally: exit 0

    def test_it_imports_nothing_from_the_network(self):
        code = Path(search.__file__).read_text(encoding="utf-8")
        assert imported_network_names(code) == []
        assert "boe_agent.network" not in code
        assert "import network" not in code


class TestOneSnapshot:
    """The five corpora are read in one `REPEATABLE READ, READ ONLY` transaction, so a projection that
    commits halfway cannot split the result."""

    def test_the_five_corpora_are_read_in_one_transaction(self, conn):
        from tests.commands.test_metrics import RecordingConnection
        noted = RecordingConnection(conn)
        search.read_search(noted, "zorzalera")
        with_corpus = [
            t for t in noted.transactions
            if any(query in t for _, query in search.CORPUS)
        ]
        (reading,) = with_corpus
        assert reading[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
        for corpus, query in search.CORPUS:
            assert query in reading, corpus
