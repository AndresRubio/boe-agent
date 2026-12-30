"""One question from start to end, with a fake translator."""

import json
from decimal import Decimal

import psycopg
import pytest

from boe_agent.db.connection import connect_db
from boe_agent.chat import schema, flow, sql_review
from boe_agent.chat.translator import ModelNotResponding, InvalidOutput, Translation
from tests.support.demo_database import apply_roles, role_dsn
from tests.chat.test_sql_review import LISTS

pytestmark = pytest.mark.db


class Fake:
    """Returns, call by call, what it was given; an exception is raised."""

    name = "fake"

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    def translate(self, messages, *, timeout):
        self.calls.append((messages, timeout))
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        return output


def _t(sql, explanation="does something"):
    return Translation(sql, explanation, json.dumps({"sql": sql}), 1000)


@pytest.fixture
def ask(migrated_connection, container_dsn):
    apply_roles(migrated_connection)
    dsn = role_dsn(container_dsn, migrated_connection.info.dbname, schema.CHAT_ROLE)

    def _ask(translator, **extra):
        # `connect_chat` can be swapped for a failing one, and `question` for one giving the NIF
        # the SQL uses, which the NIF review reads.
        connect_chat = extra.pop("connect_chat", None) or (lambda: connect_db(dsn))
        return flow.ask(extra.pop("question", "¿pregunta?"), translator=translator,
                        connect_chat=connect_chat,
                        schema_text="SCHEMA", examples=(), **extra)
    _ask.dsn = dsn
    return _ask


def _clock(*hours):
    """A clock that gives each time once; one read too many fails with StopIteration."""
    it = iter(hours)
    return lambda: next(it)


def _rushed_first_attempt(dsn):
    """A `connect_chat` whose first connection cuts at 200 ms. `flow` opens one per attempt, so
    the second keeps the role's 10 s."""
    opened = []

    def connect_chat():
        conn = connect_db(dsn)
        if not opened:
            conn.execute("SET statement_timeout = '200ms'")
            conn.commit()
        opened.append(conn)
        return conn
    return connect_chat


def test_an_answer_with_rows(ask):
    r = ask(Fake(_t("SELECT 'contracts' AS ledger, 1 AS n")))
    assert (r.result, r.attempt_number, r.rows, r.ledgers) == ("rows", 1, (("contracts", 1),),
                                                               {"contracts"})
    assert r.coverage and {f[0] for f in r.coverage} == {"contracts"}


def test_a_non_text_ledger_column_does_not_escape(ask):
    # A Postgres array comes as a list, which is not hashable: the answer still comes out, and
    # the ledgers are read from the text or the plan.
    r = ask(Fake(_t("SELECT ARRAY['contracts'] AS ledger")))
    assert r.result == "rows"


def test_no_sql(ask):
    r = ask(Fake(_t(None, "cannot")))
    assert (r.result, r.explanation, r.sql) == ("without_sql", "cannot", None)


def test_rejected_without_retry(ask):
    fake = Fake(_t("DELETE FROM grants"))
    r = ask(fake)
    assert (r.result, r.error) == ("refused", "does not start with SELECT, WITH or (")
    assert len(fake.calls) == 1


def test_a_postgres_error_and_a_good_retry(ask):
    fake = Fake(_t("SELECT nothing FROM grants"), _t("SELECT count(*) AS n FROM grants"))
    r = ask(fake)
    assert (r.result, r.attempt_number) == ("rows", 2)
    second = fake.calls[1][0]
    assert "nothing" in second[-1].content            # the error goes back to the model
    assert r.ledgers == {"grants"}


def test_invalid_output_and_a_good_retry(ask):
    r = ask(Fake(InvalidOutput("garbage", 10), _t("SELECT 1 AS n")))
    assert (r.result, r.attempt_number) == ("rows", 2)


def test_two_failures(ask):
    r = ask(Fake(_t("SELECT nothing"), _t("SELECT neither")))
    assert (r.result, r.attempt_number, r.sql) == ("error", 2, "SELECT neither")
    assert "neither" in r.error


def test_two_invalid_outputs(ask):
    r = ask(Fake(InvalidOutput("a", 1), InvalidOutput("b", 1)))
    assert (r.result, r.error) == ("invalid_output", "b")


