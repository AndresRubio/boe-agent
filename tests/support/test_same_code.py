"""`same_code`: what counts as the same code, and what the command answers."""

from pathlib import Path
import subprocess

import pytest

from tests.support import same_code
from tests.support.same_code import code

BASE = 'def f(x):\n    """Doc."""\n    return x + 1  # add\n'


@pytest.mark.parametrize(
    "new_value",
    [
        'def f(x):\n    """Something else."""\n    return x + 1\n',
        "def f(x):\n    return x + 1\n",
        '"""Module."""\n\n\ndef f(x):\n    # note\n    "loose"\n    return x + 1\n',
    ],
    ids=["rewritten docstring and comment", "removed docstring", "added loose strings"],
)
def test_comments_and_docstrings_are_not_code(new_value: str) -> None:
    assert code(new_value) == code(BASE)


@pytest.mark.parametrize(
    "new_value",
    [
        'def f(x):\n    """Doc."""\n    return x + 2\n',
        'def f(x):\n    """Doc."""\n    print("Doc.")\n    return x + 1\n',
        'def f(x):\n    """Doc."""\n    f"{x()}"\n    return x + 1\n',
        'def f(x):\n    """Doc."""\n    1\n    return x + 1\n',
        'def f(x):\n    """Doc."""\n    return x+1  # add\n',
        'def f(x):\n    """Doc."""\n    return (\n        x + 1\n    )\n',
        'def f(x):\n    """Doc."""\n    pass\n    return x + 1\n',
    ],
    ids=["changed literal", "string as argument", "loose f-string", "loose number",
         "spacing inside the line", "same expression on more lines", "an extra pass"],
)
def test_what_runs_and_the_text_of_a_code_line_count(new_value: str) -> None:
    assert code(new_value) != code(BASE)


def test_a_comment_inside_an_expression_is_not_code() -> None:
    without = "x = (\n    a\n    + b\n)\n"
    with_text = "x = (\n    a  # first\n    # and second\n    + b\n)  # end\n"
    assert code(with_text) == code(without)


def test_a_multiline_string_that_is_used_is_code() -> None:
    assert code('SQL = """\n  SELECT 1\n"""\n') != code('SQL = """\n  SELECT 2\n"""\n')
    assert code('SQL = """\n  SELECT 1\n"""\n') != code('SQL = """\n SELECT 1\n"""\n')


def test_a_separator_that_is_not_a_newline_does_not_shift_the_lines() -> None:
    with_separators = 'A = "x\u2028y"  # note\n\x0c\nB = 2  # other\n'
    assert code(with_separators) == code('A = "x\u2028y"\n\x0c\nB = 2\n')
    assert code(with_separators) != code('A = "x\u2028y"\n\x0c\nB = 3\n')


def test_a_docstring_only_class_does_not_change_when_it_is_rewritten() -> None:
    assert code('class E(Exception):\n    """Why it exists."""\n') == code(
        'class E(Exception):\n    """Another reason,\n    on two lines."""\n'
    )


WITH_MARKER = "import os  # noqa: F401 -- re-exported\nx: int = f()  # type: ignore[assignment]  # f is untyped\n"


def test_the_reason_of_a_marker_is_not_code() -> None:
    another_reason = "import os  # noqa: F401 -- other reason\nx: int = f()  # type: ignore[assignment]  # other\n"
    assert code(another_reason) == code(WITH_MARKER)


@pytest.mark.parametrize(
    "new_value",
    [
        "import os\nx: int = f()  # type: ignore[assignment]  # f is untyped\n",
        "import os  # noqa: F401 -- re-exported\nx: int = f()\n",
        "import os  # noqa: F401, E501 -- re-exported\nx: int = f()  # type: ignore[assignment]  # f\n",
        "import os  # noqa: F401 -- re-exported\nx: int = f()  # type: ignore[arg-type]  # f\n",
    ],
    ids=["noqa removed", "type: ignore removed", "noqa code added", "ignore code changed"],
)
def test_adding_removing_or_changing_a_marker_is_code(new_value: str) -> None:
    assert code(new_value) != code(WITH_MARKER)


def test_the_word_noqa_in_the_middle_of_a_comment_is_not_a_marker() -> None:
    assert code("x = 1  # no noqa here\n") == code("x = 1\n")


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("x = f()\n", "x = f()  # type: Any\n"),
        ("x = f()  # type: list[int]\n", "x = f()  # type: list[str]\n"),
        ("def g(a):\n    return a\n", "def g(a):\n    # type: (int) -> int\n    return a\n"),
    ],
    ids=["added", "changed", "a signature's, on its own line"],
)
def test_a_type_comment_is_code(before: str, after: str) -> None:
    # mypy reads it: `# type: Any` silences whatever comes from `x`.
    assert code(before) != code(after)


