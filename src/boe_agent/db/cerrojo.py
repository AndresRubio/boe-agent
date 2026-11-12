"""El cerrojo de corrida: una sola sesión que escribe por base a la vez.

Diseño `2026-11-11-unidad-t1-endurecimiento-design.md` §2.8 (F4, F8). Cada
comando que escribe lo toma al abrir su conexión (`escritura.abrir`), a mano o
programado. Es un cerrojo consultivo de **sesión**: sobrevive a los rollback y
a los commit de su conexión y se suelta al cerrarla (manual de PostgreSQL,
*Advisory Locks*; `tests/db/test_cerrojo.py` fija las dos mitades). Nadie lo
suelta a mano.

Los tres recómputos de dimensiones siguen tomando además su cerrojo de
transacción (`50_008_0001`, `50_012_0001`, `50_013_0001`): protegen a quien
llama a la librería sin pasar por aquí, como una prueba.

Es de cada base: un clon en el mismo servidor no compite con la base de la que
sale.
"""

import psycopg

from boe_agent.dominio.errores import ErrorIngesta

#: La clave del cerrojo, en la familia de las de los tres recómputos.
CLAVE_DE_CORRIDA = 50_000_0001


class CorridaEnCurso(ErrorIngesta):
    """Otra sesión tiene el cerrojo de corrida de esta base: hay otro comando
    escribiendo. No se ha escrito nada. Un comando a mano sale con 3
    (`comandos/registro.correr`)."""


def tomar(conn: psycopg.Connection) -> None:
    """Toma el cerrojo de corrida en la sesión de `conn`, sin esperar, y deja
    la conexión ociosa. Lanza `CorridaEnCurso` si otra sesión lo tiene, y
    `ValueError` si `conn` tiene una transacción abierta.

    Por qué sin esperar: una corrida que espera a otra acabaría haciendo lo
    mismo que ella con datos que ya no son los suyos. Por qué rechazar una
    transacción abierta: la función deshace lo que abre para dejar la conexión
    ociosa, y eso se llevaría por delante lo que el llamante tuviera a medias."""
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
