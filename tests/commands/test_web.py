"""The entry point of the demo, serving nothing."""

from datetime import UTC, datetime

import psycopg
import pytest

from boe_agent.commands import web
from boe_agent.db import runs
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.chat import instructions
from tests.support.event_log import captured
from boe_agent.chat.translator import (
    ModelNotResponding, InvalidOutput, Translation,
)


class Fake:
    name = "fake"

    def __init__(self, output):
        self.output = output

    def translate(self, messages, *, timeout):
        if isinstance(self.output, Exception):
            raise self.output
        return self.output


def test_without_environment_it_exits_two_and_names_it(monkeypatch, capsys):
    for variable in ("BOE_DEMO_PAGES_DSN", "BOE_DEMO_CHAT_DSN", "BOE_DEMO_MODEL"):
        monkeypatch.delenv(variable, raising=False)
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    assert "BOE_DEMO_PAGES_DSN" in capsys.readouterr().err


def test_warmup_when_it_fits():
    assert web.warm_up(Fake(Translation("SELECT 1", "x", "{}", 6000)), "E", ()) == 6000


@pytest.mark.parametrize("output", (
    Translation("SELECT 1", "x", "{}", 7500),       # 7500 + 1024 > 8192
    Translation("SELECT 1", "x", "{}", None),       # Ollama did not say how many
    InvalidOutput("garbage", 8000),
))
def test_warmup_when_it_does_not_fit_or_is_unknown(output):
    with pytest.raises(ValueError):
        web.warm_up(Fake(output), "E", ())


def test_warmup_with_invalid_output_that_fits_counts_tokens():
    # The JSON may come out wrong in the warm-up: what matters is the tokens.
    assert web.warm_up(Fake(InvalidOutput("garbage", 5000)), "E", ()) == 5000


def test_warmup_lets_an_unresponsive_model_through():
    with pytest.raises(ModelNotResponding):
        web.warm_up(Fake(ModelNotResponding("http://x", "down")), "E", ())


# --- `_main` with the database, the model and the server replaced ----------------------------


#: The stamp the `_main` tests "read" from the copy.
STAMP = runs.Stamp(startup=datetime(2026, 11, 14, 8, 0, tzinfo=UTC), base=16384, run=5)


class _Connection:
    closed = False

    def rollback(self):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def environment(monkeypatch):
    monkeypatch.setenv("BOE_DEMO_PAGES_DSN", "dsn-pages")
    monkeypatch.setenv("BOE_DEMO_CHAT_DSN", "dsn-chat")
    monkeypatch.setenv("BOE_DEMO_MODEL", "fake:1b")
    monkeypatch.delenv("BOE_DEMO_MODEL_URL", raising=False)
    connection = _Connection()
    monkeypatch.setattr(web, "connect_db", lambda dsn: connection)
    monkeypatch.setattr(web.schema, "schema_text_of", lambda conn: "E")
    monkeypatch.setattr(web.schema, "closed_lists", lambda conn: {"level1": {"grants": frozenset({"ESTADO"})}})
    monkeypatch.setattr(web, "model_prompt", lambda url, model: ("", ()))  # nothing baked
    from boe_agent.web import app as web_app
    monkeypatch.setattr(web_app, "read_loaded_period", lambda conn: ("## period: x",))
    monkeypatch.setattr(runs, "stamp", lambda conn: STAMP)
    return connection


def _with_model(monkeypatch, output):
    created = []

    def factory(url, model, *, num_ctx, skip=0):
        fake = Fake(output)
        fake.name, fake.url, fake.num_ctx, fake.skip = model, url, num_ctx, skip
        created.append(fake)
        return fake

    monkeypatch.setattr(web, "OllamaTranslator", factory)
    return created


def _record_connections(monkeypatch):
    """Replaces `connect_db`; returns the `(dsn, connection)` pairs it opens."""
    opened = []

    def connect_db(dsn):
        opened.append((dsn, _Connection()))
        return opened[-1][1]

    monkeypatch.setattr(web, "connect_db", connect_db)
    return opened


