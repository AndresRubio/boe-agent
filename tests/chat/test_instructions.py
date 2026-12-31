"""The prompt and the examples that go with it."""

import json
import re
from pathlib import Path

import pytest

from boe_agent.db import dossier
from boe_agent.chat import schema, instructions
from boe_agent.chat.guard import run_check
from boe_agent.chat.translator import FORMAT_SPEC, Message


def test_the_examples_load_and_pass_the_guard():
    examples = instructions.load_examples()
    assert 6 <= len(examples) <= 30                  # the web warns if they overflow the context
    assert any(e.sql is None for e in examples)       # one the data cannot answer
    for e in examples:
        assert e.question.strip() and e.explanation.strip()
        if e.sql is not None:
            run_check(e.sql)


def test_the_messages():
    examples = instructions.load_examples()
    m = instructions.messages("SCHEMA", examples, "¿pregunta?")
    assert m[0].role == "system"
    assert "SCHEMA" in m[0].content
    for rule in instructions.RULES:
        assert rule in m[0].content
    assert [x.role for x in m[1:-1]] == ["user", "assistant"] * len(examples)
    # In the order `FORMAT_SPEC` asks for: the explanation, and then the query.
    assert list(json.loads(m[2].content).items()) == [
        ("explanation", examples[0].explanation), ("sql", examples[0].sql)]
    assert list(FORMAT_SPEC["properties"]) == FORMAT_SPEC["required"] == ["explanation", "sql"]
    assert (m[-1].role, m[-1].content) == ("user", "¿pregunta?")


def test_the_rules_and_examples_name_only_relations_of_the_prompt():
    # The model writes a relation it has read about, and the chat still reads the others.
    hidden = {*schema.CHAT_RELATIONS, *schema.FLAT_RELATIONS} - set(schema.PROMPT_RELATIONS)
    # Three are also plain words: a table is what follows FROM or JOIN.
    texts = [*instructions.RULES, *(e.sql for e in instructions.load_examples() if e.sql)]
    named = {name for text in texts for name in re.findall(r"\b(?:FROM|JOIN) (\w+)(?!\w|\()", text)}
    assert named and named.isdisjoint(hidden)
    assert not [r for r in hidden if r.startswith("v_") and any(r in text for text in texts)]


def test_each_flat_relation_has_an_example():
    sql = "\n".join(e.sql for e in instructions.load_examples() if e.sql)
    assert [r for r in schema.FLAT_RELATIONS if not re.search(rf"\bFROM {r}\b", sql)] == []


def test_the_spanish_words_of_a_question_are_those_of_the_glossary():
    # A visitor asks in Spanish and the tables are in English: without these words the model
    # answered a question about grantors with the buyers of contracts.
    glossary = (Path(__file__).parents[2] / "docs/glossary.md").read_text(encoding="utf-8")
    rows = [[cell.strip() for cell in line.split("|")[1:3]]
            for line in glossary.splitlines() if line.startswith("|")]
    text = "\n".join(instructions.RULES)
    for spanish, english in instructions.QUESTION_WORDS.items():
        assert f"{spanish} is {english}" in text
        assert any(spanish in re.sub(r"[()]", "", s) and e == english for s, e in rows), spanish


def test_no_rule_names_a_column_the_chat_cannot_see():
    # Naming a column the chat lacks, even to forbid it, invites writing it.
    text = "\n".join(instructions.RULES)
    for columns in schema.NON_CHAT_COLUMNS.values():
        for column_name in columns:
            assert not re.search(rf"(?<!\w){column_name}(?!\w)", text), column_name


def test_the_fingerprint_changes_with_the_prompt():
    examples = instructions.load_examples()
    a = instructions.fingerprint("SCHEMA", examples)
    assert len(a) == 12 and a == instructions.fingerprint("SCHEMA", examples)
    assert a != instructions.fingerprint("OTHER", examples)
    assert a != instructions.fingerprint("SCHEMA", examples[1:])


def test_the_retry_carries_the_output_and_the_error():
    m = instructions.retry('{"sql": "x"}', "syntax error")
    assert [x.role for x in m] == ["assistant", "user"]
    assert m[0].content == '{"sql": "x"}' and "syntax error" in m[1].content


def test_the_retry_error_is_cut():
    # What goes back to the model is its own output and a bounded error, never more.
    long_text = "x" * 1000
    m = instructions.retry('{"sql": "x"}', long_text)
    assert "x" * instructions.MAX_ERROR_LENGTH + "…" in m[1].content
    assert "x" * (instructions.MAX_ERROR_LENGTH + 1) not in m[1].content
    assert instructions.MAX_ERROR_LENGTH == 400
    shortened = instructions.retry('{"sql": "x"}', "syntax error")
    assert "…" not in shortened[1].content


#: A GROUP BY or ORDER BY that names a column by position, anywhere in its list.
_POSITIONAL = re.compile(r"\b(?:GROUP|ORDER)\s+BY\s+(?:[^,()]+,\s*)*\d+\b", re.IGNORECASE)


