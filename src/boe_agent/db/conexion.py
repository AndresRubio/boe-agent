"""Conexión a Postgres: resolución de DSN y factoría de conexiones.

Sin pooling, sin singleton, sin conexión global de módulo: quien abre una
conexión es quien decide cuánto vive y quien la cierra.
"""

import os

import psycopg
from psycopg.conninfo import conninfo_to_dict

_DSN_POR_DEFECTO = "postgresql://boe:boe@localhost:5432/boe"

#: Lo que cada conexión pide al arrancar, detrás de las `options` que ya traiga
#: el DSN. El JIT de PostgreSQL, apagado: con 2025 cargado compilaba unas mil
#: funciones en 4-5 s antes de cada lectura de `v_cobertura`, también las de las
#: ramas que no se ejecutan, y no devolvía ese tiempo en ninguna lectura medida
#: (`migraciones/0040_cobertura_barata.sql` (a)). Va al arrancar y no con un
#: `SET`: un `ROLLBACK` deshace el `SET` de su transacción.
OPCIONES_DE_SESION = "-c jit=off"


def dsn() -> str:
    """Lee BOE_AGENT_DSN; si no está definida, usa el valor por defecto local."""
    return os.environ.get("BOE_AGENT_DSN", _DSN_POR_DEFECTO)


def conectar(cadena: str | None = None) -> psycopg.Connection:
    """Abre una conexión nueva a `cadena` (o a la que devuelva `dsn()` si no
    se especifica). `dsn()` lee `BOE_AGENT_DSN` y, si no está definida, usa
    el valor por defecto local -- en silencio, sin avisar de que está usando
    ese valor por defecto.

    autocommit se fija explícitamente a False: cada conexión empieza en una
    transacción implícita que el llamador controla con commit()/rollback().
    Arranca con `OPCIONES_DE_SESION`.
    """
    cadena = cadena if cadena is not None else dsn()
    # Pasar `options` tapa el `PGOPTIONS` que libpq leería si el DSN no trae
    # las suyas: se conservan las dos fuentes, en el orden de libpq.
    propias = conninfo_to_dict(cadena).get("options") or os.environ.get("PGOPTIONS")
    opciones = f"{propias} {OPCIONES_DE_SESION}" if propias else OPCIONES_DE_SESION
    conn = psycopg.connect(cadena, options=opciones)
    conn.autocommit = False
    return conn
