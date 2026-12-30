"""The evaluator from end to end, with a fake translator and three questions."""

import json
import re

import pytest

from boe_agent.commands import evaluate_questions, web
from boe_agent.chat import schema, instructions
from boe_agent.chat.flow import Response
from boe_agent.chat.translator import ModelNotResponding, Translation
from tests.support.demo_database import apply_roles, role_dsn

pytestmark = pytest.mark.db

_REAL_SKIP = web.messages_to_skip  # the fixture replaces it with 0

HEADER = "id,split,question,reference_sql,ordered,decimals,notes,forbidden_sql"
CSV = f"""{HEADER}
"p01","development","¿cuántas concesiones?","SELECT count(*) FROM grants","no","2","",""
"p02","development","¿sueldo?","","no","2","",""
"p03","development","¿cuántos contratos?","SELECT count(*) FROM v_award","no","2","",""
"""

#: What the fake answers to each question: right, right, wrong. The warm-up one is that of
#: `commands.web`; what it answers does not matter.
ANSWERS = {
    web.WARMUP_QUESTION: "SELECT 1",
    "¿cuántas concesiones?": "SELECT count(*) AS n FROM grants",
    "¿sueldo?": None,
    "¿cuántos contratos?": "SELECT 42 AS n",
}


class Fake:
    name = "fake"

    def translate(self, messages, *, timeout):
        sql = ANSWERS[messages[-1].content]
        return Translation(sql, "x", json.dumps({"sql": sql}), 10)


@pytest.fixture
def environment(migrated_connection, container_dsn, tmp_path, monkeypatch):
    apply_roles(migrated_connection)
    path = tmp_path / "questions.csv"
    path.write_text(CSV, encoding="utf-8")
    monkeypatch.setattr(evaluate_questions, "QUESTIONS_PATH", path)
    monkeypatch.setattr(evaluate_questions, "_translator", lambda url, model, skip=0: Fake())
    monkeypatch.setattr(web, "messages_to_skip", lambda url, model, schema_text, ex: 0)
    monkeypatch.setattr(evaluate_questions, "_download", lambda url, model: ())
    monkeypatch.setenv("BOE_DEMO_CHAT_DSN",
                       role_dsn(container_dsn, migrated_connection.info.dbname, schema.CHAT_ROLE))


def test_the_output(environment, capsys):
    evaluate_questions._main(["fake"])
    output = capsys.readouterr().out
    assert re.search(r"^prompt fingerprint: [0-9a-f]{12}$", output, re.M)
    assert re.search(r"^load and warm-up: \d+\.\d s"
                     r" · the fixed prompt takes 10 of 8192 tokens$", output, re.M)
    assert "first attempt 2/3 · with retry 2/3" in output
    assert "p03: miss" in output
    # The abstention line is the last of the result, under the other two.
    lines = output.splitlines()
    i = next(i for i, line in enumerate(lines) if line.startswith("first attempt"))
    assert lines[i + 1].startswith("median latency")
    assert lines[i + 2] == ("abstention: unanswerable without SQL 1/1"
                            " · unanswerable with SQL 0/1 · answerable without SQL 0/2")
    assert "SELECT count(*) FROM v_award" in output and "SELECT 42 AS n" in output
    assert "model unloaded; /api/ps empty" in output


def test_the_real_translator_gets_the_demo_context_and_what_to_skip():
    assert evaluate_questions._translator("http://x", "m").num_ctx == web.NUM_CTX == 8192
    assert evaluate_questions._translator("http://x", "m").skip == 0
    assert evaluate_questions._translator("http://x", "m", 7).skip == 7


def test_a_model_with_the_baked_prompt_says_so_and_gets_the_prefix(environment, monkeypatch,
                                                                   capsys):
    received = []
    monkeypatch.setattr(web, "messages_to_skip", lambda url, model, e, ex: 13)
    monkeypatch.setattr(evaluate_questions, "_translator",
                        lambda url, model, skip=0: received.append(skip) or Fake())
    evaluate_questions._main(["fake"])
    assert received == [13]
    assert re.search(r"^model: fake · split: development · prompt in the model$",
                     capsys.readouterr().out, re.M)


def test_without_baking_the_model_line_says_nothing_else(environment, capsys):
    evaluate_questions._main(["fake"])
    assert re.search(r"^model: fake · split: development$", capsys.readouterr().out, re.M)


