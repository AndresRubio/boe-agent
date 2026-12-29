"""La cuarentena de BDNS: los registros de L0 que no se pudieron normalizar o
que `concesion` no admite, con su motivo.

Invariantes:
- Una fila guarda las coordenadas de L0 del registro, nunca una copia.
- Una fila por grano (observación, posición y parser): un replay no escribe
  nada, y una fila resuelta que vuelve a romperse se reabre.
- Ni un carácter de máscara ni un `NUL` llegan a `detalle` o `parcial`.
- Transacción: del llamante.

Spec: `docs/superpowers/specs/storage/05-versionado.md`.
"""

from datetime import datetime
from typing import Any, NamedTuple

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from boe_agent.db.concesiones_versionadas import (
    BIGINT,
    INTEGER,
    FilaIncoherente,
    exigir_transaccion,
    texto_sucio,
    traducir,
)

#: La tabla de la que este módulo es dueño.
CUARENTENA = "cuarentena"

#: Los tres desenlaces de `poner_en_cuarentena` significan que al volver hay una
#: fila pendiente para este grano: no había y se escribió, ya había y sigue
#: pendiente (cero escrituras), o había una resuelta y el mismo grano ha vuelto
#: a romperse. El tercero es un hecho del que informar.
CUARENTENA_INSERTADA = "insertada"
CUARENTENA_REPLAY = "replay"
CUARENTENA_REABIERTA = "reabierta"

#: Los tres, para que quien llama compruebe que el desenlace recibido es uno de
#: los que sabe tratar.
DESENLACES_DE_CUARENTENA = frozenset(
    {CUARENTENA_INSERTADA, CUARENTENA_REPLAY, CUARENTENA_REABIERTA}
)

#: Los de `cuarentena`: ver los límites en `concesiones_versionadas.BIGINT`.
_RANGOS_ENTEROS: dict[str, tuple[int, int]] = {
    "page_size": INTEGER,
    "pagina": INTEGER,
    "posicion": INTEGER,
    "id_origen": BIGINT,
}


class FilaCuarentena(NamedTuple):
    """Una fila de `cuarentena` entera, con nombre y no por posición.

    Es la única fuente de verdad del orden de columnas de las consultas de
    cuarentena de este módulo: el `SELECT` se arma con
    `FilaCuarentena._fields`, uno a uno con `sql.Identifier`, y una cadena
    escrita a mano podría desincronizarse del `NamedTuple` que la interpreta.

    Lleva las seis coordenadas de L0 porque `cuarentena` guarda una referencia
    y nunca una copia, y esa decisión sólo se sostiene si las coordenadas
    resuelven a una única fila de `l0_paginas`."""

    id: int
    fuente: str
    endpoint: str
    ventana: str
    page_size: int
    pagina: int
    fetched_at: datetime
    posicion: int
    id_origen: int | None
    invariante: str
    detalle: str
    parcial: dict | None
    parser_version: str
    detectada_en: datetime
    resuelta_en: datetime | None


def _sanear(
    detalle: str, parcial: dict | None, coordenadas: str
) -> tuple[str, dict | None]:
    """El mismo espejo, del lado de `cuarentena`: si `detalle` o `parcial`
    llevan el carácter de máscara o un `NUL`, no se persisten. Devuelve el par
    ya saneado: si alguno está sucio, `detalle` se cambia entero por uno
    redactado que remite a L0 y `parcial` pasa a `None`.

    Por qué se redacta y no se rechaza: spec, «Sanitising a quarantine row»."""
    if not texto_sucio(detalle) and not texto_sucio(parcial):
        return detalle, parcial
    return (
        "detalle redactado: el texto de diagnóstico contenía el carácter "
        "con el que BDNS enmascara a las personas físicas, o un byte NUL, y "
        "no se persiste (Global Constraint 1). El registro crudo sigue en "
        f"L0, en {coordenadas}",
        None,
    )


