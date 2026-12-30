"""The schema the model reads comes from the catalogue, as the chat role sees it."""

import re

import pytest
from psycopg.sql import SQL, Literal

from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.chat import execution, schema, instructions
from tests.support.demo_database import apply_roles, role_dsn

pytestmark = pytest.mark.db


@pytest.mark.usefixtures("migrated_connection")
def test_the_text(db_connection, container_dsn):
    apply_roles(db_connection)
    conn = connect_db(role_dsn(container_dsn, db_connection.info.dbname, schema.CHAT_ROLE))
    try:
        text = schema.schema_text_of(conn)
    finally:
        conn.close()
    for relation in schema.CHAT_RELATIONS:
        assert f"\n{relation} — " in f"\n{text}", relation
    assert "\nl0_documents — " not in f"\n{text}"     # the day is in v_published_notice
    assert "own_amount" in text and "aid_equivalent" in text
    assert not re.search(r"\bcontent\b", text)     # not the text of a notice (content_hash is fine)
    assert "\ncontracts — " not in f"\n{text}"       # the table only the definer reads
    # Columns left out of the chat are not among their relation's.
    lines = text.split("\n")
    for relation, outside in schema.NON_CHAT_COLUMNS.items():
        (i,) = [n for n, line in enumerate(lines) if line.startswith(f"{relation} — ")]
        columns = {c.split(" ")[0] for c in lines[i + 1].strip().split(", ")}
        assert columns and columns.isdisjoint(outside), relation


def test_without_schema_it_says_so(db_connection):
    with pytest.raises(IncompleteSchema):
        schema.schema_text_of(db_connection)


@pytest.mark.usefixtures("migrated_connection")
def test_the_fingerprint_is_the_pinned_one(db_connection, container_dsn):
    # A rule, description, chat view column or example that changes moves the fingerprint: pin the
    # new value in FINGERPRINT, and bake the model again.
    apply_roles(db_connection)
    conn = connect_db(role_dsn(container_dsn, db_connection.info.dbname, schema.CHAT_ROLE))
    try:
        text = schema.schema_text_of(conn)
    finally:
        conn.close()
    assert instructions.fingerprint(text, instructions.load_examples()) == instructions.FINGERPRINT


@pytest.mark.usefixtures("migrated_connection")
def test_the_month_rule_names_every_month_column_of_the_chat(db_connection, container_dsn):
    # The 'YYYY-MM' rule names every chat relation with a month column, all of them text, and
    # day_window of v_coverage is text too.
    apply_roles(db_connection)
    conn = connect_db(role_dsn(container_dsn, db_connection.info.dbname, schema.CHAT_ROLE))
    try:
        text = schema.schema_text_of(conn)
    finally:
        conn.close()
    lines = text.split("\n")
    columns = {
        lines[i].split(" — ")[0]: lines[i + 1].strip().split(", ")
        for i in range(0, len(lines), 2)
    }
    (rule,) = [r for r in instructions.RULES if r.startswith("A month in text")]
    with_month = {r for r, cs in columns.items() if any(c.split(" ")[0] == "month" for c in cs)}
    assert with_month == {"v_publication_delay", "v_metric_month_end", "v_swept_windows"}
    for relation in with_month:
        assert "month text" in columns[relation], relation
        assert relation in rule, relation
    assert "day_window text" in columns["v_coverage"] and "v_coverage" in rule


# --- The closed lists come from the database ------------------------------------------


@pytest.mark.usefixtures("migrated_connection")
def test_the_closed_lists_come_from_the_copy(db_connection, container_dsn):
    from boe_agent.chat import sql_review
    from tests.db.test_views import _seed_contracts

    _seed_contracts(db_connection, [
        {"procedure_raw": "Abierto", "contract_type_raw": "Obras"},
        {"document_id": "BOE-B-2025-9001", "procedure_raw": None, "contract_type_raw": "Obras"},
    ])
    db_connection.commit()
    apply_roles(db_connection)
    conn = connect_db(role_dsn(container_dsn, db_connection.info.dbname, schema.CHAT_ROLE))
    try:
        lists = schema.closed_lists(conn)
        assert conn.info.transaction_status == conn.info.transaction_status.IDLE
    finally:
        conn.close()
    assert list(lists) == list(schema.CLOSED_LISTS) == [
        "level1", "procedure_raw", "procedures_raw", "contract_type_raw"]
    assert lists["procedure_raw"] == {"v_award": frozenset({"Abierto"})}  # without the NULL
    assert lists["procedures_raw"] == {"v_metric_procedure": frozenset({"Abierto"})}
    assert lists["contract_type_raw"] == {"v_award": frozenset({"Obras"})}
    assert set(lists["level1"]) == {"grants", "v_grant_rollup", "grantors"}
    # And the review uses them as they are: a type the copy lacks goes back to the model.
    r = sql_review.review("SELECT 1 FROM v_award WHERE contract_type_raw = 'Servicios'",
                          lists=lists)
    assert r.triggered == (sql_review.VALUE_NOT_IN_LIST,) and "Obras" in r.problems[0]


