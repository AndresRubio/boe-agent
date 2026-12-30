"""Checks that a change touched only comments and docstrings.

    uv run python -m tests.support.same_code BASE [PATH ...]

Compares each PATH of the working tree with revision BASE; without one, every `.py` that
differs, new ones included. Exit 0 when the code is the same, 1 when a file differs, 2
when there is nothing to compare. Code is each line up to its last token, without loose
strings and comments, plus the markers that silence ruff or mypy, type comments and the
encoding declaration. A program that reads `__doc__` is outside what this proves, and so
is `# pragma: no cover`, since the repository measures no coverage. Standard library only.
"""

from pathlib import Path
import argparse
import ast
import io
import os
import re
import subprocess
import sys
import tokenize

ROOT = Path(__file__).resolve().parents[2]

#: A marker after its `#`, without the reason: `noqa` (with `ruff:` or `flake8:` it silences
#: the file), `type: ignore` and `mypy:` orders.
_MARKER = re.compile(
    r"#\s*((?:(?:ruff|flake8):\s*)?(?i:noqa)(?::\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*)?"
    r"|type:\s*ignore(?:\[[^\]]*\])?"
    r"|mypy:\s*[a-z_-]+)"
)

#: A type comment, which mypy reads as an annotation. It must open the comment and runs to
#: the end of the line, because a type can hold a `#`.
_TYPE_COMMENT = re.compile(r"#\s*type:\s*(?!ignore\b)(\S.*)")

#: PEP 263: only in the first two lines, and it changes how the bytes are read.
_ENCODING = re.compile(r"#.*?coding[:=][ \t]*([-\w.]+)")

#: The tokens that are not code: comments, breaks inside a statement and indentation.
_WEIGHTLESS = frozenset(
    {tokenize.COMMENT, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
)

#: Separates a line of code from its markers. No file `ast.parse` accepts can hold it.
_NULL = "\x00"


def _tokens(text: str) -> list[tokenize.TokenInfo]:
    return list(tokenize.generate_tokens(io.StringIO(text).readline))


def _markers_by_line(tokens: list[tokenize.TokenInfo]) -> dict[int, list[str]]:
    """The markers of each line whose comment has any, type comments and encoding
    declarations included."""
    by_line: dict[int, list[str]] = {}
    for token in tokens:
        if token.type != tokenize.COMMENT:
            continue
        markers = _MARKER.findall(token.string)
        if of_type := _TYPE_COMMENT.match(token.string):
            markers.append(f"type: {of_type.group(1).rstrip()}")
        if token.start[0] <= 2 and (declared := _ENCODING.match(token.string)):
            markers.append(f"coding={declared.group(1)}")
        if markers:
            by_line[token.start[0]] = markers
    return by_line


def _statements(tokens: list[tokenize.TokenInfo]) -> list[list[tokenize.TokenInfo]]:
    """The tokens that are code, by logical line."""
    statements: list[list[tokenize.TokenInfo]] = [[]]
    for token in tokens:
        if token.type == tokenize.NEWLINE:
            statements.append([])
        elif token.type not in _WEIGHTLESS:
            statements[-1].append(token)
    return statements


def code(text: str) -> str:
    """The code lines of `text` up to their last token, with their markers, then the markers
    of lines without code. Raises `SyntaxError`. A statement of strings only does not run.
    """
    ast.parse(text)
    # The lines `tokenize` sees: `str.splitlines` also splits at `\x0c` and `\u2028`,
    # which would shift the columns.
    lines = [line.rstrip("\n") for line in io.StringIO(text).readlines()]
    tokens = _tokens(text)
    until: dict[int, int] = {}
    for statement in _statements(tokens):
        if all(token.type == tokenize.STRING for token in statement):
            continue
        for token in statement:
            (row, _), (last, column_name) = token.start, token.end
            for inner in range(row, last):
                until[inner] = len(lines[inner - 1])
            until[last] = max(until.get(last, 0), column_name)
    markers = _markers_by_line(tokens)
    of_code = [
        _NULL.join([lines[row - 1][: until[row]], *markers.get(row, [])])
        for row in sorted(until)
    ]
    loose = sorted(marker for row in markers if row not in until for marker in markers[row])
    return "\n".join([*of_code, *loose])


def env_without_git() -> dict[str, str]:
    """The environment without `GIT_*`: under a git hook `GIT_DIR` overrides `-C`."""
    return {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env_without_git(),
    )


def _changed(root: Path, base: str) -> list[str]:
    """The `.py` files that differ from `base` or that git does not track yet."""
    tracked = _git(root, "diff", "--name-only", base, "--", "*.py")
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "--", "*.py")
    return sorted(set(tracked.stdout.splitlines()) | set(untracked.stdout.splitlines()))


def _is_the_same(root: Path, base: str, path: str) -> bool:
    before = _git(root, "show", f"{base}:{path}")
    file = root / path
    if before.returncode != 0 or not file.is_file():
        return False
    try:
        return code(before.stdout) == code(file.read_text(encoding="utf-8"))
    except SyntaxError:
        return False


def main(argv: list[str] | None = None) -> int:
    arg_parser = argparse.ArgumentParser(prog="python -m tests.support.same_code")
    arg_parser.add_argument("base", help="the revision to compare with, e.g. HEAD")
    arg_parser.add_argument("paths", nargs="*", help="`.py` files, relative to the repository root")
    arg_parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = arg_parser.parse_args(argv)

    revision = _git(args.root, "rev-parse", "--verify", "--quiet", f"{args.base}^{{commit}}")
    if revision.returncode != 0:
        print(f"no such revision: {args.base}")
        return 2
    foreign = [path for path in args.paths if not path.endswith(".py")]
    if foreign:
        for path in foreign:
            print(f"not a .py: {path}")
        return 2
    paths = args.paths or _changed(args.root, args.base)
    if not paths:
        print("nothing to compare")
        return 2
    different = [path for path in paths if not _is_the_same(args.root, args.base, path)]
    for path in different:
        print(f"differs: {path}")
    print(f"same code: {len(paths) - len(different)} of {len(paths)}")
    return 1 if different else 0


if __name__ == "__main__":
    sys.exit(main())
