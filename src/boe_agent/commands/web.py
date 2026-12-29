"""Entry point of the demo: `python -m boe_agent.commands.web [--host H]`, port 8000.

It reads `BOE_DEMO_PAGES_DSN`, `BOE_DEMO_CHAT_DSN`, `BOE_DEMO_MODEL` and, if set,
`BOE_DEMO_MODEL_URL`. It is the only importer of `web/`. It applies no migration and writes
nothing. It exits 2, without serving, if a variable is missing, the copy or the model do not
answer, the model carries another prompt, or the prompt does not fit in `NUM_CTX` with
`MARGIN` to spare: Ollama would silently cut its start, the schema. The schema text is read
once, so a migration needs a restart and a new bake.
"""

import argparse
from collections.abc import Callable
import logging
import math
import os
import sys
import time

import psycopg

from boe_agent.commands import traces
from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.chat import cost, schema, instructions
from boe_agent.chat.translator import (
    ModelNotResponding, InvalidOutput, Translator, OllamaTranslator, model_prompt,
)
from boe_agent.web import quota

NUM_CTX = 8192
MARGIN = 1024
DEFAULT_URL = "http://localhost:11434"
WARMUP_QUESTION = "How many current grants are there?"
PORT = 8000

log = logging.getLogger("boe_agent.commands.web")  # not `__name__`: under `python -m` it is `__main__`


def warm_up(translator, schema_text: str, examples, *, num_ctx: int = NUM_CTX,
            timeout: float = 600.0) -> int:
    """One call with the fixed prompt and a short question; returns the tokens the prompt took.
    Raises `ModelNotResponding`, or `ValueError` if it does not fit in `num_ctx` with `MARGIN`
    to spare or Ollama did not say. Output that is not the JSON still counts its tokens."""

    messages = instructions.messages(schema_text, examples, WARMUP_QUESTION)
    try:
        tokens = translator.translate(messages, timeout=timeout).prompt_tokens
    except InvalidOutput as exc:
        tokens = exc.prompt_tokens
    if tokens is None:
        raise ValueError("Ollama did not say how many tokens the prompt takes (prompt_eval_count)")
    if tokens + MARGIN > num_ctx:
        raise ValueError(f"the fixed prompt takes {tokens} tokens and the context is {num_ctx}:"
                         f" it does not fit with {MARGIN} to spare")
    return tokens


def messages_to_skip(url: str, model: str, schema_text: str, examples) -> int:
    """How many of the prompt's first messages `model` already carries; raises
    `ModelNotResponding` or `instructions.DifferentPrompt`."""
    system, baked = model_prompt(url, model)
    return instructions.baked_prefix(system, baked, schema_text, examples)


def environment_limits(environment) -> dict:
    """The chat's limits from `BOE_DEMO_MAX_COST` (0 turns the gate off), the two
    `BOE_DEMO_QUESTIONS_PER_*` (1 or more) and `BOE_DEMO_IP_HEADER` (empty: the connection's
    address). Raises `ValueError` naming a malformed variable."""
    def integer(variable: str, by_default: int) -> int:
        raw = environment.get(variable)
        if raw is None or raw == "":
            return by_default
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value < 1:
            raise ValueError(f"{variable} must be a whole number of 1 or more, not {raw!r}")
        return value

    raw = environment.get("BOE_DEMO_MAX_COST")
    try:
        max_cost = cost.MAX_COST if raw in (None, "") else float(raw)
    except ValueError:
        raise ValueError(f"BOE_DEMO_MAX_COST must be a number, not {raw!r}") from None
    # `float` accepts `nan` and `inf`, which would silently turn the gate off.
    if not math.isfinite(max_cost) or max_cost < 0:
        raise ValueError(f"BOE_DEMO_MAX_COST must be a finite number of 0 or more,"
                         f" not {raw!r}")
    return {
        "max_cost": max_cost,
        "per_minute": integer("BOE_DEMO_QUESTIONS_PER_MINUTE", quota.PER_MINUTE),
        "per_day": integer("BOE_DEMO_QUESTIONS_PER_DAY", quota.PER_DAY),
        "ip_header": (environment.get("BOE_DEMO_IP_HEADER") or "").strip(),
    }


