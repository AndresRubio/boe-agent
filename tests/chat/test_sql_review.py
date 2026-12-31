"""The review of the model's SQL before it runs.

The queries named by question id are what the model wrote in real runs; the ones on `v_award` and
`grants` are older than the relations the prompt shows today."""

import pytest

from boe_agent.chat import evaluation, instructions, sql_review
from boe_agent.chat.sql_review import review

P12 = ("SELECT count(id) AS grants, sum(aid_equivalent) AS aid_equivalent FROM grants"
       " WHERE valid_to IS NULL AND beneficiary_nif = 'X' GROUP BY 1")
I10 = ("SELECT count(DISTINCT a.document_id) AS anuncios_publicados, sum(a.own_amount) AS"
       " total_dinero_adjudicado FROM v_award a JOIN v_published_notice ap USING"
       " (document_id) WHERE ap.day >= DATE '2025-05-01' AND ap.day < DATE '2025-06-01'"
       " GROUP BY 1")
I01 = ("SELECT '2025-02' AS month, count(DISTINCT id) AS grants, sum(aid_equivalent) AS"
       " aid_equivalent FROM grants WHERE valid_to IS NULL AND level1 = 'COMUNIDAD AUTONOMA'"
       " GROUP BY 1")
P20 = ("SELECT count(*) AS grants, sum(aid_equivalent) AS aid_equivalent FROM current_grants"
       " WHERE administration = 'Diputación Provincial de Barcelona'")
I07 = ("SELECT count(DISTINCT a.document_id) AS lotes_adjudicados, sum(a.lot_amount) FILTER"
       " (WHERE a.represents_lot) AS total_dinero_lotes FROM v_award a JOIN"
       " v_published_notice ap ON a.document_id = ap.document_id WHERE a.awardee LIKE"
       " '%ADIF%' GROUP BY 1")


def _clean(sql, **context):
    r = review(sql, **context)
    return (r.sql, r.triggered, r.problems) == (sql, (), ())


# --- GROUP BY by position over an aggregate ------------------------------------------

@pytest.mark.parametrize("entry, output", (
    (P12, P12.removesuffix(" GROUP BY 1")),
    (I10, I10.removesuffix(" GROUP BY 1")),
    ("SELECT count(*) AS n, sum(x) AS s FROM t group by 1, 2", "SELECT count(*) AS n, sum(x) AS s FROM t"),
    ("SELECT count(*) AS n FROM t GROUP BY 1 ORDER BY 1 DESC LIMIT 1",
     "SELECT count(*) AS n FROM t ORDER BY 1 DESC LIMIT 1"),
    ("SELECT round(sum(x) / count(*), 2) AS media FROM t GROUP BY 1 HAVING count(*) > 0",
     "SELECT round(sum(x) / count(*), 2) AS media FROM t HAVING count(*) > 0"),
    ("WITH a AS (SELECT count(*) AS n FROM t GROUP BY 1) SELECT n FROM a",
     "WITH a AS (SELECT count(*) AS n FROM t) SELECT n FROM a"),
))
def test_an_aggregate_only_group_by_is_removed(entry, output):
    r = review(entry)
    assert (r.sql, r.triggered, r.problems) == (output, (sql_review.REMOVED,), ())


def test_i07_removes_the_group_by_and_also_returns_the_name():
    r = review(I07)
    assert r.sql == I07.removesuffix(" GROUP BY 1")
    assert r.triggered == (sql_review.REMOVED, sql_review.NAME)


@pytest.mark.parametrize("sql", (
    I01,                                                          # the 1 is a constant
    "SELECT d.day AS day, count(*) AS n FROM t d GROUP BY 1 ORDER BY 2 DESC LIMIT 1",  # p06
    "SELECT count(*) AS n FROM t GROUP BY level1",                # by name, not position
    "SELECT (SELECT count(*) FROM t) AS n FROM u GROUP BY 1",    # a scalar subquery
    "SELECT count(*) OVER () AS n FROM t GROUP BY 1",            # a window: let Postgres say
    "SELECT count(*) AS n, 'sum()' AS t FROM x GROUP BY 2",       # a literal is no aggregate
    "SELECT count(*) AS n FROM t -- GROUP BY 1\n",               # inside a comment
    "SELECT level2, count(*) AS n FROM t GROUP BY 1",
    # A comma that does not split the SELECT list: counted as one, the 3 would land on count(*)
    # and a query Postgres accepts would go back to the model.
    "SELECT ARRAY[1, 2] AS a, count(*) AS n, level1 FROM t GROUP BY 1, 3",
    "SELECT $$a, b$$ AS a, count(*) AS n, level1 FROM t GROUP BY 1, 3",
    "SELECT E'a\\', b' AS a, count(*) AS n, level1 FROM t GROUP BY 1, 3",
))
def test_what_the_group_by_check_lets_through(sql):
    assert _clean(sql)


