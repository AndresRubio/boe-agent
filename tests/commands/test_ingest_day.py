"""The wiring of `python -m boe_agent.commands.ingest_day`: connection, migrations,
client and per-page report. `tests/db/test_redacted_pages.py` covers ingestion.

The database starts blank (`db_conn`, not `conn`): on a migrated one, `_main`
could stop applying migrations and these tests would stay green.
"""

import json
import sys

import httpx
import pytest

from tests.support import grants_server
from tests.support.connections import open_without_lock

from boe_agent.commands import ingest_day
from boe_agent.network.client import Client


@pytest.fixture
def cli(db_connection, monkeypatch):
    """The whole wiring against a blank database and a fake BDNS. The `Client` factory is
    replaced, since `_main` builds it itself; no socket is opened.
    """
    monkeypatch.setattr(ingest_day, "open_for_writing", open_without_lock(db_connection))
    monkeypatch.setattr(
        ingest_day,
        "Client",
        lambda: Client(
            transport=httpx.MockTransport(grants_server.server()),
            retries=1,
        ),
    )
    monkeypatch.setattr(
        sys, "argv", ["ingest_day", grants_server.DAY.isoformat()]
    )
    return db_connection


def _pages(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT page, content, discarded_records "
            "FROM l0_pages ORDER BY page"
        )
        return cur.fetchall()


@pytest.mark.db
class TestSingleDayWiring:
    def test_it_migrates_a_blank_database_and_ingests_the_day(self, cli, capsys):
        """Checked against the table, not the printed summary, which a `_main` that writes
        nothing would pass.
        """
        ingest_day._main()

        pages = _pages(cli)
        assert pages, "the entry point left nothing in L0"

        stored = [r for _, content, _ in pages for r in json.loads(content)]
        assert len(stored) == grants_server.ORGANISATIONS
        assert sum(d for _, _, d in pages) == grants_server.NATURAL_PERSONS
        # The owner's rule, checked on what was written.
        assert not [
            r for r in stored if r["beneficiario"].strip().startswith("*")
        ]

    def test_it_reports_each_page_as_committed_and_the_summary(self, cli, capsys):
        """If the download breaks halfway, what is written has to show without querying the
        database.
        """
        ingest_day._main()

        lines = capsys.readouterr().out.splitlines()
        by_page = [l for l in lines if l.startswith("page ")]
        assert len(by_page) == len(_pages(cli)), lines
        assert lines[-1].startswith("{"), lines[-1]
        assert f"'received': {grants_server.TOTAL}" in lines[-1]

    def test_without_argument_it_leaves_the_db_alone_and_says_usage(
        self, cli, monkeypatch, capsys
    ):
        """A usage error must not fail after migrating."""
        monkeypatch.setattr(sys, "argv", ["ingest_day"])

        with pytest.raises(SystemExit) as exc:
            ingest_day._main()

        assert "usage: python -m boe_agent.commands.ingest_day" in str(exc.value)
        with cli.cursor() as cur:
            cur.execute("SELECT to_regclass('l0_pages')")
            assert cur.fetchone()[0] is None, (
                "a usage error applied migrations, which cannot be undone"
            )

    def test_a_non_iso_date_migrates_nothing(self, cli, monkeypatch):
        monkeypatch.setattr(sys, "argv", ["ingest_day", "32/13/2025"])

        with pytest.raises(SystemExit):
            ingest_day._main()

        with cli.cursor() as cur:
            cur.execute("SELECT to_regclass('l0_pages')")
            assert cur.fetchone()[0] is None
