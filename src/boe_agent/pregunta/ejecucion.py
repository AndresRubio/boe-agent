"""Ejecutar el SQL del modelo como `boe_demo_chat` (diseño de la demo §5.1).

Capa `pregunta/`. Recibe una conexión abierta del rol del chat y nunca la
cierra; la deja siempre sin transacción, también cuando lanza, porque la
siguiente llamada al modelo puede tardar más que el
`idle_in_transaction_session_timeout` del rol (30 s).

Invariantes:
- Lo que escribe el modelo corre siempre como sentencia preparada: el cursor
  con nombre lo es, y `plan` usa `prepare=True`. Postgres no rellena una
  sentencia preparada con dos órdenes; un cursor sin nombre ni parámetros
  correría las dos (medido, psycopg 3.3.5, 2026-10-02).
- Como mucho `MAXIMO_FILAS + 1` filas salen de Postgres: el cursor con nombre
  trae lo que `fetchmany` pide, y uno sin nombre lo traería todo.
"""

from dataclasses import dataclass

import psycopg
from psycopg import errors
from psycopg.sql import SQL, Literal

MAXIMO_FILAS = 200
MENSAJE_TIEMPO = "la consulta tardó más de 10 s"

#: Las mismas filas que `comandos/metricas.py` imprime como compañeras, de los libros pedidos.
CONSULTA_COBERTURA = (
    "SELECT libro, figura, numerador, denominador, poblacion FROM v_cobertura"
    " WHERE ventana IS NULL AND libro = ANY(%s) ORDER BY libro, figura"
)

#: El `statement_timeout` de `CONSULTA_COBERTURA`, sólo dentro de su transacción. El
#: mismo que el rol de las páginas, que lee esa vista entera, y que el
#: `idle_in_transaction_session_timeout` del rol del chat.
LIMITE_COBERTURA = "30s"


class ErrorDeConsulta(Exception):
    """Postgres no pudo con la consulta: `tipo` es `"tiempo"` (el
    `statement_timeout` del rol) o `"postgres"` (todo lo demás)."""

    def __init__(self, tipo: str, mensaje: str):
        super().__init__(mensaje)
        self.tipo = tipo
        self.mensaje = mensaje


@dataclass(frozen=True)
class Resultado:
    columnas: tuple[str, ...]
    filas: tuple[tuple, ...]
    hay_mas: bool


def _deshacer(conn: psycopg.Connection) -> None:
    """Deshace la transacción de `conn`, también cuando el `ROLLBACK` falla
    una vez.

    Por qué dos: si un `FETCH` pasa del `temp_file_limit` del rol, Postgres 16
    repite el error al cerrar el portal en el `ROLLBACK`, y la conexión sigue
    en error; el segundo `ROLLBACK` la deja libre (medido, 16.15, 2026-10-03).
    Sin esto, el `ErrorDeConsulta` se perdería bajo un error crudo de psycopg
    y la transacción quedaría abierta."""
    try:
        conn.rollback()
    except psycopg.Error:
        conn.rollback()


def _como_error(exc: psycopg.Error) -> ErrorDeConsulta:
    if isinstance(exc, errors.QueryCanceled):
        return ErrorDeConsulta("tiempo", MENSAJE_TIEMPO)
    return ErrorDeConsulta("postgres", str(exc).strip())


def ejecutar(conn: psycopg.Connection, sql: str) -> Resultado:
    """Corre `sql` en una transacción de sólo lectura, por un cursor con
    nombre, y devuelve como mucho `MAXIMO_FILAS` filas, con `hay_mas` si
    había otra. Lanza `ErrorDeConsulta`. Deshace siempre."""
    try:
        conn.execute("SET TRANSACTION READ ONLY")
        with conn.cursor(name="consulta_de_la_demo") as cur:
            cur.execute(sql)
            filas = cur.fetchmany(MAXIMO_FILAS + 1)
            # Un cursor con nombre sólo abre consultas que devuelven filas
            # (`DECLARE` exige un SELECT o un VALUES), así que hay descripción.
            assert cur.description is not None
            columnas = tuple(columna.name for columna in cur.description)
        return Resultado(columnas, tuple(filas[:MAXIMO_FILAS]), len(filas) > MAXIMO_FILAS)
    except psycopg.Error as exc:
        raise _como_error(exc) from exc
    finally:
        _deshacer(conn)


def leer_todo(conn: psycopg.Connection, sql: str) -> list[tuple]:
    """Todas las filas de `sql`, por un cursor con nombre y en sólo lectura,
    para el evaluador (§6: las dos consultas se comparan enteras). Lanza
    `ErrorDeConsulta`. Deshace siempre."""
    try:
        conn.execute("SET TRANSACTION READ ONLY")
        with conn.cursor(name="lectura_del_evaluador") as cur:
            cur.execute(sql)
            return cur.fetchall()
    except psycopg.Error as exc:
        raise _como_error(exc) from exc
    finally:
        _deshacer(conn)


def plan(conn: psycopg.Connection, sql: str):
    """El plan `EXPLAIN (FORMAT JSON)` de `sql`, ya decodificado. Lanza
    `ErrorDeConsulta`. Deshace siempre.

    Por qué `prepare=True`: `sql` es texto del modelo, ya comprobado, pero el
    `EXPLAIN` se construye pegándolo; preparado, dos órdenes no caben."""
    try:
        conn.execute("SET TRANSACTION READ ONLY")
        with conn.cursor() as cur:
            cur.execute(f"EXPLAIN (FORMAT JSON) {sql}", prepare=True)
            fila = cur.fetchone()
            assert fila is not None  # EXPLAIN devuelve siempre una fila
            (contenido,) = fila
        return contenido
    except psycopg.Error as exc:
        raise _como_error(exc) from exc
    finally:
        _deshacer(conn)


def cobertura_de(conn: psycopg.Connection, libros) -> tuple[tuple, ...]:
    """Las filas sin ventana de `v_cobertura` de `libros`, ordenadas por
    libro y figura, con `LIMITE_COBERTURA` en vez del límite del rol.
    Deshace siempre, y con ello el límite.

    Por qué su propio límite (CH-1, 2026-10-25): los 10 s del rol son para el
    SQL del modelo. Esta consulta es nuestra y fija, y con enero-junio la de
    `concesiones` tarda 10,3 s, porque cada figura recorre el libro entero.
    `SET LOCAL` muere con el `ROLLBACK` de `_deshacer`, así que no llega a la
    consulta siguiente. Por qué `SET` y no `set_config`: el rol del chat no
    puede ejecutar `set_config` (`roles_demo.sql`), para que el modelo no se
    suba su propio límite; el modelo no puede mandar un `SET`, porque su SQL
    sólo corre dentro de un cursor con nombre, que exige un `SELECT`."""
    try:
        conn.execute(SQL("SET LOCAL statement_timeout = {}").format(Literal(LIMITE_COBERTURA)))
        return tuple(conn.execute(CONSULTA_COBERTURA, (sorted(libros),)).fetchall())
    finally:
        _deshacer(conn)
