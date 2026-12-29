"""Both scripts that restore the copy refuse one with unfilled materialized views."""

import subprocess
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "deploy" / "initdb" / "10-restore.sh"
AWS = ROOT / "deploy" / "aws" / "boot.sh.template"
MARKER = "FROM pg_matviews"


def _check_command(script: Path) -> str:
    (line,) = [li.strip() for li in script.read_text().splitlines() if MARKER in li]
    return line


def test_the_first_boot_checks_the_views_between_restore_and_vacuum():
    text = COMPOSE.read_text()
    order = [text.index(step) for step in (
        "pg_restore --exit-on-error", MARKER, "-c 'VACUUM (ANALYZE)'")]
    assert order == sorted(order)
    assert "psql -v ON_ERROR_STOP=1" in text[order[0]:order[1]]


@pytest.mark.db
@pytest.mark.parametrize("script", [COMPOSE, AWS], ids=["compose", "aws"])
def test_the_script_command_fails_only_with_an_unfilled_view(script, migrated_connection):
    """The SQL is what bash hands to `psql`, so an unescaped `$$` would show here."""
    line = _check_command(script)
    # A fake `psql` prints its last argument, the text of `-c`.
    query = subprocess.run(
        ["bash", "-c", 'psql() { printf %s "${@: -1}"; }\npsql ' + line[line.index("-c "):]],
        capture_output=True, text=True, check=True,
    ).stdout

    migrated_connection.execute(query)
    migrated_connection.execute("REFRESH MATERIALIZED VIEW mv_metric_sme WITH NO DATA")
    with pytest.raises(psycopg.errors.RaiseException, match="unfilled materialized views"):
        migrated_connection.execute(query)
