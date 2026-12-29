"""Unloading the model from Ollama between candidates, with no Ollama and no database."""

import json

import httpx

from boe_agent.commands.evaluate_questions import _download

URL = "http://ollama.test:11434"


def _client(lists, *, error=None):
    """A client whose `/api/ps` answers each list of `lists` in turn (the last one repeats), and
    that records what it receives in `seen`."""
    seen = []
    pending = list(lists)

    def serve(recorded_request: httpx.Request) -> httpx.Response:
        if error is not None:
            raise error
        body = json.loads(recorded_request.content) if recorded_request.content else None
        seen.append((recorded_request.method, recorded_request.url.path, body))
        if recorded_request.url.path == "/api/ps":
            names = pending.pop(0) if len(pending) > 1 else pending[0]
            return httpx.Response(200, json={"models": [{"name": n} for n in names]})
        return httpx.Response(200, json={"done": True})

    return httpx.Client(transport=httpx.MockTransport(serve)), seen


def test_it_requests_keep_alive_zero_and_sees_an_empty_ps():
    client, seen = _client([[]])
    sleeps = []
    assert _download(URL, "gemma4:latest", client=client, sleep_for=sleeps.append) == ()
    assert seen == [("POST", "/api/generate", {"model": "gemma4:latest", "keep_alive": 0}),
                    ("GET", "/api/ps", None)]
    assert sleeps == []


def test_it_waits_for_ps_to_empty():
    client, seen = _client([["gemma4:latest"], ["gemma4:latest"], []])
    sleeps = []
    assert _download(URL, "gemma4:latest", client=client, pause=0.5,
                     sleep_for=sleeps.append) == ()
    assert [v[1] for v in seen].count("/api/ps") == 3
    assert sleeps == [0.5, 0.5]


def test_if_it_never_empties_it_returns_the_names():
    client, seen = _client([["gemma4:latest", "other:1b"]])
    sleeps = []
    assert _download(URL, "gemma4:latest", client=client, waits=5,
                     sleep_for=sleeps.append) == ("gemma4:latest", "other:1b")
    assert [v[1] for v in seen].count("/api/ps") == 5
    assert len(sleeps) == 4  # no sleep after the last check


def test_a_connection_error_does_not_raise():
    client, _ = _client([[]], error=httpx.ConnectError("down"))
    assert _download(URL, "gemma4:latest", client=client, sleep_for=lambda s: None) == ("?",)