def poner_en_cuarentena(
    conn: psycopg.Connection,
    *,
    fuente: str,
    endpoint: str,
    ventana: str,
    page_size: int,
    pagina: int,
    fetched_at: datetime | str,
    posicion: int,
    id_origen: int | None,
    invariante: str,
    detalle: str,
    parcial: dict | None,
    parser_version: str,
) -> str:
    """Anota que un registro de L0 no se pudo normalizar. Devuelve cuál de los
    tres desenlaces ocurrió (`CUARENTENA_INSERTADA`, `CUARENTENA_REPLAY` o
    `CUARENTENA_REABIERTA`), y al volver hay siempre una fila pendiente para ese
    grano: es lo que significan los tres, y la única razón por la que quien
    llama puede contar un registro como "en cuarentena".

    Un replay no escribe nada, un parser distinto añade otra fila y una fila
    resuelta cuyo grano vuelve a romperse se reabre. `detalle` y `parcial` se
    redactan si están sucios, y la fila se escribe igual; un `id_origen` que no
    cabe en `bigint` se escribe como `NULL`. Cada caso y su razón: spec, «What
    `poner_en_cuarentena` records».

    Quien llama tiene que dar `page_size`, que `paginas_redactadas.leer_ventana`
    no devuelve. Lanza `FilaIncoherente` si `page_size`, `pagina` o `posicion`
    no caben en su columna, o si la fila incumple una restricción clasificada;
    una violación sin clasificar sube en crudo (`traducir`).

    Transacción: del llamante. `ValueError` si `conn.autocommit` es True.
    """
    exigir_transaccion(conn, "poner_en_cuarentena")
    _exigir_coordenadas_que_caben(
        ventana, page_size=page_size, pagina=pagina, posicion=posicion
    )
    coordenadas = (
        f"(ventana={ventana}, page_size={page_size}, pagina={pagina}, "
        f"fetched_at={fetched_at}, posicion={posicion})"
    )
    if id_origen is not None:
        minimo, maximo = _RANGOS_ENTEROS["id_origen"]
        if not minimo <= id_origen <= maximo:
            detalle = (
                f"{detalle} [id_origen omitido: el id del registro no cabe "
                f"en la columna (el rango va de {minimo} a {maximo}); sigue "
                f"recuperable desde L0, en {coordenadas}]"
            )
            id_origen = None
    detalle, parcial = _sanear(detalle, parcial, coordenadas)
    fila = {
        "fuente": fuente,
        "endpoint": endpoint,
        "ventana": ventana,
        "page_size": page_size,
        "pagina": pagina,
        "fetched_at": fetched_at,
        "posicion": posicion,
        "id_origen": id_origen,
        "invariante": invariante,
        "detalle": detalle,
        "parcial": None if parcial is None else Jsonb(parcial),
        "parser_version": parser_version,
    }
    try:
        with conn.cursor() as cur:
            if _sigue_pendiente(cur, fila):
                return CUARENTENA_REPLAY
            return _insertar_o_reabrir(cur, fila)
    except psycopg.errors.IntegrityError as exc:
        traducir(
            exc,
            f"la cuarentena de {ventana!r} (página {pagina}, posición "
            f"{posicion}, id_origen {id_origen!r}, invariante "
            f"{invariante!r})",
        )


def _exigir_coordenadas_que_caben(ventana: str, **coordenadas: int) -> None:
    for campo, valor in coordenadas.items():
        minimo, maximo = _RANGOS_ENTEROS[campo]
        if not minimo <= valor <= maximo:
            raise FilaIncoherente(
                f"la cuarentena de {ventana!r} trae {campo}={valor}, que no "
                f"cabe en su columna (el rango va de {minimo} a {maximo}). "
                f"Esa coordenada la produce este código a partir de una "
                f"página de L0, donde ya es un integer: es un bug nuestro"
            )


def _sigue_pendiente(cur: psycopg.Cursor, fila: dict[str, Any]) -> bool:
    """Si el grano de `fila` ya tiene una fila sin resolver. Se pregunta antes
    de insertar para que un replay no gaste una escritura ni un valor de
    secuencia. Transacción: del llamante."""
    cur.execute(
        sql.SQL(
            "SELECT 1 FROM {t} WHERE fuente = %s AND endpoint = %s "
            "AND ventana = %s AND page_size = %s AND pagina = %s "
            "AND fetched_at = %s AND posicion = %s "
            "AND parser_version = %s AND resuelta_en IS NULL"
        ).format(t=sql.Identifier(CUARENTENA)),
        tuple(
            fila[c]
            for c in ("fuente", "endpoint", "ventana", "page_size", "pagina",
                      "fetched_at", "posicion", "parser_version")
        ),
    )
    return cur.fetchone() is not None


