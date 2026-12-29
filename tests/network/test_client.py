"""The validation ladder of the client, including the failures that arrive with HTTP 200.

See docs/sources/bdns.md."""

from contextlib import contextmanager
import gzip
import json

import httpx
import pytest

from boe_agent.network.client import (
    STOPPED_BY_BLOCK,
    STOPPED_BY_CAP,
    DEFAULT_PAUSE,
    ExpectedAbsence,
    WAFBlock,
    Client,
    StoppedClient,
    Stop,
    InvalidResponse,
)
from tests.support.event_log import captured

# The page BDNS returns when its WAF rejects, with HTTP 200.
WAF_PAGE = (
    "<html>\n\t<head>\n\t\t<title>P&aacute;gina Rechazada</title>\n"
    "\t\t<link rel='stylesheet' type='text/css' "
    "HREF='https://webpub2.igae.hacienda.gob.es/public/include/css/apm.css'>\n"
    "\t</head>\n\t<body><h1>Acceso Denegado</h1>\n"
    "<b>Explicaci&oacute;n:</b> La petici\xf3n realizada incumple alguna "
    "pol\xedtica de seguridad de la organizaci\xf3n"
    "</body></html>"
).encode("iso-8859-1")

# The BOE 404 of a Sunday: an XML body although JSON was asked for.
NO_GAZETTE = (
    b'<?xml version="1.0" encoding="utf-8"?>\n<response>\n  <status>\n'
    b"    <code>404</code>\n    <text>La informaci\xc3\xb3n solicitada no existe"
    b"</text>\n  </status>\n</response>"
)

# The sixth failure mode (docs/sources/bdns.md): HTTP 200 and 165 bytes of valid JSON after about 60 s.
# `tests/sources/test_bdns.py` imports it too.
MAINTENANCE_BODY = (
    '{"codigo":"ERR_MANTENIMIENTO_BBDD","error":"Aplicación en Mantenimiento. '
    "Lo sentimos, la aplicación no está disponible en estos momentos. "
    'Inténtelo más tarde."}'
).encode("utf-8")


@contextmanager
def client_with(handler, **options):
    """A client over a MockTransport, closed on leaving the block. One attempt unless `options` say otherwise."""
    client = Client(
        transport=httpx.MockTransport(handler), **{"retries": 1, **options}
    )
    try:
        yield client
    finally:
        client.close()


class TestWafBlock:
    """The other WAF cases are in `tests/bdd/features/rules/`."""

    def test_doctype_counts_as_html_too(self):
        body = b"<!doctype html><html><body>Estado HTTP 404</body></html>"
        with client_with(lambda r: httpx.Response(200, content=body)) as c:
            with pytest.raises(WAFBlock):
                c.get_json("https://example.test/api")

    def test_a_block_is_requested_only_once(self):
        """Retrying a block only insists against it, so one request goes out and `WAFBlock` rises."""
        attempts = {"n": 0}

        def handler(request):
            attempts["n"] += 1
            return httpx.Response(200, content=WAF_PAGE)

        with client_with(handler, retries=3, base_wait=0) as c:
            with pytest.raises(WAFBlock):
                c.get_json("https://example.test/api")
        assert attempts["n"] == 1

    def test_after_a_block_the_next_request_does_not_go_out(self):
        """The client stays stopped, whichever door is asked next."""
        views: list[str] = []

        def handler(request):
            views.append(str(request.url))
            return httpx.Response(200, content=WAF_PAGE)

        with client_with(handler, retries=3, base_wait=0) as c:
            with pytest.raises(WAFBlock):
                c.get_json("https://example.test/api/concesiones")
            with pytest.raises(StoppedClient):
                c.get_text("https://example.test/api/other")
            assert c.stop == Stop(STOPPED_BY_BLOCK, 1)
        assert views == ["https://example.test/api/concesiones"]


