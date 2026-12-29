"""El `_main` común de los comandos que recomputan una tabla derivada entera
(`entidades`, `convocantes`, `organos`, `rutas`). No es un punto de entrada."""

from collections.abc import Callable

import psycopg

from boe_agent.db.escritura import abrir


def recomputar[R](
    proyectar: Callable[[psycopg.Connection], R], informar: Callable[[R], None]
) -> None:
    """Aplica las migraciones pendientes, corre `proyectar` contra la base de
    `BOE_AGENT_DSN`, confirma y pasa el resultado a `informar`. Si otra
    corrida tiene el cerrojo, sube `CorridaEnCurso` y el comando sale con 3
    (`registro.correr`).

    Transacción: dos. `escritura.abrir` confirma por dentro; la de la
    proyección se confirma aquí. Una migración confirmada antes de una
    proyección fallida deja el esquema puesto y la tabla intacta."""
    conn = abrir()
    try:
        resultado = proyectar(conn)
        conn.commit()
        informar(resultado)
    finally:
        conn.close()