def test_main_warms_up_and_serves_on_port_8000(environment, monkeypatch, capsys):
    created = _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 6000))
    served = []
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: served.append((app, kw)))
    web._main(["--host", "0.0.0.0"])
    # No uvicorn access log: it would print the URL with the question.
    assert served and served[0][1] == {"host": "0.0.0.0", "port": 8000, "access_log": False}
    assert created[0].url == "http://localhost:11434" and created[0].num_ctx == 8192
    output = capsys.readouterr().out
    assert "fake:1b ready" in output and "6000 of 8192" in output and "fingerprint" in output
    assert "prompt in the model" not in output and created[0].skip == 0
    assert environment.closed


def test_main_logs_web_ready_with_the_model_and_limits(environment, monkeypatch):
    _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 6000))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    monkeypatch.setenv("BOE_DEMO_QUESTIONS_PER_MINUTE", "2")
    with captured() as events:
        web._main([])
    [ready] = events.named("web.ready")
    assert ready["model"] == "fake:1b" and ready["tokens"] == 6000 and ready["num_ctx"] == 8192
    assert len(ready["fingerprint"]) == 12 and ready["prompt_in_model"] is False
    assert ready["per_minute"] == 2 and "max_cost" in ready
    assert "dsn-pages" not in events.text and "dsn-chat" not in events.text   # without the DSNs