def _insertar_o_reabrir(cur: psycopg.Cursor, fila: dict[str, Any]) -> str:
    """Escribe `fila`, o reabre la resuelta de su mismo grano, y devuelve el
    desenlace. Transacción: del llamante."""
    cur.execute(
        sql.SQL(
            "INSERT INTO {t} ({cols}) VALUES ({vals}) "
            "ON CONFLICT ON CONSTRAINT cuarentena_grano DO UPDATE SET "
            "resuelta_en = NULL, "
            "invariante = EXCLUDED.invariante, "
            "parcial = EXCLUDED.parcial, "
            "detalle = EXCLUDED.detalle || {nota} || {t}.resuelta_en || ']' "
            "WHERE {t}.resuelta_en IS NOT NULL "
            # `xmax = 0` pregunta al motor cuál de las dos ramas del upsert
            # corrió: en una fila recién INSERTADA es 0, y en una ACTUALIZADA
            # lleva el xid de esta transacción. Se pregunta en vez de deducirlo
            # de `_sigue_pendiente`, que puede haber quedado obsoleto.
            "RETURNING (xmax = 0)"
        ).format(
            t=sql.Identifier(CUARENTENA),
            cols=sql.SQL(", ").join(sql.Identifier(c) for c in fila),
            vals=sql.SQL(", ").join(sql.Placeholder() * len(fila)),
            nota=sql.Literal(
                " [reabierta: esta fila ya estaba resuelta y el mismo "
                "grano ha vuelto a romperse; resuelta_en anterior: "
            ),
        ),
        tuple(fila.values()),
    )
    devuelta = cur.fetchone()
    if devuelta is None:
        # La fila existe y está pendiente: entre `_sigue_pendiente` y esta
        # sentencia alguien la dejó así. Es un replay.
        return CUARENTENA_REPLAY
    (insertada,) = devuelta
    return CUARENTENA_INSERTADA if insertada else CUARENTENA_REABIERTA


def cuarentena_pendiente(
    conn: psycopg.Connection, *, ventana: str | None = None
) -> list[FilaCuarentena]:
    """Las filas de cuarentena sin resolver (`resuelta_en IS NULL`), en orden de
    inserción.

    `ventana=None` las devuelve todas; con una ventana, sólo las de ese día. No
    hay filtro por `invariante`: hoy nadie lo necesita y de un parámetro sin
    llamante no se puede comprobar que funcione.

    Transacción: del llamante; sólo lee y no la cierra."""
    consulta = sql.SQL("SELECT {cols} FROM {t} WHERE resuelta_en IS NULL").format(
        cols=sql.SQL(", ").join(sql.Identifier(c) for c in FilaCuarentena._fields),
        t=sql.Identifier(CUARENTENA),
    )
    parametros: tuple = ()
    if ventana is not None:
        consulta = consulta + sql.SQL(" AND ventana = %s")
        parametros = (ventana,)
    consulta = consulta + sql.SQL(" ORDER BY id")

    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return [FilaCuarentena(*fila) for fila in cur.fetchall()]


class CausaAbierta(NamedTuple):
    """Una causa de cuarentena con filas abiertas, por `(invariante, detalle)`.
    `primera_deteccion` mira todas sus filas, resueltas incluidas; `nueva` es
    que esa primera vez es posterior al `desde` que se preguntó."""

    invariante: str
    detalle: str
    abiertas: int
    primera_deteccion: datetime
    nueva: bool


