"""The review of the model's SQL before it runs.

The queries of the cases are what the model wrote in real runs, named by question id."""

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
P11 = ("WITH anuncios_febrero AS (SELECT document_id FROM v_published_notice WHERE day >="
       " DATE '2025-02-01' AND day < DATE '2025-03-01') SELECT sum(a.lot_amount) FROM"
       " v_award a JOIN anuncios_febrero af ON a.document_id = af.document_id")
I14 = ("SELECT COUNT(DISTINCT lot) AS lotes_adjudicados, SUM(lot_amount) AS"
       " total_dinero_adjudicado FROM v_award WHERE lot_amount > 10000000 GROUP BY lot"
       " ORDER BY total_dinero_adjudicado DESC")
P20 = ("SELECT count(t1.id) AS grants, sum(t1.aid_equivalent) AS aid_equivalent FROM"
       " grants AS t1 JOIN v_grant_rollup AS t2 ON t1.id = t2.id WHERE t2.level2 ="
       " 'Diputación Provincial de Barcelona' AND t1.valid_to IS NULL")
P28 = ("SELECT count(t1.id) AS current_grants, max(t1.aid_equivalent) AS"
       " mayor_ayuda_equivalente FROM grants AS t1 JOIN entities AS t2 ON t1.beneficiary_nif ="
       " t2.nif WHERE t1.valid_to IS NULL AND t2.preferred_name LIKE '%Universidad de Granada%'")
