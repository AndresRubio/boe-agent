"""The demo web: read-only pages and the chat.

It sits beside `commands/`: it imports `db/`, `domain/`, `chat/` and the readers and line
builders of `commands/`, and only `commands/web.py` imports it. Every request opens its own
connections and closes them. Endpoints are plain `def`, which FastAPI runs on its thread pool.

Invariants:
- A page draws the lines its command prints, no more and no fewer, with the NIF of every
  natural person masked (`links.mask_persons`).
- A natural person has no link and no dossier.
"""

import json
import logging
import re
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo
from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from markupsafe import escape
from starlette.exceptions import HTTPException as StarletteHTTPException

from boe_agent.commands import search, coverage, dossier, metrics, delays
from boe_agent.db import runs
from boe_agent.db import dossier as db_dossier
from boe_agent.db.connection import connect_db
from boe_agent.db.reading import read, read_several
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.domain.commitments import COMMITMENTS_LABEL
from boe_agent.domain.dossier_input import Masked, Nif, Text, classify
from boe_agent.chat import cost, schema, flow, sql_review
from boe_agent.web import quota, links, freshness, layout, reload
from boe_agent.web.quota import Quota
from boe_agent.web.shape import LEDGERS, parse

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

#: Emits `web.request`, `web.error`, `chat.question` and `chat.rejection`. No event carries the
#: URL query, the visitor's address or a database row, and typed text is masked first.
log = logging.getLogger(__name__)