class TestHeaders:
    def test_asks_for_json_explicitly(self):
        """Both source contracts ask for `Accept: application/json`, and the Sunday 404 of BOE was characterised under it."""
        seen = {}

        def handler(request):
            seen["accept"] = request.headers.get("accept")
            seen["user-agent"] = request.headers.get("user-agent")
            return httpx.Response(200, content=b"[]")

        with client_with(handler) as c:
            c.get_json("https://example.test/api")

        assert seen["accept"] == "application/json"
        # Adding `Accept` must not lose the identification header.
        assert seen["user-agent"].startswith("boe-agent/")
        # The owner of the API has to be able to reach the project from their log.
        assert "+https://github.com/AndresRubio/boe-agent;" in seen["user-agent"]


class TestEncoding:
    def test_a_latin1_json_with_200_is_not_read_as_data(self):
        """BDNS sends errors in latin-1 and successes in UTF-8, so a latin-1 200 is not decoded as data."""
        body = '{"content":[{"beneficiario":"Q2866001G CRUZ ROJA ESPAÑOLA"}],"advertencia":"x"}'
        in_latin1 = body.encode("latin-1")
        # Only the encoding is wrong: read as latin-1 it is the envelope that UTF-8 would deliver.
        assert json.loads(in_latin1.decode("latin-1")) == json.loads(body)

        with client_with(lambda r: httpx.Response(200, content=in_latin1)) as c:
            with pytest.raises(InvalidResponse, match="UTF-8"):
                c.get_json("https://example.test/api")


class TestResponseShape:
    def test_taxonomy_returns_a_bare_array(self):
        """Taxonomy endpoints do not use the paged envelope."""
        body = b'[{"id":1,"descripcion":"JUSTICIA"}]'
        with client_with(lambda r: httpx.Response(200, content=body)) as c:
            d = c.get_json("https://example.test/api/finalidades")
        assert isinstance(d, list) and d[0]["descripcion"] == "JUSTICIA"

    def test_total_elements_reads_the_envelope(self):
        body = b'{"content":[],"totalElements":19692438,"advertencia":"x"}'
        with client_with(lambda r: httpx.Response(200, content=body)) as c:
            assert c.total_elements("https://example.test/api") == 19692438

    def test_missing_total_elements_is_an_error_not_zero(self):
        body = b'{"content":[],"advertencia":"x"}'
        with client_with(lambda r: httpx.Response(200, content=body)) as c:
            with pytest.raises(InvalidResponse):
                c.total_elements("https://example.test/api")


class TestEmptyBody:
    """The fourth failure mode: an empty body with a success status, as `?vpd=ZZZ` gets with its 204."""

    def test_200_with_empty_body_is_an_invalid_response_too(self):
        """The ladder reacts to the missing body, not to the 204."""
        with client_with(lambda r: httpx.Response(200, content=b"")) as c:
            with pytest.raises(InvalidResponse) as excinfo:
                c.get_json("https://example.test/api/finalidades")
        assert "200" in str(excinfo.value)
        assert "JSON" not in str(excinfo.value)

    def test_malformed_non_empty_body_is_still_invalid_json(self):
        with client_with(lambda r: httpx.Response(200, content=b"this is not json")) as c:
            with pytest.raises(InvalidResponse) as excinfo:
                c.get_json("https://example.test/api/finalidades")
        assert "JSON" in str(excinfo.value)


class TestTheMaintenanceBody:
    """The maintenance body passes every rung but the last one, `requires_caveat`, hence the assertion on the message.

    It pins today's behaviour: a rung of its own and fewer retries are open owner decisions."""

    def test_a_count_does_not_read_it_as_a_figure(self):
        assert len(MAINTENANCE_BODY) == 165, "the measured body, to the byte"
        attempts = {"n": 0}

        def handler(request):
            attempts["n"] += 1
            return httpx.Response(
                200,
                content=MAINTENANCE_BODY,
                headers={"content-type": "application/json"},
            )

        # The default retries, which are production's, without sleeping.
        with Client(transport=httpx.MockTransport(handler), base_wait=0) as c:
            with pytest.raises(InvalidResponse, match="advertencia"):
                c.total_elements("https://example.test/api")
        # Retried like any invalid shape: about 180 s per day when live.
        assert attempts["n"] == 3


class TestConstruction:
    def test_retries_below_one_raises_value_error(self):
        """`retries=0` would never run the request."""
        with pytest.raises(ValueError):
            Client(retries=0)


