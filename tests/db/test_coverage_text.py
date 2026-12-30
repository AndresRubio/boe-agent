"""The copies of Python that `v_coverage` carries, read in the text of its last definition.

SQL cannot import Python, so these turn red when the Python side moves:

- `L0 formalizations with neither contract nor quarantine` decides what a formalization is with the
  parser's pattern, mode and endpoint. A behaviour test seeded with the constant would stay green
  while the row stopped counting real ones.
- A `quarantine` record has the same key in the view as in the retention of `yearly_totals`.
- The period marker and settings are those of `v_period`, and `coverage.PERIOD_MARKER` and
  `domain.period` mirror them.
"""

from __future__ import annotations

import re

from boe_agent.commands import coverage
from boe_agent.db import yearly_totals
from boe_agent.db.verbatim_documents import NOTICE_ENDPOINT
from boe_agent.domain.period import SINCE_SETTING, UNTIL_SETTING
from boe_agent.parsing import notices
from tests.support.migration_text import last_migration_with_view, view_body

FORMALIZATIONS_FIGURE = "L0 formalizations with neither contract nor quarantine"


def _body(view_name: str = "v_coverage") -> str:
    path = last_migration_with_view(view_name)
    return view_body(path.read_text(encoding="utf-8"), view_name)


def _branch(figure: str) -> str:
    """The top level `UNION ALL` branch that serves `figure`."""
    branches = [
        r for r in re.split(r"\bUNION\s+ALL\b", _body())
        if re.search(rf"SELECT\s+'(?:grants|contracts)',\s*'{re.escape(figure)}'", r)
    ]
    assert len(branches) == 1, f"{len(branches)} branches of v_coverage serve {figure!r}"
    return branches[0]


class TestFormalizationIsTheParsers:
    def test_the_pattern_is_the_parsers(self):
        """The migration writes `*` as `{0,}`, the same quantifier, because `tests/domain/test_mask.py`
        requires a `*` inside a migration literal to be a declared mask guard."""
        patterns = re.findall(r"\bsubstring\s*\([^']*FROM\s+'([^']*)'", _branch(FORMALIZATIONS_FIGURE))
        assert patterns == [notices.NOTICE_MODE_PATTERN.replace("*", "{0,}")], patterns

    def test_the_notice_mode_is_the_awarding_one(self):
        compared = re.findall(r"\)\s*=\s*'([^']*)'", _branch(FORMALIZATIONS_FIGURE))
        assert compared == [notices.AWARDING_MODE], compared

    def test_the_blanks_it_strips_are_blank_to_python(self):
        """The view strips XML's four blanks; `.strip()` also strips Unicode ones such as `\\xa0`,
        which is a gap left open."""
        (stripped,) = re.findall(r"btrim\s*\(.*,\s*E'([^']*)'\s*\)", _branch(FORMALIZATIONS_FIGURE))
        characters = stripped.encode("ascii").decode("unicode_escape")
        assert characters and all(c.isspace() for c in characters), repr(characters)

    def test_it_reads_notices_and_not_summaries(self):
        endpoints = re.findall(r"\bendpoint\s*=\s*'([^']*)'", _branch(FORMALIZATIONS_FIGURE))
        assert endpoints == [NOTICE_ENDPOINT], endpoints


class TestRecordIsTheSameKeyInViewAndRetention:
    def test_each_view_key_is_the_retention_one(self):
        # The retention key carries the alias `q.`; compare without aliases and blanks.
        def _flatten(expression: str) -> str:
            return re.sub(r"\s+", "", expression.replace("q.", ""))

        retention = _flatten(yearly_totals._QUARANTINED_RECORD_KEY)
        keys = re.findall(r"coalesce\s*\(\s*'id:'.*?\bposition\s*\)", _body(), flags=re.DOTALL)
        assert keys, "v_coverage has no quarantine record key"
        assert {_flatten(c) for c in keys} == {retention}, keys


class TestPeriodFlagIsTheVPeriodOne:
    """`v_period.period_label` is `''` without a period and the marker with one; the rows of
    `v_coverage` that follow the period append it to `population`."""

    def test_the_python_flag_is_the_views_one(self):
        body = _body("v_period")
        assert re.findall(r"\bELSE\s+'([^']*)'\s+END\s+AS\s+period_label\b", body) == [
            coverage.PERIOD_MARKER]
        assert re.findall(r"\bTHEN\s+'([^']*)'", body) == [""]

    def test_the_python_settings_are_those_the_view_reads(self):
        read_settings = re.findall(r"\bcurrent_setting\s*\(\s*'([^']*)'", _body("v_period"))
        assert set(read_settings) == {SINCE_SETTING, UNTIL_SETTING}, read_settings