def test_no_example_groups_or_orders_by_position():
    # The model copied a `GROUP BY 1 ORDER BY 1` tail into queries whose first column was an
    # aggregate.
    assert _POSITIONAL.search("SELECT a, count(*) FROM t GROUP BY 1 ORDER BY 1")
    assert _POSITIONAL.search("SELECT a, b FROM t GROUP BY a, 2")
    assert not _POSITIONAL.search("SELECT a FROM t GROUP BY a ORDER BY a DESC LIMIT 10")
    for e in instructions.load_examples():
        assert not _POSITIONAL.search(e.sql or ""), e.question
    assert any((e.sql or "").endswith(" GROUP BY week ORDER BY week")
               for e in instructions.load_examples())


def test_every_ranking_leaves_the_nulls_last():
    # Postgres puts them first with DESC, and `own_amount` is null in every shared lot: a ranking
    # of awards listed those before the largest one.
    rankings = [e.sql for e in instructions.load_examples() if re.search(r"\bDESC\b", e.sql or "")]
    assert len(rankings) > 5
    assert [sql for sql in rankings if re.search(r"\bDESC\b(?! NULLS LAST)", sql)] == []
    # One of them ranks awards one by one, where the nulls are.
    assert any("own_amount DESC" in sql and "GROUP BY" not in sql for sql in rankings)


def test_the_lots_of_a_ministry_are_not_only_of_works():
    # The one example with a ministry also asked for works, and the model copied that filter into
    # questions that did not.
    ministries = [e.sql for e in instructions.load_examples() if "(department)" in (e.sql or "")]
    assert ministries and not [sql for sql in ministries if "contract_type" in sql]


def test_a_part_carries_its_total():
    assert ("How many of a total, or which part of it, takes two columns over the same rows:"
            " count(*) FILTER (WHERE condition) AS part, count(*) AS total, or the same with"
            " sum.") in instructions.RULES


def test_a_name_is_searched_with_a_filter():
    # A join with the search would repeat a row for each spelling found, and an awardee found by
    # its NIF would lose the contracts that give none.
    (rule,) = [r for r in instructions.RULES if "search function" in r]
    for kind, form in instructions.HOW_TO_SEARCH.items():
        assert form in rule
        if kind in ("awardee", "department"):
            assert form == f"normalize_search({kind}) LIKE '%' || normalize_search('text') || '%'"
        else:
            assert re.fullmatch(r"(\w+) IN \(SELECT \w+ FROM search_\w+\('text'\)\)", form)


def test_the_coverage_figures():
    # A database test compares COVERAGE_FIGURES with the view.
    figures = instructions.COVERAGE_FIGURES
    assert set(figures) == {"grants", "contracts"}
    assert sum(len(v) for v in figures.values()) == 36
    assert "contract without a publication date" in figures["contracts"]
    system = instructions.messages("SCHEMA", (), "")[0].content
    (rule,) = [r for r in instructions.RULES if r.startswith("How good or complete")]
    for ledger, listing in figures.items():
        assert list(listing) == sorted(listing), ledger
        for figure in listing:
            assert figure in system, figure
        assert "; ".join(listing) in rule, ledger
    # The total is the row without a window, except the two that only come per window.
    assert ("with day_window IS NULL, except windows of the month swept and summary"
            " completeness, which only come per window ('YYYY-MM' and 'YYYY-MM-DD')") in rule
    assert set(dossier.PERIOD_FIGURES) <= set(figures["grants"] + figures["contracts"])


_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december")


def test_the_system_prompt_names_no_period():
    # The data says which months are loaded; a period here would force a bake per load.
    descriptions = "\n".join((*schema.DESCRIPTIONS.values(), *schema.COLUMN_NOTES.values()))
    system = instructions.messages(descriptions, (), "")[0].content
    assert not re.search(r"\b(19|20)[0-9]{2}\b", system)
    assert not [m for m in _MONTHS if re.search(rf"\b{m}\b", system, re.IGNORECASE)]
    assert ("The rows of v_coverage that have a window say which months are loaded"
            " (windows of the month swept, summary completeness).") in system


def test_the_pinned_fingerprint_has_its_shape():
    # The database test in test_schema_text_of.py pins the value.
    assert re.fullmatch(r"[0-9a-f]{12}", instructions.FINGERPRINT)