@pytest.mark.parametrize("sql, number", (
    ("SELECT level2, count(*) AS n FROM t GROUP BY 1, 2", 2),
    ("SELECT sum(x) AS s FROM t GROUP BY 1, level2", 1),         # not all are positions
))
def test_an_unremovable_group_by_over_an_aggregate_is_returned(sql, number):
    r = review(sql)
    assert (r.sql, r.triggered) == (sql, (sql_review.GROUPS_AGGREGATE,))
    (problem,) = r.problems
    assert f"GROUP BY {number}" in problem and "aggregate" in problem


# --- A name compared as is -----------------------------------------------------------

@pytest.mark.parametrize("sql, column_name, shape", (
    (P20, "administration", "grantors"),
    ("SELECT 1 FROM current_grants g WHERE g.beneficiary LIKE '%Universidad de Granada%'",
     "beneficiary", "beneficiary"),
    ("SELECT 1 FROM contract_awards a WHERE a.awardee LIKE '%Indra Sistemas, S.A.%'",
     "awardee", "awardee"),
    ("SELECT 1 FROM beneficiary_totals WHERE beneficiary = 'CRUZ ROJA'",
     "beneficiary", "beneficiary"),
    ("SELECT 1 FROM grantor_totals WHERE granting_body='AYUNTAMIENTO DE VIGO'",
     "granting_body", "grantors"),
    ("SELECT 1 FROM contract_lots WHERE buyer like '%Defensa%'", "buyer", "buyers"),
    ("SELECT 1 FROM current_grants WHERE lower(beneficiary) LIKE '%granada%'",
     "beneficiary", "beneficiary"),
    # `ministerio de defensa` finds nothing with `=`, and the empty total looks like no money.
    ("SELECT sum(lot_amount) FROM contract_lots WHERE department = 'ministerio de defensa'",
     "department", "department"),
    ("SELECT 1 FROM contract_lots WHERE department IN ('ministerio de defensa', 'x')",
     "department", "department"),
    # After an E'…' string with an escaped quote, what follows is SQL again.
    ("SELECT 1 FROM current_grants WHERE call_title ILIKE E'%d\\'hebron%' AND administration = 'x'",
     "administration", "grantors"),
))
def test_a_name_compared_verbatim_is_returned(sql, column_name, shape):
    r = review(sql)
    assert (r.sql, r.triggered) == (sql, (sql_review.NAME,))
    (problem,) = r.problems
    assert column_name in problem and instructions.HOW_TO_SEARCH[shape] in problem


def test_two_names_of_the_same_column_give_one_problem():
    r = review("SELECT 1 FROM current_grants WHERE beneficiary LIKE '%a%' OR beneficiary = 'b'")
    assert len(r.problems) == 1


def test_columns_of_the_same_shape_give_one_problem():
    # Two columns each repeating the form would push another problem past MAX_ERROR_LENGTH.
    r = review("SELECT 1 FROM current_grants WHERE administration = 'x' AND granting_body LIKE 'y'")
    (problem,) = r.problems
    assert problem.startswith("administration and granting_body are compared as is with = and LIKE")
    assert problem.count(instructions.HOW_TO_SEARCH["grantors"]) == 1


@pytest.mark.parametrize("sql", (
    *(f"SELECT 1 FROM t WHERE {form}" for form in instructions.HOW_TO_SEARCH.values()),
    "SELECT sum(own_amount) FROM contract_awards WHERE awardee ILIKE '%acciona%'",
    "SELECT 1 FROM current_grants WHERE administration_level = 'ESTADO'",      # closed list
    "SELECT 1 FROM contract_awards WHERE awardee_nif = 'A08435356'",           # not a name
    "SELECT 1 FROM current_grants c JOIN grantor_totals v ON v.administration = c.administration",
    "SELECT 1 FROM t WHERE administration <> 'x' AND granting_body >= 'y' AND buyer != 'z'",
    "SELECT 1 FROM current_grants WHERE beneficiary NOT LIKE '%x%'",
    "SELECT 'administration = ''a''' AS t",
    "SELECT 1 FROM t WHERE xadministration = 'a'",
    "SELECT $$ administration = 'x' $$ AS t",                                    # dollar quoted
    "SELECT $q$administration LIKE 'x'$q$ AS t",
    "SELECT E'l\\'hospitalet' AS t, 'administration = ' AS u",                   # escaped E'…'
))
def test_what_the_name_check_lets_through(sql):
    assert _clean(sql)