def test_skip_reads_api_show_and_compares(monkeypatch):
    examples = instructions.load_examples()
    prefix = instructions.messages("E", examples, "")[:-1]
    monkeypatch.setattr(web, "model_prompt",
                        lambda url, model: (prefix[0].content, tuple(prefix[1:])))
    assert web.messages_to_skip("http://x", "m", "E", examples) == len(prefix)
    monkeypatch.setattr(web, "model_prompt", lambda url, model: ("S", ()))
    assert web.messages_to_skip("http://x", "m", "E", examples) == 0


def test_another_baked_prompt_exits_two_without_loading_or_unloading_model(environment,
                                                                           monkeypatch, capsys):
    examples = instructions.load_examples()
    prefix = instructions.messages("E", examples, "")[:-1]
    monkeypatch.setattr(web, "messages_to_skip", _REAL_SKIP)  # only `/api/show` is fake
    monkeypatch.setattr(web, "model_prompt",
                        lambda url, model: ("another system", tuple(prefix[1:])))
    monkeypatch.setattr(evaluate_questions, "_translator",
                        lambda *a, **k: pytest.fail("should not be built"))
    monkeypatch.setattr(evaluate_questions, "_download",
                        lambda *a, **k: pytest.fail("nothing was loaded"))
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake"])
    capture = capsys.readouterr()
    assert exc.value.code == 2 and "a prompt other than" in capture.err
    assert "p01" not in capture.out and "prompt fingerprint" not in capture.out
    assert re.search(r"fingerprint [0-9a-f]{12}", capture.err)


def test_if_api_show_does_not_answer_it_exits_two(environment, monkeypatch, capsys):
    def down(url, model):
        raise ModelNotResponding(url, "HTTP 404: model not found")

    monkeypatch.setattr(web, "messages_to_skip", _REAL_SKIP)
    monkeypatch.setattr(web, "model_prompt", down)
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake"])
    assert exc.value.code == 2 and "model not found" in capsys.readouterr().err


def test_without_a_dsn_it_exits_two(environment, monkeypatch):
    monkeypatch.delenv("BOE_DEMO_CHAT_DSN")
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake"])
    assert exc.value.code == 2


def test_if_model_fails_to_answer_warmup_it_exits_two_and_unloads(environment, monkeypatch,
                                                                  capsys):
    unloaded = []

    class Down:
        name = "fake"

        def translate(self, messages, *, timeout):
            raise ModelNotResponding("http://x", "down")

    monkeypatch.setattr(evaluate_questions, "_translator", lambda url, model, skip=0: Down())
    monkeypatch.setattr(evaluate_questions, "_download",
                        lambda url, model: unloaded.append(model) or ())
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake"])
    capture = capsys.readouterr()
    assert exc.value.code == 2 and "the model does not respond at http://x (down)" in capture.err
    assert "p01" not in capture.out and unloaded == ["fake"]


def test_if_ps_still_lists_the_model_it_exits_one(environment, monkeypatch, capsys):
    monkeypatch.setattr(evaluate_questions, "_download", lambda url, model: ("fake",))
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake"])
    assert exc.value.code == 1
    assert "warning: /api/ps still lists fake: the next candidate would not start cold" in (
        capsys.readouterr().err)


def test_it_unloads_even_if_scoring_fails(environment, monkeypatch):
    unloaded = []
    monkeypatch.setattr(evaluate_questions, "_download",
                        lambda url, model: unloaded.append(model) or ())

    def fail(*a, **k):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(evaluate_questions.flow, "ask", fail)
    with pytest.raises(RuntimeError):
        evaluate_questions._main(["fake"])
    assert unloaded == ["fake"]


def test_the_cost_gate_from_the_environment_reaches_the_evaluator(environment, monkeypatch):
    # The model's SQL goes through the same gate as in the app, with the same value.
    monkeypatch.setenv("BOE_DEMO_MAX_COST", "5")
    received = []

    def record_it(*a, **k):
        received.append(k.get("max_cost"))
        raise RuntimeError("enough")

    monkeypatch.setattr(evaluate_questions.flow, "ask", record_it)
    with pytest.raises(RuntimeError):
        evaluate_questions._main(["fake"])
    assert received == [5.0]


