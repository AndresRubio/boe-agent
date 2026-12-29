"""Puntúa un modelo en las preguntas de la demo (diseño 2026-10-01-demo-web §6):
`python -m boe_agent.comandos.evaluar_preguntas <modelo> [desarrollo|reservado|inedito|inedito2|inedito3|inedito4]`.

Lee `BOE_DEMO_DSN_CHAT` (la copia, como el rol del chat) y, si no es el de
por defecto, `BOE_DEMO_MODELO_URL`. No aplica migraciones y no escribe nada.

Invariantes:
- Cada pregunta pasa por el flujo de verdad (`pregunta.flujo.preguntar`);
  después se leen enteras la referencia y la consulta del modelo, como el
  rol del chat, y se comparan con `pregunta.evaluacion.coincide`.
- El modelo se puntúa con el contexto con el que la demo sirve
  (`comandos.web.NUM_CTX`) y se calienta antes de la primera pregunta, para
  que la carga no gaste el presupuesto ni la latencia de ésta.
- Al acabar, también si algo falla, se descarga el modelo (`_descargar`):
  `TraductorOllama` pide `keep_alive: -1`, y el siguiente candidato no
  partiría en frío si éste siguiera cargado.
- Antes de nada con el modelo se lee lo que trae horneado (`/api/show`): el
  mismo prompt que la app, y sólo envía la pregunta; otro, sale con 2. Un
  `ModeloNoResponde` aquí sale con 2 sin descargar nada: no se cargó.
- Antes de calentar el modelo se lee entera la referencia de cada pregunta
  del tramo y también su consulta prohibida, si la lleva (la suma de dos
  libros que no se suman). Si alguna no se lee, o una columna prohibida es
  una de la referencia, sale con 2 sin tocar el modelo: un conjunto de
  preguntas roto no debe gastar la corrida de un tramo que se puntúa una vez.
- Bajo la línea de cada pregunta, si la revisión del SQL saltó, una línea
  `revisión:` con lo que saltó y en qué intento, acierte o no.
- Si las filas que se puntúan salen de un `UNION` de los dos libros, una línea
  `dos libros en una columna:`, que no cambia el acierto.
- Tras las dos líneas de resultado imprime la de abstención, que sólo
  describe: cuántas preguntas sin respuesta posible se contestaron `sql: null`.
- La primera línea es la huella del prompt: el tramo reservado se puntúa
  una vez por huella (§6). Sale con 0; con 2 si falta configuración o el
  modelo no responde, una referencia no se lee o la copia deja de responder;
  con 1 si no se pudo descargar.

Spec: `docs/superpowers/specs/2026-10-09-unidad-g1-guardrails-chat-design.md`
Spec: `docs/superpowers/specs/2026-10-17-unidad-chat-c1-c8-design.md`
Spec: `docs/superpowers/specs/2026-10-18-unidad-c12-revision-del-sql-design.md`
"""

import os
import statistics
import sys
import time

import httpx
import psycopg

# `comandos/web` es un comando hermano: `AGENTS.md` sólo prohíbe importar
# `comandos/` desde debajo. Se reutilizan `web.NUM_CTX` y `web.calentar`, para
# puntuar con el contexto y el calentamiento de la demo.
from boe_agent.comandos import web
# `comandos/trazas`: el ayudante de un comando hermano (AGENTS.md).
from boe_agent.comandos import trazas
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.pregunta import coste, ejecucion, esquema, evaluacion, flujo, instrucciones
from boe_agent.pregunta.traductor import ModeloNoResponde, TraductorOllama, prompt_del_modelo

URL_POR_DEFECTO = "http://localhost:11434"
RUTA_PREGUNTAS = None  # `None`: las empaquetadas; los tests ponen otra
TRAMOS = ("desarrollo", "reservado", "inedito", "inedito2", "inedito3", "inedito4")
USO = ("uso: python -m boe_agent.comandos.evaluar_preguntas <modelo>"
       f" [{'|'.join(TRAMOS)}]")


def _traductor(url: str, modelo: str, omitir: int = 0):
    return TraductorOllama(url, modelo, num_ctx=web.NUM_CTX, omitir=omitir)


def _omitir(url: str, modelo: str, esquema_texto: str, ejemplos) -> int:
    """Cuántos mensajes del principio del prompt trae ya `modelo` horneados;
    lanza `ModeloNoResponde` o `instrucciones.PromptDistinto`."""
    sistema, horneados = prompt_del_modelo(url, modelo)
    return instrucciones.prefijo_horneado(sistema, horneados, esquema_texto, ejemplos)


