"""Conexión a Postgres: resolución de DSN y factoría de conexiones.

Sin pooling, sin singleton, sin conexión global de módulo: quien abre una
conexión es quien decide cuánto vive y quien la cierra.
"""

import os

import psycopg

_DSN_POR_DEFECTO = "postgresql://boe:boe@localhost:5432/boe"


def dsn() -> str:
    """Lee BOE_AGENT_DSN; si no está definida, usa el valor por defecto local."""
    return os.environ.get("BOE_AGENT_DSN", _DSN_POR_DEFECTO)


def conectar(cadena: str | None = None) -> psycopg.Connection:
    """Abre una conexión nueva a `cadena` (o a la que devuelva `dsn()` si no
    se especifica).

    El parámetro no se llama `dsn` para no tapar a la función `dsn()` dentro
    del cuerpo: esa colisión de nombres era la única razón de ser del
    `_resolver_dsn()` que duplicaba a `dsn()`.

    autocommit se fija explícitamente a False: cada conexión empieza en una
    transacción implícita que el llamador controla con commit()/rollback().
    """
    conn = psycopg.connect(cadena if cadena is not None else dsn())
    conn.autocommit = False
    return conn
