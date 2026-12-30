"""Prints the Modelfile that bakes the demo's frozen prompt into an Ollama model:
`python -m boe_agent.commands.modelfile <base-model> > Modelfile`.

It reads the schema of `BOE_DEMO_CHAT_DSN` as `commands.web` does and writes the Modelfile to
standard output, and to standard error the `ollama create` command that builds it, under the
name that carries the fingerprint. It applies no migration and does not call Ollama. Exits 2
if the variable is missing, the copy does not answer or lacks the schema, or a text of the
prompt has three quotes in a row.
"""

import os
import sys

import psycopg

# A sibling command: the baked model carries the context the demo serves with.
from boe_agent.commands import web
from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.chat import schema, instructions
from boe_agent.chat.translator import NUM_PREDICT

USAGE = "usage: BOE_DEMO_CHAT_DSN=… python -m boe_agent.commands.modelfile <base-model>"


def _exit_with(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(2)


def _main(argv: list[str] | None = None) -> None:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1:
        _exit_with(USAGE)
    base = arguments[0]
    dsn = os.environ.get("BOE_DEMO_CHAT_DSN")
    if not dsn:
        _exit_with("missing BOE_DEMO_CHAT_DSN")
    try:
        conn = connect_db(dsn)
        try:
            schema_text = schema.schema_text_of(conn)
        finally:
            conn.close()
    except psycopg.OperationalError as exc:
        _exit_with(f"cannot connect to the demo copy: {exc}")
    except IncompleteSchema as exc:
        _exit_with(f"the demo copy does not have the schema: {exc}")
    examples = instructions.load_examples()
    try:
        text = instructions.modelfile(base, schema_text, examples, num_ctx=web.NUM_CTX,
                                      num_predict=NUM_PREDICT)
    except ValueError as exc:
        _exit_with(str(exc))
    name = instructions.baked_name(base, instructions.fingerprint(schema_text, examples))
    sys.stdout.write(text)
    print(f"ollama create {name} -f <file>   # save the output to <file> first",
          file=sys.stderr)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("modelfile", _main, usage=USAGE, arguments=sys.argv[1:])