class TestTheCap:
    """`Client(cap=N)` counts each request before sending it, retries included."""

    def test_with_cap_2_and_three_retries_two_requests_go_out(self):
        attempts = {"n": 0}

        def handler(request):
            attempts["n"] += 1
            return httpx.Response(500, content=b"Internal Server Error")

        with client_with(handler, retries=3, base_wait=0, cap=2) as c:
            with pytest.raises(StoppedClient):
                c.get_json("https://example.test/api")
            assert c.stop == Stop(STOPPED_BY_CAP, 2)
            assert c.requests == 2
        assert attempts["n"] == 2

    def test_a_cap_below_one_raises_value_error(self):
        """A client with a cap of 0 could ask nothing."""
        with pytest.raises(ValueError, match="cap"):
            Client(cap=0)

    def test_without_a_cap_there_is_no_stop(self):
        with client_with(lambda r: httpx.Response(200, content=b"[]")) as c:
            for _ in range(5):
                c.get_json("https://example.test/api")
            assert c.stop is None
            assert c.requests == 5


class TestRetries:
    def test_retries_and_ends_up_succeeding(self):
        attempts = {"n": 0}

        def handler(request):
            attempts["n"] += 1
            if attempts["n"] < 3:
                return httpx.Response(500, content=b"Internal Server Error")
            return httpx.Response(200, content=b'[{"id":1}]')

        with client_with(handler, retries=3, base_wait=0) as c:
            assert c.get_json("https://example.test/api") == [{"id": 1}]
        assert attempts["n"] == 3

    def test_expected_absence_is_not_retried(self):
        # The real Sunday body: it catches a WAF rung that took any `<` for a block page.
        attempts = {"n": 0}

        def handler(request):
            attempts["n"] += 1
            return httpx.Response(404, content=NO_GAZETTE)

        with client_with(handler, retries=5, base_wait=0) as c:
            with pytest.raises(ExpectedAbsence):
                c.get_json("https://example.test/api")
        assert attempts["n"] == 1, "a Sunday does not improve by retrying"

    def test_500_is_retried_and_ends_as_invalid_response(self):
        """A persistent 500 is retried and ends as `InvalidResponse`, not as a block."""
        attempts = {"n": 0}

        def handler(request):
            attempts["n"] += 1
            return httpx.Response(500, content=b"Internal Server Error")

        with client_with(handler, retries=2, base_wait=0) as c:
            with pytest.raises(InvalidResponse):
                c.get_json("https://example.test/api")
        assert attempts["n"] == 2

    def test_a_transport_error_is_retried(self):
        """A connection timeout is retried like an invalid shape."""
        attempts = {"n": 0}

        def handler(request):
            attempts["n"] += 1
            if attempts["n"] < 2:
                raise httpx.ConnectTimeout("connection timed out", request=request)
            return httpx.Response(200, content=b"[{\"id\":1}]")

        with client_with(handler, retries=2, base_wait=0) as c:
            assert c.get_json("https://example.test/api") == [{"id": 1}]
        assert attempts["n"] == 2

    @pytest.mark.parametrize("request_it", ["get_json", "get_text"])
    def test_a_damaged_compressed_body_is_retried(self, request_it):
        """`httpx.DecodingError` is not a `TransportError`: untranslated, neither the retries nor the sweep catch it."""
        attempts = {"n": 0}

        def handler(request):
            attempts["n"] += 1
            body = gzip.compress(b"[1]")
            if attempts["n"] < 2:
                body = b"\x00\x00" + body[2:]
            return httpx.Response(200, headers={"Content-Encoding": "gzip"},
                                  stream=httpx.ByteStream(body))

        with client_with(handler, retries=2, base_wait=0) as c:
            assert getattr(c, request_it)("https://example.test/api") in ([1], "[1]")
        assert attempts["n"] == 2

    def test_an_always_damaged_body_ends_as_invalid_response(self):
        def handler(request):
            return httpx.Response(200, headers={"Content-Encoding": "gzip"},
                                  stream=httpx.ByteStream(b"this is not gzip"))

        with client_with(handler, retries=2, base_wait=0) as c:
            with pytest.raises(InvalidResponse, match="example.test/api"):
                c.get_json("https://example.test/api")
            assert c.requests == 2

    def test_an_integer_python_cannot_convert_is_an_invalid_response(self):
        """Over 4.300 digits `json.loads` raises a `ValueError` that is not a `JSONDecodeError`."""
        with client_with(lambda _: httpx.Response(200, content=b"[" + b"9" * 5000 + b"]")) as c:
            with pytest.raises(InvalidResponse, match="not valid UTF-8 JSON"):
                c.get_json("https://example.test/api")

    def test_zero_base_wait_does_not_sleep(self, monkeypatch):
        """The attempts show that the empty list comes from `base_wait=0` and not from a lack of retries."""
        calls = []
        monkeypatch.setattr(
            "boe_agent.network.client.time.sleep", lambda seconds: calls.append(seconds)
        )
        attempts = {"n": 0}

        def handler(request):
            attempts["n"] += 1
            return httpx.Response(500, content=b"Internal Server Error")

        with client_with(handler, retries=3, base_wait=0) as c:
            with pytest.raises(InvalidResponse):
                c.get_json("https://example.test/api")
        assert calls == []
        assert attempts["n"] == 3

    def test_the_backoff_doubles_on_each_attempt(self, monkeypatch):
        """`base_wait * 2 ** (attempt - 1)`. Three sleeps, because two cannot tell exponential from linear backoff."""
        calls = []
        monkeypatch.setattr(
            "boe_agent.network.client.time.sleep", lambda seconds: calls.append(seconds)
        )
        with client_with(
            lambda r: httpx.Response(500, content=b"Internal Server Error"),
            retries=4,
            base_wait=0.5,
        ) as c:
            with pytest.raises(InvalidResponse):
                c.get_json("https://example.test/api")
        assert calls == [0.5, 1.0, 2.0]


    @pytest.mark.parametrize("state", [400, 401, 403, 410, 422])
    def test_a_refusal_is_requested_only_once(self, state):
        """The source already said no, and a public service should not be asked again."""
        with client_with(lambda _: httpx.Response(state, content=b"{}"),
                         retries=3, base_wait=0) as c:
            with pytest.raises(InvalidResponse, match=str(state)):
                c.get_json("https://example.test/api")
            assert c.requests == 1

    @pytest.mark.parametrize("state", [408, 429, 500, 503])
    def test_a_temporary_failure_is_retried(self, state):
        with client_with(lambda _: httpx.Response(state, content=b"{}"),
                         retries=3, base_wait=0) as c:
            with pytest.raises(InvalidResponse, match=str(state)):
                c.get_json("https://example.test/api")
            assert c.requests == 3

    @pytest.mark.parametrize("state, requested, waits", [
        (429, "7", [7.0, 7.0]),
        (503, "7", [7.0, 7.0]),
        # Shorter than our own wait: ours wins.
        (429, "1", [2.0, 4.0]),
        # The date form is not read, nor is a meaningless value.
        (429, "Wed, 21 Oct 2026 07:28:00 GMT", [2.0, 4.0]),
        (429, "-5", [2.0, 4.0]),
        (429, None, [2.0, 4.0]),
    ])
    def test_waits_what_retry_after_asks(self, monkeypatch, state, requested, waits):
        calls = []
        monkeypatch.setattr("boe_agent.network.client.time.sleep", calls.append)
        headers = {} if requested is None else {"Retry-After": requested}
        with client_with(lambda _: httpx.Response(state, content=b"{}", headers=headers),
                         retries=3, base_wait=2.0) as c:
            with pytest.raises(InvalidResponse):
                c.get_json("https://example.test/api")
        assert calls == waits

    def test_a_requested_wait_that_is_too_long_is_not_shortened(self, monkeypatch):
        """Asking again before the source wants would ignore it, so the request is given up."""
        calls = []
        monkeypatch.setattr("boe_agent.network.client.time.sleep", calls.append)
        with client_with(lambda _: httpx.Response(429, content=b"{}",
                                                  headers={"Retry-After": "3600"}),
                         retries=3, base_wait=0.5) as c:
            with pytest.raises(InvalidResponse, match="429"):
                c.get_json("https://example.test/api")
            assert c.requests == 1
        assert calls == []


