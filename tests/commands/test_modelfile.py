"""`python -m boe_agent.commands.modelfile` against the test database as the chat role: no
Ollama and no writes."""

import re

import pytest

from boe_agent.commands import modelfile, web
from boe_agent.chat import schema, instructions
from boe_agent.chat.translator import NUM_PREDICT
from tests.support.demo_database import apply_roles, role_dsn

pytestmark = pytest.mark.db


@pytest.fixture
def environment(migrated_connection, container_dsn, monkeypatch):
    apply_roles(migrated_connection)
    monkeypatch.setenv("BOE_DEMO_CHAT_DSN",
                       role_dsn(container_dsn, migrated_connection.info.dbname, schema.CHAT_ROLE))


def test_it_prints_the_modelfile_and_the_ollama_command(environment, capsys):
    modelfile._main(["gemma4:latest"])
    capture = capsys.readouterr()
    lines = capture.out.split("\n")
    assert lines[0].startswith("# ") and lines[1].startswith("# ")
    assert lines[2] == "FROM gemma4:latest"
    assert lines[3:6] == [f"PARAMETER num_ctx {web.NUM_CTX}", "PARAMETER temperature 0",
                          f"PARAMETER num_predict {NUM_PREDICT}"]
    assert len(re.findall(r"^SYSTEM \"\"\"", capture.out, re.M)) == 1
    assert len(re.findall(r"^MESSAGE ", capture.out, re.M)) == \
        2 * len(instructions.load_examples())
    fingerprint = re.search(r"fingerprint ([0-9a-f]{12})", lines[0]).group(1)
    assert capture.err.strip() == (
        f"ollama create boe-demo-gemma4:{fingerprint} -f <file>"
        "   # save the output to <file> first")


def test_the_fingerprint_is_the_apps(environment, capsys, db_connection, container_dsn):
    from boe_agent.db.connection import connect_db

    conn = connect_db(role_dsn(container_dsn, db_connection.info.dbname, schema.CHAT_ROLE))
    try:
        expected = instructions.fingerprint(schema.schema_text_of(conn),
                                            instructions.load_examples())
    finally:
        conn.close()
    modelfile._main(["qwen2.5-coder:3b"])
    capture = capsys.readouterr()
    assert f"fingerprint {expected}" in capture.out
    assert f"ollama create boe-demo-qwen25coder3b:{expected} " in capture.err


def test_without_a_dsn_it_exits_two_and_names_it(monkeypatch, capsys):
    monkeypatch.delenv("BOE_DEMO_CHAT_DSN", raising=False)
    with pytest.raises(SystemExit) as exc:
        modelfile._main(["gemma4:latest"])
    capture = capsys.readouterr()
    assert exc.value.code == 2 and "BOE_DEMO_CHAT_DSN" in capture.err and capture.out == ""


def test_without_a_base_model_it_exits_two(monkeypatch, capsys):
    monkeypatch.setenv("BOE_DEMO_CHAT_DSN", "x")
    with pytest.raises(SystemExit) as exc:
        modelfile._main([])
    assert exc.value.code == 2 and "usage:" in capsys.readouterr().err


def test_an_unresponsive_copy_exits_two(monkeypatch, capsys):
    # Nothing listens on port 1 of localhost.
    monkeypatch.setenv("BOE_DEMO_CHAT_DSN", "postgresql://u:p@127.0.0.1:1/boe")
    with pytest.raises(SystemExit) as exc:
        modelfile._main(["gemma4:latest"])
    capture = capsys.readouterr()
    assert exc.value.code == 2 and "cannot connect to the demo copy" in capture.err and capture.out == ""


def test_a_copy_without_the_schema_exits_two(db_connection, container_dsn, monkeypatch, capsys):
    # A database without migrations or demo roles: the chat sees nothing. It connects as the
    # superuser, so what is missing is the schema.
    monkeypatch.setenv("BOE_DEMO_CHAT_DSN", container_dsn)
    with pytest.raises(SystemExit) as exc:
        modelfile._main(["gemma4:latest"])
    capture = capsys.readouterr()
    assert exc.value.code == 2 and capture.out == ""
    assert "does not have the schema" in capture.err
