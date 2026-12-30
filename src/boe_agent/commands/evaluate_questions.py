"""Scores a model on the demo questions:
`python -m boe_agent.commands.evaluate_questions <model> [development|held_out|unseen|...]`.

It reads `BOE_DEMO_CHAT_DSN` (the copy, as the chat role) and `BOE_DEMO_MODEL_URL` if set.
It applies no migration and writes nothing. Every reference and forbidden query of the split
is read before the model is touched, so a broken set does not spend a split scored once per
prompt. The model is warmed up with the demo's context, and unloaded at the end. It exits 0;
2 if the configuration, model, references or copy fail; 1 if the model could not be unloaded.
"""

import os
import statistics
import sys
import time

import httpx
import psycopg

# Sibling commands: scored with the demo's `web.NUM_CTX` and `web.warm_up`.
from boe_agent.commands import web
from boe_agent.commands import traces
from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.chat import cost, execution, schema, evaluation, flow, instructions
from boe_agent.chat.translator import ModelNotResponding, OllamaTranslator

DEFAULT_URL = "http://localhost:11434"
QUESTIONS_PATH = None  # `None`: the packaged questions; tests set another
SPLITS = ("development", "held_out", "unseen", "unseen2", "unseen3", "unseen4")
USAGE = ("usage: python -m boe_agent.commands.evaluate_questions <model>"
         f" [{'|'.join(SPLITS)}]")


def _translator(url: str, model: str, skip: int = 0):
    return OllamaTranslator(url, model, num_ctx=web.NUM_CTX, skip=skip)


def _download(url: str, model: str, *, client: httpx.Client | None = None,
              waits: int = 20, pause: float = 0.5, sleep_for=time.sleep) -> tuple[str, ...]:
    """Unloads `model` from Ollama (`keep_alive: 0`) and waits until `/api/ps` lists none, so the
    next candidate starts cold. Returns `()`, or the names still loaded after `waits` checks,
    or `("?",)` on an HTTP error."""
    own = client is None
    client = httpx.Client() if client is None else client
    base = url.rstrip("/")
    try:
        client.post(f"{base}/api/generate", json={"model": model, "keep_alive": 0},
                    timeout=60.0).raise_for_status()
        loaded: list[str] = []
        for wait in range(waits):
            response = client.get(f"{base}/api/ps", timeout=10.0)
            response.raise_for_status()
            loaded = [m["name"] for m in response.json().get("models", [])]
            if not loaded:
                return ()
            if wait < waits - 1:
                sleep_for(pause)
        return tuple(loaded)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return ("?",)
    finally:
        if own:
            client.close()


