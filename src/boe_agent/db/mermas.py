"""El ancla de la merma de un día de BDNS: `recorte_proyectado` de `0044`.

Capa `db/`. Guarda el recorte de L0 que leyó cada proyección que llegó a
confirmarse (su `total_elements` y el `fetched_at` de su página más nueva), y
devuelve el más nuevo de una ventana. Con él el conductor de la proyección
calcula cuántas lápidas consiente una merma confirmada: los registros menos que
declara la fuente frente al día que L1 reflejaba (diseño B6 §2.2, DB6-11). Este
módulo no compara nada; la regla es de `comandos/proyeccion.py`.

Invariantes:
- Sólo inserta y lee: una fila por recorte distinto, nunca se corrige ni se
  borra una (`tests/db/test_mermas.py::test_el_modulo_solo_inserta_y_lee`).
- Proyectar otra vez el mismo recorte no escribe nada: `anotar_recorte_proyectado`
  compara con la fila más nueva antes de insertar.
- "Más nueva" es el `id` mayor: la proyección escribe bajo el cerrojo de corrida,
  una ventana cada vez.
- Transacción: del llamante, la misma que la proyección cuyo recorte se anota,
  para que el ancla y lo escrito en L1 entren juntos o no entre ninguno.

Spec: `docs/superpowers/specs/2026-11-14-unidad-b6-dia-menguante-design.md` §2.2.
"""

from datetime import datetime
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.db.paginas_redactadas import FUENTE_BDNS
from boe_agent.fuentes import bdns

TABLA = "recorte_proyectado"

#: Toda restricción e índice de `recorte_proyectado` sale de este código: la fila
#: la escribe `anotar_recorte_proyectado` con lo que leyó `declaracion_vigente`, y
#: nada de lo que dice la fuente llega sin pasar por L0. Una violación es un bug y
#: sube cruda. `tests/db/test_mermas.py` ata el conjunto a `pg_constraint` y
#: `pg_index`.
RESTRICCIONES_DE_ESTE_CODIGO = frozenset(
    {
        "recorte_proyectado_pkey",
        "recorte_proyectado_fuente_no_vacia",
        "recorte_proyectado_endpoint_no_vacio",
        "recorte_proyectado_ventana_es_iso",
        "recorte_proyectado_total_no_negativo",
    }
)

#: El índice que sirve a "la fila más nueva de una ventana". No es único, así que
#: ninguna escritura puede violarlo.
INDICES_QUE_NO_RESTRINGEN = frozenset({"recorte_proyectado_por_ventana_idx"})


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