def test_a_postgres_timeout_is_retried(ask):
    r = ask(Fake(_t("SELECT pg_sleep(0.5)"), _t("SELECT 1 AS n")),
            connect_chat=_rushed_first_attempt(ask.dsn))
    assert (r.result, r.attempt_number) == ("rows", 2)


def test_the_model_does_not_respond(ask):
    r = ask(Fake(ModelNotResponding("http://x:1", "ConnectError")))
    assert (r.result, r.error) == ("model", "the model does not respond at http://x:1")


def test_the_budget_is_shared_out_and_runs_out(ask):
    # The clock is read at the start, before each call and at the end. At 125 s nothing is left.
    fake = Fake(_t("SELECT nothing"), _t("SELECT 1"))
    r = ask(fake, budget=120.0, clock=_clock(0.0, 0.0, 125.0, 125.0))
    assert fake.calls[0][1] == 120.0
    assert len(fake.calls) == 1                    # no time left for the retry
    assert (r.result, r.sql) == ("error", "SELECT nothing")   # the first attempt, as it was
    assert r.warning == flow.OUT_OF_TIME_MESSAGE.format(seconds=120.0)


def test_budget_spent_before_the_first_attempt(ask):
    fake = Fake(_t("SELECT 1"))
    r = ask(fake, budget=120.0, clock=_clock(0.0, 121.0, 121.0))
    assert (fake.calls, r.result, r.sql) == ([], "model", None)
    assert r.error == flow.OUT_OF_TIME_MESSAGE.format(seconds=120.0)


def test_with_15_s_left_there_is_no_second_attempt(ask):
    # Under MIN_RETRY (20 s) a second attempt has nothing to work with.
    fake = Fake(_t("SELECT nothing"), _t("SELECT 1 AS n"))
    r = ask(fake, budget=120.0, clock=_clock(0.0, 0.0, 105.0, 105.0))
    assert len(fake.calls) == 1
    assert (r.result, r.attempt_number, r.sql) == ("error", 1, "SELECT nothing")
    assert "nothing" in r.error
    assert r.warning == flow.OUT_OF_TIME_MESSAGE.format(seconds=120.0)


def test_with_exactly_20_s_left_there_is_a_second_attempt(ask):
    fake = Fake(_t("SELECT nothing"), _t("SELECT 1 AS n"))
    r = ask(fake, budget=120.0, clock=_clock(0.0, 0.0, 100.0, 100.0))
    assert [timeout for _, timeout in fake.calls] == [120.0, 20.0]
    assert (r.result, r.attempt_number, r.warning) == ("rows", 2, None)


def test_the_model_does_not_respond_on_the_second_attempt(ask):
    # The first attempt is shown with the warning, not a "model" error without SQL.
    fake = Fake(_t("SELECT nothing"), ModelNotResponding("http://x:1", "ReadTimeout"))
    r = ask(fake)
    assert len(fake.calls) == 2
    assert (r.result, r.attempt_number, r.sql) == ("error", 1, "SELECT nothing")
    assert "nothing" in r.error
    assert r.warning == flow.FAILED_RETRY_MESSAGE.format(
        cause="the model does not respond at http://x:1 (ReadTimeout)")
    assert "ReadTimeout" in r.warning and "budget" not in r.warning


def test_a_database_down_on_connect_is_not_retried(ask):
    def down():
        raise psycopg.OperationalError("connection refused")

    fake = Fake(_t("SELECT 1 AS n"), _t("SELECT 2 AS n"))
    r = ask(fake, connect_chat=down)
    assert (r.result, r.error) == ("error", "the demo database is not responding")
    assert r.sql == "SELECT 1 AS n"
    assert len(fake.calls) == 1


def test_a_connection_lost_on_execute_is_not_retried(ask):
    def closed():
        conn = connect_db(ask.dsn)
        conn.close()                  # execute and both rollbacks fail with OperationalError
        return conn

    fake = Fake(_t("SELECT 1 AS n"), _t("SELECT 2 AS n"))
    r = ask(fake, connect_chat=closed)
    assert (r.result, r.error) == ("error", "the demo database is not responding")
    assert len(fake.calls) == 1


def test_the_retry_after_a_timeout_asks_for_a_cheaper_query(ask):
    fake = Fake(_t("SELECT pg_sleep(0.5)"), _t("SELECT 1 AS n"))
    ask(fake, connect_chat=_rushed_first_attempt(ask.dsn))
    assert "write a cheaper one" in fake.calls[1][0][-1].content


