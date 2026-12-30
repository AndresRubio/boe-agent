"""Runs the tests a change can reach (docs/testing.md#selecting-tests).

    uv run python -m tests.support.select_tests [BASE] [--list] [-- PYTEST_ARGUMENTS]

The change is the diff against the merge base with `BASE` (`main` by default) plus the
working tree. It picks whole files and, in doubt, runs more: an area it does not know
means the whole suite.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from tests.support.dependencies import Edges, reach, graph
from tests.support.mutate import split_arguments

#: What the graph cannot see: the configuration, the dependencies, and the fixtures, which
#: tests name relative to `__file__`.
WHOLE_SUITE = ("pyproject.toml", "uv.lock", "tests/fixtures/")
#: The guards of the documents, which always run.
DOC_GUARDS = ("tests/guards/", "tests/support/test_entry_points.py")
#: Areas outside `src/` and `tests/`, reached only by a path written in a `.py`.
BY_PATH_ONLY = ("docs/", ".github/", ".githooks/", ".python-version", "LICENSE", "NOTICE",
                "migrations/", "deploy/")
#: A separate uv project with its own suite, which this tool does not run.
AWS = "deploy/aws/"

_ROOT = Path(__file__).resolve().parents[2]


class Selection(NamedTuple):
    """The chosen test files, or `None` for the whole suite, and why."""

    files: tuple[str, ...] | None
    reason: str


def _under(path: str, prefix: str) -> bool:
    return path == prefix.rstrip("/") or path.startswith(prefix.rstrip("/") + "/")


def _is_test(path: str) -> bool:
    name = PurePosixPath(path).name
    return path.startswith("tests/") and name.endswith(".py") and (
        name.startswith("test_") or name.endswith("_test.py"))


def _package_that_loads_it(path: str, g: dict[str, Edges]) -> str | None:
    """The `__init__.py` of the package closest to a file that is not Python."""
    for folder in PurePosixPath(path).parents:
        if f"{folder}/__init__.py" in g:
            return f"{folder}/__init__.py"
    return None


def decide(changed: Sequence[str], g: dict[str, Edges]) -> Selection:
    """The test files a change of `changed` runs, over the graph `g`."""
    suite_files = sorted(r for r in g if _is_test(r))
    chosen = {p for p in suite_files if any(_under(p, guard) for guard in DOC_GUARDS)}
    targets = set()
    for path in changed:
        if any(_under(path, prefix) for prefix in WHOLE_SUITE):
            return Selection(None, f"whole suite: the graph does not see what {path} reaches")
        if any(_under(path, prefix) for prefix in BY_PATH_ONLY) or (
                path.endswith(".md") and not path.startswith(("src/", "tests/"))):
            continue
        if path.startswith("src/boe_agent/") or (path.startswith("tests/") and path.endswith(".py")):
            # A test file reaches itself, so this also chooses the changed tests.
            targets.add(path)
            if not path.endswith(".py") and (package := _package_that_loads_it(path, g)):
                targets.add(package)
        elif path.startswith("tests/") and path.count("/") > 1:
            folder = "/".join(path.split("/")[:2])
            chosen |= {p for p in suite_files if _under(p, folder)}
        else:
            return Selection(None, f"whole suite: {path} is outside the areas it knows")
    for test_file in suite_files:
        reaches = reach(g, test_file)
        if targets & reaches.files or any(
                _under(path, prefix) for path in changed for prefix in reaches.prefixes):
            chosen.add(test_file)
    reason = f"{len(chosen)} of {len(suite_files)} test files"
    if any(_under(path, AWS) for path in changed):
        reason += f"; {AWS} changed, also run: uv --directory {AWS.rstrip('/')} run pytest"
    return Selection(tuple(sorted(chosen)), reason)

def choose(root: Path, changed: Sequence[str]) -> Selection:
    """`decide` over `root`'s graph, or the whole suite when a file cannot be read, as a half
    written one before a commit."""
    try:
        g = graph(root)
    except ValueError as error:
        return Selection(None, f"whole suite: {error}")
    return decide(changed, g)


def _git(root: Path, *arguments: str) -> list[str]:
    output = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, text=True)
    if output.returncode != 0:
        raise ValueError(f"git {' '.join(arguments)}: {output.stderr.strip()}")
    return output.stdout.splitlines()


def changes(root: Path, base: str) -> list[str]:
    """The paths changed since the merge base with `base`, including the index, the working
    tree, new files and deleted ones. Raises `ValueError` when git fails."""
    [merge_base] = _git(root, "merge-base", base, "HEAD")
    paths = _git(root, "diff", "--name-only", "--no-renames", merge_base)
    paths += _git(root, "ls-files", "--others", "--exclude-standard")
    return sorted(set(paths))


def pytest_command(selection: Selection, arguments: Sequence[str]) -> list[str]:
    return [sys.executable, "-m", "pytest", *(selection.files or ()), *arguments]


def main(argv: Sequence[str] | None = None) -> int:
    own, from_pytest = split_arguments(list(sys.argv[1:] if argv is None else argv))
    arg_parser = argparse.ArgumentParser(prog="python -m tests.support.select_tests")
    arg_parser.add_argument("base", nargs="?", default="main")
    arg_parser.add_argument("--list", action="store_true", help="print the files and run nothing")
    arg_parser.add_argument("--root", type=Path, default=_ROOT)
    args = arg_parser.parse_args(own)
    try:
        changed = changes(args.root, args.base)
    except ValueError as error:
        print(f"selection: {error}", file=sys.stderr)
        return 2
    selection = choose(args.root, changed)
    print(f"selection: {selection.reason}", file=sys.stderr)
    if args.list:
        print("\n".join(selection.files) if selection.files is not None else "tests")
        return 0
    return subprocess.call(pytest_command(selection, from_pytest), cwd=args.root)


if __name__ == "__main__":
    sys.exit(main())
