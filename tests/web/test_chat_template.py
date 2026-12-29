"""The chat template without database or model: each outcome with its callout, the companion
figures and period line for line, figures aligned right and the example questions."""

import re
from decimal import Decimal
from html import unescape
from urllib.parse import parse_qs, urlparse

import pytest

from boe_agent.commands import metrics
from boe_agent.domain.period import DATES_LINE
from boe_agent.chat import flow, instructions
from boe_agent.chat.evaluation import load_questions
from boe_agent.web.app import (
    TWO_LEDGERS_WARNING, LEDGERS_IN_ONE_COLUMN_WARNING, NO_ROWS_WARNING, ONLY_ZEROS_WARNING,
    QUESTION_EXAMPLES, LONG_QUESTION_MESSAGE, TEMPLATES, WARNING_CAPTION,
    RESULT_TITLE, chat_context,
)
from tests.web.conftest import lines_of, split_up

_COVERAGE = (
    ("grants", "aid above face amount", 0, 91236, "current grants"),
    ("grants", "beneficiary without an entity kind", 2058, 58584, "entities with a NIF"),
    ("contracts", "awardee without a key", 165, 1648, "current contracts"),
    ("contracts", "quarantine with a current contract", 0, 0, "notices in open quarantine"),
)


def _companions(ledgers):
    lines = []
    for ledger in sorted(ledgers):
        lines.extend(metrics.companion_lines(ledger, list(_COVERAGE)))
    return lines


#: The windowed rows of `v_coverage` of a two month copy, which make the period block.
_OF_PERIOD = (
    ("grants", "windows of the month swept", "2025-01", Decimal(31), Decimal(31), "days of the month"),
    ("grants", "windows of the month swept", "2025-02", Decimal(28), Decimal(28), "days of the month"),
    ("contracts", "summary completeness", "2025-01-02", Decimal(1), Decimal(1), "summaries"),
    ("contracts", "summary completeness", "2025-02-28", Decimal(1), Decimal(1), "summaries"),
)

#: The block `metrics` prints without a period, which ends the card.
PERIOD = tuple(metrics.lines_of_period(_OF_PERIOD, None))


def _render(r=None, value="", lines=None, period=(), without_link=frozenset()):
    if lines is None:
        lines = _companions(r.ledgers) if r is not None else []
    context = chat_context(value, r, lines, without_link=without_link, period=period)
    return TEMPLATES.env.get_template("ask.html").render(**context)


def _rows(**changes):
    data = {"question": "how many?", "result": "rows", "explanation": "counts the rows",
            "sql": "SELECT count(*) AS n FROM grants", "columns": ("n",), "rows": ((7,),),
            "ledgers": frozenset({"grants"}), "attempt_number": 1, "seconds": 2.31,
            "model": f"boe-demo-gemma4:{instructions.FINGERPRINT}"}
    data.update(changes)
    return flow.Response(**data)


def _declined():
    return flow.Response("and?", "without_sql", explanation="there is no data on that",
                         model="fake")


#: Every outcome that has a title, as a response with its card.
_TITLED = tuple(flow.Response("and?", result, sql="SELECT 1", error="e")
                for result in sorted(RESULT_TITLE))

#: No question, or an outcome that is a callout alone.
_WITHOUT_CARD = (
    None,
    flow.Response("", "question_too_long", error=LONG_QUESTION_MESSAGE),
    flow.Response("", "quota", error="too many"),
    flow.Response("", "busy", error="another one running"),
)


def _text(fragment: str) -> str:
    """The visible text of a piece of HTML, with spaces joined."""
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _between(html: str, opens: str, closes: str) -> str:
    return html.split(opens, 1)[1].split(closes, 1)[0]


def _card(html: str) -> str:
    return _between(html, '<article class="card response">', "</article>")


def _footer(html: str) -> str:
    return _text(_between(html, '<footer class="r-footer">', "</footer>"))


