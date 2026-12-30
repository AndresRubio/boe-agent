"""What a Python file imports, with relative imports resolved.

It reads with `ast.walk`, so an import inside a function or class counts, and
`from M import n` counts as `M.n`, so `from .. import network` names the package it brings
in. Standard library only.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import NamedTuple


class ImportRecord(NamedTuple):
    """An imported name, absolute (`boe_agent.network.client.Client`, `socket`), and the line
    importing it."""

    line: int
    name: str


def module_and_package(path: Path, root: Path) -> tuple[str, str]:
    """The module name of `path` and the package its relative imports resolve against.
    `root` is the folder holding the top level package. An `__init__.py` is its own package.
    """
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
        return ".".join(parts), ".".join(parts)
    return ".".join(parts), ".".join(parts[:-1])


def absolute_module(node: ast.ImportFrom, package: str) -> str:
    """The module of a `from ... import` with its dots resolved against `package`. Raises
    `ValueError`, as Python does, when they climb above the top level package."""
    if not node.level:
        return node.module or ""
    parts = package.split(".") if package else []
    if node.level - 1 >= len(parts):
        raise ValueError(f"relative import of level {node.level} beyond {package!r}")
    base = parts[: len(parts) - (node.level - 1)]
    return ".".join([*base, node.module] if node.module else base)


def imports(code: str, package: str) -> list[ImportRecord]:
    """Every name `code` imports, wherever the import is, in line order."""
    found = []
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            found += [ImportRecord(node.lineno, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = absolute_module(node, package)
            found += [ImportRecord(node.lineno, f"{module}.{alias.name}") for alias in node.names]
    return sorted(found)