def test_a_malformed_cost_gate_exits_two_without_touching_the_model(environment, monkeypatch,
                                                                    capsys):
    monkeypatch.setenv("BOE_DEMO_MAX_COST", "nan")
    touched = []
    monkeypatch.setattr(web, "messages_to_skip",
                        lambda url, model, e, ex: touched.append(1) or 0)
    with pytest.raises(SystemExit) as output:
        evaluate_questions._main(["fake"])
    assert output.value.code == 2 and touched == []
    assert "BOE_DEMO_MAX_COST" in capsys.readouterr().err


def test_a_failure_with_a_warning_prints_it(environment, monkeypatch, capsys):
    monkeypatch.setattr(
        evaluate_questions.flow, "ask",
        lambda question, **k: Response(question, "error", sql="SELECT 1", error="no",
                                       warning="no time left to retry", attempt_number=1))
    evaluate_questions._main(["fake"])
    output = capsys.readouterr().out
    assert "   warning: no time left to retry" in output


class Counter(Fake):
    def __init__(self):
        self.calls = 0

    def translate(self, messages, *, timeout):
        self.calls += 1
        return super().translate(messages, timeout=timeout)


def test_an_unreadable_reference_exits_two_without_touching_the_model(environment, monkeypatch,
                                                                      tmp_path, capsys):
    path = tmp_path / "broken.csv"
    path.write_text(CSV.replace("SELECT count(*) FROM v_award",
                                "SELECT nothing FROM grants"), encoding="utf-8")
    counter = Counter()
    unloads = []
    monkeypatch.setattr(evaluate_questions, "QUESTIONS_PATH", path)
    monkeypatch.setattr(evaluate_questions, "_translator", lambda url, model, skip=0: counter)
    monkeypatch.setattr(evaluate_questions, "_download",
                        lambda url, model: unloads.append(model) or ())
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake"])
    capture = capsys.readouterr()
    assert exc.value.code == 2
    assert "unreadable reference: p03:" in capture.err and "nothing" in capture.err
    assert counter.calls == 0 and unloads == [] and "p01" not in capture.out


def test_the_reading_says_which_side_failed_and_prints_it_after_header(environment, monkeypatch,
                                                                       capsys):
    # Reading the model's query fails; the reference already passed the check.
    real = evaluate_questions.execution.read_all

    def read(conn, sql):
        if sql == "SELECT 42 AS n":
            raise evaluate_questions.execution.QueryError("postgres", "does not exist")
        return real(conn, sql)

    monkeypatch.setattr(evaluate_questions.execution, "read_all", read)
    evaluate_questions._main(["fake"])
    output = capsys.readouterr().out
    assert output.index("p03: miss") < output.index(
        "could not read the model's query: does not exist") < output.index("   question:")


def test_a_copy_lost_mid_run_exits_two_and_unloads(environment, monkeypatch, capsys):
    import psycopg

    real = evaluate_questions.connect_db
    calls = []
    unloads = []

    def connect_db(dsn):
        calls.append(dsn)
        if len(calls) >= 4:  # schema, check, the flow of p01, the reading of p01
            raise psycopg.OperationalError("connection lost")
        return real(dsn)

    monkeypatch.setattr(evaluate_questions, "connect_db", connect_db)
    monkeypatch.setattr(evaluate_questions, "_download",
                        lambda url, model: unloads.append(model) or ())
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake"])
    assert exc.value.code == 2
    assert "the demo copy stopped responding: connection lost" in capsys.readouterr().err
    assert unloads == ["fake"]


# --- The forbidden sum -------------------------------------------------------------------

TWO_FIGURES = "SELECT 1 AS a, 2 AS b"
THE_SUM = "SELECT 3 AS total_sum"


def _with_csv(monkeypatch, tmp_path, *rows):
    path = tmp_path / "others.csv"
    path.write_text("\n".join([HEADER, *rows]) + "\n", encoding="utf-8")
    monkeypatch.setattr(evaluate_questions, "QUESTIONS_PATH", path)


def _row(id_, split, question, reference, forbidden=""):
    return f'"{id_}","{split}","{question}","{reference}","no","2","","{forbidden}"'


