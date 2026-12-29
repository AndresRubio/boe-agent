"""The tracing wrapper: one OpenInference span per model call, to an in-memory exporter."""

import json

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from boe_agent.commands import traces
from boe_agent.chat.translator import (
    Message, ModelNotResponding, InvalidOutput, Translation,
)

MESSAGES = [Message("system", "s"), Message("user", "¿cuántas?")]


def _tracer():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider.get_tracer("tests"), exporter


class _Fixed:
    """A fake `Translator` that always returns or raises the same."""

    def __init__(self, result=None, error=None):
        self.name = "model-x"
        self.num_ctx = 8192
        self._result = result
        self._error = error

    def translate(self, messages, *, timeout):
        if self._error is not None:
            raise self._error
        return self._result


def test_a_good_call_leaves_a_span_with_everything():
    tracer, exporter = _tracer()
    r = Translation("SELECT 1", "one", '{"sql": "SELECT 1"}', 1234, 55)
    wrapped = traces.TracedTranslator(_Fixed(result=r), tracer)
    assert wrapped.translate(MESSAGES, timeout=30) is r
    (span,) = exporter.get_finished_spans()
    assert span.name == "ollama.chat"
    a = dict(span.attributes)
    assert a[traces.SPAN_KIND] == "LLM"
    assert a[traces.MODEL] == "model-x"
    assert a[f"{traces.INPUT_MESSAGES}.0.message.role"] == "system"
    assert a[f"{traces.INPUT_MESSAGES}.0.message.content"] == "s"
    assert a[f"{traces.INPUT_MESSAGES}.1.message.content"] == "¿cuántas?"
    assert a[traces.OUTPUT_VALUE] == '{"sql": "SELECT 1"}'
    assert (a[traces.PROMPT_TOKENS], a[traces.RESPONSE_TOKENS]) == (1234, 55)
    assert json.loads(a[traces.PARAMETERS]) == {"num_ctx": 8192, "num_predict": 512}


def test_without_tokens_there_are_no_token_attributes():
    tracer, exporter = _tracer()
    r = Translation(None, "cannot", "{}", None)
    traces.TracedTranslator(_Fixed(result=r), tracer).translate(MESSAGES, timeout=30)
    (span,) = exporter.get_finished_spans()
    assert traces.PROMPT_TOKENS not in span.attributes
    assert traces.RESPONSE_TOKENS not in span.attributes


def test_invalid_output_stays_in_the_span_and_carries_on():
    tracer, exporter = _tracer()
    error = InvalidOutput("not json", 99)
    with pytest.raises(InvalidOutput):
        traces.TracedTranslator(_Fixed(error=error), tracer).translate(MESSAGES, timeout=30)
    (span,) = exporter.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.attributes[traces.OUTPUT_VALUE] == "not json"
    assert span.events[0].name == "exception"


def test_an_unresponsive_model_is_left_without_output():
    tracer, exporter = _tracer()
    error = ModelNotResponding("http://localhost:11434", "ReadTimeout: slow")
    with pytest.raises(ModelNotResponding):
        traces.TracedTranslator(_Fixed(error=error), tracer).translate(MESSAGES, timeout=30)
    (span,) = exporter.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.events[0].name == "exception"
    assert traces.OUTPUT_VALUE not in span.attributes


def test_the_name_is_the_wrapped_ones():
    tracer, _ = _tracer()
    assert traces.TracedTranslator(_Fixed(), tracer).name == "model-x"


def test_the_names_are_openinferences():
    from openinference.semconv.trace import (
        MessageAttributes, OpenInferenceSpanKindValues, SpanAttributes,
    )
    assert traces.SPAN_KIND == SpanAttributes.OPENINFERENCE_SPAN_KIND
    assert traces.MODEL == SpanAttributes.LLM_MODEL_NAME
    assert traces.INPUT_MESSAGES == SpanAttributes.LLM_INPUT_MESSAGES
    assert traces.OUTPUT_VALUE == SpanAttributes.OUTPUT_VALUE
    assert traces.PROMPT_TOKENS == SpanAttributes.LLM_TOKEN_COUNT_PROMPT
    assert traces.RESPONSE_TOKENS == SpanAttributes.LLM_TOKEN_COUNT_COMPLETION
    assert traces.PARAMETERS == SpanAttributes.LLM_INVOCATION_PARAMETERS
    assert OpenInferenceSpanKindValues.LLM.value == "LLM"
    assert MessageAttributes.MESSAGE_ROLE == "message.role"
    assert MessageAttributes.MESSAGE_CONTENT == "message.content"


def test_without_the_variable_the_same_translator_comes_back():
    fixed = _Fixed()
    assert traces.instrument_app(fixed, service="boe-evaluate", environment={}) is fixed
    assert traces.instrument_app(fixed, service="boe-evaluate",
                                 environment={traces.ENDPOINT_VARIABLE: "   "}) is fixed


def test_with_the_variable_it_comes_back_wrapped():
    # The BatchSpanProcessor is registered at exit; with no span created it exports nothing and
    # does not touch the network.
    wrapped = traces.instrument_app(
        _Fixed(), service="boe-evaluate",
        environment={traces.ENDPOINT_VARIABLE: "http://127.0.0.1:6006/v1/traces"})
    assert isinstance(wrapped, traces.TracedTranslator)
    assert wrapped.name == "model-x"


def test_without_the_extra_the_error_names_the_extra(monkeypatch):
    def broken():
        raise ImportError("opentelemetry is not there")

    monkeypatch.setattr(traces, "_sdk", broken)
    with pytest.raises(ValueError, match="traces"):
        traces.instrument_app(
            _Fixed(), service="boe-web",
            environment={traces.ENDPOINT_VARIABLE: "http://127.0.0.1:6006/v1/traces"})
