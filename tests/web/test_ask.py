"""The chat page over a database, with a fake translator."""

import json
from itertools import takewhile

import psycopg
import pytest
from fastapi.testclient import TestClient

from boe_agent.commands import metrics
from boe_agent.db.connection import connect_db
from boe_agent.chat import flow
from boe_agent.chat.translator import InvalidOutput, Translation
from boe_agent.web import app as web_app
from boe_agent.web import quota as quota_module
from boe_agent.web.reload import Loaded
from boe_agent.web.app import (
    TWO_LEDGERS_WARNING, NO_ROWS_WARNING, ONLY_ZEROS_WARNING, WARNING_CAPTION, Settings,
    create_app,
)
from tests.support.event_log import captured
from tests.chat.test_sql_review import LISTS
from tests.web.conftest import DNI, lines_of, split_up

pytestmark = pytest.mark.db


class Fake:
    """Answers `sql`, or raises it if it is an exception, and counts the calls."""

    name = "fake"
    calls = 0

    def __init__(self, sql, explanation="counts something"):
        self.sql = sql
        self.explanation = explanation

    def translate(self, messages, *, timeout):
        self.calls += 1
        if isinstance(self.sql, Exception):
            raise self.sql
        return Translation(self.sql, self.explanation, json.dumps({"sql": self.sql}), 10)


def _client(demo, sql, *, period=(), closed_lists=None, **settings):
    """A client of an app whose model is `sql`: a query, an exception or a translator."""
    translator = Fake(sql) if isinstance(sql, str | Exception) else sql
    loaded = Loaded(stamp=None, period=period, closed_lists=closed_lists or {})
    config = Settings(pages_dsn=demo["pages_dsn"], chat_dsn=demo["chat_dsn"],
                      translator=translator, schema_text="E", examples=(),
                      loaded=loaded, **settings)
    return TestClient(create_app(config))


def _ask(demo, sql, q="what?", **settings):
    return _client(demo, sql, **settings).get("/ask", params={"q": q}).text


def _get(client, q="how many?", **kwargs):
    return client.get("/ask", params={"q": q}, **kwargs)


def _card(html):
    return html.split('<article class="card response">')[1].split("</article>")[0]


def _table(html):
    return html.split("<table")[1].split("</table>")[0]


def _group_lines(html):
    """The lines that head a block of companion figures."""
    return [line for line in lines_of(html) if not line.startswith("   ")]


BOTH_GROUPS = ["companion figures [grants]:", "companion figures [contracts]:"]


def test_without_question_it_is_the_form(demo):
    html = _client(demo, "SELECT 1").get("/ask").text
    assert 'name="q"' in html and "the model is thinking" in html and "<table" not in html
    assert lines_of(html) == []                       # no companion figure without a question
    assert 'class="card response"' not in html


def test_an_answer(demo):
    with captured() as events:
        html = _ask(demo, "SELECT awardee_nif, own_amount FROM v_award", q="who?")
    assert '<span class="chip-model">The model</span><span>counts something</span>' in html
    assert "SELECT awardee_nif, own_amount FROM v_award" in html
    assert 'href="/dossier/A08435356"' in html            # an organisation's NIF is linked
    assert "12345678Z" not in html and "****5678*" in html   # a person's is masked
    # The companion figures, each a `.ln` with its exact line, in their own card.
    lines = lines_of(html)
    assert lines[0] == "companion figures [contracts]:" and len(lines) > 1
    assert all(line.startswith("   ") and "  [" in line for line in lines[1:])
    assert "companion figures [grants]:" not in lines
    assert html.count('class="ln') == len(lines)
    assert "Data quality" in html
    assert TWO_LEDGERS_WARNING not in html
    [record] = events.named("chat.question")
    assert record["result"] == "rows" and record["level"] == "INFO"
    assert record["ledgers"] == ["contracts"] and record["reviews"] == 0


def test_both_ledgers_carry_the_warning(demo):
    html = _ask(demo, "SELECT (SELECT count(*) FROM grants) AS c,"
                " (SELECT count(*) FROM v_award) AS k")
    assert TWO_LEDGERS_WARNING in html
    assert _group_lines(html) == BOTH_GROUPS


#: A `ledger` column that names one ledger does not narrow what the text of the SQL reads.
INVENTED_LEDGER_COLUMN = (
    "SELECT 'grants' AS ledger, (SELECT sum(aid_equivalent) FROM grants)"
    " + (SELECT sum(own_amount) FROM v_award) AS total")
