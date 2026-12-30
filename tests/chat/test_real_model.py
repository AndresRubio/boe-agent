"""One question to a real Ollama (marker `model`, off by default).

    BOE_DEMO_MODEL=qwen2.5-coder:7b uv run pytest -m model tests/chat/test_real_model.py
"""

import os

import pytest

from boe_agent.commands.web import warm_up
from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import DEFAULT_DIRECTORY, apply
from boe_agent.chat import schema, flow, instructions
from boe_agent.chat.translator import OllamaTranslator
from tests.support.demo_database import apply_roles, role_dsn

pytestmark = [pytest.mark.db, pytest.mark.model]


def test_a_real_question(db_connection, container_dsn):
    model = os.environ.get("BOE_DEMO_MODEL")
    if not model:
        pytest.skip("BOE_DEMO_MODEL is not set")
    apply(db_connection, DEFAULT_DIRECTORY)
    apply_roles(db_connection)
    dsn = role_dsn(container_dsn, db_connection.info.dbname, schema.CHAT_ROLE)
    conn = connect_db(dsn)
    try:
        text = schema.schema_text_of(conn)
    finally:
        conn.close()
    examples = instructions.load_examples()
    translator = OllamaTranslator(os.environ.get("BOE_DEMO_MODEL_URL", "http://localhost:11434"),
                                  model)
    assert warm_up(translator, text, examples) > 0
    r = flow.ask("¿Cuántas concesiones vigentes hay?", translator=translator,
                 connect_chat=lambda: connect_db(dsn), schema_text=text,
                 examples=examples)
    assert r.result in {"rows", "without_sql"}, r
