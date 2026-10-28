"""El envoltorio de trazas: un tramo OpenInference por llamada al modelo,
contra un exportador en memoria (diseño 2026-10-28-trazas-phoenix §3, §6)."""

import json

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from boe_agent.comandos import trazas
from boe_agent.pregunta.traductor import (
    Mensaje, ModeloNoResponde, SalidaNoValida, Traduccion,
)

MENSAJES = [Mensaje("system", "s"), Mensaje("user", "¿cuántas?")]


def _tracer():
    exportador = InMemorySpanExporter()
    proveedor = TracerProvider()
    proveedor.add_span_processor(SimpleSpanProcessor(exportador))
    return proveedor.get_tracer("tests"), exportador


class _Fijo:
    """Un `Traductor` falso que devuelve o lanza siempre lo mismo."""

    def __init__(self, resultado=None, error=None):
        self.nombre = "modelo-x"
        self.num_ctx = 8192
        self._resultado = resultado
        self._error = error

    def traducir(self, mensajes, *, timeout):
        if self._error is not None:
            raise self._error
        return self._resultado


def test_una_llamada_buena_deja_un_tramo_con_todo():
    tracer, exportador = _tracer()
    r = Traduccion("SELECT 1", "uno", '{"sql": "SELECT 1"}', 1234, 55)
    envuelto = trazas.TraductorTrazado(_Fijo(resultado=r), tracer)
    assert envuelto.traducir(MENSAJES, timeout=30) is r
    (span,) = exportador.get_finished_spans()
    assert span.name == "ollama.chat"
    a = dict(span.attributes)
    assert a[trazas.CLASE_DE_TRAMO] == "LLM"
    assert a[trazas.MODELO] == "modelo-x"
    assert a[f"{trazas.MENSAJES_DE_ENTRADA}.0.message.role"] == "system"
    assert a[f"{trazas.MENSAJES_DE_ENTRADA}.0.message.content"] == "s"
    assert a[f"{trazas.MENSAJES_DE_ENTRADA}.1.message.content"] == "¿cuántas?"
    assert a[trazas.SALIDA] == '{"sql": "SELECT 1"}'
    assert (a[trazas.FICHAS_PROMPT], a[trazas.FICHAS_RESPUESTA]) == (1234, 55)
    assert json.loads(a[trazas.PARAMETROS]) == {"num_ctx": 8192, "num_predict": 512}


def test_sin_fichas_no_hay_atributos_de_fichas():
    tracer, exportador = _tracer()
    r = Traduccion(None, "no se puede", "{}", None)
    trazas.TraductorTrazado(_Fijo(resultado=r), tracer).traducir(MENSAJES, timeout=30)
    (span,) = exportador.get_finished_spans()
    assert trazas.FICHAS_PROMPT not in span.attributes
    assert trazas.FICHAS_RESPUESTA not in span.attributes


def test_la_salida_no_valida_queda_en_el_tramo_y_sigue_su_curso():
    tracer, exportador = _tracer()
    error = SalidaNoValida("no es json", 99)
    with pytest.raises(SalidaNoValida):
        trazas.TraductorTrazado(_Fijo(error=error), tracer).traducir(MENSAJES, timeout=30)
    (span,) = exportador.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.attributes[trazas.SALIDA] == "no es json"
    assert span.events[0].name == "exception"


def test_el_modelo_que_no_responde_queda_sin_salida():
    tracer, exportador = _tracer()
    error = ModeloNoResponde("http://localhost:11434", "ReadTimeout: lento")
    with pytest.raises(ModeloNoResponde):
        trazas.TraductorTrazado(_Fijo(error=error), tracer).traducir(MENSAJES, timeout=30)
    (span,) = exportador.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.events[0].name == "exception"
    assert trazas.SALIDA not in span.attributes


def test_el_nombre_es_el_del_envuelto():
    tracer, _ = _tracer()
    assert trazas.TraductorTrazado(_Fijo(), tracer).nombre == "modelo-x"


def test_los_nombres_son_los_de_openinference():
    from openinference.semconv.trace import (
        MessageAttributes, OpenInferenceSpanKindValues, SpanAttributes,
    )
    assert trazas.CLASE_DE_TRAMO == SpanAttributes.OPENINFERENCE_SPAN_KIND
    assert trazas.MODELO == SpanAttributes.LLM_MODEL_NAME
    assert trazas.MENSAJES_DE_ENTRADA == SpanAttributes.LLM_INPUT_MESSAGES
    assert trazas.SALIDA == SpanAttributes.OUTPUT_VALUE
    assert trazas.FICHAS_PROMPT == SpanAttributes.LLM_TOKEN_COUNT_PROMPT
    assert trazas.FICHAS_RESPUESTA == SpanAttributes.LLM_TOKEN_COUNT_COMPLETION
    assert trazas.PARAMETROS == SpanAttributes.LLM_INVOCATION_PARAMETERS
    assert OpenInferenceSpanKindValues.LLM.value == "LLM"
    assert MessageAttributes.MESSAGE_ROLE == "message.role"
    assert MessageAttributes.MESSAGE_CONTENT == "message.content"


def test_sin_variable_vuelve_el_mismo_traductor():
    fijo = _Fijo()
    assert trazas.instrumentar(fijo, servicio="boe-evaluar", entorno={}) is fijo
    assert trazas.instrumentar(fijo, servicio="boe-evaluar",
                               entorno={trazas.VARIABLE: "   "}) is fijo


def test_con_variable_vuelve_envuelto():
    # El BatchSpanProcessor queda registrado en atexit; sin tramos creados,
    # su shutdown al salir no exporta nada y no toca la red.
    envuelto = trazas.instrumentar(
        _Fijo(), servicio="boe-evaluar",
        entorno={trazas.VARIABLE: "http://127.0.0.1:6006/v1/traces"})
    assert isinstance(envuelto, trazas.TraductorTrazado)
    assert envuelto.nombre == "modelo-x"


def test_sin_el_extra_el_error_nombra_el_extra(monkeypatch):
    def roto():
        raise ImportError("no está opentelemetry")

    monkeypatch.setattr(trazas, "_sdk", roto)
    with pytest.raises(ValueError, match="trazas"):
        trazas.instrumentar(
            _Fijo(), servicio="boe-web",
            entorno={trazas.VARIABLE: "http://127.0.0.1:6006/v1/traces"})