VIEW_WITH_FOREIGN_TOTAL = (
    "SELECT p.*, g.aid FROM v_metric_procedure p CROSS JOIN"
    " (SELECT sum(aid_equivalent) AS aid FROM grants WHERE valid_to IS NULL) g")


@pytest.mark.parametrize("sql", (INVENTED_LEDGER_COLUMN, VIEW_WITH_FOREIGN_TOTAL),
                         ids=("invented ledger", "cross join"))
def test_a_ledger_column_does_not_hide_the_two_ledger_warning(demo, sql):
    with captured() as events:
        html = _ask(demo, sql)
    assert TWO_LEDGERS_WARNING in html
    assert _group_lines(html) == BOTH_GROUPS
    [record] = events.named("chat.question")
    assert record["ledgers"] == ["grants", "contracts"]


def test_more_than_two_hundred(demo):
    assert "more than 200 rows" in _ask(demo, "SELECT g FROM generate_series(1, 300) AS g")


def test_a_rejected_query_is_shown_with_its_rule(demo):
    html = _ask(demo, "DELETE FROM grants", q="delete")
    assert "DELETE FROM grants" in html and "does not start with SELECT, WITH or (" in html


def test_the_model_sql_is_escaped(demo):
    html = _ask(demo, "SELECT '<script>' AS x")
    # The page has its own `<script>`; what is watched is the model's text.
    assert "'<script>'" not in html and "&#39;&lt;script&gt;&#39;" in html


def test_without_model_it_says_so(demo):
    html = _get(demo["client"]).text
    assert "the demo started without a model" in html


def test_a_postgres_error_with_data_comes_out_masked(demo):
    # `invalid input syntax for type integer: "12345678Z"` repeats the value. The question
    # gives the DNI, or the NIF review would send the query back before Postgres speaks.
    html = _ask(demo, f"SELECT '{DNI}'::int", q=f"{DNI}?", budget=15.0)
    assert "Postgres rejected it" in html
    assert DNI not in html and "****5678*" in html


def test_the_sql_is_masked_but_not_linked(demo):
    html = _ask(demo, f"SELECT '{DNI}' AS a, 'A08435356' AS b")
    assert DNI not in html
    pre = html.split('<pre class="report-sql">')[1].split("</pre>")[0]
    assert "****5678*" in pre and "A08435356" in pre and "<a " not in pre


def test_the_explanation_is_masked_and_links_an_organisation(demo):
    html = _ask(demo, Fake("SELECT 1", explanation=f"lists {DNI} and A08435356"))
    assert DNI not in html and "****5678*" in html
    assert 'href="/dossier/A08435356"' in html


def test_the_raw_model_output_is_escaped_and_masked(demo):
    html = _ask(demo, InvalidOutput(f"<b>{DNI}</b>", 5))
    assert "the model&#39;s output is not the requested JSON" in html
    assert "<b>" not in html and "&lt;b&gt;" in html
    assert DNI not in html and "****5678*" in html


def test_the_columns_are_masked(demo):
    html = _ask(demo, f'SELECT 1 AS "{DNI}"')
    assert DNI not in html and "****5678*" in html


@pytest.mark.parametrize("length, cut", ((500, False), (600, True)))
def test_a_cell_is_cut_at_500_with_an_ellipsis(demo, length, cut):
    html = _ask(demo, f"SELECT repeat('a', {length}) AS x")
    assert "a" * 500 in html and "a" * 501 not in html
    assert ("a" * 500 + "…" in html, "…" in _table(html)) == (cut, cut)


def test_the_cut_does_not_leave_half_a_dni(demo):
    # The cut splits the mask (`****5678*`): what is left is already masked, never the DNI.
    table = _table(_ask(demo, f"SELECT repeat('x', 494) || ' {DNI}' AS x"))
    assert "5678" not in table and "1234" not in table and "****5…" in table


def test_the_cut_does_not_create_a_dni_where_there_was_none(demo):
    # `12345678Z999` is one word of 12; cut at 500 it would leave `12345678Z`.
    table = _table(_ask(demo, f"SELECT repeat('y', 490) || ' {DNI}999' AS x"))
    assert DNI not in table and "****5678*" in table