class _FakeClock:
    """The `time` the client sees: the clock moves only when the test or a sleep moves it."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = _FakeClock()
    monkeypatch.setattr("boe_agent.network.client.time", fake)
    return fake


class TestThePaceAgainstTheSource:
    """The pace against a public service lives in the client, the one point every request goes through."""

    def test_a_client_that_hits_the_source_is_born_paced(self):
        """Without an injected `transport` the client talks to the real source."""
        c = Client()
        try:
            assert c.pause == DEFAULT_PAUSE
            assert DEFAULT_PAUSE >= 1.0
        finally:
            c.close()

    def test_an_injected_transport_is_what_turns_pacing_off(self):
        with client_with(lambda r: httpx.Response(200, content=b"[]")) as c:
            assert c.pause == 0.0

    @pytest.mark.parametrize("lowered", [0.0, 0.5])
    def test_the_real_sources_pace_cannot_be_lowered(self, lowered):
        """On a client without `transport`, `pause=0` is a `ValueError`."""
        with pytest.raises(ValueError) as excinfo:
            Client(pause=lowered)
        assert "pause" in str(excinfo.value)

    def test_the_pace_can_be_raised(self):
        c = Client(pause=DEFAULT_PAUSE * 2)
        try:
            assert c.pause == DEFAULT_PAUSE * 2
        finally:
            c.close()

    def test_the_second_request_waits_the_rest_of_the_interval(self, clock):
        """A minimum interval between requests, not a blind wait."""
        with client_with(
            lambda r: httpx.Response(200, content=b"[]"), pause=0.05
        ) as c:
            c.get_json("https://example.test/api")
            assert clock.slept == []
            clock.now += 0.02
            c.get_json("https://example.test/api")
        assert clock.slept == [pytest.approx(0.03)]

    def test_a_slow_request_pays_no_extra_wait(self, clock):
        """The interval runs between starts: slow requests pay nothing extra."""

        def handler(request):
            clock.now += 0.06
            return httpx.Response(200, content=b"[]")

        with client_with(handler, pause=0.05) as c:
            c.get_json("https://example.test/api")
            c.get_json("https://example.test/api")
        assert clock.slept == []

    def test_the_pace_applies_to_total_elements_too(self, clock):
        """The `count_day` probes go through `total_elements`, not `get_json`."""
        envelope = b'{"advertencia":"x","totalElements":7,"content":[]}'
        with client_with(lambda r: httpx.Response(200, content=envelope), pause=0.05) as c:
            c.total_elements("https://example.test/api")
            c.total_elements("https://example.test/api")
        assert clock.slept == [0.05]

    def test_the_retry_is_paced_too(self, clock):
        """A retry is another request, and the pace counts from the start of the previous one."""
        attempts = {"n": 0}

        def handler(request):
            attempts["n"] += 1
            if attempts["n"] < 2:
                return httpx.Response(500, content=b"Internal Server Error")
            return httpx.Response(200, content=b"[]")

        with client_with(handler, retries=2, base_wait=0, pause=0.05) as c:
            assert c.get_json("https://example.test/api") == []
        assert clock.slept == [0.05]


class TestThePaceReachesTheYearPath:
    """The year sweep cannot run in a test, so this reads the source.

    The only way to lose the pace is an injected `transport`, and no production entry point may pass one."""

    def _client_constructions(self):
        import ast
        from pathlib import Path

        root = Path(__file__).resolve().parents[2] / "src" / "boe_agent"
        for file in sorted(root.rglob("*.py")):
            tree = ast.parse(file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name = node.func
                if ast.unparse(name) == "httpx.Client":
                    continue
                called = (
                    name.id
                    if isinstance(name, ast.Name)
                    else name.attr
                    if isinstance(name, ast.Attribute)
                    else None
                )
                if called == "Client":
                    yield str(file.relative_to(root)), node

    def test_there_are_client_constructions_to_look_at(self):
        """Positive control of the test below. By path, not file name: two files are called `taxonomies.py`."""
        found = list(self._client_constructions())
        assert len(found) >= 4, found
        assert {f for f, _ in found} >= {
            "commands/sweep.py",
            "commands/reconcile.py",
            "commands/ingest_day.py",
            "commands/taxonomies.py",
        }

    def test_no_production_entry_point_removes_its_pace(self):
        """A `transport` turns the pace off; a `pause` written here means somebody meant to touch it."""
        culprits = [
            (file, word.arg)
            for file, node in self._client_constructions()
            for word in node.keywords
            if word.arg in ("transport", "pause")
        ]
        assert culprits == [], (
            "a production Client with an injected transport or a pause does not keep the source's pace: " + repr(culprits) + repr(culprits)
        )


class TestLifecycle:
    def test_the_context_manager_closes_the_http_client(self):
        """Thousands of paged requests must not leave the pool open."""
        with client_with(lambda r: httpx.Response(200, content=b"[]")) as c:
            with c as ctx:
                assert ctx is c
                assert not c._http.is_closed
            assert c._http.is_closed


class TestLogging:
    """The `http.*` events (docs/logging.md): the health of the source, which a successful retry would hide."""

    def test_every_response_logs_its_line_without_the_query(self):
        with captured() as events:
            with client_with(lambda r: httpx.Response(200, content=b'[{"id":1}]')) as c:
                c.get_json("https://example.test/api/concesiones", {"page": 3, "nif": "X"})
        [line] = events.named("http.response")
        assert line["host"] == "example.test" and line["route"] == "/api/concesiones"
        assert line["status"] == 200 and line["bytes"] == 10 and line["level"] == "INFO"
        assert isinstance(line["ms"], int) and line["pace_wait_ms"] == 0
        assert "page" not in events.text and "nif" not in events.text

    def test_a_waf_is_not_retried_and_leaves_a_stop(self):
        """A block logs `http.stopped` with the reason and the request count, without the query."""
        with captured() as events:
            with client_with(lambda r: httpx.Response(200, content=WAF_PAGE),
                             retries=3, base_wait=0) as c:
                with pytest.raises(WAFBlock):
                    c.get_json("https://example.test/api/concesiones", {"page": 3})
        assert events.named("http.retry") == []
        assert events.named("http.exhausted") == []
        assert len(events.named("http.response")) == 1
        [stop] = events.named("http.stopped")
        assert (stop["reason"], stop["host"], stop["route"], stop["requests"],
                stop["level"]) == ("blocked", "example.test", "/api/concesiones", 1, "ERROR")
        assert "page" not in events.text

    def test_the_cap_leaves_a_stop_at_warning(self):
        with captured() as events:
            with client_with(lambda r: httpx.Response(200, content=b"[]"), cap=1) as c:
                c.get_json("https://example.test/api")
                with pytest.raises(StoppedClient):
                    c.get_json("https://example.test/api")
        [stop] = events.named("http.stopped")
        assert (stop["reason"], stop["requests"], stop["level"]) == ("cap", 1, "WARNING")

    def test_exhausted_retries_leave_an_error(self):
        with captured() as events:
            with client_with(lambda r: httpx.Response(200, content=MAINTENANCE_BODY[:20]),
                             retries=2, base_wait=0) as c:
                with pytest.raises(InvalidResponse):
                    c.get_json("https://example.test/api")
        [exhausted] = events.named("http.exhausted")
        assert exhausted["level"] == "ERROR" and exhausted["reason"] == "InvalidResponse"
        assert exhausted["attempt"] == 2 and exhausted["retries"] == 2

    def test_a_network_drop_is_logged_without_a_response(self):
        def handler(request):
            raise httpx.ConnectError("no network", request=request)

        with captured() as events:
            with client_with(handler, retries=2, base_wait=0) as c:
                with pytest.raises(httpx.ConnectError):
                    c.get_json("https://example.test/api")
        assert events.named("http.response") == []
        assert [e["reason"] for e in events.named("http.retry")] == ["ConnectError"]
        assert [e["reason"] for e in events.named("http.exhausted")] == ["ConnectError"]