def test_without_schema_the_lists_say_so(db_connection):
    with pytest.raises(IncompleteSchema):
        schema.closed_lists(db_connection)


# --- The lists are our read, with their own limit -----------------------------------------


#: A list read with 0.3 s of wait: over the limit the test sets on the session, under the
#: lists'. A `UNION`, not a `CROSS JOIN`: the template's tables are empty and the wait might
#: not run; its row comes back, so the test knows it did.
_SLOW_LIST = SQL("SELECT {c}::text FROM {e}.{r} UNION SELECT 'waited' FROM pg_sleep(0.3)")


@pytest.fixture
def chat(migrated_connection, container_dsn):
    """The chat role with a session limit of 200 ms instead of its 10 s."""
    apply_roles(migrated_connection)
    conn = connect_db(role_dsn(container_dsn, migrated_connection.info.dbname, schema.CHAT_ROLE))
    conn.execute("SET statement_timeout = '200ms'")
    conn.commit()
    yield conn
    conn.close()


def test_the_closed_lists_have_their_own_limit(chat, monkeypatch):
    # After some idle time `grants.level1` took over the role's 10 s and the web did not start.
    monkeypatch.setattr(schema, "LIST_QUERY", _SLOW_LIST)
    lists = schema.closed_lists(chat)
    assert lists["level1"]["grants"] == frozenset({"waited"})
    assert chat.info.transaction_status == chat.info.transaction_status.IDLE


def test_the_list_limit_does_not_reach_the_model_sql(chat):
    schema.closed_lists(chat)
    assert chat.execute("SHOW statement_timeout").fetchone() == ("200ms",)
    chat.rollback()
    with pytest.raises(execution.QueryError) as exc:
        execution.execute(chat, "SELECT pg_sleep(0.5)")
    assert exc.value.kind == "timeout"


def test_the_list_limit_does_not_stay_if_the_read_fails(chat, monkeypatch):
    monkeypatch.setitem(schema.CLOSED_LISTS, "level1", ("no_such_relation",))
    with pytest.raises(IncompleteSchema):
        schema.closed_lists(chat)
    assert chat.execute("SHOW statement_timeout").fetchone() == ("200ms",)


#: `grants.level1` with a cold cache at 11 MiB/s and 1 GiB, the slowest list read measured
#: (measurements.md), in milliseconds as `pg_settings`.
_SLOWEST_LIST_MS = 119_660

_READ_LIMIT = "SELECT setting::int FROM pg_settings WHERE name = 'statement_timeout'"


@pytest.mark.parametrize(("row_limit", "floor_ms"), [
    pytest.param(schema.LIST_LIMIT, _SLOWEST_LIST_MS, id="lists"),
    pytest.param(execution.COVERAGE_LIMIT, 0, id="coverage"),
])
def test_an_own_limit_goes_over_the_roles(row_limit, floor_ms, migrated_connection, container_dsn):
    # The tests above only ask for more than waits of tenths of a second: both limits set back to
    # "10s", the role's value with which the start failed, kept them green.
    apply_roles(migrated_connection)
    conn = connect_db(role_dsn(container_dsn, migrated_connection.info.dbname, schema.CHAT_ROLE))
    try:
        (of_the_role,) = conn.execute(_READ_LIMIT).fetchone()
        conn.execute(SQL("SET LOCAL statement_timeout = {}").format(Literal(row_limit)))
        (own,) = conn.execute(_READ_LIMIT).fetchone()
    finally:
        conn.close()
    assert own > max(of_the_role, floor_ms)