def test_a_first_attempt_without_time_to_retry_shows_the_warning(demo):
    # A Postgres error on a 15 s budget leaves under 20 s, so there is no second attempt.
    html = _ask(demo, "SELECT 1/0", budget=15.0)
    assert flow.OUT_OF_TIME_MESSAGE.format(seconds=15) in html
    assert "Postgres rejected it" in html


def test_the_unknown_ledgers_warning_shows_with_the_rows(demo, monkeypatch):
    warning = f"which ledgers it read is unknown: value {DNI}"
    monkeypatch.setattr(web_app.flow, "ask", lambda *a, **k: flow.Response(
        "q", "rows", sql="SELECT 1", columns=("x",), rows=((1,),), warning=warning))
    html = _ask(demo, "SELECT 1")
    assert "which ledgers it read is unknown" in html
    assert DNI not in html and "****5678*" in html
    assert "companion figures" not in html


def test_slow_coverage_shows_rows_with_warning_and_no_companions(demo, monkeypatch):
    # Without coverage the card draws no empty `companion figures [...]:` header.
    def slow(conn, ledgers_):
        raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")

    monkeypatch.setattr(flow.execution, "coverage_of", slow)
    html = _ask(demo, "SELECT awardee_nif FROM v_award LIMIT 1")
    assert flow.SLOW_COVERAGE_MESSAGE.format(row_limit="30s") in html
    assert "A08435356" in html and "not responding" not in html
    assert lines_of(html) == []


# A longer question would truncate the schema out of the prompt.


def test_a_501_character_question_does_not_reach_the_model(demo):
    translator = Fake("SELECT 1")
    q = "a" * 501
    html = _ask(demo, translator, q=q)
    assert "the question is too long: at most 500 characters" in html
    assert translator.calls == 0
    assert f'value="{q}"' in html                       # the text stays in the box


def test_a_500_character_question_reaches_the_model(demo):
    translator = Fake("SELECT 1")
    html = _ask(demo, translator, q="a" * 500)
    assert translator.calls == 1
    assert "too long" not in html and "<table" in html


EXPENSIVE = "SELECT count(*) AS n FROM grants a, grants b"


def test_an_expensive_query_is_shown_with_its_title(demo):
    html = _ask(demo, EXPENSIVE, max_cost=1.0)
    assert web_app.RESULT_TITLE["too_expensive"] in html
    assert "estimated cost" in html and "the maximum is 1" in html and "<table" not in html


def _quota(per_minute, per_day):
    return quota_module.Quota(per_minute=per_minute, per_day=per_day, clock=lambda: 1000.0)


def _with_quota(demo, quota, sql="SELECT 1 AS n", **settings):
    return _client(demo, sql, quota=quota, **settings)


def test_the_third_question_in_a_minute_is_a_429_with_retry_after(demo):
    client = _with_quota(demo, _quota(2, 500))
    for _ in range(2):
        assert _get(client).status_code == 200
    r = _get(client)
    assert r.status_code == 429 and r.headers["retry-after"] == "60"
    assert web_app.MINUTE_QUOTA_MESSAGE.format(seconds=60) in r.text
    assert 'value="how many?"' in r.text and "<table" not in r.text


def test_an_exhausted_day_is_a_429_that_says_so(demo):
    client = _with_quota(demo, _quota(100, 1))
    assert _get(client).status_code == 200
    r = _get(client)
    assert r.status_code == 429 and r.headers["retry-after"] == str(86_400 - 1000)
    # The apostrophe of the message is escaped in the page.
    assert web_app.DAY_QUOTA_MESSAGE.replace("'", "&#39;") in r.text


def test_what_does_not_reach_the_model_spends_no_quota(demo):
    client = _with_quota(demo, _quota(1, 500))
    client.get("/ask")                                   # the empty form
    client.get("/ask", params={"q": "a" * 501})          # too long
    assert _get(client).status_code == 200
    without_model = TestClient(create_app(Settings(
        pages_dsn=demo["pages_dsn"], chat_dsn=demo["chat_dsn"], quota=_quota(1, 500))))
    for _ in range(2):
        r = _get(without_model)
        assert r.status_code == 200 and "the demo started without a model" in r.text


def test_a_taken_slot_is_a_503_without_waiting(demo):
    quota = _quota(6, 500)
    translator = Fake("SELECT 1 AS n")
    client = _with_quota(demo, quota, translator)
    with quota.slot():
        r = _get(client)
    assert r.status_code == 503 and r.headers["retry-after"] == "5"
    assert web_app.BUSY_MESSAGE in r.text and translator.calls == 0
    assert _get(client).status_code == 200


