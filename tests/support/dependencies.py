"""Which files each Python file of `src/` and `tests/` reaches.

An edge comes from an import, from a module name written in a string or from a path written
in a string. Import and name edges are file paths, path edges are prefixes, since a path
can name a folder. Standard library only.
"""

from __future__ import annotations

import ast
import re
from itertools import takewhile
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from tests.support.imports import imports, module_and_package

#: Where each top level package the tool follows lives.
FOLDERS = {"boe_agent": "src/boe_agent", "tests": "tests"}

_NAME = re.compile(r"\b(?:boe_agent|tests)(?:\.[A-Za-z_]\w*)+")
_WILDCARD = re.compile(r"[*?\[]")


class Edges(NamedTuple):
    """The files reached, relative to the root, and the path prefixes reached."""

    files: frozenset[str]
    prefixes: frozenset[str]


def _files_named(name: str) -> set[str]:
    """The files importing `name` may load.

    Every prefix gives its `.py` and `__init__.py`, existing or not, so a deleted module
    still reaches whoever imports it.
    """
    parts = name.split(".")
    if parts[0] not in FOLDERS:
        return set()
    found = set()
    for end_at in range(1, len(parts) + 1):
        path = "/".join([FOLDERS[parts[0]], *parts[1:end_at]])
        found |= {f"{path}.py", f"{path}/__init__.py"}
    return found


def _docstrings(tree: ast.Module) -> set[int]:
    """The ids of the docstring constants, which talk about code and do not load it."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _operands(node: ast.expr) -> list[ast.expr]:
    """The operands of a chain `a / b / c`, in order."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return _operands(node.left) + _operands(node.right)
    return [node]


def _text(node: ast.AST) -> str | None:
    """A string constant's text, or `None` for any other node."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _paths(tree: ast.Module, docstrings: set[int]) -> list[str]:
    """Each path written in the code: the adjacent strings of a `/` chain joined, and each
    loose constant holding a slash."""
    found = []
    inside_chain = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and id(node) not in inside_chain:
            adjacent: list[str] = []
            for operand in [*_operands(node), None]:
                text = None if operand is None else _text(operand)
                if text is not None:
                    adjacent.append(text)
                    inside_chain.add(id(operand))
                    continue
                if adjacent:
                    found.append("/".join(adjacent))
                adjacent = []
            inside_chain |= {id(n) for n in ast.walk(node) if isinstance(n, ast.BinOp)}
    for node in ast.walk(tree):
        text = _text(node)
        if text is not None and "/" in text and id(node) not in docstrings | inside_chain:
            found.append(text)
    return found


def edges(path: str, code: str, roots: frozenset[str]) -> Edges:
    """What the file `path`, relative to the repository root, reaches directly.

    `roots` are the names at the root: a written path only counts when it starts with one.
    """
    _, package = module_and_package(Path(path), Path("src" if path.startswith("src/") else "."))
    tree = ast.parse(code)
    docstrings = _docstrings(tree)
    names = [i.name for i in imports(code, package)]
    for node in ast.walk(tree):
        text = _text(node)
        if text is not None and id(node) not in docstrings:
            names += _NAME.findall(text)
    files = set()
    for name in names:
        files |= _files_named(name)
    for folder in PurePosixPath(path).parents:
        if folder != PurePosixPath("."):
            files.add(f"{folder}/__init__.py")
    prefixes = set()
    for written in _paths(tree, docstrings):
        pieces = written.removeprefix("./").rstrip("/").split("/")
        # A pattern such as `notices/*.xml` reaches the folder where the wildcard starts.
        fixed = list(takewhile(lambda p: not _WILDCARD.search(p), pieces))
        cleaned = "/".join(fixed)
        if fixed and fixed[0] in roots:
            prefixes.add(cleaned)
    return Edges(frozenset(files), frozenset(prefixes))


def graph(root: Path) -> dict[str, Edges]:
    """The edges of every `.py` of `src/` and `tests/`, by path relative to `root`.

    Raises `ValueError` with the path when a file is not UTF-8 or not valid Python.
    """
    roots = frozenset(p.name for p in root.iterdir())
    found = {}
    for folder in ("src", "tests"):
        for file in sorted((root / folder).rglob("*.py")) if (root / folder).is_dir() else []:
            path = file.relative_to(root).as_posix()
            try:
                found[path] = edges(path, file.read_text(encoding="utf-8"), roots)
            except (SyntaxError, UnicodeDecodeError) as error:
                raise ValueError(f"cannot read {path}: {error}") from error
    return found


def reach(g: dict[str, Edges], test_file: str) -> Edges:
    """Everything the test file reaches, following edges from it and from each `conftest.py`
    in its folder and above."""
    pending = [test_file] + [f"{c}/conftest.py" for c in PurePosixPath(test_file).parents if c != PurePosixPath(".")]
    seen: set[str] = set()
    prefixes: set[str] = set()
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        if path in g:
            prefixes |= g[path].prefixes
            pending += [f for f in g[path].files if f not in seen]
    return Edges(frozenset(seen), frozenset(prefixes))
