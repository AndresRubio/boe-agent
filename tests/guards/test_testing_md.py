"""The folder table of docs/testing.md follows the tree: every module of `tests/support/` and
every guard of `tests/guards/` is named in its row."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TESTING_PAGE = ROOT / "docs" / "testing.md"


def row(folder: str) -> str:
    """The table row whose first cell is `folder`."""
    [line] = [line for line in TESTING_PAGE.read_text(encoding="utf-8").splitlines()
              if line.startswith(f"| `{folder}` |")]
    return line


def names_in(text: str) -> set[str]:
    return set(re.findall(r"`([^`]+)`", text))


def test_every_support_module_appears_in_its_row():
    modules = {p.stem for p in (ROOT / "tests" / "support").glob("*.py")
               if p.stem != "__init__" and not p.stem.startswith("test_")}
    assert modules, "no module found in tests/support, so the path is wrong"
    assert modules - names_in(row("tests/support/")) == set()


def test_every_guard_appears_in_its_row():
    guards = {p.name for p in (ROOT / "tests" / "guards").glob("test_*.py")}
    assert guards, "no test found in tests/guards, so the path is wrong"
    assert guards - names_in(row("tests/guards/")) == set()


def test_the_guards_row_names_no_files_that_are_gone():
    cited = {n for n in names_in(row("tests/guards/")) if re.fullmatch(r"test_\w+\.py", n)}
    assert {n for n in cited if not (ROOT / "tests" / "guards" / n).exists()} == set()