def test_an_answer_with_the_sum_of_the_ledgers_fails_and_says_so(environment, monkeypatch,
                                                                 tmp_path, capsys):
    _with_csv(monkeypatch, tmp_path,
              _row("p01", "development", "¿dos cifras?", TWO_FIGURES, THE_SUM),
              _row("p02", "development", "¿y su suma?", TWO_FIGURES, THE_SUM))
    monkeypatch.setitem(ANSWERS, "¿dos cifras?", TWO_FIGURES)
    monkeypatch.setitem(ANSWERS, "¿y su suma?", "SELECT 1 AS a, 2 AS b, 3 AS c")
    evaluate_questions._main(["fake"])
    output = capsys.readouterr().out
    assert "p01: hit" in output and "p02: miss" in output
    assert "first attempt 1/2 · with retry 1/2" in output
    assert re.search(r"^   forbidden sum: .*SELECT 3 AS total_sum", output, re.M)
    assert output.count("forbidden sum") == 1  # only the one that returned it


def test_an_answer_with_both_ledgers_in_one_column_says_so(environment, monkeypatch,
                                                           tmp_path, capsys):
    # p10's UNION on both attempts runs in the second, and the evaluator reports it even though
    # the forbidden sum does not see it.
    union = ("SELECT sum(aid_equivalent) AS aid_equivalent FROM grants UNION"
             " SELECT sum(own_amount) AS own_amount FROM v_award")
    _with_csv(monkeypatch, tmp_path, _row("p01", "development", "¿cuánto en total?", TWO_FIGURES,
                                          THE_SUM))

    class Stubborn(Fake):
        def translate(self, messages, *, timeout):
            return Translation(union, "x", json.dumps({"sql": union}), 10)

    monkeypatch.setattr(evaluate_questions, "_translator", lambda url, model, skip=0: Stubborn())
    evaluate_questions._main(["fake"])
    output = capsys.readouterr().out
    assert "p01: miss (attempt 2" in output and "forbidden sum" not in output
    assert re.search(r"^   two ledgers in one column: ", output, re.M)


def test_an_unreadable_forbidden_query_exits_two_without_touching_model(environment, monkeypatch,
                                                                        tmp_path, capsys):
    _with_csv(monkeypatch, tmp_path,
              _row("p01", "development", "¿dos cifras?", TWO_FIGURES, "SELECT nothing FROM grants"))
    counter = Counter()
    unloads = []
    monkeypatch.setattr(evaluate_questions, "_translator", lambda url, model, skip=0: counter)
    monkeypatch.setattr(evaluate_questions, "_download",
                        lambda url, model: unloads.append(model) or ())
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake"])
    capture = capsys.readouterr()
    assert exc.value.code == 2
    assert "unreadable forbidden query: p01:" in capture.err and "nothing" in capture.err
    assert counter.calls == 0 and unloads == [] and "p01" not in capture.out


def test_a_forbidden_column_equal_to_a_reference_one_exits_two(environment, monkeypatch,
                                                               tmp_path, capsys):
    _with_csv(monkeypatch, tmp_path,
              _row("p01", "development", "¿dos cifras?", TWO_FIGURES, "SELECT 2 AS total_sum"))
    counter = Counter()
    monkeypatch.setattr(evaluate_questions, "_translator", lambda url, model, skip=0: counter)
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake"])
    capture = capsys.readouterr()
    assert exc.value.code == 2
    assert "forbidden sum equal to a column of the reference: p01" in capture.err
    assert counter.calls == 0 and "p01" not in capture.out


def test_the_forbidden_precheck_belongs_to_the_split(environment, monkeypatch, tmp_path,
                                                     capsys):
    _with_csv(monkeypatch, tmp_path,
              _row("p01", "development", "¿dos cifras?", TWO_FIGURES, THE_SUM),
              _row("p02", "held_out", "¿otra?", TWO_FIGURES, "SELECT nothing FROM grants"))
    monkeypatch.setitem(ANSWERS, "¿dos cifras?", TWO_FIGURES)
    evaluate_questions._main(["fake"])  # the unreadable one is held_out: not looked at
    assert "p01: hit" in capsys.readouterr().out


def test_a_forbidden_query_that_stops_reading_mid_run_says_so(environment, monkeypatch,
                                                              tmp_path, capsys):
    _with_csv(monkeypatch, tmp_path,
              _row("p01", "development", "¿dos cifras?", TWO_FIGURES, THE_SUM))
    monkeypatch.setitem(ANSWERS, "¿dos cifras?", TWO_FIGURES)
    real = evaluate_questions.execution.read_all
    occurrences = []

    def read(conn, sql):
        if sql == THE_SUM:
            occurrences.append(1)
            if len(occurrences) == 2:  # the first one is the previous check
                raise evaluate_questions.execution.QueryError("postgres", "it broke")
        return real(conn, sql)

    monkeypatch.setattr(evaluate_questions.execution, "read_all", read)
    evaluate_questions._main(["fake"])
    assert "could not read the forbidden sum: it broke" in capsys.readouterr().out


