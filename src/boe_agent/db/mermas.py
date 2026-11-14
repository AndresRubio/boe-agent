"""Las dos tablas de la merma de un día de BDNS, de `0044`: `recorte_proyectado`,
su ancla, y `merma_aceptada`, lo que una persona acepta.

Capa `db/`. `recorte_proyectado` guarda el recorte de L0 que leyó cada proyección
que llegó a confirmarse (su `total_elements` y el `fetched_at` de su página más
nueva), y devuelve el más nuevo de una ventana. Con él el conductor de la
proyección calcula cuántas lápidas consiente una merma confirmada: los registros
menos que declara la fuente frente al día que L1 reflejaba (diseño B6 §2.2,
DB6-11). `merma_aceptada` guarda, una fila por aceptación, lo que una persona que
ha mirado la fuente da por bueno para un día que la regla automática no aplica
(diseño B6 §2.3, DB6-12), y dice cuál de ellas sigue valiendo. Este módulo no
compara nada de la proyección; la regla es de `comandos/proyeccion.py`.

Invariantes:
- Sólo inserta y lee: una fila por recorte distinto y una por aceptación, nunca
  se corrige ni se borra una (`tests/db/test_mermas.py::test_el_modulo_solo_inserta_y_lee`).
- Una aceptación vale mientras sea más nueva que la página más nueva de L0 de su
  ventana (`aceptacion_vigente`): en cuanto un recorrido escribe otra, el recorte
  vuelve a hablar y la decisión de la persona no se aplica a lo que no vio. Un 0
  caduca también con una observación completa del libro con registros, posterior a
  la aceptación: la sonda que coincide con L0 no escribe páginas (diseño B6 §2.3).
- Proyectar otra vez el mismo recorte no escribe nada: `anotar_recorte_proyectado`
  compara con la fila más nueva antes de insertar.
- "Más nueva" es el `id` mayor: la proyección escribe bajo el cerrojo de corrida,
  una ventana cada vez.
- Transacción: del llamante, la misma que la proyección cuyo recorte se anota
  (o que la proyección que aplica la aceptación), para que el ancla o la
  aceptación y lo escrito en L1 entren juntos o no entre ninguno.

Spec: `docs/superpowers/specs/2026-11-14-unidad-b6-dia-menguante-design.md` §2.2 y §2.3.
"""

from datetime import datetime
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.db import conteos, paginas_redactadas
from boe_agent.db.paginas_redactadas import FUENTE_BDNS
from boe_agent.fuentes import bdns

TABLA = "recorte_proyectado"
TABLA_ACEPTADA = "merma_aceptada"

#: Toda restricción e índice de las dos tablas sale de este código: la fila de
#: `recorte_proyectado` la escribe `anotar_recorte_proyectado` con lo que leyó
#: `declaracion_vigente`, y la de `merma_aceptada` `aceptar_merma` con argumentos
#: que el comando valida antes de conectar; nada de lo que dice la fuente llega
#: sin pasar por L0. Una violación es un bug y sube cruda. `tests/db/test_mermas.py` ata el conjunto a `pg_constraint` y
#: `pg_index`.
RESTRICCIONES_DE_ESTE_CODIGO = frozenset(
    {
        "recorte_proyectado_pkey",
        "recorte_proyectado_fuente_no_vacia",
        "recorte_proyectado_endpoint_no_vacio",
        "recorte_proyectado_ventana_es_iso",
        "recorte_proyectado_total_no_negativo",
        "merma_aceptada_pkey",
        "merma_aceptada_fuente_no_vacia",
        "merma_aceptada_endpoint_no_vacio",
        "merma_aceptada_ventana_es_iso",
        "merma_aceptada_total_no_negativo",
        "merma_aceptada_motivo_no_vacio",
    }
)

#: Los índices que sirven a "la fila más nueva de una ventana". No son únicos, así
#: que ninguna escritura puede violarlos.
INDICES_QUE_NO_RESTRINGEN = frozenset(
    {"recorte_proyectado_por_ventana_idx", "merma_aceptada_por_ventana_idx"}
)


class RecorteProyectado(NamedTuple):
    """El recorte de L0 que leyó una proyección confirmada: el total que
    declaraba y el instante de su página más nueva."""

    total_elements: int
    observada_en: datetime


