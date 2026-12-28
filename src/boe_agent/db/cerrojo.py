"""El cerrojo de corrida: una sola sesión que escribe por base a la vez.

Diseño `2026-11-11-unidad-t1-endurecimiento-design.md` §2.8. Cada comando que
escribe lo toma al abrir su conexión (`escritura.abrir`), a mano o programado.
Es un cerrojo consultivo de sesión: sobrevive a los rollback y a los commit de
su conexión y se suelta al cerrarla (manual de PostgreSQL, Advisory Locks;
`tests/db/test_cerrojo.py` fija las dos mitades). Nadie lo suelta a mano.

Los tres recómputos de dimensiones siguen tomando además su cerrojo de
transacción (`tomar_para_recomputo`, con `50_008_0001`, `50_012_0001` y
`50_013_0001`): protegen a quien
llama a la librería sin pasar por aquí, como una prueba.

Es de cada base: un clon en el mismo servidor no compite con la base de la que
sale.
"""

import psycopg

from boe_agent.dominio.errores import CorridaEnCurso

#: La clave del cerrojo, en la familia de las de los tres recómputos.
CLAVE_DE_CORRIDA = 50_000_0001


def tomar(conn: psycopg.Connection) -> None:
    """Toma el cerrojo de corrida en la sesión de `conn`, sin esperar, y deja
    la conexión ociosa. Lanza `CorridaEnCurso` si otra sesión lo tiene, y
    `ValueError` si `conn` tiene una transacción abierta.

    Transacción: la que abre la deshace al terminar.

    Sin esperar: una corrida que espera a otra acabaría haciendo lo mismo que
    ella con datos que ya no son los suyos. Rechaza una transacción abierta
    porque ese rollback se llevaría por delante lo que el llamante tuviera a
    medias."""
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise ValueError(
            "tomar el cerrojo de corrida exige una conexión sin transacción "
            "abierta: la función la deshace al terminar"
        )
    fila = conn.execute("SELECT pg_try_advisory_lock(%s)", (CLAVE_DE_CORRIDA,)).fetchone()
    conn.rollback()
    assert fila is not None  # un SELECT sin FROM devuelve siempre una fila
    (tomado,) = fila
    if not tomado:
        raise CorridaEnCurso(
            f"otra sesión tiene el cerrojo de corrida de esta base "
            f"(pg_try_advisory_lock {CLAVE_DE_CORRIDA}): hay otro comando "
            f"escribiendo. Espera a que acabe; no se ha escrito nada"
        )


def tomar_para_recomputo(conn: psycopg.Connection, clave: int, funcion: str) -> None:
    """Toma `pg_advisory_xact_lock(clave)`, que serializa las pasadas de un
    recómputo de dimensión, y espera si otra lo tiene. Lanza `ValueError`, con
    el nombre de `funcion`, si `conn.autocommit` es `True`.

    Transacción: del llamante. Su `COMMIT` o su `ROLLBACK` suelta el cerrojo.

    Sin él, dos pasadas concurrentes escriben las dos sin error y sin bloqueo
    (bajo `READ COMMITTED` no hay fallo de serialización), y gana la última,
    con una lectura anterior a la escritura de la otra, sin que nadie pueda
    saberlo. Y con `autocommit` no habría transacción que lo retuviera: la
    atomicidad "una proyección, un commit" dejaría de existir en silencio."""
    if conn.autocommit:
        raise ValueError(
            f"{funcion} exige conn.autocommit is False: la transacción es "
            f"del llamante, y sin ella una proyección a medias quedaría "
            f"escrita"
        )
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (clave,))