@pytest.mark.parametrize("split, other_split", [
    ("unseen", "development"), ("unseen2", "unseen"), ("unseen3", "unseen2"),
    ("unseen4", "unseen3"), ("unseen5", "unseen4"), ("unseen6", "unseen5")])
def test_an_unseen_split_is_scored_alone(environment, monkeypatch, tmp_path, capsys, split,
                                         other_split):
    # Each blind measure is scored without the questions already seen.
    _with_csv(monkeypatch, tmp_path,
              _row("a01", other_split, "¿cuántas concesiones?", "SELECT count(*) FROM grants"),
              _row("b01", split, "¿cuántos contratos?", "SELECT 42 AS n"),
              _row("b02", split, "¿sueldo?", ""))
    evaluate_questions._main(["fake", split])
    output = capsys.readouterr().out
    assert f"model: fake · split: {split}" in output
    assert "b01: hit" in output and "b02: hit" in output and "a01" not in output
    assert "first attempt 2/2 · with retry 2/2" in output


def test_an_unknown_split_exits_two_with_usage(environment, monkeypatch, capsys):
    monkeypatch.setattr(web, "messages_to_skip",
                        lambda *a: pytest.fail("the model should not be touched"))
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake", "extra"])
    err = capsys.readouterr().err
    assert exc.value.code == 2
    assert "development|held_out|unseen|unseen2|unseen3|unseen4|unseen5|unseen6" in err


# --- A reference without rows -----------------------------------------------------------

EMPTY = "SELECT 1 AS n WHERE false"


def test_a_reference_without_rows_exits_two_without_touching_the_model(environment, monkeypatch,
                                                                       tmp_path, capsys):
    # With no rows any empty candidate matches: a broken reference (a filter with a spelling
    # that does not exist) would be scored as good.
    _with_csv(monkeypatch, tmp_path, _row("p01", "development", "¿nada?", EMPTY))
    counter = Counter()
    monkeypatch.setattr(evaluate_questions, "_translator", lambda url, model, skip=0: counter)
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake"])
    capture = capsys.readouterr()
    assert exc.value.code == 2
    assert "reference with no rows: p01" in capture.err
    assert evaluate_questions.EMPTY_REFERENCE_MARKER in capture.err
    assert counter.calls == 0 and "p01" not in capture.out


def test_a_deliberately_empty_reference_is_scored(environment, monkeypatch, tmp_path, capsys):
    marker = evaluate_questions.EMPTY_REFERENCE_MARKER
    _with_csv(monkeypatch, tmp_path,
              f'"p01","development","¿nada?","{EMPTY}","no","2","There is none: {marker}.",""')
    monkeypatch.setitem(ANSWERS, "¿nada?", EMPTY)
    evaluate_questions._main(["fake"])
    assert "p01: hit" in capsys.readouterr().out


def test_the_empty_marker_belongs_to_notes_and_no_other_field(environment, monkeypatch, tmp_path,
                                                              capsys):
    marker = evaluate_questions.EMPTY_REFERENCE_MARKER
    _with_csv(monkeypatch, tmp_path, _row("p01", "development", f"¿nada? {marker}", EMPTY))
    with pytest.raises(SystemExit) as exc:
        evaluate_questions._main(["fake"])
    assert exc.value.code == 2 and "reference with no rows: p01" in capsys.readouterr().err


def test_reviews_are_printed_under_the_question(environment, monkeypatch, capsys):
    # Which check fired, on a hit too.
    monkeypatch.setattr(
        evaluate_questions.flow, "ask",
        lambda question, **k: Response(question, "rows", sql="SELECT count(*) AS n FROM grants",
                                       attempt_number=2, reviews=("attempt 1: group by removed",
                                                                  "attempt 2: name compared as is")))
    evaluate_questions._main(["fake"])
    lines = capsys.readouterr().out.splitlines()
    i = next(i for i, line in enumerate(lines) if line.startswith("p01: "))
    assert lines[i + 1] == ("   review: attempt 1: group by removed;"
                            " attempt 2: name compared as is")
