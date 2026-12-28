"""Las vistas materializadas de `0048` en una base de test."""

from psycopg import sql

from boe_agent.db.cifras_guardadas import RELACIONES_GUARDADAS


def _en_cada_guardada(conn, orden: str) -> None:
    for relacion in RELACIONES_GUARDADAS:
        conn.execute(sql.SQL(orden).format(sql.Identifier(relacion)))
    conn.commit()


def recalcular(conn) -> None:
    """Recalcula las vistas materializadas y confirma.

    Un test que siembra después de migrar la necesita: si no, lee las filas
    de cuando corrió `0048`."""
    _en_cada_guardada(conn, "REFRESH MATERIALIZED VIEW {}")


def quitar(conn) -> None:
    """Las borra y confirma: la base queda como una copia sin `0048`."""
    _en_cada_guardada(conn, "DROP MATERIALIZED VIEW {}")
