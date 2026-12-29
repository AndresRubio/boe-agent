"""`python -m boe_agent.commands.grantors`: who applies the migrations, in what order it commits and what it
prints. The split itself is pinned by `tests/db/test_grantors.py`.

`grants` is seeded with a direct `INSERT`, the one table the projection reads.
"""

from decimal import Decimal

import pytest

from tests.support.connections import open_without_lock

from boe_agent.commands import grantors, recomputation

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/commands-grantors"
PARSER_VERSION = "test-commands-grantors"

#: With and without an `invente_code`, so the shares are neither 0/0 nor n/n: those would not tell a right
#: line from any other.
TRIPLES = [
    ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Y", "E00123456"),
    ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Z", None),
    ("AUTONOMICA", None, "CONSEJERIA DE W", None),
]


@pytest.fixture
def cli(db_connection, monkeypatch):
    """An empty database behind `open_for_writing`: `_main` has to apply the migrations when it opens."""
    monkeypatch.setattr(recomputation, "open_for_writing", open_without_lock(db_connection))
    return db_connection


def _seed_grants(conn, triples) -> None:
    rows = []
    for sort_order, (level1, level2, level3, code) in enumerate(triples):
        identifier = sort_order + 1
        rows.append(
            {
                "id": identifier,
                "grant_code": f"C{identifier}",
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
                "level1": level1,
                "level2": level2,
                "level3": level3,
                "invente_code": code,
                "url_br": None,
                "has_project": False,
                "content_hash": f"{identifier:064x}",
                "row_hash": f"{identifier:064x}",
                "source_url": SOURCE_URL,
                "parser_version": PARSER_VERSION,
            }
        )
    columns = list(rows[0].keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO grants ({', '.join(columns)}) "
            f"VALUES ({placeholders})",
            rows,
        )


def _table_exists(conn, name: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (name,))
        return cur.fetchone()[0] is not None


class TestTransactionOrder:
    def test_it_applies_migrations_before_projecting(self, cli):
        """Without the `apply` of `_main` there is no `grantors` table to project into."""
        assert not _table_exists(cli, "grantors")

        grantors._main()

        assert _table_exists(cli, "grantors")
        with cli.cursor() as cur:
            cur.execute("SELECT count(*) FROM grantors")
            assert cur.fetchone()[0] == 0

    def test_a_failed_projection_leaves_schema_in_place_and_dimension_intact(
        self, cli, monkeypatch
    ):
        """The schema belongs to `apply`, which committed on its own."""

        def _broken(conn):
            raise RuntimeError("projection broken on purpose")

        monkeypatch.setattr(grantors, "project_grantors", _broken)

        with pytest.raises(RuntimeError):
            grantors._main()

        assert _table_exists(cli, "grantors")

    @pytest.mark.usefixtures("migrated_connection")
    def test_it_commits_the_projection_after_writing_it(self, cli):
        """A session sees its own uncommitted writes: only a `rollback` tells committed from visible."""
        _seed_grants(cli, TRIPLES)
        cli.commit()

        grantors._main()
        cli.rollback()

        with cli.cursor() as cur:
            cur.execute("SELECT count(*) FROM grantors")
            assert cur.fetchone()[0] == 3, (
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
        monkeypatch.setattr(grantors, "project_grantors", _broken)

        with pytest.raises(RuntimeError, match="projection broken on purpose"):
            grantors._main()

        assert closed["value"]
        assert db_connection.closed


@pytest.mark.usefixtures("cli")
class TestSentenceTheOperatorReads:
    @pytest.mark.usefixtures("migrated_connection")
    def test_every_share_names_its_population(self, cli, capsys):
        """A share over grantors and one over grants read the same without the bracket."""
        _seed_grants(cli, TRIPLES)
        cli.commit()

        grantors._main()

        output = capsys.readouterr().out
        assert "with an INVENTE code: 1/3 = 33.333%  [current grantors" in output, output
        assert "coverage: 3/3 = 100.000%  [current grants" in output, output

    @pytest.mark.usefixtures("migrated_connection")
    def test_it_publishes_how_many_distinct_first_levels_it_has_seen(self, cli, capsys):
        """No CHECK guards `level1`: this figure is how a fifth value gets noticed."""
        _seed_grants(cli, TRIPLES)
        cli.commit()

        grantors._main()

        output = capsys.readouterr().out
        assert "2 distinct first levels" in output, output

    @pytest.mark.usefixtures("migrated_connection")
    def test_it_names_each_grantor_written_without_code_for_bringing_two(
        self, cli, capsys
    ):
        """A grantor with two `invente_code` is written without one and does not stop the pass."""
        _seed_grants(
            cli,
            [
                ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Y", "E00123456"),
                ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Y", "E00999999"),
                ("AUTONOMICA", None, "CONSEJERIA DE W", None),
            ],
        )
        cli.commit()

        grantors._main()

        output = capsys.readouterr().out
        assert (
            "with two INVENTE codes, written without a code: 1/2 = 50.000%  "
            "[current grantors of this pass" in output
        ), output
        assert (
            "    estado / ministerio de x / direccion general de y: "
            "E00123456, E00999999 -> written without an INVENTE code" in output
        ), output
        assert "with an INVENTE code: 0/2 = 0.000%" in output, output
