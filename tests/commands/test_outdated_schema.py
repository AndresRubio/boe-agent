"""A reading command on a database without the last migration says so and changes nothing."""

import pytest

from boe_agent.commands import coverage, delays, dossier, metrics, queue, search
from tests.support.connections import UnclosableConnection
from tests.support.earlier_migrations import apply_those_before

pytestmark = pytest.mark.db


@pytest.mark.parametrize(
    ("command", "arguments", "missing"),
    [
        pytest.param(coverage, [], "v_coverage", id="coverage"),
        pytest.param(coverage, ["2025-01"], "v_coverage", id="coverage-month"),
        pytest.param(delays, [], "v_publication_delay", id="delays"),
        pytest.param(dossier, ["Q2866001G"], "v_award", id="dossier"),
        pytest.param(metrics, [], "v_metric_grantor_concentration", id="metrics"),
        pytest.param(metrics, ["2025-01"], "v_metric_grantor_concentration", id="metrics-month"),
        pytest.param(queue, ["state", "bdns", "2025-01-01", "2025-01-31"], "work_queue", id="queue"),
        pytest.param(search, ["cruz roja"], "entity_names", id="search"),
    ],
)
def test_it_exits_2_names_what_is_missing_and_applies_nothing(
    db_connection, monkeypatch, tmp_path, capsys, command, arguments, missing
):
    apply_those_before(db_connection, tmp_path, "0049")
    monkeypatch.setattr(command, "connect_db", lambda *_, **__: UnclosableConnection(db_connection))
    monkeypatch.setattr("sys.argv", [command.__name__, *arguments])

    with pytest.raises(SystemExit) as stop:
        command._main()

    output = capsys.readouterr()
    assert stop.value.code == 2
    assert missing in output.err
    assert output.out == ""
    assert db_connection.execute("SELECT to_regclass('migrations')").fetchone() == (None,)
