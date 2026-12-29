"""The mypy copy of `_CurrentRowWithoutContent` matches the generated one, field by field and type.

The class is generated from `_CurrentRowWithContent._fields`, which mypy cannot read, so a
`TYPE_CHECKING` block writes it by hand and nothing at run time sees that copy."""

from __future__ import annotations

import ast
import inspect

from boe_agent.db import redacted_pages


def _fields_of_the_mypy_copy() -> list[tuple[str, str]]:
    tree = ast.parse(inspect.getsource(redacted_pages))
    for node in tree.body:
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "TYPE_CHECKING"
        ):
            for child in node.body:
                if isinstance(child, ast.ClassDef) and child.name == "_CurrentRowWithoutContent":
                    return [
                        (field_name.target.id, ast.unparse(field_name.annotation))
                        for field_name in child.body
                        if isinstance(field_name, ast.AnnAssign) and isinstance(field_name.target, ast.Name)
                    ]
    raise AssertionError("no copy of _CurrentRowWithoutContent under TYPE_CHECKING")


def test_the_mypy_copy_has_the_fields_and_types_of_the_generated_one():
    generated = redacted_pages._CurrentRowWithoutContent
    at_runtime = [(field_name, generated.__annotations__[field_name].__name__) for field_name in generated._fields]
    assert _fields_of_the_mypy_copy() == at_runtime