def test_an_example_with_missing_fields_does_not_load(tmp_path):
    path = tmp_path / "examples.csv"
    path.write_text('question,sql,explanation\n"¿una?","SELECT 1"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="missing or extra"):
        instructions.load_examples(path=path)


# --- The Modelfile and the baked prompt ------------------------------------------------------

def _expected(schema_text="SCHEMA"):
    examples = instructions.load_examples()
    return examples, instructions.messages(schema_text, examples, "")[:-1]


def test_baked_prefix_without_messages_is_zero_whatever_the_system():
    examples, _ = _expected()
    assert instructions.baked_prefix("You are Qwen, created by Alibaba Cloud.", (),
                                     "SCHEMA", examples) == 0
    assert instructions.baked_prefix("", (), "SCHEMA", examples) == 0


def test_baked_prefix_of_the_same_prompt_is_one_plus_two_per_example():
    examples, prefix = _expected()
    assert instructions.baked_prefix(prefix[0].content, tuple(prefix[1:]), "SCHEMA",
                                     examples) == 1 + 2 * len(examples) == len(prefix)


def test_baked_prefix_of_another_prompt_rejects_naming_fingerprint():
    examples, prefix = _expected()
    fingerprint = instructions.fingerprint("SCHEMA", examples)
    pairs = tuple(prefix[1:])
    changed = list(pairs)
    changed[2] = Message(pairs[2].role, pairs[2].content + " ")
    cases = {
        "one character of the system": (prefix[0].content + "x", pairs),
        "a changed example": (prefix[0].content, tuple(changed)),
        "right messages, another system": ("You are Qwen", pairs),
        "right messages, no system": ("", pairs),
        "one example short": (prefix[0].content, pairs[:-2]),
        "one example over": (prefix[0].content, pairs + (Message("user", "z"),)),
        "a changed role": (prefix[0].content,
                           (Message("assistant", pairs[0].content),) + pairs[1:]),
        "the schema changed": (instructions.messages("OTHER", examples, "")[0].content,
                               pairs),
    }
    for name, (system, messages) in cases.items():
        with pytest.raises(instructions.DifferentPrompt) as exc:
            instructions.baked_prefix(system, messages, "SCHEMA", examples)
        assert fingerprint in str(exc.value), name
        assert "the model carries a prompt other than" in str(exc.value), name
    assert issubclass(instructions.DifferentPrompt, ValueError)


def _analyse(text):
    """What `ollama create` would read of a Modelfile: (parameters, system, messages)."""
    block = r'"""(.*?)"""'
    system = re.findall(rf"^SYSTEM {block}$", text, re.M | re.S)
    messages = [Message(r, c) for r, c in
                re.findall(rf"^MESSAGE (user|assistant) {block}$", text, re.M | re.S)]
    parameters = re.findall(r"^PARAMETER (\w+) (\S+)$", text, re.M)
    return parameters, system, messages


def test_modelfile_order_and_shape():
    examples, _ = _expected()
    text = instructions.modelfile("gemma4:latest", "SCHEMA", examples, num_ctx=8192,
                                  num_predict=512)
    lines = text.split("\n")
    fingerprint = instructions.fingerprint("SCHEMA", examples)
    assert lines[0].startswith("# ") and fingerprint in lines[0]
    assert lines[1].startswith("# ") and "KV cache" in lines[1]
    assert lines[2:5] == ["FROM gemma4:latest", "PARAMETER num_ctx 8192",
                          "PARAMETER temperature 0"]
    assert lines[5] == "PARAMETER num_predict 512"
    assert lines[6].startswith('SYSTEM """')
    assert text.endswith("\n") and not text.endswith("\n\n")
    assert len(re.findall(r"^SYSTEM ", text, re.M)) == 1
    assert len(re.findall(r"^MESSAGE ", text, re.M)) == 2 * len(examples)
    # SYSTEM goes before the MESSAGEs
    assert text.index("\nSYSTEM ") < text.index("\nMESSAGE ")


def test_the_modelfile_reads_back_as_the_prefix():
    examples, prefix = _expected()
    text = instructions.modelfile("gemma4:latest", "SCHEMA", examples, num_ctx=8192,
                                  num_predict=512)
    parameters, system, messages = _analyse(text)
    assert parameters == [("num_ctx", "8192"), ("temperature", "0"), ("num_predict", "512")]
    assert [Message("system", system[0])] + messages == prefix
    # and it is exactly what the start accepts
    assert instructions.baked_prefix(system[0], tuple(messages), "SCHEMA",
                                     examples) == len(prefix)


def test_modelfile_rejects_triple_quotes_in_any_text():
    examples = instructions.load_examples()
    with pytest.raises(ValueError):
        instructions.modelfile("m", 'SCH """ EMA', examples, num_ctx=1, num_predict=1)
    bad = (instructions.Example('p """', "SELECT 1", "e"),)
    with pytest.raises(ValueError):
        instructions.modelfile("m", "E", bad, num_ctx=1, num_predict=1)


def test_baked_name():
    assert instructions.baked_name("gemma4:latest", "3ef39f777eb8") == \
        "boe-demo-gemma4:3ef39f777eb8"
    assert instructions.baked_name("qwen2.5-coder:3b", "3ef39f777eb8") == \
        "boe-demo-qwen25coder3b:3ef39f777eb8"
    assert instructions.baked_name("Qwen2.5-Coder:7B", "h") == "boe-demo-qwen25coder7b:h"
