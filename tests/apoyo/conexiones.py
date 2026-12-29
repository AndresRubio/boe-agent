"""Las conexiones que comparten las pruebas que abren más de una, o que
conducen el `_main` de un comando.

- `dsn_de_la_base`: el DSN del contenedor apuntando a otra base del mismo
  servidor. Lo usan `tests/conftest.py`, que crea una base por prueba, y las
  pruebas que necesitan una segunda sesión sobre la base de la primera
  (`tests/db/test_cerrojo.py`, `tests/db/test_escritura.py`).
- `ConexionQueNoSeCierra`: la conexión de la prueba envuelta para que el
  `finally` de un `_main` no la cierre.
- `ConexionDePapel`: una que no es ninguna, para el `_main` que no toca SQL.
- `instante_de_la_base`: el reloj de Postgres entre dos escrituras.
- `abrir_sin_cerrojo`: el doble de `escritura.abrir` que parchean las pruebas
  de los comandos que escriben. Aplica las migraciones y no toma el cerrojo.
- `no_abre`: la forma de abrir que un modo no debe usar, que lanza.

Sólo biblioteca estándar y `boe_agent`, como los demás de `apoyo/`.
"""

from collections.abc import Callable
from typing import NoReturn
from urllib.parse import urlsplit, urlunsplit

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar


def dsn_de_la_base(dsn_contenedor: str, nombre_bd: str) -> str:
    """`dsn_contenedor` apuntando a `nombre_bd` en vez de a su base original."""
    partes = urlsplit(dsn_contenedor)
    return urlunsplit(partes._replace(path=f"/{nombre_bd}"))


class ConexionQueNoSeCierra:
    """La conexión que ve un `_main` en las pruebas: el comando cierra en su
    `finally` la conexión que abre, y la prueba necesita seguir leyendo la base
    después. Ignora `close()`, también al salir de un `with`, y delega lo demás;
    la fixture `conexion_bd` cierra la de verdad al terminar."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def close(self) -> None:
        pass


class ConexionDePapel:
    """La conexión que un `_main` abre y cierra cuando la prueba no quiere
    Postgres: lo que se mira es el parte, que se compone sin SQL."""

    def close(self) -> None:
        pass


def instante_de_la_base(conn):
    """El reloj de la base, en una transacción propia que se cierra: la
    siguiente escritura empieza después y su `now()` es posterior."""
    (ahora,) = conn.execute("SELECT clock_timestamp()").fetchone()
    conn.rollback()
    return ahora


def abrir_sin_cerrojo(conn) -> Callable[..., ConexionQueNoSeCierra]:
    """El doble de `boe_agent.db.escritura.abrir` para las pruebas de un
    comando: aplica las migraciones pendientes sobre `conn`, como `abrir`, y
    devuelve `conn` envuelta para que `_main` no la cierre. **No toma el
    cerrojo de corrida.**

    Por qué sin cerrojo: es de sesión y se suelta al cerrar la conexión, y la
    de la prueba no la cierra `_main` sino la fixture. Tomarlo dejaría la base
    cerrada para cualquier otra sesión durante el resto de la prueba (diseño T1
    §6). Sólo `tests/db/test_escritura.py` conduce el `abrir` de verdad."""

    def abrir(cadena: str | None = None) -> ConexionQueNoSeCierra:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        return ConexionQueNoSeCierra(conn)

    return abrir


def no_abre(motivo: str) -> Callable[..., NoReturn]:
    """Un `abrir` o un `conectar` que lanza `AssertionError(motivo)`. La
    prueba de un comando con dos modos parchea con él la forma de abrir que
    el modo que conduce no debe usar.

    Por qué: con las dos parcheadas sobre la misma conexión, un modo que
    abriera con la otra pasaría en verde."""

    def _abre(*args, **kwargs) -> NoReturn:
        raise AssertionError(motivo)

    return _abre