def test_a_503_for_the_slot_does_not_spend_quota(demo):
    quota = _quota(1, 1)
    client = _with_quota(demo, quota)
    with quota.slot():
        for _ in range(3):
            assert _get(client).status_code == 503
    assert _get(client).status_code == 200   # the only question of the day gets in


def test_a_copy_down_is_a_503_that_does_not_spend_quota(demo):
    # Only what would reach the model counts: the 503 goes out before the quota.
    quota = _quota(1, 1)
    dead = "postgresql://x:x@127.0.0.1:1/x"
    down = TestClient(create_app(Settings(
        pages_dsn=dead, chat_dsn=dead,
        translator=Fake("SELECT 1 AS n"), schema_text="E", examples=(), quota=quota)))
    for _ in range(2):
        assert _get(down).status_code == 503
    assert _get(_with_quota(demo, quota)).status_code == 200


def test_a_429_logs_its_rejection_with_the_quota_reason(demo):
    client = _with_quota(demo, _quota(1, 500))
    with captured() as events:
        assert _get(client).status_code == 200
        assert _get(client).status_code == 429
    assert [(e["reason"], e["status"]) for e in events.named("chat.rejection")] == [
        ("quota_minute", 429)]
    assert len(events.named("chat.question")) == 1
    assert "testclient" not in events.text            # the visitor's address is not logged


def test_the_address_may_come_from_a_header(demo):
    client = _with_quota(demo, _quota(1, 500), ip_header="X-Forwarded-For")

    def status_from(value):
        return _get(client, headers={"X-Forwarded-For": value}).status_code
    assert status_from("1.1.1.1, 9.9.9.9") == 200
    assert status_from("2.2.2.2") == 200
    assert status_from("1.1.1.1") == 429


