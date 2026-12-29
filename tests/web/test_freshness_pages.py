"""The freshness line of `/` and `/coverage`, and the reload of what the web reads at startup,
against a database."""

import json
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from boe_agent.db import runs
from boe_agent.db.connection import connect_db
from boe_agent.chat import schema, flow
from boe_agent.chat.translator import Translation
from boe_agent.web import app as web_app
from boe_agent.web import freshness, reload
from boe_agent.web.app import Settings, create_app
from tests.support.demo_database import apply_roles
from tests.db.test_runs import _run, _log
from tests.chat.test_sql_review import LISTS
from tests.web.conftest import lines_of, split_up
from tests.web.test_ask import _card
from tests.support.clock import Clock

pytestmark = pytest.mark.db

BY_HAND = "This copy records no pipeline run: its data was loaded by hand."
NO_PERMISSION = "This copy does not let the web read its runs."
PAGES = ("/", "/coverage")
OLD_PERIOD = "## period: old"


def _db_today(conn):
    """Madrid's day by the database clock, the one the web judges the delay with."""
    return conn.execute("SELECT (now() AT TIME ZONE 'Europe/Madrid')::date").fetchone()[0]


def _freshness_line(html: str) -> str | None:
    """The text of a page's `<p class="freshness">`, or `None` without one."""
    found = re.findall(r'<p class="freshness">(.*?)</p>', html, re.S)
    assert len(found) <= 1
    return found[0] if found else None


@pytest.mark.parametrize("route", PAGES)
def test_without_runs_the_line_says_it_was_loaded_by_hand(demo, route):
    html = demo["client"].get(route).text
    assert _freshness_line(html) == BY_HAND
    # Page furniture: none of the `ln` lines is this one.
    assert not any("runs" in line for line in lines_of(html))
    assert html.count('class="ln') == len(lines_of(html))


@pytest.mark.parametrize("route", PAGES)
def test_with_a_run_the_line_says_when_and_up_to_which_day(demo, route):
    today = _db_today(demo["admin"])
    _log(demo["admin"], _run(today=today))
    html = demo["client"].get(route).text
    line = _freshness_line(html)
    assert line is not None
    assert "Last pipeline run:" in line
    assert f"Data up to date through {today - timedelta(days=1)}." in line
    assert "further behind" not in line
    assert not any("runs" in text for text in lines_of(html))


@pytest.mark.parametrize("route", PAGES)
def test_with_data_ten_days_behind_the_line_says_so(demo, route):
    today = _db_today(demo["admin"])
    _log(demo["admin"], _run(today=today - timedelta(days=10)))
    line = _freshness_line(demo["client"].get(route).text)
    assert line is not None
    assert (f"Data up to date through {today - timedelta(days=11)}, 11 days ago: "
            "further behind than the daily run allows.") in line


def test_the_line_sits_in_its_place_on_every_page(demo):
    start = demo["client"].get("/").text
    # On `/`, inside the block of what is loaded and after its paragraph.
    block = start.split('<div class="block-title">')[1].split("</div>")[0]
    assert block.index("<p>The days and months") < block.index('<p class="freshness">')
    coverage = demo["client"].get("/coverage").text
    assert coverage.index('<p class="sub">') < coverage.index('<p class="freshness">')


@pytest.mark.parametrize("route", ("/delays", "/metrics", "/search?q=cruz", "/dossier?q=cruz",
                                   "/ask"))
def test_the_other_pages_do_not_have_the_line(demo, route):
    _log(demo["admin"], _run())
    html = demo["client"].get(route).text
    assert 'class="freshness"' not in html and "Last pipeline run" not in html


def test_coverage_with_a_bad_period_has_no_line(demo):
    response = demo["client"].get("/coverage", params={"since": "2025-13"})
    assert response.status_code == 400
    assert 'class="freshness"' not in response.text


def test_the_page_reads_the_newest_run_on_every_view(demo):
    admin = demo["admin"]
    _log(admin, _run(result=runs.INCOMPLETE))
    assert "incomplete" in demo["client"].get("/").text
    _log(admin, _run(result=runs.FAILED))
    assert "failed" in demo["client"].get("/").text


