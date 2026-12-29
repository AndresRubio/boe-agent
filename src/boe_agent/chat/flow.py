"""One question from start to end: the prompt, at most two model calls, the checks, the
execution, the ledgers read and their coverage, inside a time budget.

Each attempt opens its own connection as the chat role and closes it before going back to
the model, so no transaction stays open while the model thinks. There is one retry, for
output that is not the JSON asked for, a Postgres error, a timeout, the cost gate or a
reviewed query; a query the guard refuses is not retried. The model sees only what it wrote
and the Postgres error text, never a row, and no figure comes from it. A running query is
never cancelled from here, so every cancellation is the role's `statement_timeout`.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal

import psycopg
from psycopg import errors

from boe_agent.chat import cost, execution, guard, instructions, ledgers, sql_review
from boe_agent.chat.translator import ModelNotResponding, InvalidOutput, Translation

BUDGET = 120.0
#: The least time left to start the second attempt: a local model takes longer than this.
MIN_RETRY = 20.0
OUT_OF_TIME_MESSAGE = "no time left to retry: the budget of {seconds:.0f} s ran out"
FAILED_RETRY_MESSAGE = (
    "the retry gave no query ({cause}): the first attempt is shown as it is"
)
DATABASE_DOWN_MESSAGE = "the demo database is not responding"
SLOW_COVERAGE_MESSAGE = (
    "the rows are those of the query, but the data coverage could not be read within the"
    " limit of {row_limit}: the data quality figures are not shown"
)


@dataclass(frozen=True)
class Response:
    question: str
    result: str
    explanation: str | None = None
    sql: str | None = None
    columns: tuple[str, ...] = ()
    rows: tuple[tuple, ...] = ()
    has_more: bool = False
    ledgers: frozenset[str] = frozenset()
    coverage: tuple[tuple, ...] = ()
    error: str | None = None
    warning: str | None = None
    attempt_number: int = 1
    seconds: float = 0.0
    model: str = ""
    reviews: tuple[str, ...] = ()
    #: No rows, or every cell null or zero: the query found nothing, not a measured zero.
    is_empty: bool = False
    #: Problems the review sent back that ran anyway on the second attempt.
    caveats: tuple[str, ...] = ()


def _nothing(value) -> bool:
    """`NULL` or a numeric zero. Not a boolean: `false` is an answer."""
    return value is None or (isinstance(value, (int, float, Decimal))
                             and not isinstance(value, bool) and value == 0)


def _no_finding(rows) -> bool:
    """No row, or every cell `_nothing`: what `count` and `sum` give when a filter matches
    nothing."""
    return all(_nothing(v) for row in rows for v in row)


@dataclass(frozen=True)
class _Attempt:
    """How an attempt ended: the response shown if there is no other, and what is added to the
    prompt for the second one (empty if retrying would not help)."""

    response: Response
    retry: list[instructions.Message] = field(default_factory=list)


def _failed_retry(first: Response, cause: str) -> _Attempt:
    """The first attempt as it was, with why the second gave no query."""
    return _Attempt(replace(first, warning=FAILED_RETRY_MESSAGE.format(cause=cause)))


def _translate(translator, messages, *, timeout: float, base: Response,
               first: Response | None) -> Translation | _Attempt:
    """What the model answered, always with `sql`, or how the attempt ended without it."""
    with_query = first if first is not None and first.sql is not None else None
    try:
        t = translator.translate(messages, timeout=timeout)
    except ModelNotResponding as exc:
        if first is not None:
            # With a first attempt to show, the model's failure does not hide it.
            return _failed_retry(first, f"{exc} ({exc.detail})")
        return _Attempt(replace(base, result="model", error=str(exc)))
    except InvalidOutput as exc:
        if with_query is not None:
            return _failed_retry(with_query, "the output is not the requested JSON")
        return _Attempt(replace(base, result="invalid_output", error=exc.raw),
                        instructions.retry(exc.raw, "it is not the requested JSON"))
    if t.sql is None:
        if with_query is not None:
            return _failed_retry(
                with_query, f"the model declined: {t.explanation or 'no explanation'}")
        return _Attempt(replace(base, result="without_sql", explanation=t.explanation))
    return t


def _read_coverage(conn: psycopg.Connection,
                   ledgers_read: frozenset[str]) -> tuple[tuple[tuple, ...], str | None]:
    """The coverage of the ledgers read, and the warning if there was no time to read it."""
    try:
        return (execution.coverage_of(conn, ledgers_read) if ledgers_read else ()), None
    except errors.QueryCanceled:
        # `QueryCanceled` is an `OperationalError`: without this `except`, slow coverage would
        # read as the database down and throw away good rows.
        return (), SLOW_COVERAGE_MESSAGE.format(row_limit=execution.COVERAGE_LIMIT)


def _execute(sql: str, *, connect_chat: Callable[[], psycopg.Connection], max_cost: float,
             base: Response, raw: str, caveats: tuple[str, ...]) -> _Attempt:
    """How `sql`, already reviewed, ended in its own connection, closed on the way out.
    `base` carries what every outcome shows; `raw`, what the model wrote."""
    conn = None
    try:
        conn = connect_chat()
        # The cost gate: the plan before the cursor. A Postgres error already shows up here,
        # with the same retry.
        plan = execution.plan(conn, sql)
        cost.review(plan, max_cost)
        r = execution.execute(conn, sql)
        # The plan is already read: `ledgers` does not ask Postgres again.
        ledgers_read = ledgers.ledgers_read(r.columns, r.rows, sql, lambda: plan)
        coverage, warning = _read_coverage(conn, ledgers_read)
        return _Attempt(replace(
            base, result="rows", columns=r.columns, rows=r.rows, has_more=r.has_more,
            ledgers=ledgers_read, coverage=coverage, warning=warning, is_empty=_no_finding(r.rows),
            caveats=caveats))
    except cost.TooExpensive as exc:
        return _Attempt(replace(base, result="too_expensive", error=str(exc)),
                        instructions.retry(raw, f"{exc}; write a cheaper one"))
    except cost.UnreadablePlan as exc:
        # Not the model's doing: another call would not fix it.
        return _Attempt(replace(base, result="error", error=str(exc)))
    except execution.QueryError as exc:
        is_timeout = exc.kind == "timeout"
        hint = f"{exc.message}; write a cheaper one" if is_timeout else exc.message
        return _Attempt(replace(base, result="timeout" if is_timeout else "error",
                                error=exc.message),
                        instructions.retry(raw, hint))
    except psycopg.OperationalError:
        # The database is down: another model call would not fix it.
        return _Attempt(replace(base, result="error", error=DATABASE_DOWN_MESSAGE))
    except psycopg.Error as exc:
        # What falls outside `execution` (a coverage view dropped or revoked while the app
        # runs): the class only, as on the pages.
        return _Attempt(replace(base, result="error", error=type(exc).__name__))
    finally:
        if conn is not None:
            conn.close()


def _attempt(messages, *, timeout: float, base: Response, first: Response | None, translator,
             connect_chat: Callable[[], psycopg.Connection], max_cost: float,
             closed_lists: sql_review.Lists | None) -> _Attempt:
    """One whole attempt: the model, the guard, the review and the database. `base` carries the
    attempt number and earlier reviews; `first`, the first response if this is the second."""
    t = _translate(translator, messages, timeout=timeout, base=base, first=first)
    if isinstance(t, _Attempt):
        return t
    assert t.sql is not None  # without `sql`, `_translate` returns an `_Attempt`
    base = replace(base, explanation=t.explanation, sql=t.sql)
    try:
        sql = guard.run_check(t.sql)
    except guard.Rejection as exc:
        return _Attempt(replace(base, result="refused", error=exc.rule))
    rev = sql_review.review(sql, question=base.question, lists=closed_lists)
    base = replace(base, sql=rev.sql, reviews=base.reviews + tuple(
        f"attempt {base.attempt_number}: {d}" for d in rev.triggered))
    if rev.problems and first is None:
        hint = sql_review.hint(rev)
        return _Attempt(replace(base, result="sent_back", error=hint),
                        instructions.retry(t.raw, hint))
    # On the second attempt reviewed SQL runs as it is, and the card says so.
    return _execute(rev.sql, connect_chat=connect_chat, max_cost=max_cost, base=base,
                    raw=t.raw, caveats=sql_review.caveats(rev))


def ask(question: str, *, translator, connect_chat: Callable[[], psycopg.Connection],
        schema_text: str, examples, budget: float = BUDGET,
        max_cost: float = cost.MAX_COST,
        clock: Callable[[], float] = time.monotonic,
        closed_lists: sql_review.Lists | None = None) -> Response:
    """The response to `question`. Never raises for what the model or Postgres do: each outcome
    is a `result` of `Response`. Reads the clock once at the start, once before each model
    call and once at the end."""
    start = clock()
    messages = instructions.messages(schema_text, examples, question)
    base = Response(question, "model", model=translator.name)
    last = base
    out_of_time_warning = OUT_OF_TIME_MESSAGE.format(seconds=budget)
    for attempt_number in (1, 2):
        remaining = budget - (clock() - start)
        if attempt_number == 1 and remaining <= 0:
            # Not even the first attempt had time: there is no SQL to show.
            last = replace(base, error=out_of_time_warning)
            break
        if attempt_number == 2 and remaining < MIN_RETRY:
            # The first attempt is shown as it is, with why there was no second one.
            last = replace(last, warning=out_of_time_warning)
            break
        done = _attempt(
            messages, timeout=remaining,
            base=replace(base, attempt_number=attempt_number, reviews=last.reviews),
            first=last if attempt_number == 2 else None,
            translator=translator, connect_chat=connect_chat, max_cost=max_cost,
            closed_lists=closed_lists)
        last = done.response
        if not done.retry:
            break
        messages = messages + done.retry
    return replace(last, seconds=round(clock() - start, 2))


def log_line(r: Response) -> str:
    """A JSON line with what happened: the number of rows, never the rows. The web masks it and
    emits it as the `chat.question` event."""
    return json.dumps({
        "question": r.question, "sql": r.sql, "result": r.result,
        "rows": len(r.rows), "empty": r.is_empty, "seconds": r.seconds, "model": r.model,
        "attempt": r.attempt_number,
    }, ensure_ascii=False)