def _descargar(url: str, modelo: str, *, cliente: httpx.Client | None = None,
               esperas: int = 20, pausa: float = 0.5, dormir=time.sleep) -> tuple[str, ...]:
    """Descarga `modelo` de Ollama (`keep_alive: 0`) y espera a que
    `/api/ps` no liste ninguno; devuelve `()` si lo logra, o los nombres que
    siguen cargados tras `esperas` consultas. Un error HTTP no lanza:
    devuelve `("?",)`.

    Espera porque `keep_alive: 0` descarga después de contestar, y el
    siguiente candidato debe partir en frío para que su carga se mida."""
    propio = cliente is None
    cliente = httpx.Client() if cliente is None else cliente
    base = url.rstrip("/")
    try:
        cliente.post(f"{base}/api/generate", json={"model": modelo, "keep_alive": 0},
                     timeout=60.0).raise_for_status()
        cargados: list[str] = []
        for espera in range(esperas):
            respuesta = cliente.get(f"{base}/api/ps", timeout=10.0)
            respuesta.raise_for_status()
            cargados = [m["name"] for m in respuesta.json().get("models", [])]
            if not cargados:
                return ()
            if espera < esperas - 1:
                dormir(pausa)
        return tuple(cargados)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return ("?",)
    finally:
        if propio:
            cliente.close()