# --- Two ledgers in one column -------------------------------------------------------

#: What qwen2.5-coder 3b answered to p10: grant aid and contract amounts under one header.
P10_UNION = ("SELECT sum(aid_equivalent) AS aid_equivalent FROM grants WHERE"
             " beneficiary_nif = 'A28006104' AND valid_to IS NULL UNION SELECT sum(own_amount)"
             " AS own_amount FROM v_award WHERE awardee_nif = 'A28006104'")


@pytest.mark.parametrize("sql", (
    P10_UNION,
    P10_UNION.replace(" UNION ", " UNION ALL "),
    P10_UNION.replace(" UNION ", "\nunion\n"),
    # Adding up the union adds both ledgers into one figure.
    f"SELECT sum(aid_equivalent) AS total FROM ({P10_UNION}) t",
    # Through a CTE the text still names both tables.
    "WITH g AS (SELECT aid_equivalent AS e FROM grants WHERE valid_to IS NULL),"
    " k AS (SELECT own_amount AS e FROM v_award) SELECT e FROM g UNION ALL SELECT e FROM k",
    # The two columns of the view that crosses the ledgers, stacked into one.
    "SELECT grants_euros FROM v_metric_overlap WHERE nif = 'A28006104'"
    " UNION ALL SELECT contracts_euros FROM v_metric_overlap WHERE nif = 'A28006104'",
    "(SELECT sum(aid_equivalent) FROM v_grant_rollup) UNION (SELECT"
    " sum(lot_amount) FILTER (WHERE represents_lot) FROM v_award)",
))
def test_a_union_of_both_ledgers_is_returned(sql):
    r = review(sql)
    assert (r.sql, r.triggered) == (sql, (sql_review.LEDGERS_IN_ONE_COLUMN,))
    (problem,) = r.problems
    assert "UNION" in problem and "CROSS JOIN" in problem
    assert sql_review.joins_ledgers(sql)


@pytest.mark.parametrize("sql", (
    # The reference of p10: each ledger in its own column.
    "SELECT grants_euros, contracts_euros FROM v_metric_overlap WHERE nif = 'A28006104'",
    # A UNION inside one ledger.
    "SELECT sum(aid_equivalent) FROM grants WHERE level1 = 'ESTADO' AND valid_to IS NULL"
    " UNION ALL SELECT sum(aid_equivalent) FROM v_grant_rollup WHERE level1 = 'LOCAL'",
    "SELECT numerator FROM v_coverage WHERE ledger = 'contracts' AND figure = 'a' AND day_window IS NULL"
    " UNION ALL SELECT numerator FROM v_coverage WHERE ledger = 'contracts' AND figure = 'b'"
    " AND day_window IS NULL",
    # INTERSECT and EXCEPT give values of one side only: nothing is stacked.
    "SELECT beneficiary_nif FROM grants INTERSECT SELECT awardee_nif FROM v_award",
    "SELECT beneficiary_nif FROM grants EXCEPT SELECT awardee_nif FROM v_award",
    # Both ledgers without UNION, each in its column (the shape of i52).
    "SELECT g.e, c.i FROM (SELECT sum(aid_equivalent) AS e FROM grants) g CROSS JOIN"
    " (SELECT sum(own_amount) AS i FROM v_award) c",
    # The word in a literal, a comment or another name is no UNION.
    "SELECT 'union' AS x, aid_equivalent FROM grants, v_award",
    "SELECT aid_equivalent FROM grants -- union with v_award\n",
    "SELECT reunion_union FROM grants CROSS JOIN v_award",
))
def test_what_the_two_ledgers_in_one_column_check_lets_through(sql):
    assert _clean(sql)
    assert not sql_review.joins_ledgers(sql)


# --- Two ledgers added with + ----------------------------------------------------------

#: What gemma4 answered to p10, with each ledger in its subquery and the two added up.
P10_ADDED = ("SELECT (SELECT sum(aid_equivalent) FROM current_grants WHERE beneficiary_nif ="
             " 'A28006104') + (SELECT sum(own_amount) FROM contract_awards WHERE awardee_nif ="
             " 'A28006104') AS total")