def test_more_than_two_hundred(ask):
    r = ask(Fake(_t("SELECT g FROM generate_series(1, 500) AS g")))
    assert (len(r.rows), r.has_more) == (200, True)


def test_both_ledgers(ask):
    r = ask(Fake(_t("SELECT (SELECT count(*) FROM grants) AS c,"
                    " (SELECT count(*) FROM v_award) AS k")))
    assert r.ledgers == {"grants", "contracts"}


EXPENSIVE = "SELECT count(*) AS n FROM grants a, grants b"


def test_an_expensive_query_is_retried_with_the_hint(ask):
    # With a tiny maximum the cartesian product does not run.
    fake = Fake(_t(EXPENSIVE), _t("SELECT 1 AS n"))
    r = ask(fake, max_cost=1.0)
    assert (r.result, r.attempt_number) == ("rows", 2)
    hint = fake.calls[1][0][-1].content
    assert "too expensive" in hint and "write a cheaper one" in hint


def test_two_expensive_queries(ask):
    r = ask(Fake(_t(EXPENSIVE), _t(EXPENSIVE)), max_cost=1.0)
    assert (r.result, r.attempt_number, r.sql) == ("too_expensive", 2, EXPENSIVE)
    assert "estimated cost" in r.error and "the maximum is 1" in r.error


def test_the_default_maximum_lets_the_demo_queries_through(ask):
    r = ask(Fake(_t("SELECT count(*) AS n FROM grants")))
    assert r.result == "rows"


def test_an_unreadable_plan_is_an_error_without_retry(ask, monkeypatch):
    from boe_agent.chat import execution
    monkeypatch.setattr(execution, "plan", lambda conn, sql: [{"Plan": {}}])
    fake = Fake(_t("SELECT 1 AS n"), _t("SELECT 2 AS n"))
    r = ask(fake)
    assert (r.result, r.attempt_number) == ("error", 1) and "Total Cost" in r.error
    assert len(fake.calls) == 1


def test_a_single_explain_per_question(ask, monkeypatch):
    # `ledgers` uses the gate's plan: there is no second EXPLAIN.
    from boe_agent.chat import execution
    original, occurrences = execution.plan, []

    def count_the_plan(conn, sql):
        occurrences.append(sql)
        return original(conn, sql)
    monkeypatch.setattr(execution, "plan", count_the_plan)
    r = ask(Fake(_t("SELECT 1 AS n")))   # no `ledger` column and no name: the plan
    assert r.result == "rows" and len(occurrences) == 1


def test_the_log_line(ask):
    r = ask(Fake(_t("SELECT 1 AS n")))
    line = json.loads(flow.log_line(r))
    assert set(line) == {"question", "sql", "result", "rows", "seconds", "model", "attempt",
                         "empty"}
    assert line["empty"] is False


def test_a_postgres_error_outside_execution_does_not_escape(ask, monkeypatch):
    """`ask` never raises: a coverage failure (the view dropped or revoked while the app runs)
    ends in `error` with the class only."""
    def without_view(conn, ledgers_):
        raise psycopg.errors.UndefinedTable("relation \"v_coverage\" does not exist")

    monkeypatch.setattr(flow.execution, "coverage_of", without_view)
    fake = Fake(_t("SELECT 1 AS n FROM v_award LIMIT 1"))
    r = ask(fake)
    assert (r.result, r.error) == ("error", "UndefinedTable")
    assert len(fake.calls) == 1


def test_coverage_over_its_limit_keeps_the_rows(ask, monkeypatch):
    """`QueryCanceled` is an `OperationalError`: slow coverage read as "database down" would throw
    away a good answer. The rows stay, without coverage, and the warning says the limit."""
    def slow(conn, ledgers_):
        raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")

    monkeypatch.setattr(flow.execution, "coverage_of", slow)
    fake = Fake(_t("SELECT 'grants' AS ledger, 1 AS n"), _t("SELECT 2 AS n"))
    r = ask(fake)
    assert (r.result, r.rows, r.coverage) == ("rows", (("grants", 1),), ())
    assert r.ledgers == {"grants"} and r.error is None
    assert r.warning == flow.SLOW_COVERAGE_MESSAGE.format(row_limit=flow.execution.COVERAGE_LIMIT)
    assert flow.execution.COVERAGE_LIMIT in r.warning and "not responding" not in r.warning
    assert len(fake.calls) == 1