def _main(argv: list[str] | None = None) -> None:
    argumentos = sys.argv[1:] if argv is None else argv
    if not 1 <= len(argumentos) <= 2 or (len(argumentos) == 2 and argumentos[1] not in TRAMOS):
        print(USO, file=sys.stderr)
        raise SystemExit(2)
    modelo = argumentos[0]
    tramo = argumentos[1] if len(argumentos) == 2 else "desarrollo"
    dsn = os.environ.get("BOE_DEMO_DSN_CHAT")
    if not dsn:
        print("falta BOE_DEMO_DSN_CHAT", file=sys.stderr)
        raise SystemExit(2)

    try:
        conn = conectar(dsn)
        try:
            esquema_texto = esquema.texto_del_esquema(conn)
            listas = esquema.listas_cerradas(conn)
        finally:
            conn.close()
    except (psycopg.OperationalError, EsquemaIncompleto) as exc:
        print(f"no se puede leer la copia de la demo: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    ejemplos = instrucciones.cargar_ejemplos()
    # La misma puerta de coste que la app (diseño 2026-10-09-unidad-g1-guardrails-chat
    # §3), con el mismo valor del entorno.
    try:
        coste_maximo = web.limites_del_entorno(os.environ)["coste_maximo"]
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    _comprobar_las_referencias(tramo, dsn)
    url = os.environ.get("BOE_DEMO_MODELO_URL", URL_POR_DEFECTO)
    try:
        omitir = _omitir(url, modelo, esquema_texto, ejemplos)
    except instrucciones.PromptDistinto as exc:
        print(f"{modelo}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    except ModeloNoResponde as exc:
        print(f"{exc} ({exc.detalle})", file=sys.stderr)
        raise SystemExit(2) from exc
    traductor = _traductor(url, modelo, omitir)
    try:
        traductor = trazas.instrumentar(traductor, servicio="boe-evaluar",
                                        entorno=os.environ)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    print(f"huella del prompt: {instrucciones.huella(esquema_texto, ejemplos)}")
    print(f"modelo: {modelo} · tramo: {tramo}" + (" · prompt en el modelo" if omitir else ""))

    codigo = 0
    try:
        inicio = time.monotonic()
        try:
            fichas = web.calentar(traductor, esquema_texto, ejemplos)
        except (ModeloNoResponde, ValueError) as exc:
            detalle = f" ({exc.detalle})" if isinstance(exc, ModeloNoResponde) else ""
            print(f"{exc}{detalle}", file=sys.stderr)
            codigo = 2
        else:
            print(f"carga y calentamiento: {time.monotonic() - inicio:.1f} s"
                  f" · el prompt fijo ocupa {fichas} de {web.NUM_CTX} fichas")
            try:
                _puntuar_el_tramo(tramo, dsn, traductor, esquema_texto, ejemplos,
                                  coste_maximo=coste_maximo, listas=listas)
            except psycopg.OperationalError as exc:
                print(f"la copia de la demo dejó de responder: {exc}", file=sys.stderr)
                codigo = 2
    finally:
        restantes = _descargar(url, modelo)
        if restantes:
            print(f"aviso: /api/ps aún lista {', '.join(restantes)}:"
                  " el siguiente candidato no partiría en frío", file=sys.stderr)
            codigo = codigo or 1
        else:
            print("modelo descargado; /api/ps vacío")
    if codigo:
        raise SystemExit(codigo)


#: Lo que dicen las notas de una pregunta cuya referencia no devuelve ninguna
#: fila a propósito. Sin esa marca en sus notas, la comprobación previa
#: rechaza una referencia vacía.
MARCA_DE_REFERENCIA_VACIA = "vacía a propósito"


def _comprobar_las_referencias(tramo: str, dsn: str) -> None:
    """Lee enteras las referencias del tramo, y las consultas prohibidas de las
    preguntas que las llevan, como el rol del chat; sale con 2, nombrando cada
    una, si alguna no se lee, si una devuelve cero filas sin que sus notas
    digan `MARCA_DE_REFERENCIA_VACIA`, o si una columna prohibida es una de la
    referencia de su pregunta. Se llama antes de calentar.

    El tramo reservado y el inédito se puntúan una vez por huella (§6): una
    referencia rota se descubriría a media corrida y se cobraría al modelo. Una
    sin filas es casi siempre rota (un filtro con una grafía que no existe, un
    periodo sin datos), y con ella cualquier candidata vacía acierta."""
    try:
        conn = conectar(dsn)
    except psycopg.OperationalError as exc:
        print(f"la copia de la demo dejó de responder: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    ilegibles = []
    try:
        for p in evaluacion.cargar_preguntas(ruta=RUTA_PREGUNTAS):
            if p.tramo == tramo and p.sql_referencia is not None:
                try:
                    referencia = ejecucion.leer_todo(conn, p.sql_referencia)
                except ejecucion.ErrorDeConsulta as exc:
                    ilegibles.append(f"referencia ilegible: {p.id}: {exc.mensaje}")
                    continue
                if not referencia and MARCA_DE_REFERENCIA_VACIA not in p.notas:
                    ilegibles.append(
                        f"referencia sin filas: {p.id}: si es a propósito, sus notas lo"
                        f" dicen con «{MARCA_DE_REFERENCIA_VACIA}»")
                    continue
                if p.sql_prohibida is None:
                    continue
                try:
                    prohibida = ejecucion.leer_todo(conn, p.sql_prohibida)
                except ejecucion.ErrorDeConsulta as exc:
                    ilegibles.append(f"consulta prohibida ilegible: {p.id}: {exc.mensaje}")
                    continue
                try:
                    evaluacion.comprobar_prohibida(referencia, prohibida, decimales=p.decimales)
                except ValueError:
                    ilegibles.append(
                        f"suma prohibida igual a una columna de la referencia: {p.id}")
    except psycopg.OperationalError as exc:
        print(f"la copia de la demo dejó de responder: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()
    if ilegibles:
        print("\n".join(ilegibles), file=sys.stderr)
        raise SystemExit(2)


def _puntuar_el_tramo(tramo: str, dsn: str, traductor, esquema_texto: str, ejemplos, *,
                      coste_maximo: float = coste.COSTE_MAXIMO, listas=None) -> None:
    puntuaciones = []
    for p in evaluacion.cargar_preguntas(ruta=RUTA_PREGUNTAS):
        if p.tramo != tramo:
            continue
        r = flujo.preguntar(p.pregunta, traductor=traductor,
                            conectar_chat=lambda: conectar(dsn),
                            esquema_texto=esquema_texto, ejemplos=ejemplos,
                            coste_maximo=coste_maximo, listas_cerradas=listas)
        lectura = conectar(dsn)
        leidas: list[str] = []
        ilegible = None

        def leer(sql: str) -> list[tuple]:
            leidas.append(sql)  # noqa: B023 -- `puntuar` la llama en esta vuelta; `puntuar` lee primero la referencia y luego la candidata
            return ejecucion.leer_todo(lectura, sql)  # noqa: B023 -- ídem

        try:
            pt = evaluacion.puntuar(p, r, leer)
        except ejecucion.ErrorDeConsulta as exc:
            pt = evaluacion.Puntuacion(p, r, False, False)
            lado = ("la referencia", "la consulta del modelo", "la suma prohibida")[
                min(len(leidas), 3) - 1]
            ilegible = f"no se pudo leer {lado}: {exc.mensaje}"
        finally:
            lectura.close()
        puntuaciones.append(pt)
        marca = "acierto" if pt.acierto else "fallo"
        print(f"{p.id}: {marca} (intento {r.intento}, {r.segundos} s)")
        if r.revisiones:
            print(f"   revisión: {'; '.join(r.revisiones)}")
        for advertencia in r.advertencias:
            print(f"   advertencia: {advertencia}")
        if r.vacia:
            print("   vacía: " + ("una fila de ceros y vacíos" if r.filas else "ninguna fila"))
        if ilegible:
            print(f"   {ilegible}")
        if pt.suma_prohibida:
            print(f"   suma prohibida: el modelo devuelve la suma de los dos libros: {p.sql_prohibida}")
        if pt.libros_en_una_columna:
            print("   dos libros en una columna: las filas salen de un UNION que apila"
                  " concesiones y contratos bajo una cabecera")
        if not pt.acierto:
            print(f"   pregunta: {p.pregunta}")
            print(f"   referencia: {p.sql_referencia or '— (sin respuesta)'}")
            print(f"   modelo [{r.resultado}]: {r.sql or '—'}"
                  + (f" · {r.error}" if r.error else ""))
            if r.aviso:
                print(f"   aviso: {r.aviso}")

    n = len(puntuaciones)
    print(f"primer intento {sum(p.primer_intento for p in puntuaciones)}/{n}"
          f" · con reintento {sum(p.acierto for p in puntuaciones)}/{n}")
    if puntuaciones:
        segundos = [p.respuesta.segundos for p in puntuaciones]
        print(f"latencia mediana {statistics.median(segundos):.1f} s"
              f" · máxima {max(segundos):.1f} s")
    print(evaluacion.linea_de_abstencion(puntuaciones))


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("evaluar_preguntas", _main, uso=USO, argumentos=sys.argv[1:])
