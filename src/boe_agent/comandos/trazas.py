"""Una traza por llamada al modelo, para mirarlas en un Phoenix local
(diseño 2026-10-28-trazas-phoenix).

Capa `comandos/`: el ayudante hermano que `comandos/web.py` y
`comandos/evaluar_preguntas.py` importan. Sin `BOE_TRAZAS_ENDPOINT` no se
importa nada de OpenTelemetry y el traductor vuelve tal cual. La variable
nunca se pone donde escriben visitantes: una traza lleva la pregunta, el
prompt y el SQL íntegros, que el registro no guarda sin tapar (diseño §4;
2026-10-20-registro-design §2).
"""

import atexit
import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from boe_agent.pregunta.traductor import (
    NUM_PREDICT, Mensaje, SalidaNoValida, Traduccion, Traductor,
)

if TYPE_CHECKING:
    from opentelemetry.trace import Tracer

VARIABLE = "BOE_TRAZAS_ENDPOINT"

# Nombres de atributos de OpenInference, escritos como literales para que el
# módulo no importe el paquete sin la variable puesta;
# `test_los_nombres_son_los_de_openinference` los contrasta con el paquete.
CLASE_DE_TRAMO = "openinference.span.kind"
MODELO = "llm.model_name"
MENSAJES_DE_ENTRADA = "llm.input_messages"
SALIDA = "output.value"
FICHAS_PROMPT = "llm.token_count.prompt"
FICHAS_RESPUESTA = "llm.token_count.completion"
PARAMETROS = "llm.invocation_parameters"


class TraductorTrazado:
    """Un `Traductor` que delega en otro y deja un tramo por llamada; una
    excepción del envuelto se anota en el tramo y sigue su curso."""

    def __init__(self, traductor: Traductor, tracer: "Tracer") -> None:
        self._traductor = traductor
        self._tracer = tracer
        self.nombre = traductor.nombre
        self._fijos = {
            CLASE_DE_TRAMO: "LLM",
            MODELO: traductor.nombre,
            # `temperature` y `think` son literales dentro de `TraductorOllama`
            # y no se repiten aquí (diseño §3).
            PARAMETROS: json.dumps({"num_ctx": getattr(traductor, "num_ctx", None),
                                    "num_predict": NUM_PREDICT}),
        }

    def traducir(self, mensajes: list[Mensaje], *, timeout: float) -> Traduccion:
        with self._tracer.start_as_current_span("ollama.chat") as span:
            span.set_attributes(self._fijos)
            for i, m in enumerate(mensajes):
                span.set_attribute(f"{MENSAJES_DE_ENTRADA}.{i}.message.role", m.rol)
                span.set_attribute(f"{MENSAJES_DE_ENTRADA}.{i}.message.content",
                                   m.contenido)
            try:
                r = self._traductor.traducir(mensajes, timeout=timeout)
            except SalidaNoValida as exc:
                # El sentido de la traza: ver qué escribió el modelo cuando
                # no fue el JSON pedido.
                span.set_attribute(SALIDA, exc.crudo)
                raise
            span.set_attribute(SALIDA, r.crudo)
            if r.tokens_prompt is not None:
                span.set_attribute(FICHAS_PROMPT, r.tokens_prompt)
            if r.tokens_respuesta is not None:
                span.set_attribute(FICHAS_RESPUESTA, r.tokens_respuesta)
            return r


def _sdk() -> tuple[Any, Any, Any, Any]:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    return OTLPSpanExporter, Resource, TracerProvider, BatchSpanProcessor


def instrumentar(traductor: Traductor, *, servicio: str,
                 entorno: Mapping[str, str]) -> Traductor:
    """El `traductor` envuelto en trazas si `BOE_TRAZAS_ENDPOINT` está puesto;
    tal cual si no. Con la variable puesta y el extra `trazas` sin instalar
    lanza `ValueError`: un interruptor puesto nunca funciona a medias."""
    destino = (entorno.get(VARIABLE) or "").strip()
    if not destino:
        return traductor
    try:
        Exportador, Recurso, Proveedor, Procesador = _sdk()
    except ImportError as exc:
        raise ValueError(f"{VARIABLE} está puesto pero el extra `trazas` no está"
                         " instalado (`uv sync --extra dev` lo trae)") from exc
    proveedor = Proveedor(resource=Recurso.create({"service.name": servicio}))
    proveedor.add_span_processor(Procesador(Exportador(endpoint=destino)))
    # El procesador exporta por lotes en su hilo: un Phoenix caído pierde
    # tramos y nunca retrasa una llamada. El shutdown vacía la cola al salir,
    # que en una tanda de evaluación es donde está la cola.
    atexit.register(proveedor.shutdown)
    return TraductorTrazado(traductor, proveedor.get_tracer("boe_agent.comandos.trazas"))
