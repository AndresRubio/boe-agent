"""Una pregunta de principio a fin (diseño de la demo §5.1): el prompt, como
mucho dos llamadas al modelo, la comprobación previa, la ejecución, los
libros leídos y su cobertura, todo dentro de un presupuesto de tiempo.

Cada intento abre su propia conexión como el rol del chat y la cierra antes
de volver al modelo: ninguna transacción queda abierta mientras el modelo
piensa (§5.1, 5).

Invariantes (los avisos de `vacia`, `advertencias` y `MENSAJE_REINTENTO_FALLIDO`:
diseño 2026-10-25-unidad-chat-vacias-y-fallos §2):
- Como mucho dos llamadas al modelo, y el reintento es uno para todo: tras
  una salida que no es el JSON pedido, tras un error de Postgres, tras el
  `statement_timeout` o tras la puerta de coste (diseño
  2026-10-09-unidad-g1-guardrails-chat §2.1: el `EXPLAIN` corre antes del
  cursor y una consulta por encima de `coste_maximo` no corre). Una consulta
  que la comprobación previa rechaza no se reintenta: se enseña con la regla
  que la paró.
- La revisión del SQL (`revision`) va tras la comprobación previa y antes de
  abrir la conexión. Su reescritura vale en los dos intentos; lo que devuelve
  al modelo sólo se devuelve en el primero, como un reintento más
  (`revisada`), y en el segundo corre tal cual. `revisiones` dice qué saltó y
  en qué intento.
- Un solo `EXPLAIN` por intento: el plan de la puerta es el que `libros` usa.
- El modelo sólo ve lo que él mismo escribió y el texto del error de Postgres
  (acotado en `instrucciones.reintento`); nunca una fila.
- Cada llamada recibe como `timeout` lo que queda del presupuesto, y
  ninguna empieza si no queda nada; el segundo intento, además, sólo empieza
  si quedan `MINIMO_REINTENTO` segundos.
- Si el segundo intento no llega a empezar, se enseña el primero tal cual, con
  `MENSAJE_SIN_TIEMPO` como aviso. Si empieza y no da una consulta (el modelo
  no responde, declina o no devuelve el JSON pedido), también, y el aviso es
  `MENSAJE_REINTENTO_FALLIDO` con la causa. Dos salidas que no son el JSON
  pedido enseñan la segunda: no hay consulta que conservar.
- Lo que la revisión devolvió y en el segundo intento corrió tal cual sale en
  `advertencias`, para la tarjeta; el `UNION` de los dos libros no, que ya
  lleva su aviso. `revisar` recibe la pregunta y las listas cerradas
  (`listas_cerradas`, de `esquema.listas_cerradas`; sin ellas no se comprueban).
- Una respuesta sin filas, o cuyas celdas son todas nulas o cero, lleva
  `vacia`: la consulta corrió y no encontró nada, que no es un cero medido.
- Nunca se cancela una consulta en marcha desde aquí: toda cancelación se lee
  como `"tiempo"` (el `statement_timeout` del rol es el único reloj de Postgres).
- Una cobertura que pasa de `LIMITE_COBERTURA` no tira la respuesta: las filas se quedan,
  sin cobertura, y `aviso` dice el límite (`MENSAJE_COBERTURA_LENTA`).
- Una conexión perdida no se reintenta: llega como `psycopg.OperationalError`
  crudo (los dos `ROLLBACK` de `ejecucion` fallan) y acaba en `MENSAJE_BASE_CAIDA`.
- Ninguna cifra sale del modelo: `explicacion` se enseña como lo que hace la
  consulta, y las filas son las de la base.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal

import psycopg
from psycopg import errors

from boe_agent.pregunta import coste, ejecucion, guarda, instrucciones, libros, revision
from boe_agent.pregunta.traductor import ModeloNoResponde, SalidaNoValida

PRESUPUESTO = 120.0
#: Lo mínimo que tiene que quedar para empezar el segundo intento: un modelo local
#: tarda más que eso en contestar, y una llamada con menos sólo agota el plazo.
MINIMO_REINTENTO = 20.0
MENSAJE_SIN_TIEMPO = (
    "no quedó tiempo para reintentar: el presupuesto de {segundos:.0f} s se acabó"
)
MENSAJE_REINTENTO_FALLIDO = (
    "el reintento no dio una consulta ({causa}): se enseña el primer intento tal cual"
)
MENSAJE_BASE_CAIDA = "la base de la demo no responde"
MENSAJE_COBERTURA_LENTA = (
    "las filas son las de la consulta, pero la cobertura de los datos no se pudo leer"
    " dentro del límite de {limite}: no se enseñan las cifras de calidad de los datos"
)


@dataclass(frozen=True)
class Respuesta:
    pregunta: str
    resultado: str
    explicacion: str | None = None
    sql: str | None = None
    columnas: tuple[str, ...] = ()
    filas: tuple[tuple, ...] = ()
    hay_mas: bool = False
    libros: frozenset[str] = frozenset()
    cobertura: tuple[tuple, ...] = ()
    error: str | None = None
    aviso: str | None = None
    intento: int = 1
    segundos: float = 0.0
    modelo: str = ""
    revisiones: tuple[str, ...] = ()
    #: Sin filas, o todas sus celdas nulas o cero: la consulta no encontró nada.
    vacia: bool = False
    #: Lo que la revisión devolvió al modelo y en el segundo intento corrió igual.
    advertencias: tuple[str, ...] = ()


def _nada(valor) -> bool:
    """`NULL` o un cero numérico. Un booleano no: `false` es una respuesta."""
    return valor is None or (isinstance(valor, (int, float, Decimal))
                             and not isinstance(valor, bool) and valor == 0)


def _sin_hallazgo(filas) -> bool:
    """Ninguna fila, o todas sus celdas `_nada`: lo que `count` y `sum` dan cuando
    el filtro no casa con nada (9 de las 40 respuestas falladas con filas de
    `27f0f04ff1fd` eran una fila así; 4 más, ninguna fila)."""
    return all(_nada(v) for fila in filas for v in fila)


def preguntar(pregunta: str, *, traductor, conectar_chat: Callable[[], psycopg.Connection],
              esquema_texto: str, ejemplos, presupuesto: float = PRESUPUESTO,
              coste_maximo: float = coste.COSTE_MAXIMO,
              reloj: Callable[[], float] = time.monotonic,
              listas_cerradas: revision.Listas | None = None) -> Respuesta:
    """La respuesta a `pregunta`. Nunca lanza por algo que el modelo o
    Postgres hagan: cada salida es un `resultado` de `Respuesta`.

    Lee el reloj una vez al empezar, una antes de cada llamada al modelo y una
    al acabar."""
    inicio = reloj()
    mensajes = instrucciones.mensajes(esquema_texto, ejemplos, pregunta)
    base = Respuesta(pregunta, "modelo", modelo=traductor.nombre)
    ultima = base
    revisiones: tuple[str, ...] = ()
    aviso_sin_tiempo = MENSAJE_SIN_TIEMPO.format(segundos=presupuesto)

    def reintento_fallido(causa: str) -> Respuesta:
        """El primer intento, tal cual, con la causa de que el segundo no diera consulta."""
        return replace(ultima, aviso=MENSAJE_REINTENTO_FALLIDO.format(causa=causa))

    for intento in (1, 2):
        restante = presupuesto - (reloj() - inicio)
        if intento == 1 and restante <= 0:
            # Ni el primer intento tuvo tiempo: no hay SQL que enseñar.
            ultima = replace(base, resultado="modelo", error=aviso_sin_tiempo)
            break
        if intento == 2 and restante < MINIMO_REINTENTO:
            # Lo que se enseña es el primer intento, tal cual, con el aviso de por qué no
            # hubo segundo.
            ultima = replace(ultima, aviso=aviso_sin_tiempo)
            break
        try:
            t = traductor.traducir(mensajes, timeout=restante)
        except ModeloNoResponde as exc:
            if intento == 2:
                # Con un primer intento que enseñar, el fallo del modelo no lo tapa.
                ultima = reintento_fallido(f"{exc} ({exc.detalle})")
            else:
                ultima = replace(base, resultado="modelo", error=str(exc), intento=intento)
            break
        except SalidaNoValida as exc:
            if intento == 2 and ultima.sql is not None:
                ultima = reintento_fallido("la salida no es el JSON pedido")
                break
            ultima = replace(base, resultado="salida_no_valida", error=exc.crudo, intento=intento)
            mensajes = mensajes + instrucciones.reintento(exc.crudo, "no es el JSON pedido")
            continue
        if t.sql is None:
            if intento == 2 and ultima.sql is not None:
                ultima = reintento_fallido(f"el modelo declinó: {t.explicacion or 'sin explicación'}")
            else:
                ultima = replace(base, resultado="sin_sql", explicacion=t.explicacion, intento=intento)
            break
        try:
            sql = guarda.comprobar(t.sql)
        except guarda.Rechazo as exc:
            ultima = replace(base, resultado="rechazada", explicacion=t.explicacion,
                             sql=t.sql, error=exc.regla, intento=intento)
            break
        rev = revision.revisar(sql, pregunta=pregunta, listas=listas_cerradas)
        sql = rev.sql
        revisiones += tuple(f"intento {intento}: {d}" for d in rev.disparadas)
        if rev.problemas and intento == 1:
            pista = revision.pista(rev)
            ultima = replace(base, resultado="revisada", explicacion=t.explicacion, sql=sql,
                             error=pista, intento=intento)
            mensajes = mensajes + instrucciones.reintento(t.crudo, pista)
            continue
        # En el segundo intento lo revisado corre tal cual, y la tarjeta lo dice.
        advertencias = revision.advertencias(rev)
        conn = None
        try:
            conn = conectar_chat()
            # La puerta de coste: el plan antes del cursor. Un error de Postgres
            # sale ya aquí, con el mismo reintento.
            plan = ejecucion.plan(conn, sql)
            try:
                coste.revisar(plan, coste_maximo)
            except coste.DemasiadoCara as exc:
                ultima = replace(base, resultado="cara", explicacion=t.explicacion, sql=sql,
                                 error=str(exc), intento=intento)
                mensajes = mensajes + instrucciones.reintento(
                    t.crudo, f"{exc}; escribe una más barata")
                continue
            except coste.PlanIlegible as exc:
                # No es cosa del modelo: otra llamada no lo arreglaría.
                ultima = replace(base, resultado="error", explicacion=t.explicacion, sql=sql,
                                 error=str(exc), intento=intento)
                break
            r = ejecucion.ejecutar(conn, sql)
            # El plan ya está leído: `libros` no vuelve a Postgres por él.
            leidos = libros.libros_leidos(r.columnas, r.filas, sql, lambda: plan)  # noqa: B023 -- se llama aquí mismo
            cobertura: tuple[tuple, ...] = ()
            aviso = None
            try:
                cobertura = ejecucion.cobertura_de(conn, leidos) if leidos else ()
            except errors.QueryCanceled:
                # `QueryCanceled` es un `OperationalError`: sin este `except` la cobertura
                # lenta se leería como base caída y tiraría las filas, que están bien.
                aviso = MENSAJE_COBERTURA_LENTA.format(limite=ejecucion.LIMITE_COBERTURA)
            ultima = replace(base, resultado="filas", explicacion=t.explicacion, sql=sql,
                             columnas=r.columnas, filas=r.filas, hay_mas=r.hay_mas,
                             libros=leidos, cobertura=cobertura, aviso=aviso, intento=intento,
                             vacia=_sin_hallazgo(r.filas), advertencias=advertencias)
            break
        except ejecucion.ErrorDeConsulta as exc:
            es_tiempo = exc.tipo == "tiempo"
            ultima = replace(base, resultado="tiempo" if es_tiempo else "error",
                             explicacion=t.explicacion, sql=sql, error=exc.mensaje,
                             intento=intento)
            pista = f"{exc.mensaje}; escribe una más barata" if es_tiempo else exc.mensaje
            mensajes = mensajes + instrucciones.reintento(t.crudo, pista)
        except psycopg.OperationalError:
            # La base no está: otra llamada al modelo no la arreglaría.
            ultima = replace(base, resultado="error", explicacion=t.explicacion, sql=sql,
                             error=MENSAJE_BASE_CAIDA, intento=intento)
            break
        except psycopg.Error as exc:
            # Lo que queda fuera de `ejecucion` (la cobertura con la vista quitada o
            # sin permiso mientras la app corre): sólo la clase, como en las páginas.
            ultima = replace(base, resultado="error", explicacion=t.explicacion, sql=sql,
                             error=type(exc).__name__, intento=intento)
            break
        finally:
            if conn is not None:
                conn.close()
    return replace(ultima, revisiones=revisiones, segundos=round(reloj() - inicio, 2))


def linea_de_registro(r: Respuesta) -> str:
    """Una línea JSON con lo que pasó (§9). Sin filas: su número. La web la tapa y
    la emite como el evento `chat.pregunta` (diseño 2026-10-20-registro)."""
    return json.dumps({
        "pregunta": r.pregunta, "sql": r.sql, "resultado": r.resultado,
        "filas": len(r.filas), "vacia": r.vacia, "segundos": r.segundos, "modelo": r.modelo,
        "intento": r.intento,
    }, ensure_ascii=False)
