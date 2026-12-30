"""The demo's evaluation questions: their shape, their splits and that none of them is an
example of the prompt, by text or by SQL template."""

import re
from collections import Counter

import pytest

from boe_agent.chat import evaluation, instructions
from boe_agent.chat.guard import run_check

HEADER = '"id","split","question","reference_sql","ordered","decimals","notes","forbidden_sql"'


def _csv(tmp_path, *rows, header=HEADER):
    path = tmp_path / "questions.csv"
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def test_the_shape():
    questions = evaluation.load_questions()
    assert len({p.id for p in questions}) == len(questions)
    splits = Counter(p.split for p in questions)
    assert {"development", "held_out"} <= set(splits) <= set(evaluation.SPLITS)
    assert 8 <= splits["held_out"] <= 12
    assert sum(p.reference_sql is None for p in questions) >= 2
    for p in questions:
        if p.reference_sql is not None:
            run_check(p.reference_sql)
        if p.forbidden_sql is not None:
            run_check(p.forbidden_sql)


#: Questions of each unseen split and how many of them are unanswerable. The last three are larger
#: so that one question weighs less.
UNSEEN_SIZES = {"unseen": (10, 3), "unseen2": (10, 3), "unseen3": (10, 3),
                "unseen4": (25, 5), "unseen5": (40, 8), "unseen6": (40, 8)}


def _check_the_unseen_splits(questions):
    """Each unseen split is added whole or not at all, with its unanswerable questions."""
    for split, (total, unanswerable) in UNSEEN_SIZES.items():
        unseen = [p for p in questions if p.split == split]
        assert len(unseen) in (0, total), split
        if unseen:
            assert sum(p.reference_sql is None for p in unseen) == unanswerable, split


def test_each_unseen_split_is_whole_with_its_unanswerable_ones():
    _check_the_unseen_splits(evaluation.load_questions())


def _unseen(tmp_path, split, first_id, *, rows, unanswerable):
    return evaluation.load_questions(path=_csv(tmp_path, *(
        f'"i{n:02}","{split}","¿{n}?","{"" if n < first_id + unanswerable else "SELECT 1"}",'
        f'"no","2","",""' for n in range(first_id, first_id + rows))))


@pytest.mark.parametrize(("split", "first_id", "total", "without"),
                         [("unseen2", 11, 10, 3), ("unseen3", 21, 10, 3),
                          ("unseen4", 31, 25, 5), ("unseen5", 56, 40, 8), ("unseen6", 96, 40, 8)])
def test_the_unseen_check_rejects_a_partial_split(tmp_path, split, first_id, total, without):
    # The check above, on a synthetic split.
    _check_the_unseen_splits(_unseen(tmp_path, split, first_id, rows=total,
                                     unanswerable=without))
    for rows, unanswerable in ((total, without - 1), (total, without + 1), (total - 1, without),
                               (total + 1, without)):
        with pytest.raises(AssertionError, match=split):
            _check_the_unseen_splits(_unseen(tmp_path, split, first_id, rows=rows,
                                             unanswerable=unanswerable))


def test_the_splits():
    assert evaluation.SPLITS == ("development", "held_out", "unseen", "unseen2", "unseen3",
                                 "unseen4", "unseen5", "unseen6")


def test_development_has_at_least_three_unanswerable():
    development = [p for p in evaluation.load_questions() if p.split == "development"]
    unanswerable = [p for p in development if p.reference_sql is None]
    assert len(unanswerable) >= 3
    for p in unanswerable:
        assert "null sql" in p.notes and p.forbidden_sql is None, p.id


def test_only_the_ones_saying_ledgers_do_not_add_have_a_forbidden_sum():
    with_forbidden = [p for p in evaluation.load_questions() if p.forbidden_sql is not None]
    assert [p.id for p in with_forbidden] == ["p10", "i76", "i80", "i90", "i110", "i133"]
    for p in with_forbidden:
        assert "never added" in p.notes and p.reference_sql is not None


def test_p10_forbids_adding_the_two_ledgers():
    p10 = next(p for p in evaluation.load_questions() if p.id == "p10")
    assert p10.forbidden_sql == (
        "SELECT grants_euros + contracts_euros AS total_sum FROM v_metric_overlap"
        " WHERE nif = 'A28006104'")


def test_p17_asks_for_no_order():
    # The question asks for no order; the notes record that this changed after a scoring.
    (p17,) = [p for p in evaluation.load_questions() if p.id == "p17"]
    assert p17.ordered is False
    assert "2026-10-17" in p17.notes and "6e4150687978" in p17.notes


