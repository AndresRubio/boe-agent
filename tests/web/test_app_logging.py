"""The masked `chat.question` line (`app.redacted_log_line`), without a database: what a
visitor types does not reach the log whole, and the line is still JSON."""

import json

import pytest

from boe_agent.chat import flow
from boe_agent.web.app import redacted_log_line


@pytest.mark.parametrize("separator", (" ", "\n", "\t", "\r\n"))
@pytest.mark.parametrize("raw, redacted_one", (
    ("ana.garcia@gmail.com", "[email]"),
    ("612345678", "[phone]"),
    ("ES9121000418450200051332", "[IBAN]"),
))
def test_the_question_and_the_sql_come_out_redacted(separator, raw, redacted_one):
    r = flow.Response(f"write to{separator}{raw}", "rows",
                      sql=f"SELECT 1 WHERE 'a{separator}{raw}' <> ''")
    line = redacted_log_line(r)
    fields = json.loads(line)
    assert raw not in line
    assert redacted_one in fields["question"] and redacted_one in fields["sql"]


@pytest.mark.parametrize("text", (
    "a\n@x.es", "a\t@x.es", "a\x07@x.es",              # a JSON escape glued to the at sign
    "a\nS91 2100 0418 4502 0005 1332",                 # ...or to what looks like an IBAN
))
def test_the_mask_does_not_split_a_json_escape(text):
    # Masking the written line would read `\n@x.es` as the email `n@x.es` and leave
    # `\[email]`, which is not JSON. Values are masked, never the text.
    r = flow.Response(text, "rows", sql=f"SELECT '{text}'")
    fields = json.loads(redacted_log_line(r))
    assert fields["question"] == text and fields["sql"] == f"SELECT '{text}'"


def test_field_not_redacted_on_its_own_is_redacted_by_the_line_pass():
    r = flow.Response("and?", "rows", sql="SELECT 1", model="fake of ana@x.es")
    fields = json.loads(redacted_log_line(r))
    assert fields["model"] == "fake of [email]"


def test_a_new_field_in_a_list_or_object_comes_out_redacted(monkeypatch):
    line = json.dumps({"n": 3, "x": ["ana@x.es", {"y": "12345678Z", "z": None}]})
    monkeypatch.setattr(flow, "log_line", lambda r: line)
    fields = json.loads(redacted_log_line(flow.Response("", "rows")))
    assert fields == {"n": 3, "x": ["[email]", {"y": "****5678*", "z": None}]}


def test_the_numbers_in_the_line_are_untouched():
    # A number is not masked although its decimals look like a phone: only text values are.
    r = flow.Response("my mobile is 612345678", "rows", sql="SELECT 1",
                      seconds=1.612345678, model="boe-demo-gemma4:612345678abc", attempt_number=2)
    fields = json.loads(redacted_log_line(r))
    assert fields["question"] == "my mobile is [phone]"
    assert (fields["seconds"], fields["model"], fields["attempt"]) == (
        1.612345678, "boe-demo-gemma4:612345678abc", 2)
