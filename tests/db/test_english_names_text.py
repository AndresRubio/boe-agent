"""The names `0049_english_names.sql` writes into stored errors and alerts are the names the code
compares them with. Reads both as text, without a database."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import boe_agent
from boe_agent.commands.queue import INTERRUPTED_CAUSE
from boe_agent.db.migrations import DEFAULT_DIRECTORY

MIGRATION = (DEFAULT_DIRECTORY / "0049_english_names.sql").read_text(encoding="utf-8")
NODES = [
    node
    for file in Path(boe_agent.__file__).parent.rglob("*.py")
    for node in ast.walk(ast.parse(file.read_text(encoding="utf-8")))
]


def _pairs(table: str) -> dict[str, str]:
    """Old name -> new one, from the `INSERT INTO <table> VALUES` of the migration."""
    values = re.search(rf"INSERT INTO {table} VALUES\n(.*?);", MIGRATION, re.S)
    assert values
    pairs = re.findall(r"\('(\w+)', '(\w+)'\)", values[1])
    assert len(pairs) == values[1].count("(") == len(dict(pairs))
    return dict(pairs)


def test_each_new_error_name_is_a_class_of_the_code():
    classes = {node.name for node in NODES if isinstance(node, ast.ClassDef)}
    assert set(_pairs("renamed_class").values()) <= classes | {INTERRUPTED_CAUSE}


def test_each_new_word_of_an_alert_is_written_by_the_code():
    written = {
        word
        for node in NODES if isinstance(node, ast.Constant) and isinstance(node.value, str)
        for word in re.findall(r"\w+", node.value)
    }
    assert set(_pairs("renamed_key_word").values()) <= written


def test_no_name_is_translated_twice():
    for table in ("renamed_class", "renamed_key_word"):
        pairs = _pairs(table)
        assert not set(pairs) & set(pairs.values())
