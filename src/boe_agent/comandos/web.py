"""Punto de entrada de la demo: `python -m boe_agent.comandos.web [--host H]`.

Lee del entorno `BOE_DEMO_DSN_PAGINAS`, `BOE_DEMO_DSN_CHAT`, `BOE_DEMO_MODELO`
y, si no es `http://localhost:11434`, `BOE_DEMO_MODELO_URL`. Sirve en
`--host` (por defecto `127.0.0.1`) y el puerto 8000.

Capa `comandos/`: es lo único que importa `web/`. **No aplica ninguna
migración y no escribe nada**: lee la copia de la demo con sus dos roles.

Invariantes:
- Antes de servir: lee del catálogo el esquema del chat y, con `web.app.leer_cargado`,
  lo que la web recarga si la copia cambia (T2c): el sello de la copia, con el rol de las
  páginas el periodo de los datos (B8: el bloque con que acaba cada tarjeta del chat) y de
  la copia las listas cerradas que la revisión del SQL comprueba; carga los ejemplos y
  calienta el modelo con el prompt fijo. Después de servir, el periodo, las listas y los
  NIF de `organo` pueden cambiar (`web.recarga`); el texto del esquema no (cambia con una
  migración, y el modelo horneado ha de casar con él: hace falta reiniciar). Si el prompt
  no cabe en `NUM_CTX` con `MARGEN` de holgura, sale con 2 sin servir nada: Ollama lo
  truncaría en silencio por el principio, que es el esquema.
- Antes de calentar lee lo que el modelo trae horneado (`/api/show`, DW-19):
  si trae el mismo prompt que la app enviaría, el traductor envía sólo la
  pregunta (`omitir`); si trae otro, sale con 2 sin servir: un modelo
  desfasado se vuelve a hornear, no se sirve.
- Sale con 2, nombrándolo, si falta una variable, la copia no responde o no
  tiene el esquema, el modelo no responde o trae otro prompt.

La caché de prefijos de Ollama no engaña al control del contexto: en 0.35.1
`prompt_eval_count` cuenta el prompt entero aunque lo reutilice; sólo baja
`prompt_eval_duration` (medido el 2026-10-06, diseño §5.4).

El traductor es siempre `TraductorOllama`: DW-7 deja Bedrock y la API de
Anthropic para una clase y una variable futuras, que hoy no existen.

Spec: `docs/superpowers/specs/2026-10-01-demo-web-design.md` §2, §5.4.
"""

import argparse
from collections.abc import Callable
import logging
import math
import os
import sys
import time

import psycopg

# `comandos/web.py` importa a su hermano `comandos/trazas` (AGENTS.md: un
# comando puede importar el ayudante puro de otro).
from boe_agent.comandos import trazas
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.pregunta import coste, esquema, instrucciones
from boe_agent.pregunta.traductor import (
    ModeloNoResponde, SalidaNoValida, Traductor, TraductorOllama, prompt_del_modelo,
)
from boe_agent.web import cupo

NUM_CTX = 8192
MARGEN = 1024
URL_POR_DEFECTO = "http://localhost:11434"
PREGUNTA_DE_CALENTAMIENTO = "¿Cuántas concesiones vigentes hay?"
PUERTO = 8000

log = logging.getLogger("boe_agent.comandos.web")  # no `__name__`: bajo `python -m` vale `__main__`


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


def limites_del_entorno(entorno) -> dict:
    """Los límites del chat (G1): `coste_maximo` (`BOE_DEMO_COSTE_MAXIMO`, 0 apaga
    la puerta), `por_minuto` y `por_dia` (`BOE_DEMO_PREGUNTAS_POR_MINUTO`,
    `BOE_DEMO_PREGUNTAS_POR_DIA`, enteros de 1 en adelante) y `cabecera_ip`
    (`BOE_DEMO_CABECERA_IP`, vacía: la dirección de la conexión). Lanza
    `ValueError` nombrando la variable mal escrita. Pura."""
    def entero(variable: str, por_defecto: int) -> int:
        crudo = entorno.get(variable)
        if crudo is None or crudo == "":
            return por_defecto
        try:
            valor = int(crudo)
        except ValueError:
            valor = 0
        if valor < 1:
            raise ValueError(f"{variable} ha de ser un entero de 1 en adelante, no {crudo!r}")
        return valor

    crudo = entorno.get("BOE_DEMO_COSTE_MAXIMO")
    try:
        coste_maximo = coste.COSTE_MAXIMO if crudo in (None, "") else float(crudo)
    except ValueError:
        raise ValueError(f"BOE_DEMO_COSTE_MAXIMO ha de ser un número, no {crudo!r}") from None
    # `nan` e `inf` son números para `float` y apagarían la puerta en silencio.
    if not math.isfinite(coste_maximo) or coste_maximo < 0:
        raise ValueError(f"BOE_DEMO_COSTE_MAXIMO ha de ser un número finito de 0 en adelante,"
                         f" no {crudo!r}")
    return {
        "coste_maximo": coste_maximo,
        "por_minuto": entero("BOE_DEMO_PREGUNTAS_POR_MINUTO", cupo.POR_MINUTO),
        "por_dia": entero("BOE_DEMO_PREGUNTAS_POR_DIA", cupo.POR_DIA),
        "cabecera_ip": (entorno.get("BOE_DEMO_CABECERA_IP") or "").strip(),
    }