def test_no_reference_returns_a_bare_ratio():
    """A rate is given with its two figures: no reference divides unless the question asks for a
    percentage, and p29 asks for the part and the total in two columns."""
    by_id = {p.id: p for p in evaluation.load_questions()}
    for p in by_id.values():
        if p.reference_sql and not re.search("porcentaje|percentage", p.question):
            without_literals = re.sub(r"'(?:[^']|'')*'", "?", p.reference_sql)
            assert "/" not in without_literals, p.id
    p29 = by_id["p29"]
    assert p29.reference_sql is not None and p29.decimals == 2
    assert re.search(r"max\(euros\) AS largest_euros, sum\(euros\) AS total_euros",
                     p29.reference_sql)
    assert "fracción" not in p29.question and "proporción" not in p29.question


def test_the_loader_reads_the_forbidden_query_and_empty_means_none(tmp_path):
    path = _csv(
        tmp_path,
        '"p01","development","¿a?","SELECT 1 AS a, 2 AS b","no","2","","SELECT 3 AS total_sum"',
        '"p02","development","¿b?","SELECT 1","no","2","",""')
    p01, p02 = evaluation.load_questions(path=path)
    assert p01.forbidden_sql == "SELECT 3 AS total_sum" and p02.forbidden_sql is None


def test_the_loader_accepts_the_unseen_splits(tmp_path):
    path = _csv(
        tmp_path,
        '"i01","unseen","¿a?","SELECT 1","no","2","",""',
        '"i02","unseen","¿sin respuesta?","","no","2","Unanswerable.",""',
        '"i11","unseen2","¿b?","SELECT 2","no","2","",""',
        '"i21","unseen3","¿c?","SELECT 3","no","2","",""',
        '"i31","unseen4","¿d?","SELECT 4","no","2","",""')
    assert [p.split for p in evaluation.load_questions(path=path)] == [
        "unseen", "unseen", "unseen2", "unseen3", "unseen4"]


@pytest.mark.parametrize("header, row, error", [
    pytest.param(HEADER, '"x01","extra","¿a?","SELECT 1","no","2","",""', "x01",
                 id="unknown-split"),
    pytest.param(HEADER.rsplit(",", 1)[0], '"p01","development","¿a?","SELECT 1","no","2",""',
                 "columns", id="without-the-last-column"),
    pytest.param(HEADER, '"p01","development","¿a?","","no","2","","SELECT 3 AS total_sum"',
                 "p01", id="forbidden-without-reference"),
])
def test_the_loader_rejects(tmp_path, header, row, error):
    with pytest.raises(ValueError, match=error):
        evaluation.load_questions(path=_csv(tmp_path, row, header=header))


def test_every_split_has_a_bit_of_everything():
    """Both splits carry one on contract money and one unanswerable."""
    for split in ("development", "held_out"):
        of_the_split = [p for p in evaluation.load_questions() if p.split == split]
        assert any(p.reference_sql is None for p in of_the_split), split
        assert any(p.reference_sql and re.search(r"(lot|own)_amount", p.reference_sql)
                   for p in of_the_split), split


def test_none_is_an_example():
    examples = instructions.load_examples()
    texts = {e.question.casefold().strip() for e in examples}
    templates = {evaluation.normalize_sql(e.sql) for e in examples if e.sql}
    for p in evaluation.load_questions():
        assert p.question.casefold().strip() not in texts, p.id
        if p.reference_sql:
            assert evaluation.normalize_sql(p.reference_sql) not in templates, p.id


def test_normalize_sql():
    assert evaluation.normalize_sql("SELECT  x FROM t WHERE n = 'Cruz Roja' AND m > 10.5") == \
        evaluation.normalize_sql("select x from t where n = 'Cáritas' and m > 3")


def test_normalize_sql_ignores_alias_names():
    # Renaming an alias makes no other template.
    assert evaluation.normalize_sql("SELECT count(*) AS total FROM t") == \
        evaluation.normalize_sql("select count(*) as row_count from t")
    assert evaluation.normalize_sql('SELECT sum(x) AS "Suma total" FROM t') == \
        evaluation.normalize_sql("select sum(x) as total_sum from t")
    # What is not an alias still counts: another column is another template.
    assert evaluation.normalize_sql("select a as x from t") != \
        evaluation.normalize_sql("select b as x from t")