@pytest.mark.parametrize("sql", (
    P10_ADDED,
    P10_ADDED.replace(") + (", ")+("),
    "SELECT grants_euros + contracts_euros AS total FROM v_metric_overlap",
    "WITH g AS (SELECT sum(aid_equivalent) AS e FROM current_grants),"
    " k AS (SELECT sum(lot_amount) AS e FROM contract_lots) SELECT g.e + k.e FROM g, k",
))
def test_a_sum_of_both_ledgers_is_returned(sql):
    r = review(sql)
    assert (r.sql, r.triggered) == (sql, (sql_review.LEDGERS_ADDED,))
    assert r.problems == (sql_review.LEDGERS_ADDED_MESSAGE,)
    assert sql_review.caveats(r) == r.problems     # the card has no other warning for it


@pytest.mark.parametrize("sql", (
    P10_ADDED.replace(") + (", "), ("),
    # A sum inside one ledger.
    "SELECT sum(own_amount) + sum(own_amount) FROM contract_awards",
    # A date moved, by a number or an interval, while both ledgers are read.
    "SELECT DATE '2025-02-01' + 7, (SELECT count(*) FROM current_grants),"
    " (SELECT count(*) FROM contract_lots)",
    "SELECT DATE '2025-02-01' + '7 days'::interval, (SELECT count(*) FROM current_grants),"
    " (SELECT count(*) FROM contract_lots)",
    "SELECT DATE '2025-02-01' + make_interval(days => 7), (SELECT count(*) FROM current_grants),"
    " (SELECT count(*) FROM contract_lots)",
    "SELECT DATE '2025-02-01' + INTERVAL '7 days', (SELECT count(*) FROM current_grants),"
    " (SELECT count(*) FROM contract_lots)",
    # The sign in a literal or a comment.
    "SELECT 'a+b', g.grants, c.contracts FROM grantor_totals g, buyer_totals c -- g + c\n",
))
def test_what_the_two_ledgers_added_check_lets_through(sql):
    assert _clean(sql)


# --- The money of a lot repeated by a join ----------------------------------------------

@pytest.mark.parametrize("sql", (
    "SELECT sum(l.lot_amount) FROM contract_lots l JOIN contract_awards a"
    " ON l.notice_id = a.notice_id AND l.lot = a.lot",
    "SELECT a.awardee_nif, avg(T1.lot_amount) FILTER (WHERE T1.lot_amount > 0) FROM contract_awards a"
    " JOIN contract_lots AS T1 USING (notice_id, lot) GROUP BY a.awardee_nif",
    "SELECT round(sum(coalesce(l.lot_amount, 0)), 2) FROM contract_lots l,"
    " (SELECT notice_id, lot FROM contract_awards) a WHERE a.notice_id = l.notice_id",
    # Only the shared lots, which are the ones it repeats.
    "SELECT sum(l.lot_amount) FROM contract_lots l JOIN contract_awards a USING (notice_id, lot)"
    " WHERE a.lot_is_shared",
    # Inside a subquery, and with nothing wrong outside.
    "SELECT t.euros FROM (SELECT sum(lot_amount) AS euros FROM contract_lots JOIN contract_awards"
    " USING (notice_id, lot)) t",
    # The join one level down, in a subquery or a CTE.
    "SELECT avg(t.lot_amount) FROM (SELECT l.lot_amount FROM contract_lots l JOIN contract_awards a"
    " USING (notice_id, lot)) t",
    "WITH t AS (SELECT l.lot_amount FROM contract_lots l JOIN contract_awards a"
    " USING (notice_id, lot)) SELECT sum(lot_amount) FROM t",
    "WITH a AS (SELECT * FROM contract_awards), b AS (SELECT * FROM a)"
    " SELECT sum(lot_amount) FROM contract_lots JOIN b USING (notice_id, lot)",
    "SELECT sum(t.euros) FROM (SELECT l.lot_amount AS euros FROM contract_lots l"
    " JOIN contract_awards a USING (notice_id, lot)) t",
    "SELECT sum(t.euros) FROM (SELECT l.lot_amount euros FROM contract_lots l"
    " JOIN contract_awards a USING (notice_id, lot)) t",
    "WITH a (notice_id, lot) AS MATERIALIZED (SELECT notice_id, lot FROM contract_awards)"
    " SELECT sum(l.lot_amount) FROM contract_lots l JOIN a USING (notice_id, lot)",
    "SELECT sum(l.lot_amount) FROM contract_lots l CROSS JOIN LATERAL"
    " (SELECT a.awardee FROM contract_awards a WHERE a.notice_id = l.notice_id) w",
    # The mark of the lot filters another figure.
    "SELECT sum(lot_amount), count(*) FILTER (WHERE represents_lot) FROM v_award",
    # `v_award` repeats the money on each awardee by itself.
    "SELECT sum(lot_amount) FROM v_award",
    # Joined by the notice alone, a lot comes back once per award of its notice, so one awardee per
    # lot is not enough.
    *(f"SELECT sum(l.lot_amount) FROM contract_lots l JOIN contract_awards a"
      f" ON a.notice_id = l.notice_id WHERE {condition}"
      for condition in ("NOT a.lot_is_shared", "l.awardees = 1", "a.awardee_nif = 'A08435356'",
                        "NOT a.lot_is_shared AND l.lot = '1'")),
    "SELECT sum(l.lot_amount) FILTER (WHERE NOT a.lot_is_shared) FROM contract_lots l"
    " JOIN contract_awards a USING (notice_id)",
    "SELECT sum(l.lot_amount) FROM contract_lots l, contract_awards a"
    " WHERE a.notice_id = l.notice_id AND NOT a.lot_is_shared",
    # An OR lets the shared lots back in.
    "SELECT sum(l.lot_amount) FROM contract_lots l JOIN contract_awards a USING (notice_id, lot)"
    " WHERE l.awardees = 1 OR l.lot_amount > 50",
    "SELECT sum(l.lot_amount) FILTER (WHERE l.awardees = 1 OR l.lot_amount > 50)"
    " FROM contract_lots l JOIN contract_awards a USING (notice_id, lot)",
    "SELECT sum(l.lot_amount) FROM contract_lots l JOIN contract_awards a USING (notice_id, lot)"
    " WHERE l.awardees = 10",
    "SELECT sum(t.euros) FROM (SELECT l.lot_amount AS euros, a.awardee FROM contract_lots l"
    " JOIN contract_awards a USING (notice_id, lot)) t",
))
def test_the_money_of_a_lot_repeated_per_awardee_is_returned(sql):
    r = review(sql)
    assert (r.sql, r.triggered) == (sql, (sql_review.LOT_MONEY_REPEATED,))
    assert r.problems == (sql_review.LOT_MONEY_REPEATED_MESSAGE,)
    assert sql_review.caveats(r) == r.problems