def _salir(mensaje: str) -> None:
    print(mensaje, file=sys.stderr)
    raise SystemExit(2)


def _main(argv: list[str] | None = None, *,
          reloj: Callable[[], float] = time.monotonic) -> None:
    inicio = reloj()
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

    from boe_agent.web import app as web_app

    # Las páginas primero y después el chat, y las dos se cierran pase lo que pase: una
    # falla al conectar y deja la otra abierta si no se cierra aquí.
    try:
        conn_paginas = conectar(dsn_paginas)
    except psycopg.OperationalError as exc:
        _salir(f"no se puede conectar a la copia de la demo: {exc}")
    try:
        conn_chat = conectar(dsn_chat)
    except psycopg.OperationalError as exc:
        conn_paginas.close()
        _salir(f"no se puede conectar a la copia de la demo: {exc}")
    try:
        esquema_texto = esquema.texto_del_esquema(conn_chat)
        # Lo recargable, en la misma secuencia que luego usa cada recarga (el sello antes que
        # el periodo y las listas, con el chat para las listas cerradas, D4): el texto del
        # esquema se lee una vez, y esto puede cambiar con la copia.
        cargado, listas_s = web_app.leer_cargado(conn_paginas, conn_chat, reloj=reloj)
    except EsquemaIncompleto as exc:
        _salir(f"la copia de la demo no tiene el esquema: {exc}")
    except psycopg.OperationalError as exc:
        _salir(f"no se puede leer la copia de la demo: {exc}")
    finally:
        conn_paginas.close()
        conn_chat.close()
    ejemplos = instrucciones.cargar_ejemplos()
    modelo = os.environ["BOE_DEMO_MODELO"]
    try:
        limites = limites_del_entorno(os.environ)
    except ValueError as exc:
        _salir(str(exc))
    try:
        omitir = omitir_del_modelo(url, modelo, esquema_texto, ejemplos)
    except instrucciones.PromptDistinto as exc:
        _salir(f"{modelo}: {exc}")
    except ModeloNoResponde as exc:
        _salir(f"{exc} ({exc.detalle})")
    traductor: Traductor = TraductorOllama(url, modelo, num_ctx=NUM_CTX, omitir=omitir)
    try:
        traductor = trazas.instrumentar(traductor, servicio="boe-web",
                                        entorno=os.environ)
    except ValueError as exc:
        _salir(str(exc))
    try:
        fichas = calentar(traductor, esquema_texto, ejemplos)
    except (ModeloNoResponde, ValueError) as exc:
        detalle = f" ({exc.detalle})" if isinstance(exc, ModeloNoResponde) else ""
        _salir(f"{exc}{detalle}")
    print(f"modelo {traductor.nombre} listo: el prompt fijo ocupa {fichas} de {NUM_CTX} fichas;"
          f" huella {instrucciones.huella(esquema_texto, ejemplos)}"
          + (" · prompt en el modelo" if omitir else ""), flush=True)
    # `web.listo` (diseño 2026-10-20-registro): con qué arrancó esta demo y cuánto tardó, para
    # que un panel sepa qué modelo y qué huella había detrás de cada pregunta. Del periodo, sólo
    # cuántas líneas tiene: salen de `v_cobertura`, y un evento no lleva filas de la base.
    log.info("web.listo", extra={"campos": {
        "modelo": traductor.nombre, "huella": instrucciones.huella(esquema_texto, ejemplos),
        "fichas": fichas, "num_ctx": NUM_CTX, "prompt_en_el_modelo": bool(omitir),
        "periodo_lineas": len(cargado.periodo), "listas_s": listas_s,
        "arranque_s": round(reloj() - inicio, 3), **limites}})

    import uvicorn

    app = web_app.crear_app(web_app.Configuracion(
        dsn_paginas=dsn_paginas, dsn_chat=dsn_chat, traductor=traductor,
        esquema_texto=esquema_texto, ejemplos=ejemplos,
        coste_maximo=limites["coste_maximo"],
        cupo=cupo.Cupo(por_minuto=limites["por_minuto"], por_dia=limites["por_dia"]),
        cabecera_ip=limites["cabecera_ip"], periodo=cargado.periodo,
        listas_cerradas=cargado.listas_cerradas, sello=cargado.sello))
    # Sin el registro de accesos de uvicorn (G1 §2.6): imprime la URL entera, con la
    # pregunta tecleada; la app imprime su propia línea, tapada.
    uvicorn.run(app, host=argumentos.host, port=PUERTO, access_log=False)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("web", _main, argumentos=sys.argv[1:])