def test_a_type_comment_counts_whole() -> None:
    # To the end of the line, since a type can hold a `#`.
    assert code('x = f()  # type: Literal["#", "a"]\n') != code('x = f()  # type: Literal["#", "b"]\n')


@pytest.mark.parametrize(
    "comment",
    [
        "# the old type: int",
        "# a type comment (`# type: Any`), which mypy reads",
        "# a reason  # type: int",
    ],
    ids=["the word in the middle", "quoted", "after another comment"],
)
def test_only_what_starts_the_comment_is_a_type_comment(comment: str) -> None:
    # mypy only reads the one that opens the comment, so these are prose.
    assert code(f"x = 1  {comment}\n") == code("x = 1\n")
    assert code(f"x = 1  {comment} and more\n") == code("x = 1\n")


def test_two_markers_on_one_line_both_count() -> None:
    two = "import x  # noqa: F401  # type: ignore[import-untyped]\n"
    assert code("import x  # noqa: F401\n") != code(two)


@pytest.mark.parametrize(
    "marker",
    ["# ruff: noqa", "# flake8: noqa", "# ruff: noqa: F401", "# NOQA", "# mypy: ignore-errors", "# type: ignore"],
)
def test_a_marker_for_the_whole_file_is_code(marker: str) -> None:
    assert code(f"{marker}\nimport os\n") != code("import os\n")


def test_an_encoding_declaration_is_code() -> None:
    assert code("# -*- coding: latin-1 -*-\nx = 1\n") != code("x = 1\n")
    assert code("# -*- coding: latin-1 -*-\nx = 1\n") != code("# -*- coding: utf-8 -*-\nx = 1\n")
    assert code("#!/usr/bin/env python\n# vim: set fileencoding=latin-1 :\nx = 1\n") != code(
        "#!/usr/bin/env python\nx = 1\n"
    )
    # On the third line it is no longer a declaration.
    assert code("x = 1\ny = 2\n# coding: latin-1\n") == code("x = 1\ny = 2\n")


def test_a_marker_that_moves_to_another_line_is_code() -> None:
    on_the_first = "a = f()  # type: ignore[arg-type]  # f\nb = f()\n"
    on_the_second = "a = f()\nb = f()  # type: ignore[arg-type]  # f\n"
    assert code(on_the_first) != code(on_the_second)


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        env=same_code.env_without_git(),
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text(BASE, encoding="utf-8")
    (tmp_path / "b.py").write_text("X = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "a.py", "b.py")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def _command(repo: Path, *paths: str) -> int:
    return same_code.main(["HEAD", *paths, "--root", str(repo)])


def test_a_comment_only_change_exits_0(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "a.py").write_text('def f(x):\n    return x + 1  # another note\n', encoding="utf-8")
    assert _command(repo) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "same code: 1 of 1"


def test_a_code_change_exits_1_and_names_the_file(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "a.py").write_text('def f(x):\n    return x + 1  # another note\n', encoding="utf-8")
    (repo / "b.py").write_text("X = 2\n", encoding="utf-8")
    assert _command(repo) == 1
    assert capsys.readouterr().out.splitlines() == ["differs: b.py", "same code: 1 of 2"]


def test_with_nothing_to_compare_it_exits_2(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _command(repo) == 2
    assert capsys.readouterr().out.splitlines() == ["nothing to compare"]


def test_a_revision_that_does_not_exist_exits_2(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "b.py").write_text("X = 2\n", encoding="utf-8")
    assert same_code.main(["missing", "--root", str(repo)]) == 2
    assert capsys.readouterr().out.splitlines() == ["no such revision: missing"]


def test_a_path_that_is_not_py_exits_2(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "note.md").write_text("# note\n", encoding="utf-8")
    assert _command(repo, "a.py", "note.md") == 2
    assert capsys.readouterr().out.splitlines() == ["not a .py: note.md"]


def test_an_inherited_git_dir_does_not_switch_repository(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_DIR", str(tmp_path_factory.mktemp("other") / "not-a-repo"))
    (repo / "a.py").write_text('def f(x):\n    return x + 1  # another note\n', encoding="utf-8")
    assert _command(repo) == 0


def test_a_new_file_is_code(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "c.py").write_text('"""Only a docstring."""\n', encoding="utf-8")
    assert _command(repo) == 1
    assert capsys.readouterr().out.splitlines() == ["differs: c.py", "same code: 0 of 1"]


def test_a_deleted_or_unparseable_file_differs(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "a.py").unlink()
    (repo / "b.py").write_text("X = (\n", encoding="utf-8")
    assert _command(repo) == 1
    assert capsys.readouterr().out.splitlines() == ["differs: a.py", "differs: b.py", "same code: 0 of 2"]


def test_with_paths_only_those_are_checked(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "b.py").write_text("X = 2\n", encoding="utf-8")
    assert _command(repo, "a.py") == 0
    assert capsys.readouterr().out.splitlines() == ["same code: 1 of 1"]