@pytest.mark.parametrize("sql", (
    "SELECT sum(lot_amount) FROM contract_lots",
    # A filter does not repeat a lot, and each figure in its own subquery neither.
    "SELECT sum(lot_amount) FROM contract_lots WHERE (notice_id, lot) IN"
    " (SELECT notice_id, lot FROM contract_awards WHERE awardee ILIKE '%indra%')",
    "SELECT sum(lot_amount) FILTER (WHERE notice_id IN (SELECT notice_id FROM contract_awards"
    " WHERE lot_is_shared)) FROM contract_lots",
    "SELECT (SELECT sum(lot_amount) FROM contract_lots) AS lots,"
    " (SELECT sum(own_amount) FROM contract_awards) AS own",
    # The filter one level down.
    "SELECT avg(t.lot_amount) FROM (SELECT lot_amount FROM contract_lots WHERE (notice_id, lot) IN"
    " (SELECT notice_id, lot FROM contract_awards WHERE lot_is_shared)) t",
    "WITH won AS (SELECT notice_id, lot FROM contract_awards) SELECT sum(lot_amount)"
    " FROM contract_lots WHERE (notice_id, lot) IN (SELECT notice_id, lot FROM won)",
    # Joined to something with one row per lot, or one row in all.
    "SELECT sum(l.lot_amount) FROM contract_lots l JOIN (SELECT DISTINCT notice_id, lot"
    " FROM contract_awards) a USING (notice_id, lot)",
    "SELECT sum(l.lot_amount) FROM contract_lots l JOIN (SELECT notice_id, lot"
    " FROM contract_awards GROUP BY notice_id, lot) a USING (notice_id, lot)",
    "SELECT sum(l.lot_amount), max(a.n) FROM contract_lots l"
    " CROSS JOIN (SELECT count(*) AS n FROM contract_awards) a",
    # One lot with its awardees: nothing is added up.
    "SELECT l.lot_amount, a.awardee FROM contract_lots l JOIN contract_awards a"
    " USING (notice_id, lot) ORDER BY l.lot_amount DESC NULLS LAST LIMIT 1",
    "SELECT sum(a.own_amount), max(l.lot_amount) FROM contract_lots l JOIN contract_awards a"
    " USING (notice_id, lot)",
    "SELECT sum(lot_amount) FROM v_award WHERE represents_lot",
    "SELECT sum(lot_amount) FILTER (WHERE represents_lot) FROM v_award",
    "SELECT sum(t.lot_amount) FROM (SELECT * FROM v_award WHERE represents_lot) t",
    # The awards in a condition, and in the other branch of a UNION.
    "SELECT sum(l.lot_amount) FROM contract_lots l JOIN buyer_totals b ON b.buyer_nif = l.buyer_nif"
    " AND l.notice_id IN (SELECT notice_id FROM contract_awards)",
    "SELECT sum(lot_amount) FROM contract_lots"
    " WHERE lot = coalesce((SELECT lot FROM contract_awards LIMIT 1), '-')",
    "SELECT sum(own_amount) FROM contract_awards"
    " UNION ALL SELECT sum(lot_amount) FROM contract_lots",
    # An awardee is once in each lot.
    "SELECT sum(l.lot_amount) FROM contract_lots l JOIN contract_awards a USING (notice_id, lot)"
    " WHERE a.awardee_nif = 'A08435356'",
    # Nor a lot won alone.
    "SELECT sum(l.lot_amount) FROM contract_lots l JOIN contract_awards a USING (notice_id, lot)"
    " WHERE NOT a.lot_is_shared",
    "SELECT sum(l.lot_amount) FROM contract_lots l JOIN contract_awards a USING (notice_id, lot)"
    " WHERE l.awardees = 1",
    "SELECT sum(lot_amount) FROM contract_lots JOIN contract_awards USING (notice_id, lot)"
    " WHERE NOT lot_is_shared AND (buyer_nuts = 'ES300' OR buyer_nuts = 'ES511')",
    *(f"SELECT sum(l.lot_amount) FROM contract_lots l JOIN contract_awards a ON {join}"
      " WHERE NOT a.lot_is_shared"
      for join in ("a.notice_id = l.notice_id AND a.lot = l.lot",
                   "(a.notice_id, a.lot) = (l.notice_id, l.lot)",
                   "a.notice_id = l.notice_id AND coalesce(a.lot, '-') = l.lot")),
    "SELECT sum(l.lot_amount) FILTER (WHERE NOT a.lot_is_shared) FROM contract_lots l"
    " JOIN contract_awards a USING (notice_id, lot)",
    # `v_award` alone needs no join.
    "SELECT sum(lot_amount) FROM v_award WHERE awardee_nif = 'A08435356'",
    # The IS of a condition is no alias.
    "SELECT sum(CASE WHEN a.own_amount IS NULL THEN 0 ELSE 1 END) FROM contract_lots l"
    " JOIN contract_awards a USING (notice_id, lot) WHERE l.lot_amount IS NOT NULL",
    # The END of a CASE is no alias.
    "SELECT CASE WHEN l.awardees > 1 THEN l.lot_amount END, sum(CASE WHEN true THEN a.own_amount END)"
    " FROM contract_lots l JOIN contract_awards a USING (notice_id, lot) GROUP BY 1",
    "SELECT 'sum(lot_amount)' FROM contract_awards",
))
def test_what_the_repeated_lot_money_check_lets_through(sql):
    assert _clean(sql)