def test_without_column_permission_the_page_answers_and_says_so(demo):
    admin = demo["admin"]
    admin.execute(
        f"REVOKE SELECT ({', '.join(runs.WEB_COLUMNS)}) ON public.runs"
        f" FROM {schema.PAGES_ROLE}")
    admin.commit()
    for route in PAGES:
        response = demo["client"].get(route)
        assert response.status_code == 200
        assert _freshness_line(response.text) == NO_PERMISSION


def test_in_a_copy_without_runs_pages_answer_and_say_by_hand(demo):
    admin = demo["admin"]
    admin.execute("DROP TABLE publications, run_sources, runs")
    admin.commit()
    apply_roles(admin)    # the roles file runs without the table
    for route in PAGES:
        response = demo["client"].get(route)
        assert response.status_code == 200
        assert _freshness_line(response.text) == BY_HAND


def test_the_line_is_the_freshness_one_with_what_the_db_reads(demo):
    _log(demo["admin"], _run(today=_db_today(demo["admin"])))
    conn = connect_db(demo["pages_dsn"])
    try:
        expected = freshness.line(runs.last_run(conn))
    finally:
        conn.close()
    assert _freshness_line(demo["client"].get("/").text) == expected


class Fake:
    name = "fake"

    def translate(self, messages, *, timeout):
        return Translation("SELECT 1 AS n", "tally", json.dumps({"sql": "SELECT 1 AS n"}), 10)


def _watched_app(demo, *, with_stamp=True, translator=None, start_up=lambda task: task()):
    """An app that reloads on the request's own thread (`start_up` runs the check at once) with
    a clock the test moves. Returns the client and the clock."""
    admin = demo["admin"]
    stamp = runs.stamp(admin) if with_stamp else None
    admin.rollback()
    clock = Clock()
    config = Settings(
        pages_dsn=demo["pages_dsn"], chat_dsn=demo["chat_dsn"],
        translator=translator or Fake(), schema_text="E", examples=(),
        loaded=reload.Loaded(stamp=stamp, period=(OLD_PERIOD,), closed_lists=LISTS))
    app = create_app(config, clock=clock, start_up=start_up)
    return TestClient(app), clock


def _period_lines(client):
    html = client.get("/ask", params={"q": "how many?"}).text
    return lines_of(_card(html))


def _db_period(demo):
    conn = connect_db(demo["pages_dsn"])
    try:
        return list(web_app.read_loaded_period(conn))
    finally:
        conn.close()


def _break_the_period_read(monkeypatch):
    def fails(conn):
        raise RuntimeError("secret-mark")

    monkeypatch.setattr(web_app, "read_loaded_period", fails)


def test_a_reload_mid_question_does_not_mix_two_copies_in_the_card(demo):
    # A question takes `current` once. Here the reload runs while the model translates, and
    # the card keeps what the question took.
    pending = []

    class TranslatesAndReloads(Fake):
        def translate(self, messages, *, timeout):
            while pending:
                pending.pop()()
            return super().translate(messages, timeout=timeout)

    client, clock = _watched_app(demo, translator=TranslatesAndReloads(),
                                 start_up=pending.append)
    _log(demo["admin"], _run())
    clock.t += reload.INTERVAL + 1
    assert _period_lines(client) == [OLD_PERIOD]   # reloaded halfway
    assert not pending
    assert _period_lines(client) == split_up(_db_period(demo))


def test_a_failing_reload_closes_the_connections_it_opened(demo, monkeypatch):
    # A leak here would be one connection a minute for as long as the read fails.
    opened = []
    real_connect = web_app.connect_db

    def counted(dsn):
        opened.append(real_connect(dsn))
        return opened[-1]

    client, clock = _watched_app(demo)
    _log(demo["admin"], _run())
    monkeypatch.setattr(web_app, "connect_db", counted)
    _break_the_period_read(monkeypatch)
    clock.t += reload.INTERVAL + 1
    client.get("/delays")
    assert len(opened) >= 3            # the stamp's, and the two of the read that failed
    assert all(conn.closed for conn in opened)


