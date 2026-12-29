"""Leer una vista con el periodo puesto como lo pone el lector de verdad:
`SET LOCAL` con el valor como literal, porque `SET` no admite parámetros."""

from collections import Counter

from psycopg import sql


def leer_con_periodo(conn, consulta: str, periodo: tuple[str, str] | None = None) -> list:
    """Las filas de `consulta` en una transacción propia, deshecha al final."""
    try:
        if periodo is not None:
            desde, hasta = periodo
            conn.execute(sql.SQL("SET LOCAL boe.periodo_desde = {}").format(sql.Literal(desde)))
            conn.execute(sql.SQL("SET LOCAL boe.periodo_hasta = {}").format(sql.Literal(hasta)))
        return conn.execute(consulta).fetchall()
    finally:
        conn.rollback()


def filas_de_la_vista(conn, vista: str, desde: str | None, hasta: str | None) -> Counter:
    """Las filas de `vista`, contadas, en una transacción propia que se
    deshace. Un extremo `None` se deja sin poner."""
    try:
        for ajuste, valor in (("boe.periodo_desde", desde), ("boe.periodo_hasta", hasta)):
            if valor is not None:
                conn.execute(sql.SQL("SET LOCAL {} = {}").format(sql.SQL(ajuste), sql.Literal(valor)))
        return Counter(conn.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(vista))).fetchall())
    finally:
        conn.rollback()
