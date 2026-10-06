"""Punto de entrada de la demo: `python -m boe_agent.comandos.web [--host H]`.

Lee del entorno `BOE_DEMO_DSN_PAGINAS`, `BOE_DEMO_DSN_CHAT`, `BOE_DEMO_MODELO`
y, si no es `http://localhost:11434`, `BOE_DEMO_MODELO_URL`. Sirve en
`--host` (por defecto `127.0.0.1`) y el puerto 8000.

Capa `comandos/`: es lo único que importa `web/`. **No aplica ninguna
migración y no escribe nada**: lee la copia de la demo con sus dos roles.

Invariantes:
- Antes de servir: lee del catálogo el esquema del chat, carga los ejemplos
  y calienta el modelo con el prompt fijo. Si el prompt no cabe en
  `NUM_CTX` con `MARGEN` de holgura, sale con 2 sin servir nada: Ollama lo
  truncaría en silencio por el principio, que es el esquema.
- Antes de calentar lee lo que el modelo trae horneado (`/api/show`, DW-19):
  si trae el mismo prompt que la app enviaría, el traductor envía sólo la
  pregunta (`omitir`); si trae otro, sale con 2 sin servir: un modelo
  desfasado se vuelve a hornear, no se sirve.
- Sale con 2, nombrándolo, si falta una variable, la copia no responde o no
  tiene el esquema, el modelo no responde o trae otro prompt.

Límite conocido: si el modelo ya estaba cargado con este mismo prompt, la
caché de prefijos de Ollama puede contar sólo lo que cambió, y el control
del contexto pasaría con un número menor que el real; la primera arrancada
tras cargar el modelo es la que mide.

El traductor es siempre `TraductorOllama`: DW-7 deja Bedrock y la API de
Anthropic para una clase y una variable futuras, que hoy no existen.

Spec: `docs/superpowers/specs/2026-10-01-demo-web-design.md` §2, §5.4.
"""

import argparse
import os
import sys

import psycopg

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.pregunta import esquema, instrucciones
from boe_agent.pregunta.traductor import (
    ModeloNoResponde, SalidaNoValida, TraductorOllama, prompt_del_modelo,
)

NUM_CTX = 8192
MARGEN = 1024
URL_POR_DEFECTO = "http://localhost:11434"
PREGUNTA_DE_CALENTAMIENTO = "¿Cuántas concesiones vigentes hay?"
PUERTO = 8000


def calentar(traductor, esquema_texto: str, ejemplos, *, num_ctx: int = NUM_CTX,
             timeout: float = 600.0) -> int:
    """Una llamada con el prompt fijo y una pregunta corta; devuelve cuántas
    fichas ocupó el prompt. Lanza `ModeloNoResponde`, o `ValueError` si no
    cabe en `num_ctx` con `MARGEN` de holgura o si Ollama no lo dijo.

    Por qué vale una salida que no es el JSON pedido: lo que se mide es el
    prompt, no la respuesta; `SalidaNoValida` trae las mismas fichas."""
    mensajes = instrucciones.mensajes(esquema_texto, ejemplos, PREGUNTA_DE_CALENTAMIENTO)
    try:
        fichas = traductor.traducir(mensajes, timeout=timeout).tokens_prompt
    except SalidaNoValida as exc:
        fichas = exc.tokens_prompt
    if fichas is None:
        raise ValueError("Ollama no dijo cuántas fichas ocupa el prompt (prompt_eval_count)")
    if fichas + MARGEN > num_ctx:
        raise ValueError(f"el prompt fijo ocupa {fichas} fichas y el contexto es de {num_ctx}:"
                         f" no cabe con {MARGEN} de margen")
    return fichas


def omitir_del_modelo(url: str, modelo: str, esquema_texto: str, ejemplos) -> int:
    """Cuántos mensajes del principio del prompt trae ya `modelo`; lanza
    `ModeloNoResponde` o `instrucciones.PromptDistinto`."""
    sistema, horneados = prompt_del_modelo(url, modelo)
    return instrucciones.prefijo_horneado(sistema, horneados, esquema_texto, ejemplos)


def _salir(mensaje: str) -> None:
    print(mensaje, file=sys.stderr)
    raise SystemExit(2)


def _main(argv: list[str] | None = None) -> None:
    analizador = argparse.ArgumentParser(prog="python -m boe_agent.comandos.web")
    analizador.add_argument("--host", default="127.0.0.1")
    argumentos = analizador.parse_args(sys.argv[1:] if argv is None else argv)

    faltan = [v for v in ("BOE_DEMO_DSN_PAGINAS", "BOE_DEMO_DSN_CHAT", "BOE_DEMO_MODELO")
              if not os.environ.get(v)]
    if faltan:
        _salir(f"faltan variables de entorno: {', '.join(faltan)}")
    dsn_paginas = os.environ["BOE_DEMO_DSN_PAGINAS"]
    dsn_chat = os.environ["BOE_DEMO_DSN_CHAT"]
    url = os.environ.get("BOE_DEMO_MODELO_URL", URL_POR_DEFECTO)

    try:
        conn = conectar(dsn_chat)
    except psycopg.OperationalError as exc:
        _salir(f"no se puede conectar a la copia de la demo: {exc}")
    try:
        esquema_texto = esquema.texto_del_esquema(conn)
    except EsquemaIncompleto as exc:
        _salir(f"la copia de la demo no tiene el esquema: {exc}")
    finally:
        conn.close()
    ejemplos = instrucciones.cargar_ejemplos()
    modelo = os.environ["BOE_DEMO_MODELO"]
    try:
        omitir = omitir_del_modelo(url, modelo, esquema_texto, ejemplos)
    except instrucciones.PromptDistinto as exc:
        _salir(f"{modelo}: {exc}")
    except ModeloNoResponde as exc:
        _salir(f"{exc} ({exc.detalle})")
    traductor = TraductorOllama(url, modelo, num_ctx=NUM_CTX, omitir=omitir)
    try:
        fichas = calentar(traductor, esquema_texto, ejemplos)
    except (ModeloNoResponde, ValueError) as exc:
        detalle = f" ({exc.detalle})" if isinstance(exc, ModeloNoResponde) else ""
        _salir(f"{exc}{detalle}")
    print(f"modelo {traductor.nombre} listo: el prompt fijo ocupa {fichas} de {NUM_CTX} fichas;"
          f" huella {instrucciones.huella(esquema_texto, ejemplos)}"
          + (" · prompt en el modelo" if omitir else ""), flush=True)

    import uvicorn

    from boe_agent.web.app import Configuracion, crear_app

    app = crear_app(Configuracion(dsn_paginas=dsn_paginas, dsn_chat=dsn_chat,
                                  traductor=traductor, esquema_texto=esquema_texto,
                                  ejemplos=ejemplos))
    uvicorn.run(app, host=argumentos.host, port=PUERTO)


if __name__ == "__main__":
    _main()
