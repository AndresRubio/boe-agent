"""Conexión a Postgres: resolución de DSN y factoría de conexiones.

Sin pooling, sin singleton, sin conexión global de módulo: quien abre una
conexión es quien decide cuánto vive y quien la cierra.
"""

import os

import psycopg
from psycopg.conninfo import conninfo_to_dict

#: La variable de entorno que dice a qué base se conecta quien no pasa una cadena.
VARIABLE_DSN = "BOE_AGENT_DSN"


class DsnAusente(Exception):
    """`BOE_AGENT_DSN` no está definida, o está vacía, y nadie pasó una cadena.

    No es un `ErrorIngesta`: es configuración, y ningún `except` de un bucle
    de ingesta debe tragársela.

    Por qué no hay valor por defecto: apuntaba a `localhost:5432`, donde la base
    de desarrollo no escucha (está en 5433), y un comando sin la variable
    escribía en lo que contestara allí (diseño T1 §2.9, DT1-9)."""


#: Lo que cada conexión pide al arrancar, detrás de las `options` que ya traiga
#: el DSN. El JIT de PostgreSQL, apagado: con 2025 cargado compilaba unas mil
#: funciones en 4-5 s antes de cada lectura de `v_cobertura`, también las de las
#: ramas que no se ejecutan, y no devolvía ese tiempo en ninguna lectura medida
#: (`migraciones/0040_cobertura_barata.sql` (a)). Va al arrancar y no con un
#: `SET`: un `ROLLBACK` deshace el `SET` de su transacción.
OPCIONES_DE_SESION = "-c jit=off"


def dsn() -> str:
    """Lee `BOE_AGENT_DSN`. Lanza `DsnAusente` si no está definida o sólo
    trae espacios."""
    cadena = os.environ.get(VARIABLE_DSN, "")
    if not cadena.strip():
        raise DsnAusente(
            f"{VARIABLE_DSN} no está definida: di a qué base conectar, por ejemplo "
            f"`export {VARIABLE_DSN}=postgresql://boe:boe@localhost:5433/boe` para la "
            f"base de desarrollo. No hay valor por defecto"
        )
    return cadena


def conectar(cadena: str | None = None) -> psycopg.Connection:
    """Abre una conexión nueva a `cadena` (o a la que devuelva `dsn()` si no
    se especifica). `dsn()` lee `BOE_AGENT_DSN` y lanza `DsnAusente` si no
    está definida.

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