# --- Together ----------------------------------------------------------------------------

def test_two_problems_fit_together_in_the_retry_message():
    # The retry cuts at MAX_ERROR_LENGTH: a name of each form must arrive whole with another.
    for column_name in sql_review.NAME_COLUMNS:
        for sql in (P10_UNION, P10_ADDED + " FROM contract_awards WHERE true"):
            r = review(f"{sql} AND {column_name} = 'x'")
            assert len(r.problems) == 2
            assert len(sql_review.hint(r)) <= instructions.MAX_ERROR_LENGTH, column_name


def test_the_lot_money_message_arrives_whole_with_two_names():
    sql = ("SELECT sum(l.lot_amount) FROM contract_lots l JOIN contract_awards a USING (notice_id, lot)"
           " WHERE l.department = 'x' AND a.awardee = 'y'")
    text = instructions.retry("", sql_review.hint(review(sql)))[1].content
    assert sql_review.LOT_MONEY_REPEATED_MESSAGE in text


def test_no_reference_or_example_triggers_anything():
    # The review asks for what the prompt asks: an answer like the references passes whole.
    queries = [p.reference_sql for p in evaluation.load_questions() if p.reference_sql]
    queries += [e.sql for e in instructions.load_examples() if e.sql]
    assert len(queries) > 40
    assert [sql for sql in queries if not _clean(sql)] == []


