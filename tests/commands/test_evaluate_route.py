"""`commands/evaluate_route.py`: the January, February and development blocks, pairs and never a bare
percentage, no connection, and exit 2 on an unusable file.

The loaders are replaced: the test does not score the test set.
"""

from __future__ import annotations

import ast
import re
from datetime import date
from pathlib import Path

import pytest

from boe_agent.commands import evaluate_route
from boe_agent.domain import award_route
from boe_agent.domain.award_route import Label, Pair

#: A label file whose one row has a class that does not exist.
BAD_CSV = (
    "call_id,level1,call_title,award_route,labeller,label_date,note\n"
    "1,ESTADO,A,bad_class,x,2026-09-25,\n"
)


def _labels(base_title: str):
    rows: list[Label] = []
    for level1 in ("ESTADO", "AUTONOMICA", "LOCAL"):
        for _ in range(30):
            n = len(rows) + 1
            rows.append(Label(n, level1, f"Premios {base_title} {n}", "competitive",
                              "x", date(2026, 9, 25), ""))
    return tuple(rows)


def _with_five_unlabelled(labels):
    """ESTADO keeps its 30 rows and loses 5 labels: a stratum with under 30 rows would be exempt."""
    return tuple(
        e._replace(award_route=None, labeller=None, label_date=None) if i < 5 else e
        for i, e in enumerate(labels)
    )


@pytest.fixture
def without_db(monkeypatch):
    import psycopg

    def forbidden(*a, **k):
        raise AssertionError("evaluate_route opens no connections")

    monkeypatch.setattr(psycopg, "connect", forbidden)
    monkeypatch.delenv("BOE_AGENT_DSN", raising=False)
    monkeypatch.setattr(evaluate_route, "load_test_set", lambda: _labels("p"))
    monkeypatch.setattr(evaluate_route, "load_february_test_set", lambda: _labels("f"))
    monkeypatch.setattr(evaluate_route, "load_labels", lambda: _labels("d"))


def _exits_2(capsys) -> str:
    """Runs the command, which has to exit 2, and gives what it wrote to stderr."""
    with pytest.raises(SystemExit) as stop:
        evaluate_route._main()
    assert stop.value.code == 2
    return capsys.readouterr().err


def test_three_blocks_january_february_and_development_in_that_order(without_db, capsys):
    evaluate_route._main()
    output = capsys.readouterr().out
    i = output.index("January test (first measure of regex-v1): 90 calls")
    j = output.index("February test (second measure of regex-v1): 90 calls")
    k = output.index("development (seen while writing the regex; optimistic): 90 calls")
    assert i < j < k
    assert output.index("classifier: regex regex-v1") < i


def test_each_stratum_and_the_total_appear_in_each_block(without_db, capsys):
    evaluate_route._main()
    output = capsys.readouterr().out
    for stratum in ("ESTADO", "AUTONOMICA", "LOCAL", "ALL"):
        assert output.count(f"  {stratum}: ") == 3
    assert output.count("  OTROS: 0 calls (no rows)") == 3


def test_no_percentage_without_its_pair(without_db, capsys):
    evaluate_route._main()
    for line in capsys.readouterr().out.splitlines():
        for m in re.finditer(r"(\S+) = (\d+\.\d)%", line):
            assert re.fullmatch(r"\d+/\d+", m.group(1)), line


def test_format_pair():
    assert evaluate_route.format_pair(Pair(8, 10, "p")) == "8/10 = 80.0%"
    assert evaluate_route.format_pair(Pair(0, 0, "p")) == "0/0 = no rows"


@pytest.mark.parametrize(
    "file_attribute, loader_name, replaced_in_command, file_name",
    [
        pytest.param("_TEST_SET_NAME", "load_test_set", False, "award_route_test.csv", id="january"),
        pytest.param("_FEBRUARY_TEST_SET_NAME", "load_february_test_set", True,
                     "award_route_test_february.csv", id="february"),
    ],
)
def test_an_invalid_test_set_exits_2_naming_it(
    request, monkeypatch, capsys, file_attribute, loader_name, replaced_in_command, file_name
):
    """The real loader reads a malformed CSV, so the message is the one it really produces."""
    if replaced_in_command:  # the other two sets stay synthetic, so only this file is broken
        request.getfixturevalue("without_db")
    real_read = award_route._read
    broken_name = getattr(award_route, file_attribute)

    def fake_read(path, name):
        return BAD_CSV if name == broken_name else real_read(path, name)

    loader = getattr(award_route, loader_name)
    monkeypatch.setattr(award_route, "_read", fake_read)
    monkeypatch.setattr(evaluate_route, loader_name, loader)
    loader.cache_clear()
    try:
        err = _exits_2(capsys)
        assert file_name in err
        if replaced_in_command:
            assert "February" in err
    finally:
        loader.cache_clear()


@pytest.mark.parametrize(
    "loader_name, file_name, in_message",
    [
        pytest.param("load_test_set", "award_route_test.csv", "January", id="january"),
        pytest.param("load_february_test_set", "award_route_test_february.csv", "February", id="february"),
    ],
)
def test_a_missing_test_set_exits_2_naming_it(
    without_db, monkeypatch, capsys, loader_name, file_name, in_message
):
    """A missing packaged file exits 2 and names it, like an invalid one, with no traceback."""

    def absent():
        raise FileNotFoundError(f"[Errno 2] No such file or directory: '{file_name}'")

    monkeypatch.setattr(evaluate_route, loader_name, absent)
    err = _exits_2(capsys)
    assert in_message in err and file_name in err


@pytest.mark.parametrize(
    "loader_name, prefix, in_message",
    [
        pytest.param("load_test_set", "p", "January test", id="january"),
        pytest.param("load_february_test_set", "f", "February", id="february"),
    ],
)
def test_below_the_minimum_exits_2(without_db, monkeypatch, capsys, loader_name, prefix, in_message):
    shortened = _with_five_unlabelled(_labels(prefix))
    monkeypatch.setattr(evaluate_route, loader_name, lambda: shortened)
    assert in_message in _exits_2(capsys)


#: The package of `evaluate_route.py`, to resolve its relative imports the way the interpreter does.
_PACKAGE = "boe_agent.commands"


def _imported_modules(source: str):
    """Every module `source` imports, resolved to its absolute name."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if not node.level:
                if node.module:
                    yield node.module
                continue
            bits = _PACKAGE.rsplit(".", node.level - 1)
            assert len(bits) >= node.level, "relative import beyond the root package"
            base = bits[0]
            yield f"{base}.{node.module}" if node.module else base


def test_it_imports_nothing_from_db():
    """Resolved names, because `from ..db import connection` holds no literal `boe_agent.db`."""
    source = Path(evaluate_route.__file__).read_text(encoding="utf-8")
    for module in _imported_modules(source):
        assert module != "boe_agent.db" and not module.startswith("boe_agent.db."), module
