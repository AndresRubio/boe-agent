"""Every `noqa` and `type: ignore` names its code and says why (`AGENTS.md`).

Ruff (RUF100) and mypy (`warn_unused_ignores`) refuse a suppression that silences nothing,
and this guard asks for the reason, on the same line: `# noqa: B023 -- why`, or
`# type: ignore[arg-type]  # why`, since mypy rejects anything but `#` after an ignore. Only
real comments count. It walks what ruff does: the tree without `docs/` and hidden folders.
"""

from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
OUTSIDE = {"docs"}

#: Where a suppression starts inside a comment.
SUPPRESSION = re.compile(r"#\s*(?:(?:ruff|flake8):\s*)?(?i:noqa)\b|#\s*type:\s*ignore\b")
#: A well written suppression, read from its `#`.
_RUFF_CODES = r"[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*"
_MYPY_CODES = r"[a-z0-9-]+(?:\s*,\s*[a-z0-9-]+)*"
WELL_WRITTEN = re.compile(
    rf"#\s*(?:(?:ruff|flake8):\s*)?(?i:noqa):\s*{_RUFF_CODES}\s+--\s+\S"
    rf"|#\s*type:\s*ignore\[{_MYPY_CODES}\]\s*#\s*(?!(?i:noqa)\b|type:)\S"
)


def badly_written(comment: str) -> list[str]:
    """The suppressions of `comment` lacking a code or a reason, each from its `#`."""
    return [
        comment[m.start():]
        for m in SUPPRESSION.finditer(comment)
        if not WELL_WRITTEN.match(comment, m.start())
    ]


def _comments(text: str) -> list[tuple[int, str]]:
    return [
        (token.start[0], token.string)
        for token in tokenize.generate_tokens(io.StringIO(text).readline)
        if token.type == tokenize.COMMENT
    ]


def _files() -> list[Path]:
    return sorted(
        path
        for folder in ROOT.iterdir()
        if folder.is_dir() and not folder.name.startswith(".") and folder.name not in OUTSIDE
        for path in folder.rglob("*.py")
        if not any(part.startswith(".") for part in path.relative_to(ROOT).parts)
    )


def _suppressions() -> list[tuple[str, int, str]]:
    return [
        (path.relative_to(ROOT).as_posix(), line, comment)
        for path in _files()
        for line, comment in _comments(path.read_text(encoding="utf-8"))
        if SUPPRESSION.search(comment)
    ]


@pytest.mark.parametrize("comment", [
    "# noqa: F401 -- `conn` is a fixture",
    "# noqa: B023, E501 -- same reason",
    "# noqa:E402 -- after FIXTURES",
    "# type: ignore[arg-type]  # `object()` stands for a connection never used",
    "# type: ignore[call-overload, arg-type]  # the reason",
    "# type: ignore[arg-type]  # the reason  # noqa: E501 -- another reason",
    "# a comment about the noqa above",
])
def test_a_suppression_with_code_and_reason_passes(comment):
    assert badly_written(comment) == []


@pytest.mark.parametrize("comment", [
    "# noqa",
    "# noqa: F401",
    "# noqa: F401 --",
    "# noqa: F401 (mutation)",
    "# NOQA: F401",
    "# ruff: noqa",
    "# ruff: noqa: E501",
    "# type: ignore",
    "# type: ignore[arg-type]",
    "# type: ignore[arg-type] -- mypy does not read this as a suppression",
    "# type: ignore[arg-type]  # noqa: F401 -- the reason is for the other",
])
def test_a_suppression_without_code_or_reason_fails(comment):
    assert badly_written(comment) != []


def test_the_walk_reaches_the_suppressions_of_src_and_tests():
    """With a wrong path or pattern none would be read, and the test below would pass without
    looking."""
    paths = {path for path, _, _ in _suppressions()}
    assert {
        "src/boe_agent/commands/evaluate_questions.py",
        "tests/commands/test_dossier.py",
    } <= paths
    assert not any(path.startswith("docs/") for path in paths)


def test_every_suppression_names_its_code_and_says_why():
    faults = [
        f"{path}:{line}: {bad}"
        for path, line, comment in _suppressions()
        for bad in badly_written(comment)
    ]
    assert faults == [], (
        "Write `# noqa: CODE -- reason`, or `# type: ignore[code]  # reason`:\n"
        + "\n".join(faults)
    )
