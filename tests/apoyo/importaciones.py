"""Qué importa un fichero de Python, con los imports relativos resueltos.

Lo comparten las guardas que leen el grafo de imports por paquete:
`tests/guardas/test_capas.py` (las reglas de capas de `AGENTS.md`) y
`tests/apoyo/test_escaner_red.py` (`dominio/` sólo importa la estándar, y quién
importa el escáner de red). Las dos tienen que resolver `from ..red import
cliente` contra el paquete del fichero, y dos copias de esa resolución se
comportarían igual hasta el día en que alguien arreglase sólo una
(`tests/apoyo/__init__.py`).

Dos decisiones, y por qué:

- **`ast.walk`, no el `body` del módulo.** Un import dentro de una función o
  de una clase es igual de import: `comandos/web.py` importa `web/` dentro de
  su `_main`, y una guarda que mirase sólo el nivel de módulo no lo vería. Es
  el hueco que tenía la primera versión de `TestDominioSoloImportaEstandar`.
- **`from M import n` cuenta como `M.n`.** Así `from boe_agent import red` y
  `from .. import red` dicen el paquete que de verdad traen (`boe_agent.red`),
  y para lo demás da igual: la capa de `boe_agent.db.ficha` es la de
  `boe_agent.db`, y la librería de `collections.abc.Iterable` es `collections`.

Sin dependencias fuera de la librería estándar, como los demás de `apoyo/`.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import NamedTuple


class Importacion(NamedTuple):
    """Un nombre importado, absoluto (`boe_agent.red.cliente.Cliente`,
    `socket`, `__future__.annotations`), y la línea que lo importa."""

    linea: int
    nombre: str


def modulo_y_paquete(ruta: Path, raiz: Path) -> tuple[str, str]:
    """El nombre de módulo de `ruta` y el paquete contra el que se resuelven
    sus imports relativos. `raiz` es el directorio que contiene el paquete de
    primer nivel: `src/` para `boe_agent`, la raíz del repositorio para
    `tests`. Un `__init__.py` es su propio paquete, como para Python."""
    partes = list(ruta.relative_to(raiz).with_suffix("").parts)
    if partes[-1] == "__init__":
        partes.pop()
        return ".".join(partes), ".".join(partes)
    return ".".join(partes), ".".join(partes[:-1])


def modulo_absoluto(nodo: ast.ImportFrom, paquete: str) -> str:
    """El módulo de un `from ... import`, con los puntos resueltos contra
    `paquete`. Lanza `ValueError` si los puntos suben por encima del paquete
    de primer nivel, igual que Python."""
    if not nodo.level:
        return nodo.module or ""
    partes = paquete.split(".") if paquete else []
    if nodo.level - 1 >= len(partes):
        raise ValueError(f"import relativo de nivel {nodo.level} fuera de {paquete!r}")
    base = partes[: len(partes) - (nodo.level - 1)]
    return ".".join([*base, nodo.module] if nodo.module else base)


def importaciones(codigo: str, paquete: str) -> list[Importacion]:
    """Cada nombre que importa `codigo`, esté donde esté el import (función,
    clase, `if`, `try`), con los relativos resueltos contra `paquete`, en el
    orden de las líneas."""
    salida = []
    for nodo in ast.walk(ast.parse(codigo)):
        if isinstance(nodo, ast.Import):
            salida += [Importacion(nodo.lineno, alias.name) for alias in nodo.names]
        elif isinstance(nodo, ast.ImportFrom):
            modulo = modulo_absoluto(nodo, paquete)
            salida += [Importacion(nodo.lineno, f"{modulo}.{alias.name}") for alias in nodo.names]
    return sorted(salida)