def ultimo_recorte_proyectado(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> RecorteProyectado | None:
    """La fila más nueva de `ventana`, o `None` si ninguna proyección confirmada
    la ha anotado todavía.

    Transacción: del llamante. No escribe nada."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT total_elements, observada_en FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                "ORDER BY id DESC LIMIT 1"
            ).format(t=sql.Identifier(TABLA)),
            (fuente, endpoint, ventana),
        )
        fila = cur.fetchone()
    return None if fila is None else RecorteProyectado(fila[0], fila[1])


def ultima_anotacion_en(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> datetime | None:
    """El `proyectada_en` de la fila más nueva de `ventana`, o `None` si ninguna
    proyección la ha anotado.

    Transacción: del llamante. No escribe nada.

    Por qué aparte de `ultimo_recorte_proyectado`: es lo que dice si una
    aceptación de una persona ya se usó. La proyección que la aplica anota su
    recorte en la misma transacción, con el mismo `now()`, así que una anotación
    igual de nueva que la aceptación o más la ha gastado (diseño B6 §2.3)."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT proyectada_en FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                "ORDER BY id DESC LIMIT 1"
            ).format(t=sql.Identifier(TABLA)),
            (fuente, endpoint, ventana),
        )
        fila = cur.fetchone()
    return None if fila is None else fila[0]


def anotar_recorte_proyectado(
    conn: psycopg.Connection,
    *,
    ventana: str,
    recorte: RecorteProyectado,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> bool:
    """Anota que la proyección en curso leyó `recorte` para `ventana`, salvo que
    la fila más nueva de la ventana ya sea ese mismo recorte (mismo total y mismo
    instante): entonces no escribe nada. Devuelve si insertó.

    Transacción: del llamante, la de la proyección. `ValueError` si
    `conn.autocommit` es True: fuera de una transacción el ancla quedaría escrita
    aunque la proyección se deshiciera.

    Por qué compara el instante además del total: un recorrido nuevo con el mismo
    total es otra observación, y el ancla dice cuál leyó L1 (diseño B6 §2.2)."""
    if conn.autocommit:
        raise ValueError(
            "anotar_recorte_proyectado necesita una conexión con autocommit=False: "
            "el ancla entra en la transacción de la proyección que la leyó"
        )
    if ultimo_recorte_proyectado(
        conn, ventana=ventana, fuente=fuente, endpoint=endpoint
    ) == recorte:
        return False
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {t} (fuente, endpoint, ventana, total_elements, observada_en) "
                "VALUES (%s, %s, %s, %s, %s)"
            ).format(t=sql.Identifier(TABLA)),
            (fuente, endpoint, ventana, recorte.total_elements, recorte.observada_en),
        )
    return True


class MermaAceptada(NamedTuple):
    """Lo que una persona aceptó para una ventana: el total que vio en la fuente
    (el del recorte vigente, o 0 para un día vacío), cuándo y por qué."""

    total_elements: int
    aceptada_en: datetime
    motivo: str


def aceptar_merma(
    conn: psycopg.Connection,
    *,
    ventana: str,
    total_elements: int,
    motivo: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> None:
    """Inserta una fila de `merma_aceptada`: una persona acepta para `ventana` el
    total `total_elements` (el del recorte vigente, o 0), por `motivo`. El
    instante es el de la transacción (`now()`).

    Transacción: del llamante, la misma que la proyección que la aplica.
    `ValueError` si `conn.autocommit` es True: fuera de una transacción la
    aceptación quedaría escrita aunque la proyección se deshiciera. No comprueba
    que el total sea aceptable: eso lo decide el comando, que lee el recorte."""
    if conn.autocommit:
        raise ValueError(
            "aceptar_merma necesita una conexión con autocommit=False: la aceptación "
            "entra en la transacción de la proyección que la aplica"
        )
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "INSERT INTO {t} (fuente, endpoint, ventana, total_elements, motivo) "
                "VALUES (%s, %s, %s, %s, %s)"
            ).format(t=sql.Identifier(TABLA_ACEPTADA)),
            (fuente, endpoint, ventana, total_elements, motivo),
        )


