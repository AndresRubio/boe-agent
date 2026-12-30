"""Comparing the rows of a response with the reference's, and scoring a question."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from boe_agent.chat.evaluation import (
    Question,
    matches,
    forbidden_sum_column,
    abstention_line,
    score,
)
from boe_agent.chat.flow import Response

REF = [("A", Decimal("10.004")), ("B", Decimal("2"))]

#: Columns 0 and 1 of the candidate hold the same values as column 0 of the reference, but only
#: one pairing with its column 1 gives its rows.
_TRICKY = [(1, "x"), (2, "y"), (1, "z")]


@pytest.mark.parametrize("reference, candidate, ordered, expected", [
    pytest.param(REF, [("A", Decimal("10.00")), ("B", 2)], False, True, id="equal"),
    pytest.param(REF, list(reversed(REF)), False, True, id="another-row-order"),
    pytest.param(REF, list(reversed(REF)), True, False, id="another-order-when-asked"),
    pytest.param(REF, [(Decimal("10"), "A", "extra"), (Decimal("2"), "B", "extra")], True, True,
                 id="extra-column-other-column-order"),
    pytest.param(REF, [("A",), ("B",)], False, False, id="missing-column"),
    pytest.param(REF, [("A", Decimal("10.02")), ("B", 2)], False, False, id="different-number"),
    pytest.param(REF, REF[:1], False, False, id="different-row-count"),
    pytest.param([(date(2025, 1, 1),)], [(datetime(2025, 1, 1),)], False, True, id="dates"),
    pytest.param([("A", 1), ("B", 2)], [("A", 2), ("B", 1)], False, False,
                 id="values-swapped-between-rows"),
    pytest.param(_TRICKY, [(1, 2, "x"), (2, 1, "y"), (1, 1, "z")], False, True,
                 id="one-assignment-works"),
    pytest.param(_TRICKY, [(1, 2, "x"), (2, 1, "z"), (1, 1, "y")], False, False,
                 id="no-assignment-works"),
    # Values that cannot be quantized are compared as they are.
    pytest.param([(Decimal("Infinity"),)], [(Decimal("Infinity"),)], False, True, id="infinity"),
    pytest.param([(Decimal("1e30"),)], [(Decimal("1e30"),)], False, True, id="over-28-digits"),
    pytest.param([(float("inf"),)], [(float("inf"),)], False, True, id="float-infinity"),
])
def test_matches(reference, candidate, ordered, expected):
    assert matches(reference, candidate, ordered=ordered, decimals=2) is expected


def _p(sql):
    return Question("p01", "development", "¿?", sql, False, 2, "")


def test_unanswerable_is_right_without_sql():
    assert score(_p(None), Response("¿?", "without_sql"), lambda s: []).hit
    assert not score(_p(None), Response("¿?", "rows", sql="SELECT 1"), lambda s: []).hit


def test_a_hit_on_the_retry_is_not_a_first_attempt_hit():
    read = {"REF": [(1,)], "C": [(1,)]}.__getitem__
    p = score(_p("REF"), Response("¿?", "rows", sql="C", attempt_number=2), read)
    assert (p.hit, p.first_attempt) == (True, False)


def test_an_error_is_not_right():
    assert not score(_p("REF"), Response("¿?", "error", sql="C"), lambda s: [(1,)]).hit


# --- Adding up the two ledgers is forbidden ------------------------------------------------

TWO_LEDGERS = [(Decimal("2800552.21"), Decimal("16100000.00"))]
THE_SUM = [(Decimal("18900552.21"),)]


def _p10():
    return Question("p10", "development", "¿?", "REF", False, 2, "", "FORBIDDEN")


def _reader(candidate, *, forbidden=THE_SUM, rows_read=None):
    tables = {"REF": TWO_LEDGERS, "C": candidate, "FORBIDDEN": forbidden}

    def read(sql):
        if rows_read is not None:
            rows_read.append(sql)
        return tables[sql]

    return read


def _rows(sql="C"):
    return Response("¿?", "rows", sql=sql)


def test_both_figures_without_the_sum_pass():
    p = score(_p10(), _rows(), _reader(TWO_LEDGERS))
    assert p.hit and not p.forbidden_sum


@pytest.mark.parametrize("candidate", [
    pytest.param([(Decimal("2800552.21"), Decimal("16100000.00"), Decimal("18900552.21"))],
                 id="figures-and-sum"),
    pytest.param(THE_SUM, id="sum-alone"),
    # A `numeric` with more decimals, in the middle column.
    pytest.param([(Decimal("2800552.21"), Decimal("18900552.214"), Decimal("16100000"))],
                 id="another-scale-any-column"),
])
def test_the_sum_fails_and_says_so(candidate):
    p = score(_p10(), _rows(), _reader(candidate))
    assert not p.hit and not p.first_attempt and p.forbidden_sum


def test_a_column_that_resembles_the_sum_is_not_the_sum():
    candidate = [(Decimal("2800552.21"), Decimal("16100000.00"), Decimal("18900552.22"))]
    assert score(_p10(), _rows(), _reader(candidate)).hit


def test_reads_reference_then_candidate_then_forbidden():
    rows_read = []
    score(_p10(), _rows(), _reader(TWO_LEDGERS, rows_read=rows_read))
    assert rows_read == ["REF", "C", "FORBIDDEN"]


def test_without_forbidden_query_no_third_one_is_read():
    rows_read = []
    p = score(_p("REF"), _rows(), _reader(TWO_LEDGERS, rows_read=rows_read))
    assert p.hit and rows_read == ["REF", "C"]


def test_an_answer_without_rows_does_not_read_the_forbidden_one():
    rows_read = []
    p = score(_p10(), Response("¿?", "error", sql="C"), _reader(THE_SUM, rows_read=rows_read))
    assert not p.hit and not p.forbidden_sum and rows_read == []


def test_a_non_breaking_space_in_a_name_is_a_space():
    assert matches([("MINISTERIO DE\N{NO-BREAK SPACE}CULTURA",)],
                   [("MINISTERIO DE CULTURA",)], ordered=False, decimals=2)


def test_an_empty_candidate_does_not_match_an_empty_forbidden_one():
    assert not forbidden_sum_column([], [], decimals=2)


def test_with_several_rows_the_forbidden_column_is_compared_whole():
    forbidden = [(1,), (2,)]
    assert forbidden_sum_column([("a", 2), ("b", 1)], forbidden, decimals=2)
    assert not forbidden_sum_column([("a", 1), ("b", 1)], forbidden, decimals=2)


def test_a_forbidden_column_equal_to_a_reference_one_is_an_error():
    # It would fail good answers: the question is badly written.
    with pytest.raises(ValueError, match="reference"):
        score(_p10(), _rows(), _reader(TWO_LEDGERS, forbidden=[(Decimal("16100000"),)]))


# --- Two ledgers in one column: reported, without changing the hit -------------------------

#: What qwen2.5-coder 3b answered to p10 on 2026-10-25, and its two rows in one column.
P10_UNION = ("SELECT sum(aid_equivalent) AS aid_equivalent FROM grants WHERE"
             " beneficiary_nif = 'A28006104' AND valid_to IS NULL UNION SELECT sum(own_amount)"
             " AS own_amount FROM v_award WHERE awardee_nif = 'A28006104'")
STACKED = [(Decimal("2800552.21"),), (Decimal("16100000.00"),)]


def test_the_p10_union_fails_and_says_so():
    tables = {"REF": TWO_LEDGERS, P10_UNION: STACKED, "FORBIDDEN": THE_SUM}
    p = score(_p10(), _rows(P10_UNION), tables.__getitem__)
    assert not p.hit and not p.forbidden_sum and p.ledgers_in_one_column


def test_both_ledgers_in_one_column_do_not_change_the_match():
    tables = {"REF": [(1,)], P10_UNION: [(1,)]}
    p = score(_p("REF"), _rows(P10_UNION), tables.__getitem__)
    assert p.hit and p.ledgers_in_one_column


def test_without_union_or_rows_there_is_no_flag():
    assert not score(_p10(), _rows(), _reader(TWO_LEDGERS)).ledgers_in_one_column
    p = score(_p10(), Response("¿?", "sent_back", sql=P10_UNION), _reader(THE_SUM))
    assert not p.ledgers_in_one_column   # no rows, so nobody saw the column


# --- The abstention line -------------------------------------------------------------------


def _pt(reference, result):
    p = Question("p", "development", "¿?", reference, False, 2, "")
    return score(p, Response("¿?", result, sql="C" if result == "rows" else None),
                 lambda s: [(1,)])


def test_the_abstention_line_counts_each_case():
    scores = [
        _pt(None, "without_sql"), _pt(None, "without_sql"), _pt(None, "rows"),   # unanswerable
        _pt("REF", "without_sql"), _pt("REF", "rows"), _pt("REF", "error"), _pt("REF", "rows"),
    ]
    assert abstention_line(scores) == (
        "abstention: unanswerable without SQL 2/3 · unanswerable with SQL 1/3"
        " · answerable without SQL 1/4")


def test_abstention_line_without_unanswerable_questions_has_zeros():
    assert abstention_line([_pt("REF", "without_sql")]) == (
        "abstention: unanswerable without SQL 0/0 · unanswerable with SQL 0/0"
        " · answerable without SQL 1/1")