def test_a_connection_lost_in_coverage_is_still_database_down(ask, monkeypatch):
    def lost(conn, ledgers_):
        raise psycopg.OperationalError("server closed the connection unexpectedly")

    monkeypatch.setattr(flow.execution, "coverage_of", lost)
    fake = Fake(_t("SELECT 'grants' AS ledger, 1 AS n"), _t("SELECT 2 AS n"))
    r = ask(fake)
    assert (r.result, r.error, r.warning) == ("error", flow.DATABASE_DOWN_MESSAGE, None)
    assert len(fake.calls) == 1


# --- The SQL review before running ----------------------------------------------------------

NAME = "SELECT count(*) AS n FROM current_grants WHERE administration = 'Barcelona'"
GOOD_NAME = ("SELECT count(*) AS n FROM current_grants WHERE grantor_id IN"
             " (SELECT id FROM search_grantors('barcelona'))")


def test_aggregate_only_group_by_is_removed_and_runs_first_time(ask):
    fake = Fake(_t("SELECT count(*) AS n FROM grants GROUP BY 1"))
    r = ask(fake)
    assert (r.result, r.attempt_number, r.sql) == ("rows", 1, "SELECT count(*) AS n FROM grants")
    assert r.reviews == ("attempt 1: group by removed",)
    assert len(fake.calls) == 1


def test_a_name_compared_as_is_goes_back_without_touching_the_db(ask):
    fake = Fake(_t(NAME), _t(GOOD_NAME))
    opened = []

    def counted():
        opened.append(1)
        return connect_db(ask.dsn)
    r = ask(fake, connect_chat=counted)
    assert (r.result, r.attempt_number, r.sql) == ("rows", 2, GOOD_NAME)
    assert len(opened) == 1                         # only the second attempt connected
    hint = fake.calls[1][0][-1].content
    assert "search_grantors" in hint
    assert r.reviews == ("attempt 1: name compared as is",)


def test_on_the_second_attempt_flagged_sql_runs_anyway(ask):
    fake = Fake(_t(NAME), _t(NAME))
    r = ask(fake)
    assert (r.result, r.attempt_number, r.sql) == ("rows", 2, NAME)
    assert r.reviews == ("attempt 1: name compared as is",
                         "attempt 2: name compared as is")


def test_without_time_to_retry_the_review_is_shown(ask):
    fake = Fake(_t(NAME), _t(GOOD_NAME))
    r = ask(fake, budget=120.0, clock=_clock(0.0, 0.0, 105.0, 105.0))
    assert len(fake.calls) == 1
    assert (r.result, r.attempt_number, r.sql) == ("sent_back", 1, NAME)
    assert "search_grantors" in r.error
    assert r.warning == flow.OUT_OF_TIME_MESSAGE.format(seconds=120.0)


def test_if_the_model_does_not_answer_the_retry_the_review_shows(ask):
    fake = Fake(_t(NAME), ModelNotResponding("http://x:1", "ReadTimeout"))
    r = ask(fake)
    assert (r.result, r.attempt_number, r.sql) == ("sent_back", 1, NAME)
    assert r.warning == flow.FAILED_RETRY_MESSAGE.format(
        cause="the model does not respond at http://x:1 (ReadTimeout)")


#: p10 as qwen2.5-coder 3b answered it, and p10's reference.
P10_UNION = ("SELECT sum(aid_equivalent) AS aid_equivalent FROM grants WHERE"
             " beneficiary_nif = 'A28006104' AND valid_to IS NULL UNION SELECT sum(own_amount)"
             " AS own_amount FROM v_award WHERE awardee_nif = 'A28006104'")
GOOD_P10 = ("SELECT grants_euros, contracts_euros FROM v_metric_overlap"
            " WHERE nif = 'A28006104'")


def test_the_union_of_both_ledgers_goes_back_to_the_model_once(ask):
    fake = Fake(_t(P10_UNION), _t(GOOD_P10))
    r = ask(fake, question="¿y A28006104?")
    assert (r.result, r.attempt_number, r.sql) == ("rows", 2, GOOD_P10)
    assert "CROSS JOIN" in fake.calls[1][0][-1].content
    assert r.reviews == ("attempt 1: two ledgers in one column",)


def test_with_nothing_to_review_there_are_no_reviews(ask):
    assert ask(Fake(_t("SELECT 1 AS n"))).reviews == ()


# --- Finding nothing, and what a retry does not fix -----------------------------------------