def test_without_question_the_box_the_examples_and_no_answer():
    html = _render()
    assert 'id="question-q" name="q"' in html and 'action="/ask"' in html
    assert re.search(r'<p id="thinking"[^>]* hidden>the model is thinking…</p>', html)
    assert "<table" not in html and 'class="card response"' not in html
    assert lines_of(html) == []


def test_the_examples_come_from_the_development_split():
    """The examples are p16, p14 and p25 in English. A question on screen must not be one the
    model is scored on."""
    questions = {p.id: p for p in load_questions()}
    sources = ("p16", "p14", "p25")
    assert len(QUESTION_EXAMPLES) == len(sources)
    assert all(questions[i].split == "development" for i in sources)


def test_every_example_is_a_link_that_works_without_javascript():
    html = _render()
    links = re.findall(r'<a class="example" href="([^"]+)" data-question="([^"]+)">([^<]+)</a>', html)
    assert len(links) == len(QUESTION_EXAMPLES)
    for (href, datum, text), question in zip(links, QUESTION_EXAMPLES):
        url = urlparse(unescape(href))
        assert url.path == "/ask" and parse_qs(url.query) == {"q": [question]}
        assert unescape(datum) == unescape(text) == question


def test_the_javascript_is_short_finds_its_elements_and_the_copy_button_starts_hidden():
    html = _render(_rows())
    script = html.split('<script>\n(function () {')[1].split("</script>")[0]
    assert len(script.strip().splitlines()) <= 40
    ids = re.findall(r'getElementById\("([^"]+)"\)', script)
    assert ids and all(f'id="{i}"' in html for i in ids)
    classes = re.findall(r'querySelectorAll\("[^"]*\.([a-z]+)(?:\[[^"]*)?"\)', script)
    assert classes == ["example", "copy"]
    assert all(f'class="{c}"' in html for c in classes)
    assert '<button class="copy" type="button" hidden>' in html


def test_the_answer_has_question_explanation_sql_table_and_footer():
    html = _render(_rows())
    card = _card(html)
    assert '<h2 class="r-question">how many?</h2>' in card
    assert '<span class="chip-model">The model</span><span>counts the rows</span>' in card
    assert '<details class="r-sql" open>' in card
    assert '<pre class="report-sql">SELECT count(*) AS n FROM grants</pre>' in card
    assert '<div class="table-scroll"><table class="table result">' in card
    assert _footer(card) == f"boe-demo-gemma4:{instructions.FINGERPRINT} · attempt 1 · 2.31 s"
    assert "more than 200 rows" not in html


def test_over_two_hundred_rows_goes_in_the_footer():
    assert _footer(_render(_rows(has_more=True))).endswith("· 2.31 s more than 200 rows")


def test_without_model_the_footer_leaves_no_loose_separator():
    html = _render(flow.Response("hello?", "model", error="the demo started without a model"))
    assert _footer(html) == "attempt 1 · 0.0 s"


def _alignment(table: str) -> list[list[bool]]:
    """For each row, header first, whether each cell goes right."""
    return [[css_class == ' class="num"' for css_class in re.findall(r"<t[hd]( class=\"[a-z]+\")?>", row)]
            for row in re.findall(r"<tr>(.*?)</tr>", table)]


def _table(html: str) -> str:
    return _between(html, "<table", "</table>")


def test_a_figure_column_is_all_right_aligned_with_its_header():
    # Figure columns at the start, in the middle and at the end.
    r = _rows(columns=("n", "name", "euros", "date_value", "total"),
              rows=((1, "one", Decimal("2.50"), "2025-01-02", 7),
                    (None, "12", Decimal("-3"), "2025-01-03", 8)))
    table = _table(_render(r))
    columns = [True, False, True, False, True]
    assert _alignment(table) == [columns, columns, columns]
    rows = re.findall(r"<tr>(.*?)</tr>", table.split("<tbody>")[1])
    # The NULL comes out empty and aligned with its column; a `12` in a text column does not.
    assert rows[1].startswith('<td class="num"></td><td>12</td><td class="num">-3</td>')


