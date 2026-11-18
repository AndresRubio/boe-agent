"""Las lecturas que comparten la corrida de la tubería y su proyección: leer y
deshacer, el reloj de la base, el motivo de un fallo sin su mensaje, los días
que la fila anterior dejó por proyectar y las ventanas que L0 tocó.

No es un punto de entrada: lo usan la corrida y su proyección
(`comandos/tuberia.py` y `comandos/proyeccion_de_corrida.py`), y no importa a
ninguna de las dos.

Está aparte para que la corrida no dependa de la proyección para leer su propio
reloj: cada lectura está una vez y los dos módulos la importan del mismo sitio.

Invariantes:
- Cada lectura deshace la transacción que abre: nada queda abierto mientras la
  corrida sale a la red.
- `motivo` nunca lleva el mensaje de una excepción: un `psycopg.Error` va como
  su clase y su SQLSTATE (`cola.texto_del_fallo`) y cualquier otra como su
  clase.

Spec: `docs/superpowers/specs/2026-11-12-unidad-t2-tuberia-mac-design.md`
(§2.6, pasos 1 y 8).
"""

from collections.abc import Callable
from datetime import datetime

import psycopg

# `cola` y `fuentes_de_corrida` son comandos hermanos: `AGENTS.md` sólo prohíbe
# importar `comandos/` desde debajo. `cola` aporta el texto de un fallo;
# `fuentes_de_corrida`, el registro de una fuente con el lector de su L0.
from boe_agent.comandos import cola
from boe_agent.comandos.fuentes_de_corrida import FuenteDeCorrida
from boe_agent.db import corridas


def leer[T](conn: psycopg.Connection, lectura: Callable[[], T]) -> T:
    """Corre `lectura` y deshace la transacción que abre.

    Los lectores de `db/` dejan la transacción al llamante, y una corrida que
    la dejara abierta mientras sale a la red fijaría el `xmin` durante horas."""
    try:
        return lectura()
    finally:
        conn.rollback()


def reloj_de_la_base(conn: psycopg.Connection) -> datetime:
    """`now()` de la base, en una transacción suya que deshace."""
    fila = leer(conn, lambda: conn.execute("SELECT now()").fetchone())
    assert fila is not None  # un SELECT sin FROM devuelve siempre una fila
    return fila[0]


def motivo(exc: Exception) -> str:
    """Por qué un día o una corrida no acabó bien: un `psycopg.Error` como su
    clase y su SQLSTATE (`cola.texto_del_fallo`), cualquier otra excepción
    como su clase.

    Va sin mensaje porque el de psycopg puede citar una fila, y el de una
    proyección no le dice al dueño nada que no diga su clase; rehacer el día a
    mano con `proyeccion` enseña el resto."""
    if isinstance(exc, psycopg.Error):
        return cola.texto_del_fallo(exc)
    return type(exc).__name__


def sin_proyectar_antes(conn: psycopg.Connection, nombre: str) -> tuple[str, ...]:
    """Los días que la fila anterior de `nombre` dejó por proyectar. Deshace la
    lectura."""
    return leer(conn, lambda: corridas.sin_proyectar(conn, fuente=nombre))


def tocadas(conn: psycopg.Connection, fuente: FuenteDeCorrida, desde: datetime) -> list[str]:
    """Las ventanas del L0 de `fuente` con algo guardado desde `desde`. Deshace
    la lectura."""
    return leer(conn, lambda: fuente.ventanas_tocadas(conn, desde))