class Stopwatch:
    """ASGI middleware that emits `web.request` for each HTTP request. It logs the route
    template (`/dossier/{nif}`), so a person's NIF typed in the URL never reaches the log.

    `async def` although the project has no async: only a middleware sees the response status,
    and Starlette calls a middleware that way."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = time.monotonic()
        state = {"code": 500}

        async def send_wrapper(message) -> None:
            if message["type"] == "http.response.start":
                state["code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            route = scope.get("route")
            code = state["code"]
            log.log(logging.ERROR if code >= 500 else logging.INFO, "web.request",
                    extra={"fields": {
                        "method": scope.get("method", ""),
                        "route": getattr(route, "path", None) or "unrouted",
                        "status": code,
                        "ms": round((time.monotonic() - start) * 1000)}})


# The set of buyers has no default and must be a `frozenset`: a template that forgets it, or
# passes a missing variable (an `Undefined`, which iterates as empty), would link every buyer
# without a word. This way it fails in the tests.
def _require_frozenset(without_link) -> frozenset[str]:
    if not isinstance(without_link, frozenset):
        raise TypeError(f"without_link must be a frozenset, not {type(without_link).__name__}")
    return without_link


def _link_filter(text, without_link):
    """A part of a line: persons masked, then NIFs linked. Lines arrive already masked whole
    (`_redacted`), so this is the second layer."""
    return links.for_chat(text, without_link=_require_frozenset(without_link))


#: The most one chat cell shows: a value can be 1 MB and the role's limits allow 201 rows.
MAX_CELL = 500


def _chat_text_filter(text) -> str:
    """What the model or Postgres wrote (SQL, an error, raw output, a warning), with persons
    masked and nothing linked: it repeats data, inside a `<pre>`. Jinja escapes it."""
    return links.mask_persons(text)


def _cell_filter(value, without_link):
    """A chat cell, masked and linked, cut to `MAX_CELL` characters with `…`.

    Mask, cut, mask again: cutting first could split a DNI and leave eight of its characters
    visible, and a cut can leave at the end a nine character word that was the head of a longer
    one (`12345678Z999`). A cut cell is not linked."""
    buyers = _require_frozenset(without_link)
    text = links.mask_persons(value)
    if len(text) <= MAX_CELL:
        return links.link(text, without_link=buyers)
    return escape(links.mask_persons(text[:MAX_CELL]) + "…")


TEMPLATES.env.filters["link"] = _link_filter
TEMPLATES.env.filters["chat_text"] = _chat_text_filter
TEMPLATES.env.filters["cell"] = _cell_filter

#: A cell that is a figure as the command prints it (`2010449.44`, `-3`, `100.000%`), or a ratio
#: with its count (`top1 = 28223.34/28223.34 = 100.000%`), is aligned right.
_FIGURE_VALUE = re.compile(r"^-?[0-9][0-9.,]*%?$")
_RATIO = re.compile(r"^[a-z0-9_]+ = -?[0-9][0-9.,]*/-?[0-9][0-9.,]* = [0-9][0-9.]*%$")


def _is_figure_value(text) -> bool:
    text = str(text)
    return bool(_FIGURE_VALUE.match(text) or _RATIO.match(text))


def _figure_columns_of(cells) -> frozenset[int]:
    """The column indexes where every cell of `cells`, pairs of `(index, text)`, is a figure.
    The header is aligned by the same set."""
    columns: dict[int, bool] = {}
    for i, text in cells:
        columns[i] = columns.get(i, True) and _is_figure_value(text)
    return frozenset(i for i, figures_only in columns.items() if figures_only)


def _figure_columns(block) -> frozenset[int]:
    """The figure columns of a `table` block; the index counts separators, as the template
    does. A `-` is the gap the command prints and does not decide its column."""
    def cells():
        for row in block.extra.get("rows", ()):
            i = 0
            for fragment in row.fragments:
                if fragment.role == "sep":
                    i += 1
                elif fragment.role == "cell" and fragment.text != "-":
                    yield i, fragment.text
    return _figure_columns_of(cells())


def _chat_figure_columns(rows) -> frozenset[int]:
    """The same for the rows of a chat query, where a NULL does not decide its column."""
    return _figure_columns_of(
        (i, value) for row in rows for i, value in enumerate(row) if value is not None)


TEMPLATES.env.globals["figure_columns"] = _figure_columns
TEMPLATES.env.globals["chat_figure_columns"] = _chat_figure_columns
# `base.html` prints it on every page, so no page with figures can leave it out. The commands'
# line builders do not carry it, so it never shows twice.
TEMPLATES.env.globals["commitments_label"] = COMMITMENTS_LABEL

#: How the blocks of each page are grouped into cards.
_CARDS = {
    "start": layout.by_ledger,
    "coverage": layout.by_ledger,
    "metrics": lambda blocks: layout.by_header(blocks, frozenset({"section"})),
    "dossier": lambda blocks: layout.by_header(blocks, frozenset({"section"})),
    "search": lambda blocks: layout.by_header(blocks, frozenset({"group"})),
}


def _redacted(lines) -> list[str]:
    """`lines` with every natural person masked, one whole line at a time.

    It runs before `parse`: `shape` splits a line at spaces and signs (`## 12345678 Z` gives
    `12345678` and ` Z`) and no piece alone is a NIF. The mask only swaps characters of a NIF
    for `*`, so the shape of the line does not change."""
    return [links.mask_persons(line) for line in lines]


def page_context(title, lines, *, key, without_link, active=None, form=None,
                 value="", state=200, freshness_line=None) -> dict:
    """What `lines.html` draws: the command's lines masked, shaped into blocks and grouped
    into cards. `value`, the typed text that goes back into the box, is masked too.

    `without_link` has no default, since forgetting it would link the buyers. `freshness_line`
    is page furniture and not a command line: it is neither masked nor grouped."""
    lines = _redacted(lines)
    value = links.mask_persons(value)
    blocks = parse(lines)
    arrange = _CARDS.get(key)
    cards = arrange(blocks) if arrange else layout.by_header(blocks, frozenset())
    return {"title": title, "lines": lines, "blocks": blocks, "cards": cards,
            "key": key, "active": active, "form": form, "value": value,
            "state": state, "without_link": without_link, "freshness": freshness_line}


#: A longer question would overflow the margin left in `NUM_CTX`, and Ollama would truncate
#: the start of the prompt, which is the schema.
MAX_QUESTION_LENGTH = 500
LONG_QUESTION_MESSAGE = (
    f"the question is too long: at most {MAX_QUESTION_LENGTH} characters")

TWO_LEDGERS_WARNING = (
    "this query read tables of both ledgers; the two ledgers are never added together")
#: Shown instead of `TWO_LEDGERS_WARNING` when the SQL that ran stacks both ledgers with
#: `UNION` (`sql_review.joins_ledgers`).
LEDGERS_IN_ONE_COLUMN_WARNING = (
    "this query stacks rows of grants and of contracts in one column with UNION: they are"
    " figures of two ledgers, which are never added together, even under one header")
#: The usual cause of an empty answer is a filter that does not match the data as written, so
#: the page says it, and a zero is not read as a measured zero.
NO_ROWS_WARNING = (
    "the query found nothing: no rows. The usual cause is a filter that does not match the data"
    " as it is written (a name, a value from a list, a NIF): check it on the pages before"
    " reading it as a zero")
ONLY_ZEROS_WARNING = (
    "the query found nothing: one row of zeros and blanks, which is what count and sum give"
    " when the filter matches no row. Check it on the pages before reading it as a zero")
#: Goes before each of the response's `caveats`. It does not say the first attempt had the
#: problem: the second one can bring a new one.
WARNING_CAPTION = "the SQL review warns about this, and the query ran anyway"

#: p16, p14 and p25 of `data/demo_questions.csv`, in English. Development questions only: an
#: example on screen must not be one the model is scored on. How well it answers them in
#: English is unmeasured.
QUESTION_EXAMPLES = (
    "Which aid instrument has the most current grants?",
    "How many lots were awarded by negotiated procedure without publication,"
    " and how much money do they add up to?",
    "How many NIFs are both grant beneficiaries and contract awardees?",
)

#: What the page says for each outcome that is not a table.
RESULT_TITLE = {
    "refused": "the check before running it refused it",
    "error": "Postgres rejected it",
    "timeout": "the query did not finish",
    "model": "the model did not answer",
    "invalid_output": "the model's output is not the requested JSON (shown as it came)",
    "too_expensive": "the query did not run: it is too expensive",
    "sent_back": "the SQL review sent it back to the model",
}

#: Outcomes that come from neither the model nor the database, shown as a callout without a card.
NO_CARD = ("question_too_long", "quota", "busy")

PERSON_MESSAGE = "the demo shows no dossier of a natural person"
#: What `/search` answers, without reading the database, when `links.is_person_search` takes
#: the input for a person's NIF.
PERSON_SEARCH_MESSAGE = (
    "the demo does not search for the NIF of a natural person, nor for anything with seven"
    " digits in a row, which could be part of one")


def _is_of_person(key: str) -> bool:
    """`True` if the demo has no dossier for `key`: a natural person (`nif:X`) or an `idp:N`.

    `idp:N` is a beneficiary whose NIF BDNS hid, which it does for natural persons, so it is
    treated as one rather than building a dossier of someone nobody can identify."""
    # A key with `*` is a masked NIF. None resolves to one today.
    if key.startswith("idp:"):
        return True
    return key.startswith("nif:") and (
        "*" in key or links.is_person_nif(key[4:]))


def chat_context(value, r, lines, *, without_link, period) -> dict:
    """What `ask.html` draws: the question in the box, the response (`r`, or `None` without a
    question), the period block that ends its card (`period`, lines of `metrics`) and the
    companion figures of the ledgers it read. Lines and period are masked.

    `period` has no default: forgetting it would drop the period from every card."""
    lines = _redacted(lines)
    period = _redacted(period)
    return {
        "title": "ask", "value": value, "r": r, "lines": lines,
        "period": period, "period_parts": layout.parts(parse(period)),
        "quality": layout.parts(parse(lines)),
        # A dossier link for each NIF in the question, under the rules of `link`.
        "question_nifs": (
            links.linkable_nifs(r.question, without_link=without_link) if r is not None else ()),
        "two_ledgers": r is not None and len(r.ledgers) == 2,
        "two_ledgers_warning": TWO_LEDGERS_WARNING,
        "ledgers_in_one_column": (r is not None and r.sql is not None
                                  and sql_review.joins_ledgers(r.sql)),
        "one_column_warning": LEDGERS_IN_ONE_COLUMN_WARNING,
        "no_rows_warning": NO_ROWS_WARNING,
        "only_zeros_warning": ONLY_ZEROS_WARNING,
        "caveat_caption": WARNING_CAPTION,
        "result_titles": RESULT_TITLE,
        "no_card": NO_CARD,
        "examples": QUESTION_EXAMPLES,
        "without_link": without_link,
    }


#: What the page says when a question is not let in.
MINUTE_QUOTA_MESSAGE = ("too many questions in a row from this address:"
                        " try again in {seconds} s")
DAY_QUOTA_MESSAGE = "the demo has used up today's questions: come back tomorrow"
BUSY_MESSAGE = "another question is running: try again in a few seconds"


def period_usage(route: str) -> str:
    """What the page at `route` says about a badly given period, under the reason."""
    return (
        f"the period is given in YYYY-MM months: {route}?since=YYYY-MM (that month) or"
        f" {route}?since=YYYY-MM&until=YYYY-MM (from one to the other, both included)"
    )


PERIOD_USAGE = period_usage("/metrics")


def read_period_rows(conn) -> list[tuple]:
    """The rows of `v_coverage` that say which days were looked at, by ledger and window. The
    other figures are left out: several scan a whole ledger.

    Raises `IncompleteSchema` if the copy lacks a table. Transaction: rolled back."""
    return read_several(
        conn, tables=coverage.REQUIRED_TABLES,
        queries={"period": (db_dossier.PERIOD_QUERY,
                            {"figures": list(db_dossier.PERIOD_FIGURES)})},
    )["period"]


def read_loaded_period(conn) -> tuple[str, ...]:
    """The period block `metrics` prints without a period. It is read at startup and on each
    reload, not per question. Raises `IncompleteSchema`; rolls its transaction back."""
    return tuple(metrics.lines_of_period(read_period_rows(conn), None))


def read_loaded(pages_conn, conn_chat, *,
                clock: Callable[[], float] = time.monotonic) -> tuple[reload.Loaded, float]:
    """What the web reads from the copy and a reload reads again: the stamp and the period with
    the pages role, the closed lists with the chat role. Returns them with the seconds the
    lists took. Closes no connection.

    The stamp goes first, so the rest can only be newer; read last, a change in between would
    hide behind a new stamp. The `rollback` closes the stamp's transaction before the period
    opens its read-only one."""
    stamp = runs.stamp(pages_conn)
    pages_conn.rollback()
    period = read_loaded_period(pages_conn)
    before = clock()
    lists = schema.closed_lists(conn_chat)
    lists_s = round(clock() - before, 3)
    return reload.Loaded(stamp=stamp, period=period, closed_lists=lists), lists_s


def request_period(since: str, until: str) -> metrics.Period | None:
    """The period of `?since=&until=` by the command's rule: none, everything loaded; `since`
    alone, that month; both, a range. An empty value is absent (a form sent blank).

    Raises `metrics.InvalidPeriod`, also for `until` alone: there is no first month to count
    from, and any guess would give a figure for another period."""
    if until and not since:
        raise metrics.InvalidPeriod("until without since: a period starts with since")
    return metrics.read_period([value for value in (since, until) if value])


#: libpq settings of the reload's connections: 10 s to connect, and a silent connection is
#: dropped after about 60 s. Without them a network that loses packets would hold the one reload
#: for the system's keepalive. The database's `statement_timeout` cuts a slow query.
RELOAD_CONNECTION = {"connect_timeout": 10, "keepalives": 1, "keepalives_idle": 30,
                     "keepalives_interval": 10, "keepalives_count": 3}


def connect_for_reload(dsn: str) -> psycopg.Connection:
    """A connection to `dsn` with `RELOAD_CONNECTION` on top."""
    return connect_db(make_conninfo(dsn, **RELOAD_CONNECTION))


@dataclass(frozen=True)
class Settings:
    """What the app needs, read from the environment by `commands/web.py`.

    `quota=None` takes the default limits. `ip_header` names the header with the visitor's
    address behind a trusted proxy; empty uses the connection's, which a client cannot choose.
    `loaded` is what the app starts with and `Reload` replaces when the copy changes."""

    pages_dsn: str
    chat_dsn: str
    translator: object | None = None
    schema_text: str = ""
    examples: tuple = ()
    budget: float = flow.BUDGET
    max_cost: float = cost.MAX_COST
    # `Quota` and not `quota.Quota`: inside the class, `quota` is this field.
    quota: Quota | None = None
    ip_header: str = ""
    #: The default has no stamp, so the copy is not watched: otherwise every test app would
    #: reload behind the test's back. It has no period and no lists to check either.
    loaded: reload.Loaded = field(default_factory=lambda: reload.Loaded(
        stamp=None, period=(), closed_lists={}))


def _redact_values(value):
    """`value`, read from a JSON line, with every text at any depth passed through
    `links.mask_for_log`. Object keys stay."""
    if isinstance(value, str):
        return links.mask_for_log(value)
    if isinstance(value, dict):
        return {key: _redact_values(v) for key, v in value.items()}
    if isinstance(value, list):
        return [_redact_values(v) for v in value]
    return value


def redacted_log_line(r: flow.Response) -> str:
    """The log line of `r` with every text value masked: the question, the SQL the model copied
    from it and any field added later.

    Values are masked, never the written line: `json.dumps` writes a newline as `\\n`, whose `n`
    would glue to the DNI after it and hide its left edge from the mask."""
    fields = _redact_values(json.loads(flow.log_line(r)))
    return json.dumps(fields, ensure_ascii=False)


def _in_page_order(ledgers: frozenset[str]) -> list[str]:
    """`ledgers` in the order the pages show them: grants, then contracts."""
    return [ledger for ledger in LEDGERS if ledger in ledgers]


def log_question(r: flow.Response) -> None:
    """Emits `chat.question`: the masked log line plus reviews, caveats and ledgers, which carry
    no visitor text. INFO only for rows that found something."""
    fields = json.loads(redacted_log_line(r))
    fields["reviews"] = len(r.reviews)
    fields["caveats"] = len(r.caveats)
    fields["ledgers"] = _in_page_order(r.ledgers)
    level = logging.INFO if r.result == "rows" and not r.is_empty else logging.WARNING
    log.log(level, "chat.question", extra={"fields": fields})


def record_rejection(reason: str, status: int) -> None:
    """Emits `chat.rejection`: a question that never reached the model, and why."""
    log.warning("chat.rejection", extra={"fields": {"reason": reason, "status": status}})


class _Site:
    """What the routes of one app share: its settings, what a reload replaces and the buyers.
    Creating it does not connect."""

    def __init__(self, config: Settings, *, clock: Callable[[], float],
                 start_up: Callable[[Callable[[], None]], None]) -> None:
        self.config = config
        self._clock = clock
        self.reloader = reload.Reload(
            config.loaded, read_stamp=self._read_stamp, read=self._read_all,
            clock=clock, start_up=start_up)
        #: The buyers' NIFs with the stamp they were read under (`without_link`).
        self._buyers: tuple[runs.Stamp | None, frozenset[str]] | None = None

    @contextmanager
    def connection(self):
        conn = connect_db(self.config.pages_dsn)
        try:
            yield conn
        finally:
            conn.close()

    def _read_stamp(self) -> runs.Stamp:
        conn = connect_for_reload(self.config.pages_dsn)
        try:
            return runs.stamp(conn)
        finally:
            conn.close()

    def _read_all(self) -> tuple[reload.Loaded, float]:
        pages_conn = connect_for_reload(self.config.pages_dsn)
        try:
            conn_chat = connect_for_reload(self.config.chat_dsn)
            try:
                return read_loaded(pages_conn, conn_chat, clock=self._clock)
            finally:
                conn_chat.close()
        finally:
            pages_conn.close()

    def without_link(self) -> frozenset[str]:
        """The NIFs of `buyers`, read on first use and kept while the reload serves the same
        stamp. The stamp is taken before the read, so a reload in between makes the next page
        read again. Lazy, because creating the app must not connect; a failed read keeps
        nothing."""
        stamp = self.reloader.current.stamp
        saved = self._buyers
        if saved is not None and saved[0] == stamp:
            return saved[1]
        with self.connection() as conn:
            rows = read(
                conn, tables=("buyers",), query="SELECT buyer_nif FROM buyers")
        nifs = frozenset(row[0].upper() for row in rows if row[0])
        # An empty result (a copy not yet projected) is not kept, or every buyer would be linked
        # for as long as the app lives.
        if not nifs:
            return nifs
        self._buyers = (stamp, nifs)
        return nifs

    def page(self, request, title, lines, *, key, active=None, form=None, value="",
             state=200, with_links=True, freshness_line=None):
        """Renders `lines.html`. `key` picks the description and the card layout; `active`, the
        highlighted navigation entry (none on error pages)."""
        # Error pages read nothing to decide what to link: the copy may be what failed.
        buyers = self.without_link() if lines and with_links else frozenset()
        return TEMPLATES.TemplateResponse(
            request,
            "lines.html",
            page_context(title, lines, key=key, active=active,
                         form=form, value=value, state=state,
                         without_link=buyers, freshness_line=freshness_line),
            status_code=state,
        )


def _log_error(request: Request, exc: Exception) -> None:
    # The class and the route template only, like the page.
    route = request.scope.get("route")
    log.error("web.error", extra={"fields": {
        "route": getattr(route, "path", None) or "unrouted",
        "exception": type(exc).__name__}})


def _handle_errors(app: FastAPI, site: _Site) -> None:
    """The error pages, which do not read the database (`with_links=False`)."""

    @app.exception_handler(IncompleteSchema)
    def incomplete_schema(request: Request, exc: IncompleteSchema):
        _log_error(request, exc)
        return site.page(
            request, "the copy is missing part of its schema", [str(exc)], key="error", state=503,
            with_links=False)

    @app.exception_handler(psycopg.OperationalError)
    def database_unresponsive(request: Request, exc: psycopg.OperationalError):
        # The class only: the message can carry the DSN or data. Covers a stopped or unreachable
        # copy and the pages' `statement_timeout`.
        _log_error(request, exc)
        return site.page(
            request, "the demo database is not responding", [type(exc).__name__], key="error",
            state=503, with_links=False)

    @app.exception_handler(psycopg.DataError)
    def invalid_input(request: Request, exc: psycopg.DataError):
        # Text Postgres will not take (a NUL in `q`): the input's fault. The class only.
        _log_error(request, exc)
        return site.page(
            request, "the input is not valid", [type(exc).__name__], key="error",
            state=400, with_links=False)

    @app.exception_handler(psycopg.Error)
    def half_built_database(request: Request, exc: psycopg.Error):
        # A missing permission, column or function in the copy. The class only.
        _log_error(request, exc)
        return site.page(
            request, "the demo database cannot answer", [type(exc).__name__],
            key="error", state=503, with_links=False)

    @app.exception_handler(StarletteHTTPException)
    def unknown_route(request: Request, exc: StarletteHTTPException):
        # Without this an unknown URL answers FastAPI's JSON. The line is fixed because the typed
        # path is visitor input, and there is no `web.error`: the app did not fail.
        if exc.status_code == 404:
            return site.page(request, "that page does not exist",
                             ["404: no page has that address"], key="error",
                             state=404, with_links=False)
        return site.page(request, "the request cannot be served", [str(exc.status_code)],
                         key="error", state=exc.status_code, with_links=False)


def _serve_ledgers(app: FastAPI, site: _Site) -> None:
    """The pages that summarise both ledgers: `/`, `/coverage`, `/delays` and `/metrics`."""

    @app.get("/", response_class=HTMLResponse)
    def start(request: Request):
        with site.connection() as conn:
            rows = read_period_rows(conn)
            last = runs.last_run(conn)
        return site.page(request, "what is loaded", coverage.lines(rows),
                         key="start", active="start",
                         freshness_line=freshness.line(last))

    @app.get("/coverage", response_class=HTMLResponse)
    def coverage_page(request: Request, since: str = "", until: str = ""):
        try:
            period = request_period(since, until)
        except metrics.InvalidPeriod as exc:
            return site.page(request, "coverage", [str(exc), period_usage("/coverage")],
                             key="error", state=400, with_links=False)
        with site.connection() as conn:
            rows = coverage.read_coverage(conn, period, saved=True)
            last = runs.last_run(conn)
        return site.page(request, "coverage", coverage.coverage_lines(rows, period),
                         key="coverage", active="coverage",
                         freshness_line=freshness.line(last))

    @app.get("/delays", response_class=HTMLResponse)
    def delays_page(request: Request):
        with site.connection() as conn:
            rows = delays.read_delays(conn)
        return site.page(request, "publication delays", delays.delay_lines(rows),
                         key="delays", active="delays")

    @app.get("/metrics", response_class=HTMLResponse)
    def metrics_page(request: Request, since: str = "", until: str = ""):
        try:
            period = request_period(since, until)
        except metrics.InvalidPeriod as exc:
            return site.page(request, "metrics", [str(exc), PERIOD_USAGE], key="error",
                             state=400, with_links=False)
        try:
            measures = metrics.measures()
        except metrics.ImpossibleMeasure as exc:
            return site.page(request, "metrics", [str(exc)], key="error", state=503,
                             with_links=False)
        with site.connection() as conn:
            report = metrics.read_metrics(conn, period, saved=True)
        lines = metrics.report_lines(report.rows, report.companions, measures,
                                     in_period=report.in_period,
                                     page_companions=report.page_companions, period=period)
        return site.page(request, "metrics", lines, key="metrics", active="metrics")


def dossier_lines(site: _Site, text: str) -> tuple[list[str], int]:
    """The lines of `commands.dossier` for `text` and the HTTP status. A masked input and a
    person's NIF (typed, inside the text or resolved) are refused; the first two before
    connecting. 404 only when nothing matches: candidates, an empty dossier and both refusals
    are pages with content, so 200."""
    entry = classify(text)
    if isinstance(entry, Masked):
        return [dossier.MASKED_MESSAGE], 200
    if links.is_person_search(text):
        return [PERSON_MESSAGE], 200
    # `classify` takes `LANZAROTE` for a `Nif` (K, L and M allow a body without digits): what
    # cannot be linked is searched as a name.
    if isinstance(entry, Nif) and not links.is_linkable(entry.value):
        entry = Text(text)
    with site.connection() as conn:
        resolution = db_dossier.resolve(conn, entry)
        found = None
        if isinstance(resolution, db_dossier.UniqueKey):
            if _is_of_person(resolution.key):
                return [PERSON_MESSAGE], 200
            found = db_dossier.read_dossier(
                conn, resolution.key, tables=dossier.REQUIRED_TABLES)
    lines, _code = dossier.output_lines(
        text, resolution, found, on_web=True, redact=links.mask_persons)
    return lines, 404 if isinstance(resolution, db_dossier.NothingFound) else 200


def _on_one_line(typed: str) -> str:
    """The typed text with every run of spaces and line breaks as one space.

    The pages repeat the search inside a report line, and `shape.parse` splits on line breaks:
    a typed one would draw a line the command never printed, with any figure the link's author
    wanted."""
    return " ".join(typed.split())


def _serve_dossiers(app: FastAPI, site: _Site) -> None:
    """`/search` and `/dossier`, the pages that read what the visitor types."""

    @app.get("/search", response_class=HTMLResponse)
    def search_page(request: Request, q: str = ""):
        text = _on_one_line(q)
        if not text:
            return site.page(request, "search", [], key="search", form="search")
        # Before connecting, so a right and a wrong digit give the same answer.
        if links.is_person_search(text):
            return site.page(request, "search", [PERSON_SEARCH_MESSAGE], key="search",
                             form="search", value=text)
        with site.connection() as conn:
            results = search.read_search(conn, text)
        return site.page(
            request, "search", search.search_lines(text, results),
            key="search", form="search", value=text)

    def dossier_page(request: Request, typed: str):
        text = _on_one_line(typed)
        if not text:  # `classify` raises on an empty input
            return site.page(request, "dossier", [], key="dossier", active="dossier",
                             form="dossier")
        lines, state = dossier_lines(site, text)
        return site.page(
            request, "dossier", lines, key="dossier", active="dossier",
            form="dossier", value=text, state=state)

    @app.get("/dossier/{nif}", response_class=HTMLResponse)
    def dossier_by_nif(request: Request, nif: str):
        return dossier_page(request, nif)

    @app.get("/dossier", response_class=HTMLResponse)
    def dossier_by_text(request: Request, q: str = ""):
        return dossier_page(request, q)


class _Chat:
    """`/ask`: the quota of one app and what it does with each question."""

    def __init__(self, site: _Site) -> None:
        self._site = site
        self._config = site.config
        self._quota = self._config.quota if self._config.quota is not None else quota.Quota()

    def _address(self, request: Request) -> str:
        """The address the quota counts: the first value of the configured header (behind a
        proxy the client comes first), or the connection's."""
        if self._config.ip_header:
            value = request.headers.get(self._config.ip_header, "")
            if value.strip():
                return value.split(",")[0].strip()
        return request.client.host if request.client else ""

    def _respond(self, request, text, r, *, loaded, without_link=frozenset(), state=200,
                 wait=None):
        lines = []
        # Without coverage (the limit passed) there are no companion figures, not even headers:
        # the response's warning says why.
        if r is not None and r.coverage:
            for ledger in _in_page_order(r.ledgers):
                lines.extend(metrics.companion_lines(ledger, r.coverage))
        headers = {"Retry-After": str(wait)} if wait is not None else None
        # The question goes back masked: a typed DNI is not repeated on screen.
        value = links.mask_persons(text)
        if r is not None:
            r = replace(r, question=links.mask_persons(r.question))
        return TEMPLATES.TemplateResponse(
            request, "ask.html",
            chat_context(value, r, lines, without_link=without_link, period=loaded.period),
            status_code=state, headers=headers)

    def ask(self, request: Request, q: str):
        # Read once per request, so the card's period and the review's lists come from the same
        # copy even if a reload replaces it.
        loaded = self._site.reloader.current
        text = q.strip()
        if len(text) > MAX_QUESTION_LENGTH:
            # Neither the model nor the database.
            record_rejection("question_too_long", 200)
            return self._respond(
                request, text, flow.Response("", "question_too_long", error=LONG_QUESTION_MESSAGE),
                loaded=loaded)
        if not text:
            return self._respond(request, text, None, loaded=loaded)
        if self._config.translator is None:
            record_rejection("without_model", 200)
            return self._respond(
                request, text, flow.Response(text, "model", error="the demo started without a model"),
                loaded=loaded)
        # Slot and quota come before the model. The slot first: a 503, for a busy slot or a copy
        # that is down, must not spend the minute or the day.
        with self._quota.slot() as is_free:
            if not is_free:
                record_rejection("busy", 503)
                return self._respond(
                    request, text, flow.Response("", "busy", error=BUSY_MESSAGE),
                    loaded=loaded, state=503, wait=quota.SLOT_WAIT)
            # Before counting: if the copy does not answer, the 503 goes out now.
            without_link = self._site.without_link()
            rejection = self._quota.count(self._address(request))
            if rejection is not None:
                message = (MINUTE_QUOTA_MESSAGE.format(seconds=rejection.wait)
                           if rejection.reason == "minute" else DAY_QUOTA_MESSAGE)
                record_rejection(f"quota_{rejection.reason}", 429)
                return self._respond(
                    request, text, flow.Response("", "quota", error=message),
                    loaded=loaded, state=429, wait=rejection.wait)
            r = flow.ask(
                text, translator=self._config.translator,
                connect_chat=lambda: connect_db(self._config.chat_dsn),
                schema_text=self._config.schema_text, examples=self._config.examples,
                budget=self._config.budget, max_cost=self._config.max_cost,
                closed_lists=loaded.closed_lists)
            log_question(r)
        return self._respond(request, text, r, loaded=loaded, without_link=without_link)


def _serve_chat(app: FastAPI, site: _Site) -> None:
    chat = _Chat(site)

    @app.get("/ask", response_class=HTMLResponse)
    def ask_page(request: Request, q: str = ""):
        return chat.ask(request, q)


def create_app(config: Settings, *, clock: Callable[[], float] = time.monotonic,
               start_up: Callable[[Callable[[], None]], None] = reload.in_thread) -> FastAPI:
    """The app with its routes. It does not connect until the first request.

    `clock` and `start_up` are the reload's seams for tests. Every request calls
    `reloader.touch`, which checks the copy on another thread: no visit waits for it."""
    site = _Site(config, clock=clock, start_up=start_up)
    app = FastAPI(title="boe-agent · demo", docs_url=None, redoc_url=None, openapi_url=None,
                  dependencies=[Depends(site.reloader.touch)])
    app.add_middleware(Stopwatch)
    _handle_errors(app, site)
    _serve_ledgers(app, site)
    _serve_dossiers(app, site)
    _serve_chat(app, site)
    return app