def test_text_column_first_then_two_figure_columns():
    r = _rows(columns=("procedures_raw", "lots_awarded", "total_money"),
              rows=(("Negociado sin publicidad", 161, Decimal("273642389.37")),))
    assert _alignment(_table(_render(r))) == [[False, True, True], [False, True, True]]


def test_a_figure_column_with_a_text_is_all_left_aligned():
    r = _rows(columns=("a",), rows=((1,), ("two",), (None,)))
    assert _alignment(_table(_render(r))) == [[False]] * 4


def test_a_long_cell_wraps_and_a_short_one_does_not():
    r = _rows(columns=("a", "b"), rows=(("x" * 49, "y" * 48),))
    body = _between(_render(r), "<tbody>", "</tbody>")
    assert f'<td class="long">{"x" * 49}</td><td>{"y" * 48}</td>' in body


def test_without_rows_the_table_is_empty_and_the_callout_says_so():
    html = _render(_rows(rows=(), is_empty=True))
    assert "<tbody>\n    </tbody>" in html
    card = _card(html)
    assert '<div class="call warning r-empty" role="note">' in card
    assert card.count('class="call ') == 1
    assert NO_ROWS_WARNING in card and ONLY_ZEROS_WARNING not in card
    assert '<span class="dot is_empty" aria-hidden="true"></span>' in card
    assert "Data quality" in html                 # the coverage stays below


def test_a_row_of_zeros_has_the_zeros_callout_and_the_table():
    html = _render(_rows(columns=("n", "s"), rows=((0, None),), is_empty=True))
    assert ONLY_ZEROS_WARNING in html and NO_ROWS_WARNING not in html
    assert "<td class=\"num\">0</td>" in html and 'class="dot is_empty"' in html


def test_an_answer_with_something_has_no_callout_or_amber_dot():
    html = _render(_rows())
    assert "r-empty" not in html and 'class="dot"' in html
    assert NO_ROWS_WARNING not in html and ONLY_ZEROS_WARNING not in html


def test_second_attempt_caveats_go_one_by_one_with_their_caption():
    r = _rows(attempt_number=2, caveats=("lot_amount repeats: added with <filter>", "another"))
    card = _card(_render(r))
    calls = re.findall(r'<div class="call warning r-caveat" role="note">.*?</div>', card)
    assert len(calls) == 2
    assert f"{WARNING_CAPTION}: lot_amount repeats: added with &lt;filter&gt;" in calls[0]
    assert f"{WARNING_CAPTION}: another" in calls[1]
    # They sit in the callout box, before the table.
    assert card.index("r-caveat") < card.index("<table")


@pytest.mark.parametrize("ledgers", [{"grants"}, {"contracts"}, {"grants", "contracts"}])
def test_every_companion_is_an_ln_with_its_exact_line(ledgers):
    html = _render(_rows(ledgers=frozenset(ledgers)))
    assert lines_of(html) == split_up(_companions(ledgers))
    assert html.count('class="ln') == len(lines_of(html))
    quality = _between(html, '<section class="card quality"', "</section>")
    assert "<h2 id=\"quality-title\">Data quality</h2>" in quality
    assert quality.count('class="ln') == len(lines_of(html))   # all in their card


def test_without_ledgers_there_is_no_quality_card():
    html = _render(_rows(ledgers=frozenset()))
    assert lines_of(html) == [] and "Data quality" not in html


def test_both_ledgers_have_their_warning_inside_the_card():
    card = _card(_render(_rows(ledgers=frozenset({"grants", "contracts"}))))
    assert '<div class="call warning" role="note">' in card and TWO_LEDGERS_WARNING in card
    assert LEDGERS_IN_ONE_COLUMN_WARNING not in card


#: A model's answer that stacks two ledgers under one header.
STACKING_UNION = ("SELECT sum(aid_equivalent) AS aid_equivalent FROM grants WHERE"
                  " beneficiary_nif = 'A28006104' AND valid_to IS NULL UNION SELECT sum(own_amount)"
                  " AS own_amount FROM v_award WHERE awardee_nif = 'A28006104'")


