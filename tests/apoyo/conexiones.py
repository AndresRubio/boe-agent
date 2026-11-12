"""Las conexiones que comparten las pruebas que abren más de una, o que
conducen el `_main` de un comando.

- `dsn_de_la_base`: el DSN del contenedor apuntando a otra base del mismo
  servidor. Lo usan `tests/conftest.py`, que crea una base por prueba, y las
  pruebas que necesitan una segunda sesión sobre la base de la primera
  (`tests/db/test_cerrojo.py`, `tests/db/test_escritura.py`).

Sólo biblioteca estándar y `boe_agent`, como los demás de `apoyo/`.
"""

from urllib.parse import urlsplit, urlunsplit


def dsn_de_la_base(dsn_contenedor: str, nombre_bd: str) -> str:
    """`dsn_contenedor` apuntando a `nombre_bd` en vez de a su base original."""
    partes = urlsplit(dsn_contenedor)
    return urlunsplit(partes._replace(path=f"/{nombre_bd}"))
