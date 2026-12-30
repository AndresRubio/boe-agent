"""The Ollama client, against a fake transport: no network and no model."""

import json

import httpx
import pytest

from boe_agent.chat.translator import (
    FORMAT_SPEC, Message, ModelNotResponding, InvalidOutput, OllamaTranslator,
    model_prompt,
)

URL = "http://localhost:11434"
MESSAGES = [Message("system", "s"), Message("user", "¿cuántas?")]


def _translator(handler, **options) -> tuple[OllamaTranslator, list]:
    requested = []

    def register(recorded_request):
        requested.append(recorded_request)
        return handler(recorded_request)

    client = httpx.Client(transport=httpx.MockTransport(register))
    return OllamaTranslator(URL, "qwen2.5-coder:7b", client=client, **options), requested


def _response(content: str, tokens=1234, answer_tokens=None):
    body = {"message": {"role": "assistant", "content": content},
            "prompt_eval_count": tokens, "done": True}
    if answer_tokens is not None:
        body["eval_count"] = answer_tokens
    return lambda _p: httpx.Response(200, json=body)


def test_a_good_response():
    t, requested = _translator(_response(json.dumps({"sql": "SELECT 1", "explanation": "one"})))
    r = t.translate(MESSAGES, timeout=30)
    assert (r.sql, r.explanation, r.prompt_tokens) == ("SELECT 1", "one", 1234)
    body = json.loads(requested[0].content)
    assert requested[0].url == f"{URL}/api/chat"
    assert body["model"] == "qwen2.5-coder:7b"
    assert body["stream"] is False
    assert body["format"] == FORMAT_SPEC
    assert body["keep_alive"] == -1
    assert body["think"] is False
    assert body["options"] == {"temperature": 0, "num_ctx": 8192, "num_predict": 512}
    assert body["messages"] == [{"role": "system", "content": "s"},
                                {"role": "user", "content": "¿cuántas?"}]


def test_the_response_tokens():
    t, _ = _translator(_response(json.dumps({"sql": "SELECT 1", "explanation": "one"}),
                                 answer_tokens=55))
    assert t.translate(MESSAGES, timeout=30).response_tokens == 55


def test_without_eval_count_the_response_tokens_are_none():
    t, _ = _translator(_response(json.dumps({"sql": "SELECT 1", "explanation": "one"})))
    assert t.translate(MESSAGES, timeout=30).response_tokens is None


@pytest.mark.parametrize("sql", (None, "", "   "))
def test_no_sql_is_none(sql):
    t, _ = _translator(_response(json.dumps({"sql": sql, "explanation": "cannot"})))
    assert t.translate(MESSAGES, timeout=30).sql is None


@pytest.mark.parametrize("content", ("not json", "[]", '{"sql": "SELECT 1"}',
                                     '{"sql": 3, "explanation": "x"}'))
def test_an_output_that_is_not_the_requested_one(content):
    t, _ = _translator(_response(content, tokens=99))
    with pytest.raises(InvalidOutput) as exc:
        t.translate(MESSAGES, timeout=30)
    assert (exc.value.raw, exc.value.prompt_tokens) == (content, 99)


def test_no_connection():
    def down(recorded_request):
        raise httpx.ConnectError("refused", request=recorded_request)

    t, _ = _translator(down)
    with pytest.raises(ModelNotResponding) as exc:
        t.translate(MESSAGES, timeout=30)
    assert str(exc.value) == f"the model does not respond at {URL}"


def test_timed_out():
    def slow(recorded_request):
        raise httpx.ReadTimeout("slow", request=recorded_request)

    t, _ = _translator(slow)
    with pytest.raises(ModelNotResponding):
        t.translate(MESSAGES, timeout=1)


def test_a_model_that_is_not_downloaded():
    t, _ = _translator(lambda _p: httpx.Response(404, json={"error": "model not found"}))
    with pytest.raises(ModelNotResponding) as exc:
        t.translate(MESSAGES, timeout=30)
    assert "model not found" in exc.value.detail


