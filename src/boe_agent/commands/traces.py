"""One trace per model call, to look at in a local Phoenix.

Without `BOE_TRACES_ENDPOINT` nothing of OpenTelemetry is imported and the translator comes
back as it is. The variable is never set where visitors type: a trace carries the question,
the prompt and the SQL unmasked, which the log does not keep.
"""

import atexit
import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from boe_agent.chat.translator import (
    NUM_PREDICT, Message, InvalidOutput, Translation, Translator,
)

if TYPE_CHECKING:
    from opentelemetry.trace import Tracer

ENDPOINT_VARIABLE = "BOE_TRACES_ENDPOINT"

# OpenInference attribute names, as literals so the package is not imported when the variable
# is unset; a test compares them with the package.
SPAN_KIND = "openinference.span.kind"
MODEL = "llm.model_name"
INPUT_MESSAGES = "llm.input_messages"
OUTPUT_VALUE = "output.value"
PROMPT_TOKENS = "llm.token_count.prompt"
RESPONSE_TOKENS = "llm.token_count.completion"
PARAMETERS = "llm.invocation_parameters"


class TracedTranslator:
    """A `Translator` that delegates to another and leaves one span per call; an exception of
    the wrapped one is recorded on the span and goes on."""

    def __init__(self, translator: Translator, tracer: "Tracer") -> None:
        self._translator = translator
        self._tracer = tracer
        self.name = translator.name
        self._fixed = {
            SPAN_KIND: "LLM",
            MODEL: translator.name,
            # `temperature` and `think` are literals in `OllamaTranslator`, not repeated here.
            PARAMETERS: json.dumps({"num_ctx": getattr(translator, "num_ctx", None),
                                    "num_predict": NUM_PREDICT}),
        }

    def translate(self, messages: list[Message], *, timeout: float) -> Translation:
        with self._tracer.start_as_current_span("ollama.chat") as span:
            span.set_attributes(self._fixed)
            for i, m in enumerate(messages):
                span.set_attribute(f"{INPUT_MESSAGES}.{i}.message.role", m.role)
                span.set_attribute(f"{INPUT_MESSAGES}.{i}.message.content",
                                   m.content)
            try:
                r = self._translator.translate(messages, timeout=timeout)
            except InvalidOutput as exc:
                # The point of the trace: see what the model wrote when it was not the JSON.
                span.set_attribute(OUTPUT_VALUE, exc.raw)
                raise
            span.set_attribute(OUTPUT_VALUE, r.raw)
            if r.prompt_tokens is not None:
                span.set_attribute(PROMPT_TOKENS, r.prompt_tokens)
            if r.response_tokens is not None:
                span.set_attribute(RESPONSE_TOKENS, r.response_tokens)
            return r


def _sdk() -> tuple[Any, Any, Any, Any]:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    return OTLPSpanExporter, Resource, TracerProvider, BatchSpanProcessor


def instrument_app(translator: Translator, *, service: str,
                   environment: Mapping[str, str]) -> Translator:
    """`translator` wrapped in traces if `BOE_TRACES_ENDPOINT` is set, else as it is. Raises
    `ValueError` if it is set and the `traces` extra is missing."""
    destination = (environment.get(ENDPOINT_VARIABLE) or "").strip()
    if not destination:
        return translator
    try:
        Exporter, Resource, Provider, Processor = _sdk()
    except ImportError as exc:
        raise ValueError(f"{ENDPOINT_VARIABLE} is set but the `traces` extra is not installed"
                         " (`uv sync --extra dev` brings it)") from exc
    provider = Provider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(Processor(Exporter(endpoint=destination)))
    # The processor exports in batches on its own thread, so a Phoenix that is down never delays
    # a call. The shutdown at exit flushes what an evaluation run still has queued.
    atexit.register(provider.shutdown)
    return TracedTranslator(translator, provider.get_tracer("boe_agent.commands.traces"))
