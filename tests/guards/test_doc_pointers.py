"""Every `docs/...md` page a comment or docstring of `src/` and `tests/` points at exists,
and so does its `#section`.

Without this, renaming a heading leaves the pointer dangling and nothing goes red.
"""

import ast
import io
import re
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

POINTER = re.compile(r"(?<![\w/])(?P<page>docs/[\w./-]*?\.md)(?:#(?P<section>[\w-]+))?")
TITLE = re.compile(r"^#{1,6}\s+(.*\S)\s*$", re.MULTILINE)
CODE_BLOCK = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)


def prose(code: str) -> str:
    """The comments and docstrings of `code`. A path in any other string is data."""
    comments = [token.string for token in tokenize.generate_tokens(io.StringIO(code).readline)
                if token.type == tokenize.COMMENT]
    docstrings = [
        ast.get_docstring(node, clean=False) for node in ast.walk(ast.parse(code))
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    return "\n".join([*comments, *filter(None, docstrings)])


def sections(page: str) -> set[str]:
    """The anchors of a page's headings, as GitHub builds them."""
    return {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")
            for title in TITLE.findall(CODE_BLOCK.sub("", page))}


def broken(text: str, pages: dict[str, set[str]]) -> list[str]:
    """The pointers of `text` to a page not in `pages` or to a section its page lacks."""
    return [
        found[0] for found in POINTER.finditer(text)
        if found["page"] not in pages
        or (found["section"] and found["section"] not in pages[found["page"]])
    ]


def _pages() -> dict[str, set[str]]:
    return {page.relative_to(ROOT).as_posix(): sections(page.read_text(encoding="utf-8"))
            for page in (ROOT / "docs").rglob("*.md")}


def test_prose_is_the_comments_and_docstrings_only():
    code = '"""See docs/a.md."""\n\nDATA = "docs/b.md"  # and docs/c.md\n\ndef f():\n    """docs/d.md"""\n'
    assert [m["page"] for m in POINTER.finditer(prose(code))] == ["docs/c.md", "docs/a.md", "docs/d.md"]


def test_sections_are_the_anchors_of_the_headings():
    page = "# The `page` store, again\n## L0: one-store\n```bash\n# not a heading\n```\n"
    assert sections(page) == {"the-page-store-again", "l0-one-store"}


@pytest.mark.parametrize("pointer", ["docs/gone.md", "docs/a.md#gone", "docs/sub/a.md"])
def test_a_missing_page_or_section_is_broken(pointer):
    assert broken(f"See {pointer}.", {"docs/a.md": {"here"}}) == [pointer]


def test_an_existing_page_and_section_are_not():
    assert broken("docs/a.md, (docs/a.md#here) and tests/docs/gone.md",
                  {"docs/a.md": {"here"}}) == []


def test_every_pointer_to_a_page_has_its_target():
    pages = _pages()
    texts = {
        file.relative_to(ROOT).as_posix(): prose(file.read_text(encoding="utf-8"))
        for folder in ("src", "tests")
        for file in sorted((ROOT / folder).rglob("*.py"))
        if file != Path(__file__).resolve()
    }
    found = [m for text in texts.values() for m in POINTER.finditer(text)]
    assert len(found) > 10, "the pattern finds no pointers, so this guard proves nothing"
    assert any(m["section"] for m in found), "no pointer names a section any more"
    dangling = [f"{path}: {pointer}" for path, text in texts.items()
                for pointer in broken(text, pages)]
    assert not dangling, "pointers with no target:\n  " + "\n  ".join(dangling)
