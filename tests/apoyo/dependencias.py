"""Qué ficheros del repositorio alcanza cada fichero de Python de `src/` y `tests/`.

Lo usa `seleccion` para saber qué pruebas puede tocar un cambio. Una arista sale de un
import, de un nombre de módulo escrito en una cadena o de una ruta escrita en una cadena.
Las aristas de imports y nombres son rutas de fichero; las de rutas son prefijos, porque una
ruta puede nombrar una carpeta. Sólo la librería estándar, como el resto de `apoyo/`.

Spec: `docs/superpowers/specs/2026-11-24-seleccion-de-tests-design.md`.
"""

from __future__ import annotations

import ast
import re
from itertools import takewhile
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from tests.apoyo.importaciones import importaciones, modulo_y_paquete

#: Dónde vive cada paquete de primer nivel que la herramienta sigue.
CARPETAS = {"boe_agent": "src/boe_agent", "tests": "tests"}

_NOMBRE = re.compile(r"\b(?:boe_agent|tests)(?:\.[A-Za-z_]\w*)+")
_COMODIN = re.compile(r"[*?\[]")


class Aristas(NamedTuple):
    """Ficheros alcanzados, como rutas relativas a la raíz, y prefijos de ruta alcanzados."""

    ficheros: frozenset[str]
    prefijos: frozenset[str]


def _ficheros_de_nombre(nombre: str) -> set[str]:
    """Los ficheros que pueden cargarse al importar `nombre`.

    Cada prefijo del nombre da su `.py` y su `__init__.py`, existan o no: así un módulo
    borrado sigue alcanzando a quien lo importa, y los paquetes de encima salen solos."""
    partes = nombre.split(".")
    if partes[0] not in CARPETAS:
        return set()
    salida = set()
    for fin in range(1, len(partes) + 1):
        ruta = "/".join([CARPETAS[partes[0]], *partes[1:fin]])
        salida |= {f"{ruta}.py", f"{ruta}/__init__.py"}
    return salida


def _docstrings(arbol: ast.Module) -> set[int]:
    """Los `id` de las constantes que son docstrings: hablan del código, no lo cargan."""
    salida = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            primera = nodo.body[0] if nodo.body else None
            if isinstance(primera, ast.Expr) and isinstance(primera.value, ast.Constant):
                salida.add(id(primera.value))
    return salida


def _operandos(nodo: ast.expr) -> list[ast.expr]:
    """Los operandos de una cadena `a / b / c`, en orden."""
    if isinstance(nodo, ast.BinOp) and isinstance(nodo.op, ast.Div):
        return _operandos(nodo.left) + _operandos(nodo.right)
    return [nodo]


def _texto(nodo: ast.AST) -> str | None:
    """El texto de una constante de cadena; `None` para cualquier otro nodo."""
    if isinstance(nodo, ast.Constant) and isinstance(nodo.value, str):
        return nodo.value
    return None


def _rutas(arbol: ast.Module, docstrings: set[int]) -> list[str]:
    """Cada ruta escrita en el código: los trozos de texto seguidos de una cadena de `/`
    unidos, y cada constante suelta que lleva una barra."""
    salida = []
    dentro_de_cadena = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.BinOp) and isinstance(nodo.op, ast.Div) and id(nodo) not in dentro_de_cadena:
            tramo: list[str] = []
            for operando in [*_operandos(nodo), None]:
                texto = None if operando is None else _texto(operando)
                if texto is not None:
                    tramo.append(texto)
                    dentro_de_cadena.add(id(operando))
                    continue
                if tramo:
                    salida.append("/".join(tramo))
                tramo = []
            dentro_de_cadena |= {id(n) for n in ast.walk(nodo) if isinstance(n, ast.BinOp)}
    for nodo in ast.walk(arbol):
        texto = _texto(nodo)
        if texto is not None and "/" in texto and id(nodo) not in docstrings | dentro_de_cadena:
            salida.append(texto)
    return salida


def aristas(ruta: str, codigo: str, raices: frozenset[str]) -> Aristas:
    """Lo que alcanza directamente el fichero `ruta` (relativa a la raíz del repositorio).

    `raices` son los nombres de la raíz: una ruta escrita sólo cuenta si empieza por uno."""
    _, paquete = modulo_y_paquete(Path(ruta), Path("src" if ruta.startswith("src/") else "."))
    arbol = ast.parse(codigo)
    docstrings = _docstrings(arbol)
    nombres = [i.nombre for i in importaciones(codigo, paquete)]
    for nodo in ast.walk(arbol):
        texto = _texto(nodo)
        if texto is not None and id(nodo) not in docstrings:
            nombres += _NOMBRE.findall(texto)
    ficheros = set()
    for nombre in nombres:
        ficheros |= _ficheros_de_nombre(nombre)
    for carpeta in PurePosixPath(ruta).parents:
        if carpeta != PurePosixPath("."):
            ficheros.add(f"{carpeta}/__init__.py")
    prefijos = set()
    for escrita in _rutas(arbol, docstrings):
        piezas = escrita.removeprefix("./").rstrip("/").split("/")
        # Un patrón como `anuncios/*.xml` alcanza la carpeta donde empieza el comodín.
        fijas = list(takewhile(lambda p: not _COMODIN.search(p), piezas))
        limpia = "/".join(fijas)
        if fijas and fijas[0] in raices:
            prefijos.add(limpia)
    return Aristas(frozenset(ficheros), frozenset(prefijos))


def grafo(raiz: Path) -> dict[str, Aristas]:
    """Las aristas de cada `.py` de `src/` y `tests/`, por ruta relativa a `raiz`.

    Lanza `ValueError` con la ruta si un fichero no es UTF-8 o no es Python válido."""
    raices = frozenset(p.name for p in raiz.iterdir())
    salida = {}
    for carpeta in ("src", "tests"):
        for fichero in sorted((raiz / carpeta).rglob("*.py")) if (raiz / carpeta).is_dir() else []:
            ruta = fichero.relative_to(raiz).as_posix()
            try:
                salida[ruta] = aristas(ruta, fichero.read_text(encoding="utf-8"), raices)
            except (SyntaxError, UnicodeDecodeError) as error:
                raise ValueError(f"no se pudo leer {ruta}: {error}") from error
    return salida


def alcance(g: dict[str, Aristas], prueba: str) -> Aristas:
    """Todo lo que alcanza el fichero de pruebas `prueba`, siguiendo las aristas desde él y
    desde cada `conftest.py` de su carpeta y de las de encima."""
    pendientes = [prueba] + [f"{c}/conftest.py" for c in PurePosixPath(prueba).parents if c != PurePosixPath(".")]
    vistos: set[str] = set()
    prefijos: set[str] = set()
    while pendientes:
        ruta = pendientes.pop()
        if ruta in vistos:
            continue
        vistos.add(ruta)
        if ruta in g:
            prefijos |= g[ruta].prefijos
            pendientes += [f for f in g[ruta].ficheros if f not in vistos]
    return Aristas(frozenset(vistos), frozenset(prefijos))
