"""`python -m boe_agent.commands.routes`: who applies the migrations, that the pass is committed and what is
printed. No split and no percentage come out: the range is printed by `metrics`, beside its error.

What `classify_routes` writes is pinned by `tests/db/test_routes.py`.
"""

from pathlib import Path

import pytest

from boe_agent.commands import routes, recomputation
from boe_agent.domain.route_classifier import VERSION
from tests.support.connections import open_without_lock
from tests.support.network_scanner import imported_network_names
from tests.db.test_routes import OPEN_CALL, DIRECT, GROUPS, _grant
from tests.db.test_views import _seed_grants, _everything

pytestmark = pytest.mark.db


@pytest.fixture
def cli(db_connection, monkeypatch):
    monkeypatch.setattr(recomputation, "open_for_writing", open_without_lock(db_connection))
    return db_connection


@pytest.fixture
def seeded(cli, migrated_connection):
    # `cli` and `migrated_connection` are the same connection (tests/conftest.py).
    _seed_grants(migrated_connection, [_grant(0, 1, DIRECT), _grant(1, 2, GROUPS), _grant(2, 3, OPEN_CALL)])
    migrated_connection.commit()
    return cli


def _report(calls: int, new: int, unchanged: int) -> list[str]:
    return [
        f"{VERSION}: {calls} calls with current grants; {new} new, 0 changed,"
        f" {unchanged} unchanged; 0 rows retained without current grants",
        f"  with more than one current title: 0/{calls}  [calls with current grants]",
        "  the range and its measured error: python -m boe_agent.commands.metrics",
    ]


def test_on_a_blank_database_it_applies_migrations(cli, capsys):
    assert _everything(cli, "SELECT to_regclass('call_routes')") == [(None,)]
    cli.rollback()
    routes._main()
    assert _everything(cli, "SELECT count(*) FROM call_routes") == [(0,)]
    assert capsys.readouterr().out.splitlines()[0] == _report(0, new=0, unchanged=0)[0]


def test_it_classifies_commits_and_prints(seeded, capsys):
    routes._main()
    seeded.rollback()  # what `_main` had not committed disappears here
    assert _everything(seeded, "SELECT count(*) FROM call_routes") == [(3,)]
    assert capsys.readouterr().out.splitlines() == _report(3, new=3, unchanged=0)
    # A second pass changes nothing and says it in the same three lines: no split by class and no percentage.
    routes._main()
    assert capsys.readouterr().out.splitlines() == _report(3, new=0, unchanged=3)


def test_it_imports_nothing_from_the_network():
    code = Path(routes.__file__).read_text(encoding="utf-8")
    assert imported_network_names(code) == []
    assert "boe_agent.network" not in code
