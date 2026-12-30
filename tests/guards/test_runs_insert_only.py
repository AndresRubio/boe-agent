"""`db/runs.py` only inserts and reads.

The run tables are insert only, and the newest row is what the next run reads. The guard
searches the whole file, comments included, so a change that needs either word comes here.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "src" / "boe_agent" / "db" / "runs.py"
WORDS = re.compile(r"\b(UPDATE|DELETE)\b", re.IGNORECASE)


def test_runs_neither_updates_nor_deletes():
    text = MODULE.read_text(encoding="utf-8")
    assert WORDS.findall(text) == []
