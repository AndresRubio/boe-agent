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
from dataclasses import dataclass, field, replace
from decimal import Decimal

import psycopg
from psycopg import errors

from boe_agent.pregunta import coste, ejecucion, guarda, instrucciones, libros, revision
from boe_agent.pregunta.traductor import ModeloNoResponde, SalidaNoValida, Traduccion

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


@dataclass(frozen=True)
class _Intento:
    """Cómo acabó un intento: la respuesta que se enseña si no hay otro y lo que se
    añade al prompt para el segundo (vacío si reintentar no serviría)."""

    respuesta: Respuesta
    reintento: list[instrucciones.Mensaje] = field(default_factory=list)


def _reintento_fallido(primera: Respuesta, causa: str) -> _Intento:
    """El primer intento, tal cual, con la causa de que el segundo no diera consulta."""
    return _Intento(replace(primera, aviso=MENSAJE_REINTENTO_FALLIDO.format(causa=causa)))


def _traducir(traductor, mensajes, *, timeout: float, base: Respuesta,
              primera: Respuesta | None) -> Traduccion | _Intento:
    """Lo que el modelo contestó, siempre con `sql`, o cómo acabó el intento sin él."""
    con_consulta = primera if primera is not None and primera.sql is not None else None
    try:
        t = traductor.traducir(mensajes, timeout=timeout)
    except ModeloNoResponde as exc:
        if primera is not None:
            # Con un primer intento que enseñar, el fallo del modelo no lo tapa.
            return _reintento_fallido(primera, f"{exc} ({exc.detalle})")
        return _Intento(replace(base, resultado="modelo", error=str(exc)))
    except SalidaNoValida as exc:
        if con_consulta is not None:
            return _reintento_fallido(con_consulta, "la salida no es el JSON pedido")
        return _Intento(replace(base, resultado="salida_no_valida", error=exc.crudo),
                        instrucciones.reintento(exc.crudo, "no es el JSON pedido"))
    if t.sql is None:
        if con_consulta is not None:
            return _reintento_fallido(
                con_consulta, f"el modelo declinó: {t.explicacion or 'sin explicación'}")
        return _Intento(replace(base, resultado="sin_sql", explicacion=t.explicacion))
    return t


def _leer_cobertura(conn: psycopg.Connection,
                    leidos: frozenset[str]) -> tuple[tuple[tuple, ...], str | None]:
    """La cobertura de los libros leídos y el aviso de que no dio tiempo a leerla."""
    try:
        return (ejecucion.cobertura_de(conn, leidos) if leidos else ()), None
    except errors.QueryCanceled:
        # `QueryCanceled` es un `OperationalError`: sin este `except` la cobertura
        # lenta se leería como base caída y tiraría las filas, que están bien.
        return (), MENSAJE_COBERTURA_LENTA.format(limite=ejecucion.LIMITE_COBERTURA)


def _ejecutar(sql: str, *, conectar_chat: Callable[[], psycopg.Connection], coste_maximo: float,
              base: Respuesta, crudo: str, advertencias: tuple[str, ...]) -> _Intento:
    """Cómo acabó `sql`, ya revisado, en su propia conexión, que se cierra al salir.
    `base` lleva lo que toda salida enseña; `crudo`, lo que el modelo escribió."""
    conn = None
    try:
        conn = conectar_chat()
        # La puerta de coste: el plan antes del cursor. Un error de Postgres
        # sale ya aquí, con el mismo reintento.
        plan = ejecucion.plan(conn, sql)
        coste.revisar(plan, coste_maximo)
        r = ejecucion.ejecutar(conn, sql)
        # El plan ya está leído: `libros` no vuelve a Postgres por él.
        leidos = libros.libros_leidos(r.columnas, r.filas, sql, lambda: plan)
        cobertura, aviso = _leer_cobertura(conn, leidos)
        return _Intento(replace(
            base, resultado="filas", columnas=r.columnas, filas=r.filas, hay_mas=r.hay_mas,
            libros=leidos, cobertura=cobertura, aviso=aviso, vacia=_sin_hallazgo(r.filas),
            advertencias=advertencias))
    except coste.DemasiadoCara as exc:
        return _Intento(replace(base, resultado="cara", error=str(exc)),
                        instrucciones.reintento(crudo, f"{exc}; escribe una más barata"))
    except coste.PlanIlegible as exc:
        # No es cosa del modelo: otra llamada no lo arreglaría.
        return _Intento(replace(base, resultado="error", error=str(exc)))
    except ejecucion.ErrorDeConsulta as exc:
        es_tiempo = exc.tipo == "tiempo"
        pista = f"{exc.mensaje}; escribe una más barata" if es_tiempo else exc.mensaje
        return _Intento(replace(base, resultado="tiempo" if es_tiempo else "error",
                                error=exc.mensaje),
                        instrucciones.reintento(crudo, pista))
    except psycopg.OperationalError:
        # La base no está: otra llamada al modelo no la arreglaría.
        return _Intento(replace(base, resultado="error", error=MENSAJE_BASE_CAIDA))
    except psycopg.Error as exc:
        # Lo que queda fuera de `ejecucion` (la cobertura con la vista quitada o
        # sin permiso mientras la app corre): sólo la clase, como en las páginas.
        return _Intento(replace(base, resultado="error", error=type(exc).__name__))
    finally:
        if conn is not None:
            conn.close()