# --- A value outside a closed list -----------------------------------------------------

#: The lists as `schema.closed_lists` reads them.
LISTS = {
    "administration_level": frozenset({"AUTONOMICA", "ESTADO", "LOCAL", "OTROS"}),
    "procedure": frozenset({"Abierto", "Negociado sin publicidad", "Negociado con publicidad",
                            "Restringido"}),
    "contract_type": frozenset({
        "Servicios", "Suministros", "Obras", "Mixto - Suministros", "Mixto - Servicios",
        "Mixto - Obras"}),
}

#: The mistakes of real runs, on today's columns.
WRONG_LEVEL = "SELECT count(*) AS calls FROM current_grants WHERE administration_level = 'MINISTERIO'"
WRONG_TYPE = ("SELECT count(DISTINCT notice_id) AS n FROM contract_lots WHERE contract_type ="
              " 'Negociado sin publicidad'")


@pytest.mark.parametrize("sql, column_name, value", (
    (WRONG_LEVEL, "administration_level", "MINISTERIO"),
    (WRONG_TYPE, "contract_type", "Negociado sin publicidad"),
    ("SELECT 1 FROM current_grants r WHERE r.administration_level = 'Estado'",
     "administration_level", "Estado"),
    ("SELECT 1 FROM contract_lots WHERE procedure IN ('Abierto', 'Directo')",
     "procedure", "Directo"),
))
def test_a_value_not_in_the_list_is_returned(sql, column_name, value):
    r = review(sql, lists=LISTS)
    assert (r.sql, r.triggered) == (sql, (sql_review.VALUE_NOT_IN_LIST,))
    (problem,) = r.problems
    assert problem.startswith(f"{column_name} cannot be '{value}'")
    assert all(v in problem for v in LISTS[column_name])


def test_the_message_gives_the_values_of_the_list():
    (problem,) = review(WRONG_LEVEL, lists=LISTS).problems
    assert problem == ("administration_level cannot be 'MINISTERIO': it is AUTONOMICA, ESTADO,"
                       " LOCAL or OTROS")


def test_two_bad_values_of_one_column_go_in_one_message():
    sql = ("SELECT 1 FROM current_grants WHERE administration_level = 'MINISTERIO'"
           " OR administration_level IN ('AUTONOMA', 'LOCAL')")
    (problem,) = review(sql, lists=LISTS).problems
    assert problem.startswith("administration_level cannot be 'MINISTERIO' or 'AUTONOMA':")


def test_a_doubled_quote_in_the_literal_is_read_whole():
    sql = "SELECT 1 FROM current_grants WHERE administration_level = 'O''HARA'"
    (problem,) = review(sql, lists=LISTS).problems
    assert "'O'HARA'" in problem


@pytest.mark.parametrize("sql", (
    WRONG_LEVEL, WRONG_TYPE,                                                   # without lists, no check
    "SELECT 1 FROM current_grants WHERE administration_level = 'ESTADO'",
    "SELECT 1 FROM contract_lots WHERE contract_type IN ('Obras', 'Mixto - Obras')",
    # Wrapped: let Postgres say.
    "SELECT 1 FROM current_grants WHERE lower(administration_level) = 'estado'",
    "SELECT 1 FROM current_grants WHERE administration_level ILIKE '%estado%'",
    "SELECT 1 FROM current_grants WHERE administration_level <> 'MINISTERIO'",
    "SELECT 1 FROM grantors WHERE administration_level_raw = 'MINISTERIO'",      # another column
    "SELECT administration_level, count(*) FROM current_grants GROUP BY administration_level",
    # A literal on the left is not read.
    "SELECT 1 FROM current_grants WHERE 'MINISTERIO' = administration_level",
    "SELECT 1 FROM current_grants WHERE call_title = 'administration_level = ''MINISTERIO'''",
))
def test_what_the_closed_list_check_lets_through(sql):
    assert _clean(sql, lists=None if sql in (WRONG_LEVEL, WRONG_TYPE) else LISTS)


# --- A NIF the question does not give ----------------------------------------------------

#: i41 in unseen4: the NIF of the third prompt example, copied to another question.
I41_NIF = ("SELECT count(DISTINCT lot) AS lotes_adjudicados FROM v_award WHERE"
           " awardee_nif = 'A08435356'")
I41_QUESTION = "¿Cuántos lotes ganó la UTE Lote 2 Norte en febrero?"


