"""La cola de trabajo de la decisión 21: `cola_de_trabajo (fuente, ventana)`.

Capa `db/`. La costura entre un rango de días y quien los procesa: `encolar`
pone días, `reclamar` se lleva los que tocan, y cada uno acaba en `completar`
o en `fallar`, que reintenta con espera creciente y, al agotar
`MAXIMO_INTENTOS`, lo deja en `dead_letter` -- **a la vista, nunca
descartado en silencio**. `devolver` lo deja `pendiente` sin gastar un intento,
para el día que no se terminó por algo que no es del día. `sin_cerrar` lee lo
que no está `hecho`. `reparto` cuenta cómo está un calendario y `extremos`
dice entre qué días vive la cola de una fuente.

**Este módulo no sabe nada de páginas ni de fuentes.** Qué es "procesar un
día" lo decide el conductor (`comandos/cola.py`, que pasa cada ventana por
el barrido de su fuente); aquí sólo están el cerrojo y el contador.

Invariantes:
- Una fila no se borra nunca. `dead_letter` sólo se abandona por
  `encolar(..., reabrir=True)`, explícito; `hecho` sólo vuelve a `pendiente`
  por `encolar(..., rebarrer=True)`, explícito.
- Sólo quien tiene el reclamo cambia el estado: `completar`, `fallar` y
  `devolver` sobre una fila que no está `en_curso` lanzan `TransicionInvalida`.
- Un arrendamiento caducado se puede volver a reclamar y **no cuenta como
  intento**: sólo un fallo observado sube `intentos` (DO1-9).
- Todo instante sale de un único reloj: el `ahora` que pasa quien llama o, si
  no pasa ninguno, `now()` de Postgres -- nunca el reloj de Python, que no es
  el mismo que escribió `disponible_en` ni `reclamada_en`.
- Transacción: `encolar`, `reparto`, `sin_cerrar` y `extremos`, del llamante;
  `reclamar`, `completar`, `fallar` y `devolver` confirman la suya (y con ella
  lo que el llamante tuviera pendiente en la conexión), y la deshacen si lanzan.
  El `except BaseException` de las cuatro es deliberado: un Ctrl-C a mitad
  del `UPDATE` también tiene que deshacer, y relanzan siempre.

Spec: `docs/superpowers/specs/2026-09-23-unidad-o1-cola-design.md` (§2.2,
§2.3) y `docs/superpowers/specs/ingestion/09-orquestacion.md` (decisión 21).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import psycopg
from psycopg import sql

from boe_agent.dominio.errores import ErrorIngesta

#: Pública: el modo de sólo lectura de `comandos/cola.py` comprueba que la
#: tabla existe sin crearla, y para eso hay que nombrarla desde fuera.
TABLA = "cola_de_trabajo"

#: El conjunto cerrado de `estado`, el mismo que exige el CHECK
#: `cola_de_trabajo_estado_en_el_conjunto_cerrado` de `0021` (DO1-4), en el
#: orden en que `reparto` los devuelve.
ESTADO_PENDIENTE = "pendiente"
ESTADO_EN_CURSO = "en_curso"
ESTADO_HECHO = "hecho"
ESTADO_FALLIDO = "fallido"
ESTADO_DEAD_LETTER = "dead_letter"

ESTADOS = (
    ESTADO_PENDIENTE,
    ESTADO_EN_CURSO,
    ESTADO_HECHO,
    ESTADO_FALLIDO,
    ESTADO_DEAD_LETTER,
)

#: La sexta casilla de `reparto`: una ventana del calendario sin fila en la
#: cola. No es un estado de la tabla -- ninguna fila lo lleva --, y por eso
#: no está en `ESTADOS`.
SIN_ENCOLAR = "sin_encolar"

#: El fallo número `MAXIMO_INTENTOS` deja la fila en `dead_letter`. Con
#: `ESPERA_BASE` son cuatro reintentos a 5, 10, 20 y 40 minutos: 75 minutos
#: de margen para una caída de la fuente antes de rendirse (DO1-7).
MAXIMO_INTENTOS = 5

#: La espera tras el primer fallo; el `k`-ésimo espera
#: `ESPERA_BASE * 2 ** (k - 1)`.
ESPERA_BASE = timedelta(minutes=5)

#: Cuánto vale un reclamo antes de que otro proceso lo pueda tomar. Cuatro
#: veces el mega-día medido (~41 min, `ingestion/04-sync.md`), para que un
#: 2025-11-03 vivo no se lo lleve un segundo proceso a mitad de paginación.
ARRENDAMIENTO = timedelta(hours=3)


@dataclass(frozen=True)
class Trabajo:
    """Un día reclamado: lo que `reclamar` entrega y `completar`/`fallar`
    reciben. `intentos` son los fallos observados antes de este reclamo."""

    fuente: str
    ventana: str
    intentos: int


class TransicionInvalida(ErrorIngesta):
    """`completar`, `fallar` o `devolver` sobre una fila que no está `en_curso`, o
    que no existe.

    Por qué: el estado de una fila sólo lo cambia quien la tiene reclamada.
    Completar un `pendiente` saltaría el día sin haberlo hecho, y fallar un
    `hecho` o un `dead_letter` reabriría por la puerta de atrás lo que sólo
    `encolar(..., rebarrer=True)` o `encolar(..., reabrir=True)` pueden
    reabrir."""


def _exigir_transaccion_explicita(conn: psycopg.Connection, funcion: str) -> None:
    if conn.autocommit:
        raise ValueError(
            f"{funcion} necesita una conexión con autocommit=False: el "
            "reclamo y su UPDATE tienen que compartir una transacción, y con "
            "autocommit=True no hay ninguna que controlar"
        )


def _exigir_zona(ahora: datetime | None) -> None:
    if ahora is not None and ahora.tzinfo is None:
        raise ValueError(
            f"ahora={ahora!r} no lleva zona horaria: contra un timestamptz se "
            "leería en la zona de la sesión, y el reloj dejaría de ser uno"
        )


#: `ahora` en SQL: el del llamante o, si no hay, el de Postgres.
_AHORA = sql.SQL("COALESCE(%(ahora)s::timestamptz, now())")

#: Cuándo una fila se puede reclamar: un `pendiente` o un `fallido` cuyo
#: `disponible_en` ya pasó, o un `en_curso` cuyo arrendamiento caducó (su
#: dueño desapareció). Una sola copia, que leen `reclamar`, para elegir, y
#: `sin_cerrar`, para decir de cada fila si espera a alguien o a nadie.
_RECLAMABLE = sql.SQL(
    "((estado IN ('pendiente', 'fallido') AND disponible_en <= {ahora}) "
    "OR (estado = 'en_curso' "
    "AND reclamada_en < {ahora} - %(arrendamiento)s::interval))"
).format(ahora=_AHORA)

#: La ventana opcional de `reclamar`: con `desde` y `hasta` en NULL, la
#: fuente entera. Las ventanas son días ISO, que ordenan como cadenas igual
#: que como fechas.
_EN_LA_VENTANA = sql.SQL(
    "(%(desde)s::text IS NULL OR ventana BETWEEN %(desde)s AND %(hasta)s)"
)


def encolar(
    conn: psycopg.Connection,
    *,
    fuente: str,
    ventanas: Sequence[str],
    reabrir: bool = False,
    rebarrer: bool = False,
    ahora: datetime | None = None,
) -> dict[str, int]:
    """Pone en la cola cada una de `ventanas` que no tenga ya fila, como
    `pendiente` y disponible desde `ahora`.

    Una ventana ya encolada no se toca, esté en el estado que esté (`ON
    CONFLICT DO NOTHING`): encolar un `hecho` lo deja `hecho`. Con
    `reabrir=True`, además, las que estén en `dead_letter` vuelven a
    `pendiente` con `intentos = 0`, sin `ultimo_error` y disponibles desde
    `ahora`. Con `rebarrer=True`, lo mismo les pasa a las que estén `hecho`.
    Las dos banderas son independientes, y ninguna toca un `pendiente`, un
    `en_curso` ni un `fallido`.

    Devuelve `{nuevas, ya_encoladas, reabiertas, rearmadas}` sobre las
    ventanas distintas de la lista, con las cuatro claves siempre: `nuevas +
    ya_encoladas` es cuántas hay, y las `reabiertas` y las `rearmadas` están
    entre las `ya_encoladas`.

    `ValueError` si `conn.autocommit` es True o `ahora` no lleva zona. Una
    `fuente` fuera de `{'bdns', 'boe'}` o una ventana que no es ISO sube cruda
    desde su CHECK: es un fallo de quien llama, no de la fuente.

    Transacción: del llamante, también cuando se lanza. No sale a la red.

    Por qué `reabrir` es la única salida de `dead_letter`: un día que agotó
    sus intentos tiene un problema que reintentar solo no arregla, y volver a
    procesarlo es una decisión de una persona, que se escribe en la llamada.
    Por qué `rebarrer` re-arma la misma fila: la clave es `(fuente,
    ventana)` y `fuente` es un conjunto cerrado de dos, así que un día no
    tiene otra fila donde volver a encolarse, y sin esto un `hecho` no se
    vuelve a reclamar nunca mientras la fuente sigue moviéndose detrás de él
    (altas tardías, retiradas). No reescribe nada de lo que el día valió: eso
    lo dicen los libros (`conteos_dia`, `observaciones_boe`), a los que el
    re-barrido añade y nunca quita. Por qué `intentos` vuelve a 0: un
    re-barrido es un ciclo nuevo y el presupuesto de `MAXIMO_INTENTOS` es
    suyo entero; lo que costó el anterior también está en los libros."""
    _exigir_transaccion_explicita(conn, "encolar")
    _exigir_zona(ahora)
    distintas = list(dict.fromkeys(ventanas))
    if not distintas:
        return {"nuevas": 0, "ya_encoladas": 0, "reabiertas": 0, "rearmadas": 0}

    parametros = {"fuente": fuente, "ventanas": distintas, "ahora": ahora}
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {t} (fuente, ventana, estado, disponible_en, actualizado_en) "
                "SELECT %(fuente)s, v, 'pendiente', {ahora}, {ahora} "
                "FROM unnest(%(ventanas)s::text[]) AS v "
                "ON CONFLICT (fuente, ventana) DO NOTHING "
                "RETURNING ventana"
            ).format(t=sql.Identifier(TABLA), ahora=_AHORA),
            parametros,
        )
        nuevas = len(cur.fetchall())

        reabiertas = 0
        if reabrir:
            cur.execute(
                sql.SQL(
                    "UPDATE {t} SET estado = 'pendiente', intentos = 0, "
                    "ultimo_error = NULL, disponible_en = {ahora}, "
                    "actualizado_en = {ahora} "
                    "WHERE fuente = %(fuente)s AND ventana = ANY(%(ventanas)s) "
                    "AND estado = 'dead_letter' "
                    "RETURNING ventana"
                ).format(t=sql.Identifier(TABLA), ahora=_AHORA),
                parametros,
            )
            reabiertas = len(cur.fetchall())

        rearmadas = 0
        if rebarrer:
            cur.execute(
                sql.SQL(
                    "UPDATE {t} SET estado = 'pendiente', intentos = 0, "
                    "ultimo_error = NULL, disponible_en = {ahora}, "
                    "actualizado_en = {ahora} "
                    "WHERE fuente = %(fuente)s AND ventana = ANY(%(ventanas)s) "
                    "AND estado = 'hecho' "
                    "RETURNING ventana"
                ).format(t=sql.Identifier(TABLA), ahora=_AHORA),
                parametros,
            )
            rearmadas = len(cur.fetchall())

    return {
        "nuevas": nuevas,
        "ya_encoladas": len(distintas) - nuevas,
        "reabiertas": reabiertas,
        "rearmadas": rearmadas,
    }


def reclamar(
    conn: psycopg.Connection,
    *,
    fuente: str,
    n: int = 1,
    ahora: datetime | None = None,
    desde: str | None = None,
    hasta: str | None = None,
) -> list[Trabajo]:
    """Se lleva hasta `n` días de `fuente`, por orden de ventana, y los deja
    `en_curso` con `reclamada_en = ahora`. Con `desde` y `hasta` (días ISO,
    los dos extremos incluidos) sólo se lleva días de dentro.

    Reclamable es lo que dice `_RECLAMABLE`. Retomar uno caducado **no** sube
    `intentos`. Una lista vacía es "no hay nada que hacer ahora", no un error.

    `ValueError` si `conn.autocommit` es True, `n < 1`, `ahora` no lleva zona,
    sólo llega uno de `desde` y `hasta`, o la ventana va al revés.

    Transacción: la suya, confirmada antes de volver (y con ella lo que el
    llamante tuviera pendiente); si lanza, deshecha. No sale a la red.

    Por qué `FOR UPDATE SKIP LOCKED`: dos procesos que reclaman a la vez se
    llevan filas disjuntas y ninguno espera al otro -- sin `SKIP LOCKED` el
    segundo se queda bloqueado en la primera fila del primero hasta que éste
    confirma, y después la encuentra ya `en_curso`. Por qué confirma aquí: el
    reclamo tiene que verse desde otro proceso antes de que empiece el
    trabajo del día, que puede durar 40 minutos. Por qué la ventana: el
    re-barrido del domingo devuelve días viejos a la cola, y sin ventana la
    corrida diaria siguiente se los llevaría por delante de ayer (diseño T1
    §2.3)."""
    _exigir_transaccion_explicita(conn, "reclamar")
    _exigir_zona(ahora)
    if n < 1:
        raise ValueError(f"reclamar necesita n >= 1, no {n!r}")
    if (desde is None) != (hasta is None):
        raise ValueError(
            f"reclamar necesita la ventana entera o ninguna: desde={desde!r}, "
            f"hasta={hasta!r}"
        )
    if desde is not None and hasta is not None and hasta < desde:
        raise ValueError(
            f"la ventana va al revés: desde={desde} es posterior a hasta={hasta}; "
            "no se llevaría nada y parecería que no hay nada que hacer"
        )

    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "WITH elegidas AS ("
                    "  SELECT fuente, ventana FROM {t} "
                    "  WHERE fuente = %(fuente)s AND {en_la_ventana} AND {reclamable} "
                    "  ORDER BY ventana "
                    "  LIMIT %(n)s "
                    "  FOR UPDATE SKIP LOCKED"
                    ") "
                    "UPDATE {t} AS c SET estado = 'en_curso', "
                    "reclamada_en = {ahora}, actualizado_en = {ahora} "
                    "FROM elegidas AS e "
                    "WHERE c.fuente = e.fuente AND c.ventana = e.ventana "
                    "RETURNING c.fuente, c.ventana, c.intentos"
                ).format(
                    t=sql.Identifier(TABLA),
                    ahora=_AHORA,
                    reclamable=_RECLAMABLE,
                    en_la_ventana=_EN_LA_VENTANA,
                ),
                {
                    "fuente": fuente,
                    "ahora": ahora,
                    "arrendamiento": ARRENDAMIENTO,
                    "n": n,
                    "desde": desde,
                    "hasta": hasta,
                },
            )
            filas = cur.fetchall()
        conn.commit()
    except BaseException:
        conn.rollback()
        raise

    # `RETURNING` no promete orden: se reordena aquí.
    return [Trabajo(*fila) for fila in sorted(filas, key=lambda fila: fila[1])]


def _bloquear_en_curso(
    cur: psycopg.Cursor, trabajo: Trabajo, operacion: str
) -> int:
    """Bloquea la fila de `trabajo` y devuelve sus `intentos`; lanza
    `TransicionInvalida` si no existe o no está `en_curso`."""
    cur.execute(
        sql.SQL(
            "SELECT estado, intentos FROM {t} "
            "WHERE fuente = %s AND ventana = %s FOR UPDATE"
        ).format(t=sql.Identifier(TABLA)),
        (trabajo.fuente, trabajo.ventana),
    )
    fila = cur.fetchone()
    if fila is None:
        raise TransicionInvalida(
            f"{operacion} {trabajo.fuente} {trabajo.ventana}: la ventana no "
            "está en la cola"
        )
    estado, intentos = fila
    if estado != ESTADO_EN_CURSO:
        raise TransicionInvalida(
            f"{operacion} {trabajo.fuente} {trabajo.ventana}: la fila está "
            f"{estado!r}, no {ESTADO_EN_CURSO!r}; sólo quien la reclamó puede "
            "cerrarla"
        )
    return intentos


def completar(conn: psycopg.Connection, trabajo: Trabajo) -> None:
    """Cierra `trabajo` como `hecho`: suelta el reclamo y borra `ultimo_error`.
    `intentos` se queda como estaba, como constancia de lo que costó.

    Lanza `TransicionInvalida` si la fila no existe o no está `en_curso`.
    `ValueError` si `conn.autocommit` es True.

    Transacción: la suya, confirmada antes de volver; si lanza, deshecha y la
    fila intacta. No sale a la red.

    Por qué no mira `trabajo.intentos` ni la hora del reclamo: la fila no
    guarda quién la reclamó, así que un proceso cuyo arrendamiento caducó y
    fue retomado por otro todavía puede cerrarla. Es el mismo día y el
    trabajo está hecho; el aviso está en `ARRENDAMIENTO`, que es largo."""
    _exigir_transaccion_explicita(conn, "completar")
    try:
        with conn.cursor() as cur:
            _bloquear_en_curso(cur, trabajo, "completar")
            cur.execute(
                sql.SQL(
                    "UPDATE {t} SET estado = 'hecho', reclamada_en = NULL, "
                    "ultimo_error = NULL, actualizado_en = now() "
                    "WHERE fuente = %s AND ventana = %s"
                ).format(t=sql.Identifier(TABLA)),
                (trabajo.fuente, trabajo.ventana),
            )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def fallar(
    conn: psycopg.Connection,
    trabajo: Trabajo,
    *,
    error: str,
    ahora: datetime | None = None,
) -> str:
    """Anota un fallo de `trabajo`: `intentos += 1` y `ultimo_error = error`.
    Si con éste llega a `MAXIMO_INTENTOS`, la fila pasa a `dead_letter`; si
    no, a `fallido` con `disponible_en = ahora + ESPERA_BASE * 2 ** (intentos
    - 1)`. En los dos casos se suelta el reclamo. Devuelve el estado nuevo.

    Lanza `TransicionInvalida` si la fila no existe o no está `en_curso`.
    `ValueError` si `conn.autocommit` es True o `ahora` no lleva zona. Un
    `error` vacío sube crudo desde `cola_de_trabajo_error_no_vacio`.

    Transacción: la suya, confirmada antes de volver; si lanza, deshecha y la
    fila intacta. No sale a la red.

    Por qué `dead_letter` y no borrar: un día que no se consigue es un hecho
    sobre la cobertura, y `v_cobertura` lo cuenta desde esta fila (`dias en
    dead_letter`). Borrarlo haría que el rango pareciera más corto, no más
    sano. Por qué la espera crece: una fuente caída o un corte de transporte
    no se arreglan reintentando al segundo, y cada reintento es una petición a
    un servicio público."""
    _exigir_transaccion_explicita(conn, "fallar")
    _exigir_zona(ahora)
    try:
        with conn.cursor() as cur:
            intentos = _bloquear_en_curso(cur, trabajo, "fallar") + 1
            parametros = {
                "fuente": trabajo.fuente,
                "ventana": trabajo.ventana,
                "intentos": intentos,
                "error": error,
                "ahora": ahora,
            }
            if intentos >= MAXIMO_INTENTOS:
                estado = ESTADO_DEAD_LETTER
                cur.execute(
                    sql.SQL(
                        "UPDATE {t} SET estado = 'dead_letter', "
                        "intentos = %(intentos)s, ultimo_error = %(error)s, "
                        "reclamada_en = NULL, actualizado_en = {ahora} "
                        "WHERE fuente = %(fuente)s AND ventana = %(ventana)s"
                    ).format(t=sql.Identifier(TABLA), ahora=_AHORA),
                    parametros,
                )
            else:
                estado = ESTADO_FALLIDO
                cur.execute(
                    sql.SQL(
                        "UPDATE {t} SET estado = 'fallido', "
                        "intentos = %(intentos)s, ultimo_error = %(error)s, "
                        "reclamada_en = NULL, "
                        "disponible_en = {ahora} + %(espera)s::interval, "
                        "actualizado_en = {ahora} "
                        "WHERE fuente = %(fuente)s AND ventana = %(ventana)s"
                    ).format(t=sql.Identifier(TABLA), ahora=_AHORA),
                    {**parametros, "espera": ESPERA_BASE * 2 ** (intentos - 1)},
                )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return estado


def devolver(conn: psycopg.Connection, trabajo: Trabajo) -> None:
    """Devuelve `trabajo` a `pendiente` sin gastar un intento: suelta el
    reclamo y deja `intentos`, `ultimo_error` y `disponible_en` como estaban,
    así que el día se puede reclamar en seguida.

    Lanza `TransicionInvalida` si la fila no existe o no está `en_curso`.
    `ValueError` si `conn.autocommit` es True.

    Transacción: la suya, confirmada antes de volver; si lanza, deshecha y la
    fila intacta. No sale a la red.

    Por qué existe: un cliente que se paró (un bloqueo, un tope) o una parada
    dura no dicen nada del día, y `fallar` les gastaría un intento; a la
    quinta corrida el día quedaría en `dead_letter` por algo que no es suyo
    (diseño T1 §2.2, DT1-2 y DT1-3). `pendiente` con `intentos > 0` ya era un
    estado legal: no hace falta columna ni estado nuevo."""
    _exigir_transaccion_explicita(conn, "devolver")
    try:
        with conn.cursor() as cur:
            _bloquear_en_curso(cur, trabajo, "devolver")
            cur.execute(
                sql.SQL(
                    "UPDATE {t} SET estado = 'pendiente', reclamada_en = NULL, "
                    "actualizado_en = now() "
                    "WHERE fuente = %s AND ventana = %s"
                ).format(t=sql.Identifier(TABLA)),
                (trabajo.fuente, trabajo.ventana),
            )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


@dataclass(frozen=True)
class FilaAbierta:
    """Una fila de la cola que no está `hecho`, como la lee `sin_cerrar`.
    `reclamable` dice si `reclamar` se la llevaría en el mismo instante."""

    ventana: str
    estado: str
    intentos: int
    ultimo_error: str | None
    disponible_en: datetime
    reclamable: bool


def sin_cerrar(
    conn: psycopg.Connection, *, fuente: str, ahora: datetime | None = None
) -> list[FilaAbierta]:
    """Cada fila de `fuente` que no está `hecho`, por orden de ventana, con
    si `reclamar` se la llevaría en `ahora` (o en el `now()` de Postgres).

    `ValueError` si `conn.autocommit` es True o `ahora` no lleva zona.

    Transacción: del llamante; sólo lee. No sale a la red.

    Por qué: "no había nada que reclamar" no es "no queda nada": un `fallido`
    en espera, un `en_curso` cuyo dueño murió o un `dead_letter` siguen sin
    cerrar, y quien informa de la cola tiene que poder nombrarlos (diseño T1
    §2.2 y §2.3). `reclamable` sale del mismo predicado que usa `reclamar`."""
    _exigir_transaccion_explicita(conn, "sin_cerrar")
    _exigir_zona(ahora)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT ventana, estado, intentos, ultimo_error, disponible_en, "
                "{reclamable} FROM {t} "
                "WHERE fuente = %(fuente)s AND estado <> 'hecho' "
                "ORDER BY ventana"
            ).format(t=sql.Identifier(TABLA), reclamable=_RECLAMABLE),
            {"fuente": fuente, "ahora": ahora, "arrendamiento": ARRENDAMIENTO},
        )
        return [FilaAbierta(*fila) for fila in cur.fetchall()]


def reparto(
    conn: psycopg.Connection,
    *,
    fuente: str,
    ventanas: Sequence[str],
) -> dict[str, int]:
    """Cuántas de `ventanas` hay en cada estado de la cola de `fuente`, más
    `sin_encolar` para las que no tienen fila. Las seis claves salen siempre,
    en el orden de `ESTADOS` seguido de `SIN_ENCOLAR`, y suman
    `len(ventanas)` (una ventana repetida en la lista cuenta dos veces).

    Un `en_curso` con el arrendamiento caducado sale como `en_curso`: nada lo
    caduca en segundo plano, sólo el próximo `reclamar`.

    `ValueError` si `ventanas` viene vacío o `conn.autocommit` es True.

    Transacción: del llamante; sólo lee. No sale a la red.

    Por qué el `LEFT JOIN` con el calendario a la izquierda: manda el
    calendario, no las filas -- como en `conteos.reparto_del_rango` --, así
    que un día que nadie encoló sale en `sin_encolar` en vez de no salir, y
    un rango sin cola no se lee como un rango limpio."""
    _exigir_transaccion_explicita(conn, "reparto")
    if not ventanas:
        raise ValueError(
            "reparto necesita al menos una ventana: un reparto de cero días "
            "diría que no falta nada sin haber mirado nada"
        )

    lista = list(ventanas)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT coalesce(c.estado, %s), count(*) "
                "FROM unnest(%s::text[]) AS v(ventana) "
                "LEFT JOIN {t} AS c ON c.fuente = %s AND c.ventana = v.ventana "
                "GROUP BY 1"
            ).format(t=sql.Identifier(TABLA)),
            (SIN_ENCOLAR, lista, fuente),
        )
        contados: dict[str, int] = dict(cur.fetchall())

    resultado = {clave: contados.pop(clave, 0) for clave in (*ESTADOS, SIN_ENCOLAR)}
    if contados or sum(resultado.values()) != len(lista):
        raise ValueError(
            f"el reparto no cuadra con el calendario de {len(lista)} días: "
            f"{resultado} y fuera del conjunto {contados}"
        )
    return resultado


def extremos(conn: psycopg.Connection, *, fuente: str) -> tuple[str, str] | None:
    """La ventana más antigua y la más nueva de `fuente`, `(min, max)`, sea cual
    sea el estado de cada fila, o `None` si la fuente no tiene ninguna.

    `ValueError` si `conn.autocommit` es True.

    Transacción: del llamante; sólo lee. No sale a la red.

    Por qué sin mirar el estado: el primer día nuevo de la pasada diaria es el
    siguiente al más nuevo que la cola conoce. Un día que `encolar(...,
    rebarrer=True)` re-armó ya no es `hecho`, y el más nuevo `hecho` retrocedería
    tras cada re-barrido (diseño T2 §2.4)."""
    _exigir_transaccion_explicita(conn, "extremos")
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT min(ventana), max(ventana) FROM {t} WHERE fuente = %s").format(
                t=sql.Identifier(TABLA)
            ),
            (fuente,),
        )
        fila = cur.fetchone()
    # Un agregado sin `GROUP BY` devuelve siempre una fila.
    assert fila is not None
    minima, maxima = fila
    return None if minima is None else (minima, maxima)