def _main(argv: list[str] | None = None) -> None:
    arguments = sys.argv[1:] if argv is None else argv
    if not 1 <= len(arguments) <= 2 or (len(arguments) == 2 and arguments[1] not in SPLITS):
        print(USAGE, file=sys.stderr)
        raise SystemExit(2)
    model = arguments[0]
    split = arguments[1] if len(arguments) == 2 else "development"
    dsn = os.environ.get("BOE_DEMO_CHAT_DSN")
    if not dsn:
        print("missing BOE_DEMO_CHAT_DSN", file=sys.stderr)
        raise SystemExit(2)

    try:
        conn = connect_db(dsn)
        try:
            schema_text = schema.schema_text_of(conn)
            lists = schema.closed_lists(conn)
        finally:
            conn.close()
    except (psycopg.OperationalError, IncompleteSchema) as exc:
        print(f"cannot read the demo copy: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    examples = instructions.load_examples()
    # The same cost gate as the app, with the same environment value.
    try:
        max_cost = web.environment_limits(os.environ)["max_cost"]
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    _check_references(split, dsn)
    url = os.environ.get("BOE_DEMO_MODEL_URL", DEFAULT_URL)
    try:
        skip = web.messages_to_skip(url, model, schema_text, examples)
    except instructions.DifferentPrompt as exc:
        print(f"{model}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    except ModelNotResponding as exc:
        print(f"{exc} ({exc.detail})", file=sys.stderr)
        raise SystemExit(2) from exc
    translator = _translator(url, model, skip)
    try:
        translator = traces.instrument_app(translator, service="boe-evaluate",
                                           environment=os.environ)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    print(f"prompt fingerprint: {instructions.fingerprint(schema_text, examples)}")
    print(f"model: {model} · split: {split}" + (" · prompt in the model" if skip else ""))

    code = 0
    try:
        start = time.monotonic()
        try:
            tokens = web.warm_up(translator, schema_text, examples)
        except (ModelNotResponding, ValueError) as exc:
            detail = f" ({exc.detail})" if isinstance(exc, ModelNotResponding) else ""
            print(f"{exc}{detail}", file=sys.stderr)
            code = 2
        else:
            print(f"load and warm-up: {time.monotonic() - start:.1f} s"
                  f" · the fixed prompt takes {tokens} of {web.NUM_CTX} tokens")
            try:
                _score_split(split, dsn, translator, schema_text, examples,
                             max_cost=max_cost, lists=lists)
            except psycopg.OperationalError as exc:
                print(f"the demo copy stopped responding: {exc}", file=sys.stderr)
                code = 2
    finally:
        remaining = _download(url, model)
        if remaining:
            print(f"warning: /api/ps still lists {', '.join(remaining)}:"
                  " the next candidate would not start cold", file=sys.stderr)
            code = code or 1
        else:
            print("model unloaded; /api/ps empty")
    if code:
        raise SystemExit(code)


#: The words the notes of a question with a deliberately empty reference must carry.
EMPTY_REFERENCE_MARKER = "empty on purpose"


def _check_references(split: str, dsn: str) -> None:
    """Reads every reference and forbidden query of the split as the chat role, before the model
    is warmed up. Exits 2, naming each, if one cannot be read, returns no rows without
    `EMPTY_REFERENCE_MARKER` in its notes, or has a forbidden column in the reference. An empty
    reference would let any empty answer pass."""
    try:
        conn = connect_db(dsn)
    except psycopg.OperationalError as exc:
        print(f"the demo copy stopped responding: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    broken = []
    try:
        for p in evaluation.load_questions(path=QUESTIONS_PATH):
            if p.split == split and p.reference_sql is not None:
                try:
                    reference = execution.read_all(conn, p.reference_sql)
                except execution.QueryError as exc:
                    broken.append(f"unreadable reference: {p.id}: {exc.message}")
                    continue
                if not reference and EMPTY_REFERENCE_MARKER not in p.notes:
                    broken.append(
                        f"reference with no rows: {p.id}: if that is intended, its notes say"
                        f" '{EMPTY_REFERENCE_MARKER}'")
                    continue
                if p.forbidden_sql is None:
                    continue
                try:
                    forbidden = execution.read_all(conn, p.forbidden_sql)
                except execution.QueryError as exc:
                    broken.append(f"unreadable forbidden query: {p.id}: {exc.message}")
                    continue
                try:
                    evaluation.check_forbidden(reference, forbidden, decimals=p.decimals)
                except ValueError:
                    broken.append(
                        f"forbidden sum equal to a column of the reference: {p.id}")
    except psycopg.OperationalError as exc:
        print(f"the demo copy stopped responding: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()
    if broken:
        print("\n".join(broken), file=sys.stderr)
        raise SystemExit(2)


def _score_split(split: str, dsn: str, translator, schema_text: str, examples, *,
                 max_cost: float = cost.MAX_COST, lists=None) -> None:
    scores = []
    for p in evaluation.load_questions(path=QUESTIONS_PATH):
        if p.split != split:
            continue
        r = flow.ask(p.question, translator=translator,
                     connect_chat=lambda: connect_db(dsn),
                     schema_text=schema_text, examples=examples,
                     max_cost=max_cost, closed_lists=lists)
        reading = connect_db(dsn)
        rows_read: list[str] = []
        unreadable = None

        def read(sql: str) -> list[tuple]:
            rows_read.append(sql)  # noqa: B023 -- `score` calls it within this iteration
            return execution.read_all(reading, sql)  # noqa: B023 -- same

        try:
            pt = evaluation.score(p, r, read)
        except execution.QueryError as exc:
            pt = evaluation.Score(p, r, False, False)
            side = ("the reference", "the model's query", "the forbidden sum")[
                min(len(rows_read), 3) - 1]
            unreadable = f"could not read {side}: {exc.message}"
        finally:
            reading.close()
        scores.append(pt)
        marker = "hit" if pt.hit else "miss"
        print(f"{p.id}: {marker} (attempt {r.attempt_number}, {r.seconds} s)")
        if r.reviews:
            print(f"   review: {'; '.join(r.reviews)}")
        for caveat in r.caveats:
            print(f"   caveat: {caveat}")
        if r.is_empty:
            print("   empty: " + ("a row of zeros and nulls" if r.rows else "no rows"))
        if unreadable:
            print(f"   {unreadable}")
        if pt.forbidden_sum:
            print(f"   forbidden sum: the model returns the sum of the two ledgers: {p.forbidden_sql}")
        if pt.ledgers_in_one_column:
            print("   two ledgers in one column: the rows come from a UNION that stacks"
                  " grants and contracts under one header")
        if not pt.hit:
            print(f"   question: {p.question}")
            print(f"   reference: {p.reference_sql or '— (unanswerable)'}")
            print(f"   model [{r.result}]: {r.sql or '—'}"
                  + (f" · {r.error}" if r.error else ""))
            if r.warning:
                print(f"   warning: {r.warning}")

    n = len(scores)
    print(f"first attempt {sum(p.first_attempt for p in scores)}/{n}"
          f" · with retry {sum(p.hit for p in scores)}/{n}")
    if scores:
        seconds = [p.response.seconds for p in scores]
        print(f"median latency {statistics.median(seconds):.1f} s"
              f" · maximum {max(seconds):.1f} s")
    print(evaluation.abstention_line(scores))


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("evaluate_questions", _main, usage=USAGE, arguments=sys.argv[1:])