def ultima_merma_aceptada(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> MermaAceptada | None:
    """La aceptación más nueva de `ventana` (el `id` mayor), o `None` si nadie
    ha aceptado nada para ella. Valga o no todavía: eso es `aceptacion_vigente`.

    Transacción: del llamante. No escribe nada."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT total_elements, aceptada_en, motivo FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                "ORDER BY id DESC LIMIT 1"
            ).format(t=sql.Identifier(TABLA_ACEPTADA)),
            (fuente, endpoint, ventana),
        )
        fila = cur.fetchone()
    return None if fila is None else MermaAceptada(*fila)


def _fuente_volvio_con_registros(
    conn: psycopg.Connection,
    *,
    ventana: str,
    desde: datetime,
    fuente: str,
    endpoint: str,
) -> bool:
    """Si el libro tiene una observación completa de `ventana` (`accion` en
    `conteos.ACCIONES_COMPLETAS`) con un total positivo observada después de
    `desde`.

    Transacción: del llamante. No escribe nada."""
    return any(
        fila.accion in conteos.ACCIONES_COMPLETAS
        and fila.total_elements is not None
        and fila.total_elements > 0
        for fila in conteos.totales_desde(
            conn, ventana=ventana, desde=desde, fuente=fuente, endpoint=endpoint
        )
    )


def ventanas_con_cero_caducado(
    conn: psycopg.Connection,
    *,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> list[str]:
    """Las ventanas cuya anotación más nueva en `recorte_proyectado` es la de un
    0 aceptado (total 0: sólo un 0 aceptado la escribe, porque L0 no guarda un
    recorte vacío) y cuyo 0 ya no vale (`aceptacion_vigente` da `None`), en orden.

    Transacción: del llamante. No escribe nada.

    Por qué: un 0 aceptado caduca cuando el libro trae una observación completa
    con registros, y si la fuente volvió con el mismo total la barrida anota
    `sin_cambios` sin escribir ninguna página. L0 no se mueve, así que la tubería,
    que proyecta los días cuyo L0 se movió, no volvería a proyectar el día y sus
    concesiones seguirían enterradas. Con esta lista lo proyecta (diseño B6 §2.3).
    Una vez proyectado, el ancla pasa a ser el recorte leído y el día sale de ella."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT ventana FROM (SELECT DISTINCT ON (ventana) ventana, total_elements "
                "FROM {t} WHERE fuente = %s AND endpoint = %s "
                "ORDER BY ventana, id DESC) AS ultimas WHERE total_elements = 0 "
                "ORDER BY ventana"
            ).format(t=sql.Identifier(TABLA)),
            (fuente, endpoint),
        )
        ceros = [fila[0] for fila in cur.fetchall()]
    return [
        ventana
        for ventana in ceros
        if aceptacion_vigente(conn, ventana=ventana, fuente=fuente, endpoint=endpoint) is None
    ]


def aceptacion_vigente(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> MermaAceptada | None:
    """La aceptación más nueva de `ventana` si sigue valiendo. Vale mientras es más
    nueva que la página más nueva de L0 de la ventana (cualquier página, cualquier
    `page_size`), y una aceptación de **0** vale además mientras el libro no traiga
    una observación completa con registros posterior a ella
    (`_fuente_volvio_con_registros`). `None` si no hay aceptación o ya no vale. Una
    ventana sin ninguna página en L0 no tiene nada que la desmienta, y la aceptación
    vale.

    Transacción: del llamante. No escribe nada, no sale a la red.

    Por qué la más nueva y no cualquiera: una persona que acepta un total distinto
    desmiente la anterior. Por qué contra L0 y no contra el reloj: lo que caduca una
    aceptación es que la fuente haya vuelto a hablar, no el tiempo. Y por qué el 0
    mira también el libro: una sonda que coincide con el recorte viejo de L0 (la
    fuente se recuperó con los mismos registros) anota `sin_cambios` y no escribe
    ninguna página, así que L0 no se mueve y sin esta comprobación el 0 enterraría el
    día para siempre (diseño B6 §2.3). Al caducar, el día se vuelve a proyectar desde
    L0 y sus concesiones vuelven como `nuevas`: el historial dice que la fuente las
    retiró y las devolvió. Un `fallo` con total no caduca el 0: su recorrido no
    terminó, y la siguiente barrida que sí termine (una fila completa, o páginas
    nuevas en L0) lo caduca."""
    aceptada = ultima_merma_aceptada(conn, ventana=ventana, fuente=fuente, endpoint=endpoint)
    if aceptada is None:
        return None
    ultima_pagina = paginas_redactadas.ultima_pagina_vista(
        conn, ventana=ventana, fuente=fuente, endpoint=endpoint
    )
    if ultima_pagina is not None and aceptada.aceptada_en <= ultima_pagina:
        return None
    if aceptada.total_elements == 0 and _fuente_volvio_con_registros(
        conn, ventana=ventana, desde=aceptada.aceptada_en, fuente=fuente, endpoint=endpoint
    ):
        return None
    return aceptada