@pytest.mark.parametrize("ledgers", (
    frozenset({"grants", "contracts"}),
    # The column warning comes from the SQL, so one ledger in `ledgers` changes nothing.
    frozenset({"grants"}),
))
def test_both_ledgers_in_one_column_have_their_own_warning(ledgers):
    r = _rows(sql=STACKING_UNION, columns=("aid_equivalent",),
              rows=((Decimal("2800552.21"),), (Decimal("16100000.00"),)),
              ledgers=ledgers, attempt_number=2)
    card = _card(_render(r))
    calls = _between(card, '<div class="r-calls">', '<div class="table-scroll">')
    assert _text(calls) == LEDGERS_IN_ONE_COLUMN_WARNING
    assert TWO_LEDGERS_WARNING not in card      # the other one says it, and more clearly
    # The column stays on the card: the warning does not remove the answer.
    assert "16100000" in _text(card).replace(".", "").replace(",", "")


def test_without_rows_the_union_has_no_column_warning():
    r = flow.Response("?", "sent_back", sql=STACKING_UNION, error="UNION…", model="fake")
    assert LEDGERS_IN_ONE_COLUMN_WARNING not in _render(r)


@pytest.mark.parametrize("r", (
    _rows(),
    _rows(rows=(), is_empty=True),
    _declined(),
    flow.Response("and?", "error", sql="SELECT 1/0", error="division by zero", model="fake"),
), ids=("rows", "no rows", "without_sql", "error"))
def test_the_card_ends_with_the_metrics_period_block(r):
    """The prompt does not tell the model the period, so the card draws the lines `metrics`
    prints from the data, under a zero too. One of them says the two ledgers are dated by
    different events."""
    card = _card(_render(r, lines=[], period=PERIOD))
    assert lines_of(card) == split_up(PERIOD)
    assert DATES_LINE in lines_of(card)
    # At the end of the card: after the table and the callouts, with only the footer below,
    # which is no command's line.
    for before in ("</table>", '<div class="r-calls">'):
        if before in card:
            assert card.index(before) < card.index('class="ln'), before
    assert card.rindex('class="ln') < card.index('<footer class="r-footer">')
    assert 'class="ln' not in card.split('<footer class="r-footer">')[1]


def test_the_period_goes_in_the_card_and_companions_in_theirs():
    html = _render(_rows(ledgers=frozenset({"contracts"})), period=PERIOD)
    assert lines_of(html) == split_up([*PERIOD, *_companions({"contracts"})])
    assert html.count('class="ln') == len(lines_of(html))


def test_chat_lines_are_masked_too():
    """Companion figures and period are masked like the pages, the whole line before it is
    shaped: `## 12345678 Z` splits into two pieces that are no NIF on their own."""
    html = _render(_rows(), lines=["## 12345678 Z", "   12345678Z: 1/2 = 50.000%  [x]"],
                   period=("## period: 12 345 678-Z",))
    assert lines_of(html) == ["## period: ****5678*", "## ****5678*",
                              "   ****5678*: 1/2 = 50.000%  [x]"]
    assert "12345678" not in html


@pytest.mark.parametrize("r", _WITHOUT_CARD, ids=("no question", "long one", "quota", "busy"))
def test_without_card_there_is_no_period_chip_or_pages_to_check(r):
    html = _render(r, lines=[], period=PERIOD)
    assert lines_of(html) == []
    assert 'class="chip-draft"' not in html and 'class="r-check"' not in html


@pytest.mark.parametrize("result", sorted(RESULT_TITLE))
def test_every_tableless_outcome_is_a_callout_with_title_and_error(result):
    r = flow.Response("and?", result, sql="SELECT <x>", error="failed <b>&",
                      model="fake", attempt_number=2, seconds=1.5)
    html = _render(r, lines=[])
    call = _between(html, '<div class="call bad" role="alert">', "</div></div>")
    assert f"<p>{RESULT_TITLE[result]}: </p>".replace("'", "&#39;") in call
    assert '<pre class="output">failed &lt;b&gt;&amp;</pre>' in call
    assert "<table" not in html
    assert _footer(html) == "fake · attempt 2 · 1.5 s"