I07 = ("SELECT count(DISTINCT a.document_id) AS lotes_adjudicados, sum(a.lot_amount) FILTER"
       " (WHERE a.represents_lot) AS total_dinero_lotes FROM v_award a JOIN"
       " v_published_notice ap ON a.document_id = ap.document_id WHERE a.awardee_raw LIKE"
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


# --- sum(lot_amount) without represents_lot ------------------------------------------

@pytest.mark.parametrize("sql", (
    P11, I14,
    "SELECT sum(lot_amount) FROM v_award WHERE unkeyed_lot = FALSE",   # p21
    "SELECT sum(DISTINCT a.lot_amount) AS s FROM v_award a",
))
def test_a_lot_sum_without_the_filter_is_returned(sql):
    r = review(sql)
    assert (r.sql, r.triggered) == (sql, (sql_review.LOT,))
    (problem,) = r.problems
    assert "represents_lot" in problem and instructions.LOTS_SUM in problem


@pytest.mark.parametrize("sql", (
    "SELECT sum(lot_amount) FILTER (WHERE represents_lot) AS euros FROM v_award",
    "SELECT sum(lot_amount) AS euros FROM v_award WHERE represents_lot",
    "SELECT sum(own_amount) AS euros FROM v_award",
    "SELECT 'sum(lot_amount)' AS text",
))
def test_what_the_lot_sum_check_lets_through(sql):
    assert _clean(sql)


# --- A name compared as is -----------------------------------------------------------

@pytest.mark.parametrize("sql, column_name, shape", (
    (P20, "level2", "grantors"),
    (P28, "preferred_name", "beneficiary"),
    ("SELECT 1 FROM v_award a WHERE a.awardee_raw LIKE '%Indra Sistemas, S.A.%'",
     "awardee_raw", "awardee"),                                       # i19
    ("SELECT 1 FROM v_grant_rollup WHERE beneficiary_raw = 'CRUZ ROJA'",
     "beneficiary_raw", "beneficiary"),
    ("SELECT 1 FROM entity_names WHERE name_raw like '%once%'", "name_raw", "beneficiary"),
    ("SELECT 1 FROM grantors WHERE level3='AYUNTAMIENTO DE VIGO'", "level3", "grantors"),
    ("SELECT 1 FROM grantor_spellings WHERE level2_raw = 'x'", "level2_raw", "grantors"),
    ("SELECT 1 FROM v_award WHERE buyer_raw LIKE '%Defensa%'", "buyer_raw", "buyers"),
    ("SELECT 1 FROM buyer_spellings WHERE department_raw = 'x'", "department_raw", "buyers"),
    ("SELECT 1 FROM entities WHERE lower(preferred_name) LIKE '%granada%'",
     "preferred_name", "beneficiary"),
    # After an E'…' string with an escaped quote, what follows is SQL again.
    ("SELECT 1 FROM grants WHERE description ILIKE E'%d\\'hebron%' AND level2 = 'x'",
     "level2", "grantors"),
))
def test_a_name_compared_verbatim_is_returned(sql, column_name, shape):
    r = review(sql)
    assert (r.sql, r.triggered) == (sql, (sql_review.NAME,))
    (problem,) = r.problems
    assert column_name in problem and instructions.HOW_TO_SEARCH[shape] in problem


def test_two_names_of_the_same_column_give_one_problem():
    r = review("SELECT 1 FROM entities WHERE preferred_name LIKE '%a%' OR preferred_name = 'b'")
    assert len(r.problems) == 1


@pytest.mark.parametrize("shape", ("beneficiary", "grantors", "buyers"))  # several columns
def test_columns_of_the_same_shape_give_one_problem(shape):
    # level2 and level3 each repeating the grantor form would push the message with a lot sum
    # past MAX_ERROR_LENGTH, and the retry would cut it.
    columns = [c for c, f in sql_review.NAME_COLUMNS.items() if f == shape]
    location = " AND ".join(f"{c} {'LIKE' if i % 2 else '='} 'x'" for i, c in enumerate(columns))
    r = review(f"SELECT sum(lot_amount) FROM t WHERE {location}")
    assert r.triggered == (sql_review.LOT, sql_review.NAME)
    (lot, name) = r.problems
    assert all(c in name for c in columns)
    assert name.count(instructions.HOW_TO_SEARCH[shape]) == 1
    assert len(sql_review.hint(r)) <= instructions.MAX_ERROR_LENGTH


@pytest.mark.parametrize("sql", (
    "SELECT 1 FROM v_award WHERE " + instructions.AWARDEE_PREDICATE,
    "SELECT sum(own_amount) FROM v_award WHERE awardee_raw ILIKE '%acciona%'",  # p23
    "SELECT 1 FROM grants WHERE level1 = 'ESTADO'",                           # closed list
    "SELECT 1 FROM grants c JOIN grantors v ON v.level2 = c.level2",       # a join
    "SELECT 1 FROM grants WHERE level2 <> 'x' AND level3 >= 'y' AND level2 != 'z'",
    "SELECT 1 FROM entities WHERE preferred_name NOT LIKE '%x%'",
    "SELECT 'level2 = ''a''' AS t",
    "SELECT 1 FROM t WHERE xlevel2 = 'a'",
    "SELECT $$ level2 = 'x' $$ AS t",                                            # dollar quoted
    "SELECT $q$level2 LIKE 'x'$q$ AS t",
    "SELECT E'l\\'hospitalet' AS t, 'level2 = ' AS u",                          # escaped E'…'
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


# --- Together ----------------------------------------------------------------------------

def test_several_problems_fit_together_in_the_retry_message():
    # The retry cuts at MAX_ERROR_LENGTH: a lot sum and a name of each form must arrive whole.
    for shape, column_name in (("grantors", "level2"), ("beneficiary", "preferred_name"),
                               ("buyers", "buyer_raw"), ("awardee", "awardee_raw")):
        r = review(f"SELECT sum(lot_amount) FROM t WHERE {column_name} = 'x'")
        assert len(r.problems) == 2
        assert len(sql_review.hint(r)) <= instructions.MAX_ERROR_LENGTH, shape
        # And the UNION of the two ledgers with a name of each form.
        r = review(f"{P10_UNION} AND {column_name} = 'x'")
        assert len(r.problems) == 2
        assert len(sql_review.hint(r)) <= instructions.MAX_ERROR_LENGTH, shape


def test_no_reference_or_example_triggers_anything():
    # The review asks for what the prompt asks: an answer like the references passes whole.
    queries = [p.reference_sql for p in evaluation.load_questions() if p.reference_sql]
    queries += [e.sql for e in instructions.load_examples() if e.sql]
    assert len(queries) > 40
    assert [sql for sql in queries if not _clean(sql)] == []


# --- A value outside a closed list -----------------------------------------------------

#: The lists as `schema.closed_lists` reads them; `grantors` stores `level1` in lower case.
LEVELS = frozenset({"AUTONOMICA", "ESTADO", "LOCAL", "OTROS"})
PROCEDURES = frozenset({"Abierto", "Negociado sin publicidad", "Negociado con publicidad",
                        "Restringido"})
LISTS = {
    "level1": {"grants": LEVELS, "v_grant_rollup": LEVELS,
               "grantors": frozenset(v.lower() for v in LEVELS)},
    "procedure_raw": {"v_award": PROCEDURES},
    "procedures_raw": {"v_metric_procedure": PROCEDURES},
    "contract_type_raw": {"v_award": frozenset({
        "Servicios", "Suministros", "Obras", "Mixto - Suministros", "Mixto - Servicios",
        "Mixto - Obras"})},
}

#: What the model wrote in real runs (i41, I01 above and one of unseen4).
I41 = "SELECT count(*) AS calls FROM v_grant_rollup WHERE level1 = 'MINISTERIO'"
I48 = ("SELECT count(DISTINCT document_id) AS n FROM v_award WHERE contract_type_raw ="
       " 'Negociado sin publicidad'")


@pytest.mark.parametrize("sql, column_name, value", (
    (I41, "level1", "MINISTERIO"),
    (I01, "level1", "COMUNIDAD AUTONOMA"),
    (I48, "contract_type_raw", "Negociado sin publicidad"),
    ("SELECT 1 FROM v_grant_rollup r WHERE r.level1 = 'Estado'", "level1", "Estado"),
    ("SELECT 1 FROM v_award WHERE procedure_raw IN ('Abierto', 'Directo')",
     "procedure_raw", "Directo"),
    ("SELECT 1 FROM v_metric_procedure WHERE procedures_raw = 'Menor'",
     "procedures_raw", "Menor"),
))
def test_a_value_not_in_the_list_is_returned(sql, column_name, value):
    r = review(sql, lists=LISTS)
    assert (r.sql, r.triggered) == (sql, (sql_review.VALUE_NOT_IN_LIST,))
    (problem,) = r.problems
    assert problem.startswith(f"{column_name} cannot be '{value}'")
    for relation, field_values in LISTS[column_name].items():
        assert relation in problem and all(v in problem for v in field_values)


def test_the_message_groups_relations_with_the_same_values():
    (problem,) = review(I41, lists=LISTS).problems
    assert problem == ("level1 cannot be 'MINISTERIO': in grants and v_grant_rollup,"
                       " AUTONOMICA, ESTADO, LOCAL or OTROS; in grantors, autonomica, estado,"
                       " local or otros")


def test_two_bad_values_of_one_column_go_in_one_message():
    sql = "SELECT 1 FROM grants WHERE level1 = 'MINISTERIO' OR level1 IN ('AUTONOMA', 'LOCAL')"
    (problem,) = review(sql, lists=LISTS).problems
    assert problem.startswith("level1 cannot be 'MINISTERIO' or 'AUTONOMA':")


def test_a_doubled_quote_in_the_literal_is_read_whole():
    (problem,) = review("SELECT 1 FROM grants WHERE level1 = 'O''HARA'", lists=LISTS).problems
    assert "'O'HARA'" in problem


@pytest.mark.parametrize("sql", (
    I41, I48,                                                   # without lists, no check
    "SELECT 1 FROM grants WHERE level1 = 'ESTADO'",
    "SELECT 1 FROM grantors WHERE level1 = 'estado'",        # valid in one relation
    "SELECT 1 FROM v_award WHERE contract_type_raw IN ('Obras', 'Mixto - Obras')",
    "SELECT 1 FROM grants WHERE lower(level1) = 'estado'",  # wrapped: let Postgres say
    "SELECT 1 FROM grants WHERE level1 ILIKE '%estado%'",
    "SELECT 1 FROM grants WHERE level1 <> 'MINISTERIO'",
    "SELECT 1 FROM grantors WHERE level1_raw = 'MINISTERIO'",  # another column
    "SELECT level1, count(*) FROM grants GROUP BY level1",
    "SELECT 1 FROM grants WHERE 'MINISTERIO' = level1",     # a literal on the left is not read
    "SELECT 1 FROM grants WHERE description = 'level1 = ''MINISTERIO'''",
))
def test_what_the_closed_list_check_lets_through(sql):
    assert _clean(sql, lists=None if sql in (I41, I48) else LISTS)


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
    r = review(f"{P10_UNION} AND level1 = 'MINISTERIO'", lists=LISTS)
    assert r.triggered == (sql_review.VALUE_NOT_IN_LIST, sql_review.LEDGERS_IN_ONE_COLUMN)
    assert sql_review.caveats(r) == (r.problems[0],)
    assert sql_review.caveats(review("SELECT 1")) == ()


def test_a_list_and_the_lot_sum_fit_together_in_the_retry():
    r = review("SELECT sum(lot_amount) FROM v_award WHERE contract_type_raw = 'Abierto'",
               lists=LISTS)
    assert len(r.problems) == 2
    assert len(sql_review.hint(r)) <= instructions.MAX_ERROR_LENGTH


def test_no_reference_or_example_triggers_the_lists():
    pairs = [(p.question, p.reference_sql) for p in evaluation.load_questions() if p.reference_sql]
    pairs += [(e.question, e.sql) for e in instructions.load_examples() if e.sql]
    assert len(pairs) > 40
    assert [sql for question, sql in pairs
            if sql_review.VALUE_NOT_IN_LIST in review(sql, lists=LISTS).triggered] == []


def test_three_references_search_a_nif_their_question_does_not_give():
    """A person wrote these with the database open: i26, i39 and i41 put the NIF they searched.
    The model has nowhere to look it up, so a NIF the question does not give is what the check
    sends back. No prompt example does it."""
    with_nif = [p.id for p in evaluation.load_questions() if p.reference_sql
                and sql_review.NIF_NOT_ASKED in review(p.reference_sql, question=p.question).triggered]
    assert with_nif == ["i26", "i39", "i41"]
    assert [e.sql for e in instructions.load_examples() if e.sql
            and review(e.sql, question=e.question).triggered] == []


# --- Edges ---------------------------------------------------------------------------

def test_a_relation_without_rows_has_no_list_and_does_not_raise():
    # A copy with a ledger not loaded: `closed_lists` gives empty sets.
    without_contracts = {"contract_type_raw": {"v_award": frozenset()}}
    assert _clean("SELECT 1 FROM v_award WHERE contract_type_raw = 'Obras'",
                  lists=without_contracts)
    halfway = {"level1": {"grants": frozenset(), "grantors": frozenset({"estado"})}}
    (problem,) = review("SELECT 1 FROM grants WHERE level1 = 'MINISTERIO'", lists=halfway).problems
    assert problem == "level1 cannot be 'MINISTERIO': in grantors, estado"


def test_list_and_nif_go_before_the_name_and_arrive_whole():
    # `instructions.retry` cuts the hint at the end: with the three problems at once, what is
    # cut is the message about the name, the longest.
    sql = ("SELECT sum(own_amount) FROM v_award WHERE awardee_raw = 'Cruz Roja'"
           " AND awardee_nif = 'A08435356' AND contract_type_raw = 'Abierto'")
    r = review(sql, question="¿cuánto ganó Cruz Roja?", lists=LISTS)
    assert r.triggered == (sql_review.VALUE_NOT_IN_LIST, sql_review.NIF_NOT_ASKED, sql_review.NAME)
    hint = sql_review.hint(r)
    assert len(hint) > instructions.MAX_ERROR_LENGTH
    cut_off = hint[:instructions.MAX_ERROR_LENGTH]
    assert r.problems[0] in cut_off and r.problems[1] in cut_off