def test_without_rows_the_answer_is_empty(ask):
    r = ask(Fake(_t("SELECT 1 AS n WHERE false")))
    assert (r.result, r.rows, r.is_empty) == ("rows", (), True)
    assert json.loads(flow.log_line(r))["empty"] is True


def test_a_row_of_zeros_and_nulls_is_empty(ask):
    # What `count` and `sum` give when the filter matches nothing.
    r = ask(Fake(_t("SELECT count(*) AS n, sum(aid_equivalent) AS s, 0.0::numeric AS d"
                    " FROM grants WHERE false")))
    assert (r.result, r.rows, r.is_empty) == ("rows", ((0, None, Decimal("0.0")),), True)


@pytest.mark.parametrize("sql", (
    "SELECT 0 AS n, 'x' AS t",
    "SELECT false AS b",                       # a boolean is not a zero
    "SELECT 0 AS a UNION ALL SELECT 1",
    "SELECT '' AS t",                          # empty text: something to see
))
def test_a_row_with_something_is_not_empty(ask, sql):
    r = ask(Fake(_t(sql)))
    assert (r.result, r.is_empty) == ("rows", False)


def test_flagged_sql_run_on_the_second_attempt_says_so(ask):
    r = ask(Fake(_t(NAME), _t(NAME)))
    assert (r.result, r.attempt_number) == ("rows", 2)
    assert r.caveats == sql_review.caveats(sql_review.review(NAME))
    assert len(r.caveats) == 1 and "search_grantors" in r.caveats[0]


def test_what_runs_on_the_first_attempt_has_no_caveats(ask):
    assert ask(Fake(_t(GOOD_NAME))).caveats == ()


def test_the_union_of_both_ledgers_does_not_repeat_its_warning(ask):
    # The card has its own warning for it.
    r = ask(Fake(_t(P10_UNION), _t(P10_UNION)), question="¿y A28006104?")
    assert (r.result, r.attempt_number, r.caveats) == ("rows", 2, ())


def test_if_the_model_declines_the_retry_the_first_attempt_shows(ask):
    fake = Fake(_t("SELECT nothing"), _t(None, "the data does not say"))
    r = ask(fake)
    assert (r.result, r.attempt_number, r.sql) == ("error", 1, "SELECT nothing")
    assert r.warning == flow.FAILED_RETRY_MESSAGE.format(
        cause="the model declined: the data does not say")
    assert len(fake.calls) == 2


def test_if_the_retry_is_not_the_json_the_first_attempt_shows(ask):
    r = ask(Fake(_t("SELECT nothing"), InvalidOutput("garbage", 1)))
    assert (r.result, r.attempt_number, r.sql) == ("error", 1, "SELECT nothing")
    assert r.warning == flow.FAILED_RETRY_MESSAGE.format(cause="the output is not the requested JSON")


def test_a_declined_retry_after_invalid_output_is_no_sql(ask):
    # With no query to keep, the second attempt is what is shown.
    r = ask(Fake(InvalidOutput("a", 1), _t(None, "no")))
    assert (r.result, r.attempt_number, r.warning) == ("without_sql", 2, None)


def test_the_closed_lists_reach_the_review(ask):
    fake = Fake(_t("SELECT count(*) AS n FROM current_grants WHERE administration_level = 'MINISTERIO'"),
                _t("SELECT count(*) AS n FROM current_grants WHERE administration_level = 'ESTADO'"))
    r = ask(fake, closed_lists=LISTS)
    assert (r.result, r.attempt_number) == ("rows", 2)
    assert r.reviews == ("attempt 1: value outside the closed list",)
    assert "AUTONOMICA, ESTADO, LOCAL or OTROS" in fake.calls[1][0][-1].content


def test_without_lists_the_value_is_not_checked(ask):
    fake = Fake(_t("SELECT count(*) AS n FROM current_grants WHERE administration_level = 'MINISTERIO'"))
    r = ask(fake)
    assert (r.result, r.attempt_number, r.reviews, r.is_empty) == ("rows", 1, (), True)


def test_the_question_reaches_the_review(ask):
    fake = Fake(_t("SELECT count(*) AS n FROM v_award WHERE awardee_nif = 'A08435356'"),
                _t("SELECT 1 AS n"))
    r = ask(fake)
    assert r.reviews == ("attempt 1: nif the question does not give",)
    assert "A08435356" in fake.calls[1][0][-1].content
