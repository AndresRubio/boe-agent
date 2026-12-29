"""Every SQL the prompt shows or the evaluator compares is planned as the chat role on the
migrated template with the demo roles, so a hidden column, a dropped relation or a renamed
figure fails here and not in a scoring run."""

import pytest
from psycopg import errors

from boe_agent.db.connection import connect_db
from boe_agent.chat import schema, evaluation, instructions
from tests.support.demo_database import apply_roles, role_dsn
from tests.db.test_views import _seed_contracts

pytestmark = pytest.mark.db


@pytest.fixture
def chat(migrated_connection, container_dsn):
    _seed_contracts(migrated_connection, [
        {"awardee_raw": "TELEFÓNICA DE ESPAÑA, S.A.U."},
        {"awardee_raw": "UTE ACCIONA-INDRA", "awardee_nif": "U12345678"},
    ])
    migrated_connection.commit()
    apply_roles(migrated_connection)
    conn = connect_db(role_dsn(container_dsn, migrated_connection.info.dbname, schema.CHAT_ROLE))
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def _queries() -> list[tuple[str, str]]:
    """`(name, sql)` of each prompt example with SQL, each reference and each forbidden query."""
    output = [(f"example {i}", e.sql) for i, e in enumerate(instructions.load_examples(), 1)
              if e.sql]
    for p in evaluation.load_questions():
        if p.reference_sql:
            output.append((f"{p.id} reference", p.reference_sql))
        if p.forbidden_sql:
            output.append((f"{p.id} forbidden", p.forbidden_sql))
    return output


def test_every_query_is_planned_as_the_chat(chat):
    queries = _queries()
    assert len(queries) >= 30
    failures = []
    for name, sql in queries:
        try:
            chat.execute(f"EXPLAIN {sql}")
        except errors.Error as e:
            failures.append((name, str(e).splitlines()[0]))
        finally:
            chat.rollback()
    assert failures == []


@pytest.mark.parametrize("sql", (
    "SELECT sum(face_amount) FROM grants",
    "SELECT sum(award_amount) FROM v_award",
    "SELECT day_window FROM l0_documents",
))
def test_the_test_sees_what_the_chat_does_not(chat, sql):
    # If EXPLAIN did not fail on what the chat lacks, the test above would prove nothing.
    with pytest.raises(errors.Error):
        chat.execute(f"EXPLAIN {sql}")
    chat.rollback()


def test_the_awardee_predicate_ignores_accents_and_case(chat):
    # The rule, as it is, as a chat query over v_award.
    query = ("SELECT awardee_raw FROM v_award WHERE "
             + instructions.AWARDEE_PREDICATE.replace("%", "%%")
             .replace("'text'", "%s"))
    chat.execute(f"EXPLAIN {query}", ("telefonica",))
    for text in ("telefonica", "TELEFÓNICA", "Telefónica de España", "indra"):
        rows = chat.execute(query, (text,)).fetchall()
        assert len(rows) == 1, text
    # ILIKE does not find «telefonica» without the accent.
    assert chat.execute("SELECT count(*) FROM v_award"
                        " WHERE awardee_raw ILIKE '%telefonica%'").fetchone() == (0,)
    chat.rollback()
