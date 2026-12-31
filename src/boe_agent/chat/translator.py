"""The model that translates a question into SQL, behind an interface.

`OllamaTranslator` talks to a local Ollama over `httpx`, without `network.Client`, which
exists for the public APIs. `num_ctx` is explicit: Ollama's default context (~4k) would
silently cut the start of the prompt, which is the schema. `keep_alive = -1` keeps the model
loaded between questions. `num_predict` caps the answer: without it, qwen2.5-coder:3b wrote
28,212 tokens for one question, while the longest real answer measured is 175.

With `skip`, the prefix already baked into the model is left out of what goes over the wire.
"""

import json
from dataclasses import dataclass
from typing import Protocol

import httpx

NUM_PREDICT = 512

#: Ollama makes the model write the fields in this order. The explanation goes first, so the
#: model says what it is going to count before it writes the query.
FORMAT_SPEC = {
    "type": "object",
    "properties": {
        "explanation": {"type": "string"},
        "sql": {"type": ["string", "null"]},
    },
    "required": ["explanation", "sql"],
}


@dataclass(frozen=True)
class Message:
    role: str
    content: str


@dataclass(frozen=True)
class Translation:
    """What the model answered. `sql` is `None` if it says the data cannot answer.
    `prompt_tokens` is Ollama's `prompt_eval_count` and `response_tokens` its `eval_count`."""

    sql: str | None
    explanation: str
    raw: str
    prompt_tokens: int | None
    response_tokens: int | None = None


class InvalidOutput(Exception):
    """The model answered something other than the requested JSON."""

    def __init__(self, raw: str, prompt_tokens: int | None):
        super().__init__("the model output is not the requested JSON")
        self.raw = raw
        self.prompt_tokens = prompt_tokens


class ModelNotResponding(Exception):
    """No answer from the model: no connection, timeout or an HTTP error."""

    def __init__(self, url: str, detail: str):
        super().__init__(f"the model does not respond at {url}")
        self.url = url
        self.detail = detail


class Translator(Protocol):
    name: str

    def translate(self, messages: list[Message], *, timeout: float) -> Translation: ...


class OllamaTranslator:
    """`POST {url}/api/chat` without streaming, with structured output (`FORMAT_SPEC`)."""

    def __init__(self, url: str, model: str, *, num_ctx: int = 8192,
                 client: httpx.Client | None = None, skip: int = 0):
        self.url = url.rstrip("/")
        self.name = model
        self.num_ctx = num_ctx
        self.skip = skip
        self._client = client if client is not None else httpx.Client()

    def translate(self, messages: list[Message], *, timeout: float) -> Translation:
        body = {
            "model": self.name,
            "messages": [{"role": m.role, "content": m.content} for m in messages[self.skip:]],
            "stream": False,
            "format": FORMAT_SPEC,
            "keep_alive": -1,
            # Models think by default: nimble:9b took over 120 s without this, 4.7 s with it.
            "think": False,
            "options": {"temperature": 0, "num_ctx": self.num_ctx,
                        "num_predict": NUM_PREDICT},
        }
        try:
            response = self._client.post(f"{self.url}/api/chat", json=body,
                                         timeout=timeout)
        except httpx.HTTPError as exc:
            raise ModelNotResponding(self.url, f"{type(exc).__name__}: {exc}") from exc
        if response.status_code != 200:
            raise ModelNotResponding(self.url, f"HTTP {response.status_code}: "
                                     f"{response.text[:300]}")
        # A 200 without `message.content` is the server (or a proxy) failing, not an output
        # worth a retry.
        try:
            data = response.json()
        except ValueError as exc:
            raise ModelNotResponding(self.url, f"response is not JSON: {response.text[:300]}") from exc
        message = data.get("message") if isinstance(data, dict) else None
        raw = message.get("content") if isinstance(message, dict) else None
        if not isinstance(raw, str):
            raise ModelNotResponding(self.url, f"response without message.content: "
                                     f"{response.text[:300]}")
        tokens = data.get("prompt_eval_count")
        answer_tokens = data.get("eval_count")
        try:
            answer = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise InvalidOutput(raw, tokens) from exc
        if (not isinstance(answer, dict) or "sql" not in answer
            or not isinstance(answer.get("explanation"), str)
            or not (answer["sql"] is None or isinstance(answer["sql"], str))):
            raise InvalidOutput(raw, tokens)
        sql = answer["sql"]
        return Translation(sql if sql and sql.strip() else None, answer["explanation"],
                           raw, tokens, answer_tokens)


def model_prompt(url: str, model: str, *, client: httpx.Client | None = None,
                 timeout: float = 30.0) -> tuple[str, tuple[Message, ...]]:
    """The `system` and `messages` that `model` carries (`POST {url}/api/show`), or `("", ())`.
    Raises `ModelNotResponding` on an HTTP error, a status other than 200 or a malformed body.
    In Ollama 0.35.1 `system` is a string, absent for some models."""
    base = url.rstrip("/")
    own = client is None
    client = httpx.Client() if client is None else client
    try:
        try:
            response = client.post(f"{base}/api/show", json={"model": model},
                                   timeout=timeout)
        except httpx.HTTPError as exc:
            raise ModelNotResponding(base, f"{type(exc).__name__}: {exc}") from exc
    finally:
        if own:
            client.close()
    if response.status_code != 200:
        raise ModelNotResponding(base, f"HTTP {response.status_code}: {response.text[:300]}")
    try:
        data = response.json()
    except ValueError as exc:
        raise ModelNotResponding(base, f"response is not JSON: {response.text[:300]}") from exc
    system = data.get("system") or "" if isinstance(data, dict) else None
    baked = data.get("messages") or [] if isinstance(data, dict) else None
    if (not isinstance(system, str) or not isinstance(baked, list)
        or not all(isinstance(m, dict) and isinstance(m.get("role"), str)
                   and isinstance(m.get("content"), str) for m in baked)):
        raise ModelNotResponding(base, f"malformed /api/show: {response.text[:300]}")
    return system, tuple(Message(m["role"], m["content"]) for m in baked)
