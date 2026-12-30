"""Every `python -m` entry point lives in `commands/`, `AGENTS.md` states how many there are,
and each answers `--help` without doing anything.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
SOURCE = ROOT / "src"

#: The literal `== "__main__"` does not match a docstring quoting the command.
STRICT_PATTERN = re.compile(r'^if __name__ == "__main__":$', re.MULTILINE)

NUMBERS = {
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "twenty-one": 21, "twenty-two": 22,
    "twenty-three": 23,
}


def _entry_points() -> list[Path]:
    return sorted(
        p for p in SOURCE.rglob("*.py")
        if STRICT_PATTERN.search(p.read_text(encoding="utf-8"))
    )


def _run_it(command: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Runs `commands.<command>` without any `BOE_*` variable: an option that did not stop the
    command would leave it with no database, having asked the source nothing."""
    environment = {k: v for k, v in os.environ.items() if not k.startswith("BOE_")}
    return subprocess.run(
        [sys.executable, "-m", f"boe_agent.commands.{command}", *arguments],
        capture_output=True, text=True, timeout=120, check=False, env=environment)


@pytest.mark.parametrize("command", [p.stem for p in _entry_points()])
def test_help_prints_usage_and_does_not_run_the_command(command):
    done = _run_it(command, "--help")
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("usage:"), done.stdout
    assert f"python -m boe_agent.commands.{command}" in done.stdout


@pytest.mark.parametrize("command", [
    "grantors", "entities", "buyers", "routes", "taxonomies"])
def test_an_argless_writing_command_refuses_extra_arguments(command):
    """`entities 2025-01` would not recompute January: it would recompute the whole table."""
    done = _run_it(command, "2025-01")
    assert done.returncode == 1
    assert "usage:" in done.stderr and "MissingDsn" not in done.stderr, done.stderr


def test_all_live_in_commands_and_none_in_db():
    for path in _entry_points():
        assert path.parent.name == "commands", path


def test_agents_md_states_the_real_figure():
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    m = re.search(r"\*\*([\w-]+) entry points\*\*", text)
    assert m is not None, "AGENTS.md no longer states how many entry points there are"
    assert NUMBERS[m.group(1).lower()] == len(_entry_points()), (
        f"AGENTS.md says {m.group(1)} and there are {[p.stem for p in _entry_points()]}"
    )
