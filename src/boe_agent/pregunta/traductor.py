"""El modelo que traduce una pregunta en SQL, detrás de una interfaz
(diseño de la demo §5.4, DW-7).

Capa `pregunta/`. `TraductorOllama` habla con un Ollama local por HTTP con
`httpx`, sin `red.Cliente`: aquél existe para las API públicas de la
administración (ritmo, WAF, reintentos), y esto es localhost (AGENTS.md
nombra la excepción). Un traductor de Bedrock o de la API de Anthropic sería
otra clase con el mismo `traducir`; no se construye ahora.

Por qué `num_ctx` explícito: con el contexto por defecto de Ollama (~4k) el
prompt de la demo (~5-7k fichas) se truncaría en silencio por el principio,
que es el esquema. `keep_alive = -1` deja el modelo cargado entre preguntas.
"""

import json
from dataclasses import dataclass
from typing import Protocol

import httpx

FORMATO = {
    "type": "object",
    "properties": {
        "sql": {"type": ["string", "null"]},
        "explicacion": {"type": "string"},
    },
    "required": ["sql", "explicacion"],
}


@dataclass(frozen=True)
class Mensaje:
    rol: str
    contenido: str


@dataclass(frozen=True)
class Traduccion:
    """Lo que el modelo contestó. `sql` es `None` si dice que los datos no
    pueden responder. `tokens_prompt` es el `prompt_eval_count` de Ollama."""

    sql: str | None
    explicacion: str
    crudo: str
    tokens_prompt: int | None


class SalidaNoValida(Exception):
    """El modelo contestó algo que no es el JSON pedido."""

    def __init__(self, crudo: str, tokens_prompt: int | None):
        super().__init__("la salida del modelo no es el JSON pedido")
        self.crudo = crudo
        self.tokens_prompt = tokens_prompt


class ModeloNoResponde(Exception):
    """No hubo respuesta del modelo: sin conexión, tiempo agotado o un error HTTP."""

    def __init__(self, url: str, detalle: str):
        super().__init__(f"el modelo no responde en {url}")
        self.url = url
        self.detalle = detalle


class Traductor(Protocol):
    nombre: str

    def traducir(self, mensajes: list[Mensaje], *, timeout: float) -> Traduccion: ...


class TraductorOllama:
    """`POST {url}/api/chat` sin streaming, con salida estructurada (`FORMATO`)."""

    def __init__(self, url: str, modelo: str, *, num_ctx: int = 8192,
                 cliente: httpx.Client | None = None):
        self.url = url.rstrip("/")
        self.nombre = modelo
        self.num_ctx = num_ctx
        self._cliente = cliente if cliente is not None else httpx.Client()

    def traducir(self, mensajes: list[Mensaje], *, timeout: float) -> Traduccion:
        cuerpo = {
            "model": self.nombre,
            "messages": [{"role": m.rol, "content": m.contenido} for m in mensajes],
            "stream": False,
            "format": FORMATO,
            "keep_alive": -1,
            # Piensan por defecto (2026-10-05, nimble:9b: más de 120 s sin esto, 4,7 s con ello).
            "think": False,
            "options": {"temperature": 0, "num_ctx": self.num_ctx},
        }
        try:
            respuesta = self._cliente.post(f"{self.url}/api/chat", json=cuerpo,
                                            timeout=timeout)
        except httpx.HTTPError as exc:
            raise ModeloNoResponde(self.url, f"{type(exc).__name__}: {exc}") from exc
        if respuesta.status_code != 200:
            raise ModeloNoResponde(self.url, f"HTTP {respuesta.status_code}: "
                                   f"{respuesta.text[:300]}")
        # Un 200 que no trae `message.content` no es una salida del modelo que
        # valga reintentar: es el servidor (o un proxy) el que no responde bien.
        try:
            datos = respuesta.json()
        except ValueError as exc:
            raise ModeloNoResponde(self.url, f"respuesta no JSON: {respuesta.text[:300]}") from exc
        mensaje = datos.get("message") if isinstance(datos, dict) else None
        crudo = mensaje.get("content") if isinstance(mensaje, dict) else None
        if not isinstance(crudo, str):
            raise ModeloNoResponde(self.url, f"respuesta sin message.content: "
                                   f"{respuesta.text[:300]}")
        tokens = datos.get("prompt_eval_count")
        try:
            objeto = json.loads(crudo)
        except json.JSONDecodeError as exc:
            raise SalidaNoValida(crudo, tokens) from exc
        if (not isinstance(objeto, dict) or "sql" not in objeto
                or not isinstance(objeto.get("explicacion"), str)
                or not (objeto["sql"] is None or isinstance(objeto["sql"], str))):
            raise SalidaNoValida(crudo, tokens)
        sql = objeto["sql"]
        return Traduccion(sql if sql and sql.strip() else None, objeto["explicacion"],
                          crudo, tokens)