def _intentar(mensajes, *, timeout: float, base: Respuesta, primera: Respuesta | None, traductor,
              conectar_chat: Callable[[], psycopg.Connection], coste_maximo: float,
              listas_cerradas: revision.Listas | None) -> _Intento:
    """Un intento entero: el modelo, la comprobación previa, la revisión y la base.
    `base` trae el número de intento y las revisiones de los anteriores; `primera`,
    la respuesta del primero si éste es el segundo."""
    t = _traducir(traductor, mensajes, timeout=timeout, base=base, primera=primera)
    if isinstance(t, _Intento):
        return t
    assert t.sql is not None  # sin `sql`, `_traducir` devuelve un `_Intento`
    base = replace(base, explicacion=t.explicacion, sql=t.sql)
    try:
        sql = guarda.comprobar(t.sql)
    except guarda.Rechazo as exc:
        return _Intento(replace(base, resultado="rechazada", error=exc.regla))
    rev = revision.revisar(sql, pregunta=base.pregunta, listas=listas_cerradas)
    base = replace(base, sql=rev.sql, revisiones=base.revisiones + tuple(
        f"intento {base.intento}: {d}" for d in rev.disparadas))
    if rev.problemas and primera is None:
        pista = revision.pista(rev)
        return _Intento(replace(base, resultado="revisada", error=pista),
                        instrucciones.reintento(t.crudo, pista))
    # En el segundo intento lo revisado corre tal cual, y la tarjeta lo dice.
    return _ejecutar(rev.sql, conectar_chat=conectar_chat, coste_maximo=coste_maximo, base=base,
                     crudo=t.crudo, advertencias=revision.advertencias(rev))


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
    aviso_sin_tiempo = MENSAJE_SIN_TIEMPO.format(segundos=presupuesto)
    for intento in (1, 2):
        restante = presupuesto - (reloj() - inicio)
        if intento == 1 and restante <= 0:
            # Ni el primer intento tuvo tiempo: no hay SQL que enseñar.
            ultima = replace(base, error=aviso_sin_tiempo)
            break
        if intento == 2 and restante < MINIMO_REINTENTO:
            # Lo que se enseña es el primer intento, tal cual, con el aviso de por qué no
            # hubo segundo.
            ultima = replace(ultima, aviso=aviso_sin_tiempo)
            break
        hecho = _intentar(
            mensajes, timeout=restante,
            base=replace(base, intento=intento, revisiones=ultima.revisiones),
            primera=ultima if intento == 2 else None,
            traductor=traductor, conectar_chat=conectar_chat, coste_maximo=coste_maximo,
            listas_cerradas=listas_cerradas)
        ultima = hecho.respuesta
        if not hecho.reintento:
            break
        mensajes = mensajes + hecho.reintento
    return replace(ultima, segundos=round(reloj() - inicio, 2))


def linea_de_registro(r: Respuesta) -> str:
    """Una línea JSON con lo que pasó (§9). Sin filas: su número. La web la tapa y
    la emite como el evento `chat.pregunta` (diseño 2026-10-20-registro)."""
    return json.dumps({
        "pregunta": r.pregunta, "sql": r.sql, "resultado": r.resultado,
        "filas": len(r.filas), "vacia": r.vacia, "segundos": r.segundos, "modelo": r.modelo,
        "intento": r.intento,
    }, ensure_ascii=False)