def test_without_a_configured_header_the_header_does_not_count(demo):
    client = _with_quota(demo, _quota(1, 500))
    assert _get(client, headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    assert _get(client, headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 429


def test_typed_question_comes_out_masked_and_is_not_logged_whole(demo):
    with captured() as events:
        html = _ask(demo, "SELECT 1 AS n", q=f"what did {DNI} get?")
    assert DNI not in html and "****5678*" in html
    [record] = events.named("chat.question")          # the line is there: nothing is skipped
    assert DNI not in events.text and "****5678*" in record["question"]
    assert "<table" in html                            # the answer is complete


def test_typed_email_phone_and_iban_do_not_reach_the_log(demo):
    q = "what did ana@x.es, 612345678, ES9121000418450200051332 get?"
    with captured() as events:
        html = _ask(demo, "SELECT 1 AS n", q=q)
    [record] = events.named("chat.question")
    for raw in ("ana@x.es", "612345678", "ES9121000418450200051332"):
        assert raw not in events.text
    assert record["question"] == "what did [email], [phone], [IBAN] get?"
    assert "<table" in html


@pytest.mark.parametrize("separator", ("\n", "\t", "\r", "\r\n"))
@pytest.mark.parametrize("shape, raw", (
    ("12345678Z", "12345678"), ("X1234567L", "1234567"), ("12.345.678-Z", "12.345.678"),
))
def test_the_log_redacts_before_escaping_a_newline(demo, separator, shape, raw):
    # `json.dumps` writes a newline as `\n`, and a mask over the written line would not see
    # the left edge of `\n12345678Z`: question and SQL are masked before the line is written.
    translator = Fake(f"SELECT 1 AS n WHERE 'of{separator}{shape}' <> ''")
    with captured() as events:
        _ask(demo, translator, q=f"grants of{separator}{shape}")
    [record] = events.named("chat.question")
    assert raw not in events.text
    assert raw not in record["question"] and "****" in record["question"]
    assert raw not in record["sql"] and "****" in record["sql"]
    assert record["result"] == "rows"


def test_a_buyer_is_not_linked_and_a_company_is(demo):
    translator = Fake("SELECT buyer_nif, 'A08435356' AS company FROM buyers",
                      explanation="the buyer Q2826000H and the company A08435356")
    html = _ask(demo, translator)
    assert "Q2826000H" in html
    assert 'href="/dossier/Q2826000H"' not in html
    assert 'href="/dossier/A08435356"' in html


def _metrics_period_block(admin):
    """The first lines of `commands.metrics` without a period, up to the first view."""
    data = metrics.read_metrics(admin)
    report = metrics.report_lines(data.rows, data.companions, metrics.measures(),
                                  in_period=data.in_period,
                                  page_companions=data.page_companions)
    return list(takewhile(lambda line: not line.startswith("## v_metric_"), report))


def test_period_read_at_startup_is_the_metrics_block_and_ends_card(demo):
    conn = connect_db(demo["pages_dsn"])
    try:
        period = web_app.read_loaded_period(conn)
    finally:
        conn.close()
    expected = _metrics_period_block(demo["admin"])
    assert expected[0] == "## period: everything loaded, no month filter"
    assert list(period) == expected
    html = _ask(demo, "SELECT count(*) AS n FROM grants", period=period)
    assert lines_of(_card(html)) == split_up(expected)


def test_the_period_is_not_read_on_every_question(demo, monkeypatch):
    """It is read once, at startup, like the schema text: each card draws the one in
    `Settings`, not one read with the question."""
    monkeypatch.setattr(web_app, "read_loaded_period",
                        lambda conn: pytest.fail("the period was read with a question"))
    client = _client(demo, "SELECT 1 AS n", period=("## period: from the settings",))
    for _ in range(2):
        assert lines_of(_card(_get(client).text)) == ["## period: from the settings"]


def test_a_row_of_zeros_has_its_warning_and_is_logged_as_warning(demo):
    with captured() as events:
        html = _ask(demo, "SELECT count(*) AS n, sum(aid_equivalent) AS s FROM grants"
                    " WHERE level1 = 'MINISTERIO'")
    assert ONLY_ZEROS_WARNING in html and NO_ROWS_WARNING not in html
    assert 'class="dot is_empty"' in html and "<table" in html
    [record] = events.named("chat.question")
    assert record["level"] == "WARNING" and record["empty"] is True
    assert (record["result"], record["rows"]) == ("rows", 1)


def test_without_rows_it_carries_the_other_warning(demo):
    with captured() as events:
        html = _ask(demo, "SELECT beneficiary_nif FROM grants WHERE level1 = 'MINISTERIO'")
    assert NO_ROWS_WARNING in html and ONLY_ZEROS_WARNING not in html
    [record] = events.named("chat.question")
    assert record["level"] == "WARNING" and record["empty"] is True and record["rows"] == 0


def test_an_answer_with_something_stays_at_info_without_warning(demo):
    with captured() as events:
        html = _ask(demo, "SELECT count(*) AS n FROM grants")
    assert ONLY_ZEROS_WARNING not in html and 'class="dot"' in html
    [record] = events.named("chat.question")
    assert record["level"] == "INFO" and record["empty"] is False
    assert record["caveats"] == 0


def test_flagged_sql_run_on_second_attempt_is_noted_on_the_card(demo):
    # The fake answers the same twice: the review sends it back and then it runs as it is.
    with captured() as events:
        html = _ask(demo, "SELECT count(*) AS n FROM buyer_totals WHERE buyer = 'x'")
    assert f"{WARNING_CAPTION}: buyer is compared as is" in html
    assert "search_buyers" in html and "attempt 2" in html
    [record] = events.named("chat.question")
    assert record["caveats"] == 1 and record["reviews"] == 2


def test_the_closed_lists_from_settings_reach_the_review(demo):
    sql = "SELECT count(*) AS n FROM current_grants WHERE administration_level = 'MINISTERIO'"
    html = _ask(demo, sql, closed_lists=LISTS)
    assert f"{WARNING_CAPTION}: administration_level cannot be &#39;MINISTERIO&#39;" in html
    assert "AUTONOMICA, ESTADO, LOCAL or OTROS" in html and ONLY_ZEROS_WARNING in html
    assert WARNING_CAPTION not in _ask(demo, sql)   # without lists there is nothing to warn of


def test_an_unanswered_retry_states_the_cause(demo):
    class Down(Fake):
        def translate(self, messages, *, timeout):
            if self.calls == 1:
                raise flow.ModelNotResponding("http://x:1", "ReadTimeout")
            return super().translate(messages, timeout=timeout)

    html = _ask(demo, Down("SELECT 1/0"))
    assert flow.FAILED_RETRY_MESSAGE.format(
        cause="the model does not respond at http://x:1 (ReadTimeout)") in html
    assert "Postgres rejected it" in html and "budget" not in html