def test_the_sql_review_has_its_title():
    # A reviewed first attempt without a retry is shown like the other outcomes.
    assert RESULT_TITLE["sent_back"] == "the SQL review sent it back to the model"


def test_no_sql_is_an_informative_callout():
    html = _render(_declined())
    assert '<div class="call info" role="note">' in html
    assert "<p>the data cannot answer this question</p>" in html
    assert "<table" not in html and '<details class="r-sql"' not in html


def test_the_flow_warning_shows_on_every_branch_and_is_escaped():
    for r in (_rows(warning="warning <i>"),
              flow.Response("q", "error", error="e", warning="warning <i>")):
        html = _render(r, lines=[])
        assert '<div class="call warning" role="note">' in html and "warning &lt;i&gt;" in html


def test_a_long_question_is_a_callout_without_card():
    r = flow.Response("", "question_too_long", error=LONG_QUESTION_MESSAGE)
    html = _render(r, value="a" * 501)
    assert '<div class="call warning" role="alert">' in html and LONG_QUESTION_MESSAGE in html
    assert 'class="card response"' not in html and "<table" not in html
    assert f'value="{"a" * 501}"' in html


DRAFT_CHIP = '<span class="chip-draft">Draft</span>'
CHECK_PAGES = ("/dossier", "/search", "/metrics", "/coverage")


def _check(html: str) -> str:
    return _between(html, '<aside class="r-check"', "</aside>")


@pytest.mark.parametrize("r", (_rows(), _declined(), *_TITLED), ids=lambda r: r.result)
def test_every_card_has_the_draft_chip_in_its_header(r):
    header = _between(_render(r, lines=[]), '<header class="r-header">', "</header>")
    assert header.count(DRAFT_CHIP) == 1


@pytest.mark.parametrize("r", (_rows(), *_TITLED), ids=lambda r: r.result)
def test_the_card_ends_with_the_pages_to_check(r):
    card = _card(_render(r, lines=[]))
    assert re.findall(r'<a href="(/[a-z]+)"', _check(card)) == list(CHECK_PAGES)
    # Before the footer: part of the answer, not a side note of the page.
    assert card.index('class="r-check"') < card.index('<footer class="r-footer">')


def test_if_the_model_declines_there_are_no_pages_to_check():
    # What the data lacks, no page has either.
    assert 'class="r-check"' not in _render(_declined())


def test_a_company_nif_in_the_question_links_to_its_dossier():
    html = _render(_rows(question="Which bodies gave aid to Q3918001C and to A08435356?"))
    links = re.findall(r'<a class="r-dossier" href="([^"]+)">([^<]+)</a>', _check(html))
    assert links == [("/dossier/Q3918001C", "Dossier of Q3918001C"),
                     ("/dossier/A08435356", "Dossier of A08435356")]


def test_neither_a_person_nor_a_buyer_links_to_a_dossier():
    # Even with an unmasked question, although the app masks it first.
    r = _rows(question="How much did 12345678Z, Q2826000H and A08435356 win?")
    block = _check(_render(r, without_link=frozenset({"Q2826000H"})))
    assert re.findall(r'class="r-dossier" href="([^"]+)"', block) == ["/dossier/A08435356"]
    assert "12345678Z" not in block and "5678" not in block


def test_without_nif_in_question_there_is_no_direct_dossier_link():
    assert 'class="r-dossier"' not in _check(_render(_rows()))


def test_the_page_says_the_answer_is_a_draft_without_a_figure():
    # The footer promises that no figure is added: no fixed text carries a number.
    html = _render(_rows(question="how many?"), lines=[])
    sub = _text(_between(html, '<p class="sub">', "</p>"))
    assert "draft" in sub and "often" in sub
    fixed = sub + _text(_check(html)) + _text(_between(_render(), '<ol class="steps"', "</ol>"))
    assert not re.search(r"\d", fixed)
