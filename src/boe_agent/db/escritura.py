"""La conexión de un comando que escribe: abierta, con el cerrojo de corrida
y con el esquema al día.

Diseño `2026-11-11-unidad-t1-endurecimiento-design.md` §2.8. Los doce `_main`
que escriben la abren con `abrir()`; los modos de sólo lectura (`cola estado`,
`--completitud`) siguen con `conexion.conectar()` y no toman el cerrojo. Es la
única llamada a `migraciones.aplicar` de `src/`
(`tests/guardas/test_capas.py`).
"""

import psycopg

from boe_agent.db import cerrojo
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar


def abrir(cadena: str | None = None) -> psycopg.Connection:
    """Abre una conexión a `cadena` (o a `BOE_AGENT_DSN`), toma el cerrojo de
    corrida y aplica las migraciones pendientes. Devuelve la conexión ociosa;
    cerrarla suelta el cerrojo. Si tomar el cerrojo o aplicar lanza
    (`CorridaEnCurso`, `MigracionAlterada`...), cierra la conexión y relanza.
    `DsnAusente` sale de `conectar` antes de abrir nada, así que no hay
    conexión que cerrar.

    Por qué el cerrojo antes que las migraciones: dos comandos que aplicaran a
    la vez competirían por el mismo DDL, y uno que encuentra la base ocupada no
    debe cambiarla."""
    conn = conectar(cadena)
    try:
        cerrojo.tomar(conn)
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
    except BaseException:
        conn.close()
        raise
    return conn
