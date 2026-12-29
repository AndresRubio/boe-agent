"""`python -m boe_agent.commands.buyers`: who applies the migrations, in what order it commits and what it
prints. The split itself is pinned by `tests/db/test_buyers.py`.

`contracts` is seeded with a direct `INSERT`, the one table the projection reads.
"""

from decimal import Decimal

import pytest

from tests.support.connections import open_without_lock

from boe_agent.commands import buyers, recomputation

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/commands-buyers"
PARSER_VERSION = "test-commands-buyers"

#: One buyer with a mapped `department_code` and one without, so the shares are neither 0/0 nor n/n.
ROWS = [
    ("Q2801660H", "ADIF - Presidencia", None, "4335", "SANIDAD"),
    ("Q2826000H", "AYUNTAMIENTO DE X", "ES300", None, None),
]


@pytest.fixture
def cli(db_connection, monkeypatch):
    """An empty database behind `open_for_writing`: `_main` has to apply the migrations when it opens."""
    monkeypatch.setattr(recomputation, "open_for_writing", open_without_lock(db_connection))
    return db_connection


def _seed_contracts(conn, rows) -> None:
    columns = []
    for sort_order, (nif, name, nuts, dept_code, dept_raw) in enumerate(rows):
        identifier = sort_order + 1
        columns.append(
            {
                "document_id": f"BOE-B-2025-{identifier}",
                "lot": None,
                "awardee_raw": "EMPRESA ADJUDICATARIA SL",
                "awardee_nif": "B12345678",
                "award_amount": Decimal("1000.00"),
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
    names = list(columns[0].keys())
    placeholders = ", ".join(f"%({c})s" for c in names)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO contracts ({', '.join(names)}) "
            f"VALUES ({placeholders})",
            columns,
        )


def _table_exists(conn, name: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (name,))
        return cur.fetchone()[0] is not None


class TestTransactionOrder:
    def test_it_applies_migrations_before_projecting(self, cli):
        """Without the `apply` of `_main` there is no `buyers` table to project into."""
        assert not _table_exists(cli, "buyers")

        buyers._main()

        assert _table_exists(cli, "buyers")

    def test_a_failed_projection_leaves_schema_in_place_and_dimension_intact(
        self, cli, monkeypatch
    ):
        """The schema belongs to `apply`, which committed on its own."""

        def _broken(conn):
            raise RuntimeError("projection broken on purpose")

        monkeypatch.setattr(buyers, "project_buyers", _broken)

        with pytest.raises(RuntimeError):
            buyers._main()

        assert _table_exists(cli, "buyers")

    @pytest.mark.usefixtures("migrated_connection")
    def test_it_commits_the_projection_after_writing_it(self, cli):
        """A session sees its own uncommitted writes: only a `rollback` tells committed from visible."""
        _seed_contracts(cli, ROWS)
        cli.commit()

        buyers._main()
        cli.rollback()

        with cli.cursor() as cur:
            cur.execute("SELECT count(*) FROM buyers")
            assert cur.fetchone()[0] == 2, (
                "the projection was not committed: a later rollback undid it"
            )

    def test_it_always_closes_the_connection(self, db_connection, monkeypatch):
        """The projection is broken on purpose: a `close()` outside the `finally` would still close
        on the happy path."""
        closed = {"value": False}
        original_close = db_connection.close

        def _close():
            closed["value"] = True
            original_close()

        def _broken(conn):
            raise RuntimeError("projection broken on purpose")

        monkeypatch.setattr(db_connection, "close", _close)
        monkeypatch.setattr(recomputation, "open_for_writing", lambda: db_connection)
        monkeypatch.setattr(buyers, "project_buyers", _broken)

        with pytest.raises(RuntimeError, match="projection broken on purpose"):
            buyers._main()

        assert closed["value"]
        assert db_connection.closed


@pytest.mark.usefixtures("cli")
class TestSentenceTheOperatorReads:
    @pytest.mark.usefixtures("migrated_connection")
    def test_every_share_names_its_population(self, cli, capsys):
        """A share over buyers and one over contracts read the same without the bracket."""
        _seed_contracts(cli, ROWS)
        cli.commit()

        buyers._main()

        output = capsys.readouterr().out
        assert "with a domain: 1/2 = 50.000%  [current buyers" in output, output
        assert "with a domain: 1/2 = 50.000%  [current contracts" not in output, output
        assert (
            "coverage: 2/2 = 100.000%  [current contracts with a buyer" in output
        ), output

    @pytest.mark.usefixtures("migrated_connection")
    def test_the_two_coverages_come_out_on_two_lines(self, cli, capsys):
        """`buyer_nif` is nullable: coverage and contracts with a buyer have different denominators."""
        _seed_contracts(cli, ROWS)
        cli.commit()

        buyers._main()

        output = capsys.readouterr().out
        coverage_lines = [l for l in output.splitlines() if "coverage:" in l]
        lines_with_buyer = [
            l for l in output.splitlines() if "contracts with a buyer:" in l
        ]
        assert len(coverage_lines) == 1, output
        assert len(lines_with_buyer) == 1, output
        assert "contracts with a buyer: 2/2 = " in output, output

    @pytest.mark.usefixtures("migrated_connection")
    def test_it_publishes_how_many_distinct_domains_it_has_seen(self, cli, capsys):
        """No CHECK guards `policy_domain`: this figure is how a third value gets noticed."""
        _seed_contracts(cli, ROWS)
        cli.commit()

        buyers._main()

        output = capsys.readouterr().out
        assert "distinct domains: 2/2 = " in output, output
        assert "2 distinct domains: 2/2 = " not in output, output

    @pytest.mark.usefixtures("migrated_connection")
    def test_it_names_each_buyer_with_several_departments(self, cli, capsys):
        """Two codes of one domain leave the department empty, and the line names the buyer and the codes."""
        _seed_contracts(
            cli,
            [
                ("Q2801660H", "ADIF - Presidencia", None, "9575", "ONE"),
                ("Q2801660H", "ADIF - Presidencia", None, "9586", "TWO"),
                ("Q2826000H", "AYUNTAMIENTO DE X", "ES300", None, None),
            ],
        )
        cli.commit()

        buyers._main()

        output = capsys.readouterr().out
        assert (
            "with several departments of one domain: 1/2 = 50.000%  "
            "[current buyers of this pass" in output
        ), output
        assert (
            "    Q2801660H: 9575, 9586 -> department left empty, domain 16" in output
        ), output

    @pytest.mark.usefixtures("migrated_connection")
    def test_it_names_each_unmapped_buyer_spelling_by_distinct_domains(
        self, cli, capsys
    ):
        """A buyer with codes of two domains (`9586` Transport, `4335` Health) is written unmapped and does
        not stop the pass."""
        _seed_contracts(
            cli,
            [
                ("Q2801660H", "ADIF - Presidencia", None, "9586", "ONE"),
                ("Q2801660H", "ADIF - Presidencia", None, "4335", "TWO"),
                ("Q2826000H", "AYUNTAMIENTO DE X", "ES300", None, None),
            ],
        )
        cli.commit()

        buyers._main()

        output = capsys.readouterr().out
        assert (
            "with codes of different domains, written unmapped: 1/2 = "
            "50.000%  [current buyers" in output
        ), output
        assert (
            "    Q2801660H: 4335, 9586 -> different domains, written unmapped"
            in output
        ), output
        # It is not a buyer with several codes of one domain.
        assert "department left empty" not in output, output
