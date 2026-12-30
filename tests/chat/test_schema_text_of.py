"""The schema the model reads comes from the catalogue, as the chat role sees it."""

import re

import pytest
from psycopg.sql import SQL, Literal

from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.chat import execution, schema, instructions
from boe_agent.domain import award_route, entity_kind
from tests.support.demo_database import apply_roles, role_dsn

pytestmark = pytest.mark.db


@pytest.fixture
def text(migrated_connection, container_dsn):
    """The schema text the chat role reads."""
    apply_roles(migrated_connection)
    conn = connect_db(role_dsn(container_dsn, migrated_connection.info.dbname, schema.CHAT_ROLE))
    try:
        return schema.schema_text_of(conn)
    finally:
        conn.close()


def _columns_of(text: str) -> dict[str, dict[str, str]]:
    """The lines of `text` as relation -> column -> what follows its name."""
    columns: dict[str, dict[str, str]] = {}
    relation = ""
    for line in text.split("\n"):
        if line.startswith("  "):
            name, rest = line.strip().split(" ", 1)
            columns[relation][name] = rest
        else:
            relation, description = line.split(" — ")
            assert description == schema.DESCRIPTIONS[relation]
            columns[relation] = {}
    return columns


def test_the_text(text):
    columns = _columns_of(text)
    assert tuple(columns) == schema.PROMPT_RELATIONS
    assert all(columns.values())
    assert columns["current_grants"]["aid_equivalent"] == "numeric -- euros"
    assert columns["current_grants"]["has_project"] == "boolean"
    # A column that means something else in one relation.
    assert columns["contract_awards"]["own_amount"].endswith("null in a shared lot")
    assert columns["awardee_totals"]["own_amount"].endswith("euros won alone")
    assert "ledger" not in columns["v_metric_overlap"] and "ledger" in columns["v_coverage"]


def test_every_note_and_untold_column_is_of_a_column_that_exists(text):
    columns = _columns_of(text)
    written = "\n".join(rest for of_one in columns.values() for rest in of_one.values())
    for name, note in schema.COLUMN_NOTES.items():
        assert any(name in of_one for of_one in columns.values()), name
        assert note in written, name
    for (relation, name), note in schema.COLUMN_NOTES_IN.items():
        assert note in columns[relation][name]
    assert set(schema.UNTOLD_COLUMNS) <= set(columns)


def test_the_prompt_shows_nothing_the_chat_did_not_already_read(text):
    # CPV, SME, bids and the two moneys that overstate stay out until the owner decides.
    for relation, columns in _columns_of(text).items():
        for name in columns:
            assert not re.search(r"cpv|sme|bids|face_amount|award_amount|subject|hash", name), (
                relation, name)


def test_without_schema_it_says_so(db_connection):
    with pytest.raises(IncompleteSchema):
        schema.schema_text_of(db_connection)


def test_the_fingerprint_is_the_pinned_one(text):
    # A rule, description, note, column or example that changes moves the fingerprint: pin the new
    # value in FINGERPRINT, and bake the model again.
    assert instructions.fingerprint(text, instructions.load_examples()) == instructions.FINGERPRINT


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
    assert lists == {
        "administration_level": frozenset(),                       # no grants loaded
        "procedure": frozenset({"Abierto"}),                       # without the NULL
        "contract_type": frozenset({"Obras"}),
        "beneficiary_kind": entity_kind.KINDS,
        "award_route": award_route.CLASSES,
    }
    # And the review uses them as they are: a type the copy lacks goes back to the model.
    r = sql_review.review("SELECT 1 FROM contract_lots WHERE contract_type = 'Servicios'",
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
    # After some idle time the levels of the grants took over the role's 10 s and the web did not
    # start.
    monkeypatch.setattr(schema, "LIST_QUERY", _SLOW_LIST)
    lists = schema.closed_lists(chat)
    assert lists["administration_level"] == frozenset({"waited"})
    assert chat.info.transaction_status == chat.info.transaction_status.IDLE


def test_the_list_limit_does_not_reach_the_model_sql(chat):
    schema.closed_lists(chat)
    assert chat.execute("SHOW statement_timeout").fetchone() == ("200ms",)
    chat.rollback()
    with pytest.raises(execution.QueryError) as exc:
        execution.execute(chat, "SELECT pg_sleep(0.5)")
    assert exc.value.kind == "timeout"


def test_the_list_limit_does_not_stay_if_the_read_fails(chat, monkeypatch):
    monkeypatch.setitem(schema.CLOSED_LISTS, "procedure", "no_such_relation")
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