class _Clock:
    """Advances only when a replaced step says how long it took, so the sums are exact."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def step(self, seconds, returns_value):
        def do_it(*args, **kwargs):
            self.now += seconds
            return returns_value

        return do_it


def test_main_says_in_web_ready_how_long_startup_and_lists_took(environment, monkeypatch):
    # Each step takes a power of two: if the sum leaves one out, the total says which.
    from boe_agent.web import app as web_app

    _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 6000))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    clock = _Clock()
    monkeypatch.setattr(web, "connect_db", clock.step(1.0, environment))   # twice: chat and pages
    monkeypatch.setattr(web.schema, "schema_text_of", clock.step(4.0, "E"))
    monkeypatch.setattr(web.schema, "closed_lists", clock.step(8.1254, {"level1": {}}))
    monkeypatch.setattr(web_app, "read_loaded_period", clock.step(16.0, ("## period: x",)))
    monkeypatch.setattr(web, "warm_up", clock.step(32.0, 6000))
    monkeypatch.setattr(web_app, "create_app", clock.step(64.0, object()))   # after the event
    with captured() as events:
        web._main([], clock=clock)
    [ready] = events.named("web.ready")
    assert ready["lists_s"] == 8.125      # the lists only, in milliseconds
    assert ready["startup_s"] == 62.125   # 1 + 1 + 4 + 8.1254 + 16 + 32, without `create_app`


def test_web_ready_counts_the_period_lines_and_does_not_carry_them(environment, monkeypatch):
    # They come from `v_coverage`, and an event carries no database rows. The app does get the
    # block: every chat card ends with it.
    from boe_agent.web import app as web_app

    _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 6000))
    configurations = _configurations(monkeypatch)
    block = ("## period: all loaded", "the dates", "january: 41178 of 41178")
    monkeypatch.setattr(web_app, "read_loaded_period", lambda conn: block)
    with captured() as events:
        web._main([])
    [ready] = events.named("web.ready")
    assert ready["period_lines"] == 3 and "period" not in ready
    assert not any(line in events.text for line in block)
    assert configurations[0].loaded.period == block


def test_main_passes_the_environment_limits_to_the_app(environment, monkeypatch):
    # The cost gate, the quota and the address header come from the environment.
    _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 6000))
    configurations = _configurations(monkeypatch)
    for variable, value in (("BOE_DEMO_MAX_COST", "5"), ("BOE_DEMO_QUESTIONS_PER_MINUTE", "2"),
                            ("BOE_DEMO_QUESTIONS_PER_DAY", "3"), ("BOE_DEMO_IP_HEADER", "X-Real-IP")):
        monkeypatch.setenv(variable, value)
    web._main([])
    (config,) = configurations
    assert (config.max_cost, config.ip_header) == (5.0, "X-Real-IP")
    assert (config.quota.per_minute, config.quota.per_day) == (2, 3)
    # The closed lists read from the copy at startup reach the app.
    assert config.loaded.closed_lists == {"level1": {"grants": frozenset({"ESTADO"})}}


def test_the_default_limits_and_a_malformed_one():
    limits = web.environment_limits({})
    assert limits == {"max_cost": 10_000_000.0, "per_minute": 6, "per_day": 500,
                      "ip_header": ""}
    with pytest.raises(ValueError, match="BOE_DEMO_QUESTIONS_PER_DAY"):
        web.environment_limits({"BOE_DEMO_QUESTIONS_PER_DAY": "many"})
    with pytest.raises(ValueError, match="BOE_DEMO_QUESTIONS_PER_MINUTE"):
        web.environment_limits({"BOE_DEMO_QUESTIONS_PER_MINUTE": "0"})   # zero would mean none
    for raw in ("nan", "inf", "-1", "a lot"):                            # they would switch the gate off
        with pytest.raises(ValueError, match="BOE_DEMO_MAX_COST"):
            web.environment_limits({"BOE_DEMO_MAX_COST": raw})
    assert web.environment_limits({"BOE_DEMO_MAX_COST": "0"})["max_cost"] == 0.0


def _bake(monkeypatch, *, swap=None):
    """Makes `/api/show` return the app's prompt for schema "E" (with `swap`, a changed system
    text); returns how many examples there are."""
    examples = instructions.load_examples()
    prefix = instructions.messages("E", examples, "")[:-1]
    system = prefix[0].content + (swap or "")
    monkeypatch.setattr(web, "model_prompt",
                        lambda url, model: (system, tuple(prefix[1:])))
    return len(examples)


def test_main_with_baked_prompt_skips_the_prefix_and_says_so(environment, monkeypatch, capsys):
    k = _bake(monkeypatch)
    created = _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 400))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    web._main([])
    assert created[0].skip == 1 + 2 * k
    output = capsys.readouterr().out
    assert "prompt in the model" in output
    assert f"fingerprint {instructions.fingerprint('E', instructions.load_examples())}" in output


def test_main_with_another_baked_prompt_exits_two_naming_fingerprint(environment, monkeypatch,
                                                                     capsys):
    _bake(monkeypatch, swap=" and more")
    _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 400))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("should not serve"))
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert instructions.fingerprint("E", instructions.load_examples()) in err
    assert "fake:1b" in err and "a prompt other than" in err


def test_main_exits_two_if_api_show_does_not_answer(environment, monkeypatch, capsys):
    def down(url, model):
        raise ModelNotResponding(url, "HTTP 404: model not found")

    monkeypatch.setattr(web, "model_prompt", down)
    created = _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 400))
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2 and not created
    assert "model not found" in capsys.readouterr().err


def test_main_does_not_serve_if_the_prompt_does_not_fit(environment, monkeypatch, capsys):
    _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 7500))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("should not serve"))
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    assert "does not fit" in capsys.readouterr().err


def test_main_exits_two_if_the_model_does_not_answer(environment, monkeypatch, capsys):
    _with_model(monkeypatch, ModelNotResponding("http://localhost:11434", "ConnectError: no"))
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "the model does not respond at http://localhost:11434" in err and "ConnectError" in err


def test_main_exits_two_if_the_copy_is_down(environment, monkeypatch, capsys):
    def down(dsn):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(web, "connect_db", down)
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    assert "cannot connect to the demo copy" in capsys.readouterr().err


@pytest.mark.parametrize("read, failure, messages", [
    pytest.param("schema_text_of", IncompleteSchema("the chat cannot see: grants"),
                 ("the chat cannot see: grants",), id="copy-lacks-schema"),
    # `QueryCanceled` is an `OperationalError`: unhandled it would be a traceback and exit 1.
    pytest.param("closed_lists", psycopg.errors.QueryCanceled(
                     "canceling statement due to statement timeout"),
                 ("cannot read the demo copy", "statement timeout"), id="lists-timeout"),
])
def test_main_exits_two_if_the_schema_or_the_lists_cannot_be_read(
        environment, monkeypatch, capsys, read, failure, messages):
    def failing(conn):
        raise failure

    monkeypatch.setattr(web.schema, read, failing)
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert all(message in err for message in messages)
    assert environment.closed


# --- The loaded period is read once, at startup, with the pages role ----------------------


def _configurations(monkeypatch):
    import uvicorn

    from boe_agent.web import app as web_app
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    configurations = []
    monkeypatch.setattr(web_app, "create_app",
                        lambda config: configurations.append(config) or object())
    return configurations


def test_main_reads_the_period_once_with_the_pages_role(environment, monkeypatch):
    from boe_agent.web import app as web_app

    _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 6000))
    configurations = _configurations(monkeypatch)
    opened = _record_connections(monkeypatch)
    reads = []
    monkeypatch.setattr(web_app, "read_loaded_period",
                        lambda conn: reads.append(conn) or ("## period: read",))
    web._main([])
    (config,) = configurations
    assert config.loaded.period == ("## period: read",)
    (pages,) = [conn for dsn, conn in opened if dsn == "dsn-pages"]
    assert reads == [pages] and pages.closed


@pytest.mark.parametrize("failure, message", (
    (IncompleteSchema("missing: v_coverage"), "missing: v_coverage"),
    # It did connect: the read failed, and with a cold cache that is usually the role's limit.
    (psycopg.errors.QueryCanceled("canceling statement due to statement timeout"),
     "cannot read the demo copy"),
))
def test_main_exits_two_if_the_period_cannot_be_read(environment, monkeypatch, capsys,
                                                     failure, message):
    from boe_agent.web import app as web_app

    def failing(conn):
        raise failure

    monkeypatch.setattr(web_app, "read_loaded_period", failing)
    import uvicorn
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("should not serve"))
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    assert message in capsys.readouterr().err
    assert environment.closed


# --- The stamp of the copy is read before the period and reaches the app --------------------


def test_main_reads_stamp_with_pages_before_period_and_passes_to_app(
        environment, monkeypatch):
    # Why before: what is read after the stamp can only be newer than it, and the reload
    # compares stamps; a stamp read after the period could hide a change.
    from boe_agent.web import app as web_app

    _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 6000))
    configurations = _configurations(monkeypatch)
    opened = _record_connections(monkeypatch)
    calls = []
    monkeypatch.setattr(runs, "stamp", lambda conn: calls.append(("stamp", conn)) or STAMP)
    monkeypatch.setattr(web_app, "read_loaded_period",
                        lambda conn: calls.append(("period", conn)) or ("## period: read",))
    web._main([])
    (config,) = configurations
    assert config.loaded.stamp == STAMP
    (pages,) = [conn for dsn, conn in opened if dsn == "dsn-pages"]
    assert calls == [("stamp", pages), ("period", pages)]


def test_main_opens_the_pages_before_the_chat_and_closes_both(environment, monkeypatch):
    _with_model(monkeypatch, Translation("SELECT 1", "x", "{}", 6000))
    _configurations(monkeypatch)
    opened = _record_connections(monkeypatch)
    web._main([])
    assert [dsn for dsn, _ in opened] == ["dsn-pages", "dsn-chat"]
    assert all(conn.closed for _, conn in opened)


def test_main_if_chat_cannot_connect_closes_pages_and_exits_two(environment, monkeypatch,
                                                                capsys):
    pages = _Connection()

    def connect_db(dsn):
        if dsn == "dsn-chat":
            raise psycopg.OperationalError("connection refused")
        return pages

    monkeypatch.setattr(web, "connect_db", connect_db)
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2 and pages.closed
    assert "cannot connect to the demo copy" in capsys.readouterr().err


def test_main_if_reading_the_stamp_fails_exits_two_and_closes_both(environment, monkeypatch,
                                                                   capsys):
    opened = _record_connections(monkeypatch)

    def fail(conn):
        raise psycopg.OperationalError("server closed the connection")

    monkeypatch.setattr(runs, "stamp", fail)
    with pytest.raises(SystemExit) as exc:
        web._main([])
    assert exc.value.code == 2
    assert "cannot read the demo copy" in capsys.readouterr().err
    assert len(opened) == 2 and all(conn.closed for _, conn in opened)
