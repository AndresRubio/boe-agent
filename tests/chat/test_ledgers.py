"""Which ledgers a response read, in three layers."""

import pytest

from boe_agent.commands import metrics
from boe_agent.chat import schema
from boe_agent.chat.ledgers import (
    GRANTS, CONTRACTS, LEDGER_OF, ledgers_read, by_column, by_names, by_plan,
)

BOTH = frozenset({GRANTS, CONTRACTS})


def _without_plan():
    raise AssertionError("the plan should not be needed")


def test_the_ledger_column_rules():
    assert by_column(("ledger", "n"), [("contracts", 1)]) == {CONTRACTS}
    assert by_column(("ledger",), []) is None
    assert by_column(("n",), [(1,)]) is None


@pytest.mark.parametrize("rows", [
    # A Postgres array comes as a list and a jsonb as a dict: not hashable, and `by_column`
    # may not raise for what the model returns.
    [(["contracts"],)], [({"a": 1},)], [("contracts",), (None,)],
])
def test_a_non_text_value_is_not_a_ledger_and_does_not_crash(rows):
    assert by_column(("ledger",), rows) is None


@pytest.mark.parametrize("sql, ledgers", [
    ("SELECT * FROM v_award", {CONTRACTS}),
    ("select sum(aid_equivalent) from grants", {GRANTS}),
    ("SELECT * FROM search_entities('x')", {GRANTS}),
    ("SELECT (search_awardees('x')).*", {CONTRACTS}),
    ("SELECT * FROM v_swept_windows", {GRANTS}),
    ("SELECT 1", None),
    ('SELECT * FROM "grants"', {GRANTS}),
    ("SELECT day FROM v_published_notice", {CONTRACTS}),
    # A relation in a literal or a comment does not count.
    ("SELECT * FROM v_award WHERE subject_matter ILIKE '%grants%'", {CONTRACTS}),
    ("SELECT 1 -- grants", None),
    ("SELECT * FROM v_award WHERE subject_matter = '--' AND 1 = 1 -- grants", {CONTRACTS}),
    ("SELECT '/*', * FROM grants -- */ v_award", {GRANTS}),
    # An output column named like a table is not a table, in the list or in ORDER BY.
    ("SELECT count(*) AS entities FROM v_award ORDER BY entities DESC", {CONTRACTS}),
    ('SELECT count(*) AS "entities" FROM v_award', {CONTRACTS}),
    # A table that shares its name with a column still counts.
    ("SELECT count(*) AS entities FROM entities", {GRANTS}),
    ("SELECT 1 FROM v_award ORDER BY (SELECT count(*) FROM entities)", BOTH),
    ("WITH x AS (SELECT * FROM entities ORDER BY nif) SELECT * FROM x, v_award", BOTH),
])
def test_the_names(sql, ledgers):
    assert by_names(sql) == ledgers


@pytest.mark.parametrize("sql, ledgers", [
    ("SELECT * FROM v_coverage", BOTH),
    ("SELECT * FROM v_coverage WHERE ledger = 'contracts'", {CONTRACTS}),
    ("SELECT * FROM V_COVERAGE WHERE LEDGER = 'contracts'", {CONTRACTS}),
    # The value is case sensitive: `'CONTRACTS'` is no ledger and filters nothing.
    ("SELECT * FROM v_coverage WHERE ledger = 'CONTRACTS'", BOTH),
    ("SELECT * FROM v_coverage WHERE NOT ledger = 'contracts'", BOTH),
    ("SELECT * FROM v_coverage WHERE NOT (ledger = 'contracts')", BOTH),
    ("SELECT count(*) FROM v_coverage WHERE ledger <> 'contracts'", BOTH),
    ("SELECT count(*) FROM v_coverage WHERE ledger != 'contracts'", BOTH),
    ("SELECT * FROM v_coverage WHERE ledger = 'contracts' OR figure = 'x'", BOTH),
    # A filter in a comment, a literal or an identifier does not filter.
    ("SELECT * FROM v_coverage -- WHERE ledger = 'contracts'", BOTH),
    ("SELECT * FROM v_coverage WHERE note = 'ledger = ''contracts'''", BOTH),
    ("""SELECT figure AS "ledger = 'contracts'" FROM v_coverage""", BOTH),
])
def test_coverage_is_one_ledger_only_through_a_clean_filter(sql, ledgers):
    assert by_names(sql) == ledgers


def test_the_plan_as_a_last_resort():
    plan = [{"Plan": {"Node Type": "Hash Join", "Plans": [
        {"Node Type": "Seq Scan", "Relation Name": "grants"},
        {"Node Type": "Seq Scan", "Relation Name": "l0_documents"},
    ]}}]
    assert by_plan(plan) == BOTH
    assert by_plan([{"Plan": {"Node Type": "Result"}}]) == frozenset()


def test_without_ledger_column_text_rules_and_else_the_plan():
    assert ledgers_read(("n",), [(1,)], "SELECT * FROM v_award", _without_plan) == {CONTRACTS}
    assert ledgers_read(("n",), [(1,)], "SELECT 1",
                        lambda: [{"Plan": {"Relation Name": "contracts"}}]) == {CONTRACTS}