def causas_abiertas(conn: psycopg.Connection, *, desde: datetime) -> list[CausaAbierta]:
    """Las filas abiertas de `cuarentena` agrupadas por `(invariante,
    detalle)`, en ese orden. `nueva` es que el par se vio por primera vez en
    `desde` o después. `desde` lleva zona.

    Transacción: del llamante.

    La primera vez cuenta entre todas las filas y no sólo las abiertas: una
    causa que se vio, se resolvió y volvió no es nueva, y un informe que la
    llamara nueva cada vez que vuelve gritaría por lo conocido (diseño
    2026-11-11-unidad-t1-endurecimiento §2.10). Se ordena en Python porque
    `ORDER BY` depende de la colación de la base."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT invariante, detalle, "
                "       count(*) FILTER (WHERE resuelta_en IS NULL), "
                "       min(detectada_en) "
                "FROM {t} GROUP BY invariante, detalle "
                "HAVING count(*) FILTER (WHERE resuelta_en IS NULL) > 0"
            ).format(t=sql.Identifier(CUARENTENA)),
        )
        filas = cur.fetchall()
    return sorted(
        CausaAbierta(invariante, detalle, abiertas, primera, primera >= desde)
        for invariante, detalle, abiertas, primera in filas
    )


def _esta_abierta(cur: psycopg.Cursor, id_cuarentena: int) -> bool:
    """Si la fila sigue sin resolver; `ValueError` si no existe. Transacción:
    del llamante."""
    cur.execute(
        sql.SQL("SELECT resuelta_en FROM {t} WHERE id = %s").format(
            t=sql.Identifier(CUARENTENA)
        ),
        (id_cuarentena,),
    )
    fila = cur.fetchone()
    if fila is None:
        raise ValueError(f"no hay ninguna fila de cuarentena con id={id_cuarentena!r}")
    (resuelta_en,) = fila
    return resuelta_en is None


def marcar_resuelta(conn: psycopg.Connection, *, id_cuarentena: int) -> None:
    """Marca una fila de cuarentena como resuelta (`resuelta_en = now()`).

    Una fila que ya estaba resuelta no se vuelve a marcar y no se emite ninguna
    escritura. Un `id` que no existe es `ValueError`, no un no-op silencioso.

    Transacción: del llamante. `ValueError` si `conn.autocommit` es True.

    Reprocesar dos veces no puede reescribir cuándo se resolvió, por el mismo
    motivo por el que el camino `sin_cambios` no mueve `ingested_at`. Y "no he
    encontrado la fila" y "ya estaba" son cosas distintas."""
    exigir_transaccion(conn, "marcar_resuelta")
    tabla = sql.Identifier(CUARENTENA)
    with conn.cursor() as cur:
        if not _esta_abierta(cur, id_cuarentena):
            return
        cur.execute(
            sql.SQL("UPDATE {t} SET resuelta_en = now() WHERE id = %s").format(t=tabla),
            (id_cuarentena,),
        )


#: Lo que `marcar_sustituida` cuelga del `detalle` de la fila que cierra. Sin
#: `*` ni `NUL`: `cuarentena_detalle_no_enmascarado` rechaza el primero y
#: Postgres no guarda el segundo en `text`, y cualquiera de los dos tiraría la
#: ventana entera al cerrar una fila.
NOTA_SUSTITUIDA = (
    " [sustituida: una proyección posterior de su ventana ha vuelto a juzgar "
    "el registro desde otra observación de L0 o con otro parser; no se admitió]"
)


def marcar_sustituida(conn: psycopg.Connection, *, id_cuarentena: int) -> None:
    """Cierra una fila de cuarentena que una proyección posterior de su ventana
    ha sustituido (`resuelta_en = now()`) y cuelga `NOTA_SUSTITUIDA` de su
    `detalle`, en una sola sentencia.

    Una fila que ya estaba resuelta no se toca y no se emite ninguna escritura.
    Un `id` que no existe es `ValueError`, igual que en `marcar_resuelta`.

    Transacción: del llamante, la de la proyección que sustituyó la fila.
    `ValueError` si `conn.autocommit` es True.

    No basta `marcar_resuelta`: "resuelta" ha significado siempre "el registro
    está en `concesion`", y una fila sustituida no lo está. Su registro tiene ya
    otro juicio vivo (otra fila con el grano de hoy, o una versión escrita desde
    otra observación), o ha desaparecido de la fuente. La nota lo dice en la
    fila misma, como ya lo dice una fila reabierta, sin cambiar el esquema de
    `cuarentena` (diseño 2026-10-15-revision-correcciones §3). Se cierra porque, abierta, el registro se contaba una vez por
    fila en `v_cobertura` y en la retención de la conciliación."""
    exigir_transaccion(conn, "marcar_sustituida")
    tabla = sql.Identifier(CUARENTENA)
    with conn.cursor() as cur:
        if not _esta_abierta(cur, id_cuarentena):
            return
        cur.execute(
            sql.SQL(
                "UPDATE {t} SET resuelta_en = now(), detalle = detalle || %s "
                "WHERE id = %s AND resuelta_en IS NULL"
            ).format(t=tabla),
            (NOTA_SUSTITUIDA, id_cuarentena),
        )