@pytest.mark.parametrize("response", (
    httpx.Response(200, text="<html>proxy</html>"),
    httpx.Response(200, json=[1, 2]),
    httpx.Response(200, json={"message": None}),
    httpx.Response(200, json={"message": {"content": None}}),
))
def test_a_200_without_content_means_the_model_does_not_respond(response):
    t, _ = _translator(lambda _p: response)
    with pytest.raises(ModelNotResponding):
        t.translate(MESSAGES, timeout=30)


# --- The prompt baked into the model ---------------------------------------------------------

LONG_ONES = [Message("system", "s"), Message("user", "e1"), Message("assistant", "r1"),
             Message("user", "e2"), Message("assistant", "r2"), Message("user", "¿cuántas?")]


def test_skip_sends_the_list_without_its_start():
    t, requested = _translator(_response(json.dumps({"sql": "SELECT 1", "explanation": "one"})),
                               skip=5)
    t.translate(LONG_ONES, timeout=30)
    assert json.loads(requested[0].content)["messages"] == [
        {"role": "user", "content": "¿cuántas?"}]
    assert len(LONG_ONES) == 6  # the caller's list is not touched


def test_skip_with_the_retry_too():
    # The flow builds the whole list with the retry at the end; only the start is cut.
    t, requested = _translator(_response(json.dumps({"sql": "SELECT 1", "explanation": "one"})),
                               skip=3)
    t.translate(LONG_ONES + [Message("assistant", "bad"), Message("user", "fix it")], timeout=30)
    sent = json.loads(requested[0].content)["messages"]
    assert [m["content"] for m in sent] == ["e2", "r2", "¿cuántas?", "bad", "fix it"]


def _show(body_json):
    requested = []

    def handler(recorded_request):
        requested.append(recorded_request)
        return httpx.Response(200, json=body_json)

    return httpx.Client(transport=httpx.MockTransport(handler)), requested


def test_model_prompt_reads_system_and_messages():
    client, requested = _show({
        "system": "SYS", "messages": [{"role": "user", "content": "p"},
                                      {"role": "assistant", "content": "r"}],
        "modelfile": "...", "details": {}})
    assert model_prompt(URL + "/", "boe-demo-x:1", client=client) == (
        "SYS", (Message("user", "p"), Message("assistant", "r")))
    assert requested[0].method == "POST" and str(requested[0].url) == f"{URL}/api/show"
    assert json.loads(requested[0].content) == {"model": "boe-demo-x:1"}


def test_model_prompt_without_messages_or_system():
    client, _ = _show({"details": {}})
    assert model_prompt(URL, "m", client=client) == ("", ())
    client, _ = _show({"system": "S"})
    assert model_prompt(URL, "m", client=client) == ("S", ())


@pytest.mark.parametrize("body", (
    [1, 2], {"system": 3}, {"messages": "x"}, {"messages": [1]},
    {"messages": [{"role": "user"}]}, {"messages": [{"role": "user", "content": 5}]},
))
def test_model_prompt_with_a_malformed_body(body):
    client, _ = _show(body)
    with pytest.raises(ModelNotResponding):
        model_prompt(URL, "m", client=client)


def test_model_prompt_with_a_body_that_is_not_json():
    client = httpx.Client(transport=httpx.MockTransport(
        lambda _p: httpx.Response(200, text="<html>")))
    with pytest.raises(ModelNotResponding):
        model_prompt(URL, "m", client=client)


def test_model_prompt_with_404_or_no_connection():
    client = httpx.Client(transport=httpx.MockTransport(
        lambda _p: httpx.Response(404, json={"error": "model not found"})))
    with pytest.raises(ModelNotResponding) as exc:
        model_prompt(URL, "m", client=client)
    assert "model not found" in exc.value.detail

    def down(recorded_request):
        raise httpx.ConnectError("refused", request=recorded_request)

    client = httpx.Client(transport=httpx.MockTransport(down))
    with pytest.raises(ModelNotResponding) as exc:
        model_prompt(URL, "m", client=client)
    assert str(exc.value) == f"the model does not respond at {URL}"