def test_a_composition_filtered_to_one_ledger_reads_both():
    # Only `v_coverage` has the filter rule: trusting a filter in the text, which can be
    # faked, would let the SQL narrow the ledgers.
    sql = ("SELECT ledger, axis, euros FROM v_metric_composition"
           " WHERE ledger = 'grants' AND axis = 'entity_kind'")
    assert ledgers_read(("ledger", "axis", "euros"), [("grants", "entity_kind", 1)], sql,
                        _without_plan) == BOTH


def test_ledger_column_adds_to_what_the_text_names_never_trims_it():
    # The column says one ledger and the text names the other: both.
    assert ledgers_read(("ledger",), [("grants",)], "SELECT * FROM v_award",
                        _without_plan) == BOTH
    # With no relation in the text, the column adds its own and the plan what it reads.
    assert ledgers_read(("ledger",), [("contracts",)], "SELECT 'contracts' AS ledger",
                        lambda: [{"Plan": {"Relation Name": "grants"}}]) == BOTH
    assert ledgers_read(("ledger",), [("contracts",)], "SELECT 'contracts' AS ledger, 1 AS n",
                        lambda: [{"Plan": {"Node Type": "Result"}}]) == {CONTRACTS}


@pytest.mark.parametrize("columns, row, sql", [
    # One figure adding money of both ledgers under a column that names only one.
    (("ledger", "total"), ("grants", 2150),
     "SELECT 'grants' AS ledger, (SELECT sum(aid_equivalent) FROM grants)"
     " + (SELECT sum(own_amount) FROM v_award) AS total"),
    # `v_metric_procedure` says `contracts` on every row; the join adds a grant total.
    (("ledger", "aid"), ("contracts", 7),
     "SELECT p.*, g.aid FROM v_metric_procedure p CROSS JOIN"
     " (SELECT sum(aid_equivalent) AS aid FROM grants WHERE valid_to IS NULL) g"),
])
def test_an_invented_ledger_column_does_not_hide_a_ledger(columns, row, sql):
    assert ledgers_read(columns, [row], sql, _without_plan) == BOTH


def test_a_notices_day_belongs_to_contracts():
    # `l0_documents` stays listed because the plan of the view names it underneath.
    assert LEDGER_OF["v_published_notice"] == {CONTRACTS}
    assert LEDGER_OF["l0_documents"] == {CONTRACTS}


def test_every_allowed_relation_has_a_ledger():
    # `contracts` too: the plan of a demo_chat view names the public tables underneath.
    for relation in (*schema.CHAT_RELATIONS, "l0_documents", "contracts"):
        assert relation in LEDGER_OF or relation == "v_coverage", relation


def test_the_metrics_views_match_those_of_the_command():
    for view_name, ledgers in metrics.LEDGERS.items():
        expected = BOTH if view_name == "v_metric_overlap" else frozenset(ledgers)
        assert LEDGER_OF[view_name] == expected, view_name


def test_the_overlap_is_both_ledgers_whatever_its_column_says():
    # In the real view the `ledger` column says `contracts` on every row.
    sql = "SELECT * FROM v_metric_overlap"
    assert ledgers_read(("ledger", "nif"), [("contracts", "A1")], sql, _without_plan) == BOTH
    assert ledgers_read(("n",), [(1,)], sql, _without_plan) == BOTH
    assert ledgers_read(("ledger", "n"), [("contracts", 1)],
                        "WITH s AS (SELECT * FROM V_METRIC_OVERLAP) SELECT * FROM s",
                        _without_plan) == BOTH


def test_naming_the_overlap_in_a_literal_or_comment_does_not_count():
    sql = (
        "SELECT ledger FROM v_award -- v_metric_overlap\n"
        "WHERE x = 'v_metric_overlap'"
    )
    assert ledgers_read(("ledger",), [("contracts",)], sql, _without_plan) == {CONTRACTS}


@pytest.mark.parametrize("note", [
    r"E'it\'s'",             # the backslash escapes the quote
    r"e'it\'s'",
    r"E'\\'",                # and an escaped backslash does not escape the closing one
    r"E'a''b\'c'",           # a doubled quote does not close it either
    r"'x' LIKE'\'",          # the `E` of `LIKE` is not that of `E'…'`
    "$$it's$$",
    "$tag$here $$ it's$tag$",
    "$A$here $a$ it's$A$",   # the tag is case sensitive
    "1 /* it's */",
    "1 -- it's\n",
    "1 -- it's\r",           # a carriage return ends a comment too
    '\'x\' AS "it\'s"',      # a quote inside an identifier
    '\'x\' AS "a--b"',
])
def test_a_string_does_not_hide_the_relations_that_follow_it(note):
    sql = (f"SELECT {note}, (SELECT sum(aid_equivalent) FROM grants)"
           " + (SELECT sum(own_amount) FROM v_award) AS total, 'end' AS f")
    assert by_names(sql) == BOTH


@pytest.mark.parametrize("literal", [r"E'it\'s grants'", "$$grants$$", "$t$grants$t$"])
def test_what_a_string_says_is_not_a_relation(literal):
    assert by_names(f"SELECT {literal} AS t FROM v_award") == {CONTRACTS}


def test_a_dollar_inside_a_name_does_not_open_a_string():
    sql = ("SELECT 1 AS a$b$, (SELECT sum(aid_equivalent) FROM grants) AS c$b$"
           " FROM v_award")
    assert by_names(sql) == BOTH