def test_a_new_run_reloads_the_period_after_the_interval(demo):
    client, clock = _watched_app(demo)
    assert _period_lines(client) == [OLD_PERIOD]
    _log(demo["admin"], _run())
    # Before the minute the request checks nothing and the card keeps the old period.
    clock.t += reload.INTERVAL - 1
    assert _period_lines(client) == [OLD_PERIOD]
    # Past the minute one request triggers the reload, and the next one sees the new data.
    clock.t += 2
    client.get("/delays")
    period = _period_lines(client)
    assert period != [OLD_PERIOD]
    assert period == split_up(_db_period(demo))


def test_the_closed_lists_are_reloaded_too(demo, monkeypatch):
    seen = []
    real_ask = flow.ask

    def spy(text, **kwargs):
        seen.append(kwargs["closed_lists"])
        return real_ask(text, **kwargs)

    monkeypatch.setattr(web_app.flow, "ask", spy)
    client, clock = _watched_app(demo)
    _period_lines(client)
    assert seen == [LISTS]
    _log(demo["admin"], _run())
    clock.t += reload.INTERVAL + 1
    client.get("/delays")
    _period_lines(client)
    conn = connect_db(demo["chat_dsn"])
    try:
        from_the_database = schema.closed_lists(conn)
    finally:
        conn.close()
    assert seen[-1] == from_the_database and seen[-1] != LISTS


def test_without_stamp_the_app_does_not_watch_the_copy(demo):
    client, clock = _watched_app(demo, with_stamp=False)
    _log(demo["admin"], _run())
    clock.t += 10 * reload.INTERVAL
    client.get("/delays")
    assert _period_lines(client) == [OLD_PERIOD]


def test_a_failing_reload_keeps_serving_the_old_and_keeps_the_page(demo, monkeypatch):
    client, clock = _watched_app(demo)
    _log(demo["admin"], _run())
    _break_the_period_read(monkeypatch)
    clock.t += reload.INTERVAL + 1
    assert client.get("/delays").status_code == 200
    assert _period_lines(client) == [OLD_PERIOD]


def _buyer_reads(monkeypatch):
    reads = []
    real_read = web_app.read

    def counted(conn, **kwargs):
        reads.append(kwargs["tables"])
        return real_read(conn, **kwargs)

    monkeypatch.setattr(web_app, "read", counted)
    return lambda: len([t for t in reads if t == ("buyers",)])


def test_buyers_are_reread_when_the_stamp_changes_and_not_before(demo, monkeypatch):
    buyers = _buyer_reads(monkeypatch)
    client, clock = _watched_app(demo)
    client.get("/search", params={"q": "test_set"})
    client.get("/search", params={"q": "cruz"})
    assert buyers() == 1                       # two pages under one stamp, one read
    _log(demo["admin"], _run())
    clock.t += reload.INTERVAL + 1
    client.get("/search", params={"q": "test_set"})    # triggers the reload and already sees it
    assert buyers() == 2
    client.get("/search", params={"q": "cruz"})
    assert buyers() == 2


def test_without_stamp_buyers_are_read_once_as_usual(demo, monkeypatch):
    buyers = _buyer_reads(monkeypatch)
    client, clock = _watched_app(demo, with_stamp=False)
    client.get("/search", params={"q": "test_set"})
    _log(demo["admin"], _run())
    clock.t += 10 * reload.INTERVAL
    client.get("/search", params={"q": "cruz"})
    assert buyers() == 1


def test_reload_connections_do_not_wait_without_limit(demo, monkeypatch):
    # A silent connection would hold the reload for hours.
    from psycopg.conninfo import conninfo_to_dict

    requested = []
    real_connect = web_app.connect_db

    def noted(dsn):
        requested.append(conninfo_to_dict(dsn))
        return real_connect(dsn)

    client, clock = _watched_app(demo)
    _log(demo["admin"], _run())
    monkeypatch.setattr(web_app, "connect_db", noted)
    clock.t += reload.INTERVAL + 1
    client.get("/delays")
    from_the_reload = [d for d in requested if "keepalives_idle" in d]
    assert len(from_the_reload) == 3     # the stamp's, then the pages' and the chat's to read
    for dsn in from_the_reload:
        assert {k: str(v) for k, v in web_app.RELOAD_CONNECTION.items()}.items() <= dsn.items()
    assert _period_lines(client) != [OLD_PERIOD]   # and the reload worked