def _exit_with(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(2)


def _main(argv: list[str] | None = None, *,
          clock: Callable[[], float] = time.monotonic) -> None:
    start = clock()
    arg_parser = argparse.ArgumentParser(prog="python -m boe_agent.commands.web")
    arg_parser.add_argument("--host", default="127.0.0.1")
    arguments = arg_parser.parse_args(sys.argv[1:] if argv is None else argv)

    missing = [v for v in ("BOE_DEMO_PAGES_DSN", "BOE_DEMO_CHAT_DSN", "BOE_DEMO_MODEL")
               if not os.environ.get(v)]
    if missing:
        _exit_with(f"missing environment variables: {', '.join(missing)}")
    pages_dsn = os.environ["BOE_DEMO_PAGES_DSN"]
    chat_dsn = os.environ["BOE_DEMO_CHAT_DSN"]
    url = os.environ.get("BOE_DEMO_MODEL_URL", DEFAULT_URL)

    from boe_agent.web import app as web_app

    # Pages first, then chat; if the second connection fails the first is closed here.
    try:
        pages_conn = connect_db(pages_dsn)
    except psycopg.OperationalError as exc:
        _exit_with(f"cannot connect to the demo copy: {exc}")
    try:
        conn_chat = connect_db(chat_dsn)
    except psycopg.OperationalError as exc:
        pages_conn.close()
        _exit_with(f"cannot connect to the demo copy: {exc}")
    try:
        schema_text = schema.schema_text_of(conn_chat)
        # What a reload reads again, in the reload's order. The schema text is read only here.
        loaded, lists_s = web_app.read_loaded(pages_conn, conn_chat, clock=clock)
    except IncompleteSchema as exc:
        _exit_with(f"the demo copy does not have the schema: {exc}")
    except psycopg.OperationalError as exc:
        _exit_with(f"cannot read the demo copy: {exc}")
    finally:
        pages_conn.close()
        conn_chat.close()
    examples = instructions.load_examples()
    model = os.environ["BOE_DEMO_MODEL"]
    try:
        limits = environment_limits(os.environ)
    except ValueError as exc:
        _exit_with(str(exc))
    try:
        skip = messages_to_skip(url, model, schema_text, examples)
    except instructions.DifferentPrompt as exc:
        _exit_with(f"{model}: {exc}")
    except ModelNotResponding as exc:
        _exit_with(f"{exc} ({exc.detail})")
    translator: Translator = OllamaTranslator(url, model, num_ctx=NUM_CTX, skip=skip)
    try:
        translator = traces.instrument_app(translator, service="boe-web",
                                           environment=os.environ)
    except ValueError as exc:
        _exit_with(str(exc))
    try:
        tokens = warm_up(translator, schema_text, examples)
    except (ModelNotResponding, ValueError) as exc:
        detail = f" ({exc.detail})" if isinstance(exc, ModelNotResponding) else ""
        _exit_with(f"{exc}{detail}")
    print(f"model {translator.name} ready: the fixed prompt takes {tokens} of {NUM_CTX} tokens;"
          f" fingerprint {instructions.fingerprint(schema_text, examples)}"
          + (" · prompt in the model" if skip else ""), flush=True)
    # What this demo started with and how long it took. Only the count of period lines: they
    # come from `v_coverage`, and an event carries no database row.
    log.info("web.ready", extra={"fields": {
        "model": translator.name, "fingerprint": instructions.fingerprint(schema_text, examples),
        "tokens": tokens, "num_ctx": NUM_CTX, "prompt_in_model": bool(skip),
        "period_lines": len(loaded.period), "lists_s": lists_s,
        "startup_s": round(clock() - start, 3), **limits}})

    import uvicorn

    app = web_app.create_app(web_app.Settings(
        pages_dsn=pages_dsn, chat_dsn=chat_dsn, translator=translator,
        schema_text=schema_text, examples=examples,
        max_cost=limits["max_cost"],
        quota=quota.Quota(per_minute=limits["per_minute"], per_day=limits["per_day"]),
        ip_header=limits["ip_header"], loaded=loaded))
    # No uvicorn access log: it prints the whole URL with the typed question. The app logs its
    # own masked line.
    uvicorn.run(app, host=arguments.host, port=PORT, access_log=False)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("web", _main, usage=None, arguments=sys.argv[1:])