def test_a_nif_the_question_does_not_give_is_returned():
    r = review(I41_NIF, question=I41_QUESTION)
    assert (r.sql, r.triggered) == (I41_NIF, (sql_review.NIF_NOT_ASKED,))
    (problem,) = r.problems
    assert problem == ("the SQL uses the NIF A08435356 and the question does not give it: remove"
                       " that NIF and search by the name the question gives")


def test_two_foreign_nifs_go_in_one_message():
    sql = "SELECT 1 FROM entities WHERE key = 'nif:A08435356' OR nif = 'Q2866001G'"
    (problem,) = review(sql, question="¿y Cruz Roja?").problems
    assert problem.startswith(
        "the SQL uses the NIFs A08435356 and Q2866001G and the question does not give them")


@pytest.mark.parametrize("sql, question", (
    (I41_NIF, ""),                                              # without a question, no check
    (I41_NIF, "¿Cuántos lotes ganó A08435356?"),
    (I41_NIF, "¿Cuántos lotes ganó a08435356?"),
    (I41_NIF, "¿Cuántos lotes ganó el NIF A-08435356?"),
    (I41_NIF.replace("'A08435356'", "'nif:A08435356'"), "¿y A08435356?"),
    (I41_NIF.replace("'A08435356'", "'2025-01-01'"), I41_QUESTION),    # not a NIF
    (I41_NIF.replace("'A08435356'", "'BOE-B-2025-9001'"), I41_QUESTION),
    (I41_NIF.replace("'A08435356'", "'%A08435356%'"), "¿y A08435356?"),
    ("SELECT 1 FROM entities WHERE preferred_name ILIKE '%A08435356 S.A.%'", "¿y A08435356 S.A.?"),
))
def test_what_the_nif_check_lets_through(sql, question):
    assert _clean(sql, question=question)


def test_the_caveats_are_the_problems_minus_the_union():
    r = review(f"{P10_UNION} AND administration_level = 'MINISTERIO'", lists=LISTS)
    assert r.triggered == (sql_review.VALUE_NOT_IN_LIST, sql_review.LEDGERS_IN_ONE_COLUMN)
    assert sql_review.caveats(r) == (r.problems[0],)
    assert sql_review.caveats(review("SELECT 1")) == ()


def test_no_reference_or_example_triggers_the_lists():
    pairs = [(p.question, p.reference_sql) for p in evaluation.load_questions() if p.reference_sql]
    pairs += [(e.question, e.sql) for e in instructions.load_examples() if e.sql]
    assert len(pairs) > 40
    assert [sql for question, sql in pairs
            if sql_review.VALUE_NOT_IN_LIST in review(sql, lists=LISTS).triggered] == []


def test_the_references_that_search_a_nif_their_question_does_not_give():
    """Their authors had the database open and wrote the NIF they had found. The model has nowhere
    to look it up, so a NIF the question does not give is what the check sends back. No prompt
    example does it."""
    with_nif = [p.id for p in evaluation.load_questions() if p.reference_sql
                and sql_review.NIF_NOT_ASKED in review(p.reference_sql, question=p.question).triggered]
    assert with_nif == ["i26", "i39", "i41", "i62", "i69", "i81", "i82",
                        "i115", "i120", "i123", "i126", "i127"]
    assert [e.sql for e in instructions.load_examples() if e.sql
            and review(e.sql, question=e.question).triggered] == []


# --- Edges ---------------------------------------------------------------------------

def test_a_ledger_without_rows_has_no_list_and_does_not_raise():
    # `closed_lists` gives an empty set for a ledger that is not loaded.
    assert _clean(WRONG_TYPE, lists={"contract_type": frozenset()})


def test_list_and_nif_go_before_the_name_and_arrive_whole():
    # `instructions.retry` cuts the hint at the end: with the three problems at once, what is
    # cut is the message about the name, the longest.
    sql = ("SELECT sum(own_amount) FROM contract_awards WHERE awardee = 'Cruz Roja'"
           " AND awardee_nif = 'A08435356' AND contract_type = 'Abierto' AND granting_body = 'x'")
    r = review(sql, question="¿cuánto ganó Cruz Roja?", lists=LISTS)
    assert r.triggered == (sql_review.VALUE_NOT_IN_LIST, sql_review.NIF_NOT_ASKED, sql_review.NAME)
    hint = sql_review.hint(r)
    assert len(hint) > instructions.MAX_ERROR_LENGTH
    cut_off = hint[:instructions.MAX_ERROR_LENGTH]
    assert r.problems[0] in cut_off and r.problems[1] in cut_off
