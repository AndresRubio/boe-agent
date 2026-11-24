"""Corre las pruebas que un cambio puede alcanzar.

    uv run python -m tests.apoyo.seleccion [BASE] [--lista] [-- ARGUMENTOS_DE_PYTEST]

El cambio es el diff contra la base de fusión con `BASE` (`main` si no se da) más el árbol de
trabajo. Elige ficheros enteros, nunca pruebas sueltas. Ante la duda corre más: una zona que no
conoce manda a la suite entera. No sustituye a la corrida de meta de `pruebas.md`.

Spec: `docs/superpowers/specs/2026-11-24-seleccion-de-tests-design.md`.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from tests.apoyo.dependencias import Aristas, alcance, grafo
from tests.apoyo.mutar import partir

#: De la lista de suite entera de `pruebas.md`, lo que el grafo no ve: la configuración y
#: las dependencias, y las fixturas, que las pruebas nombran relativas a `__file__`.
TODA_LA_SUITE = ("pyproject.toml", "uv.lock", "tests/fixtures/")
#: Las guardas de docs de `pruebas.md`: corren siempre, en menos de un segundo.
GUARDAS_DE_DOCS = ("tests/guardas/", "tests/apoyo/test_puntos_de_entrada.py")
#: Zonas fuera de `src/` y `tests/`: sólo las alcanza una ruta escrita en una prueba.
SOLO_POR_RUTA = ("docs/", ".github/", ".githooks/", ".python-version", "LICENSE", "NOTICE",
                 "migraciones/", "despliegue/")
#: Otro proyecto de uv, con su propia suite, que esta herramienta no corre.
AWS = "despliegue/aws/"

_RAIZ = Path(__file__).resolve().parents[2]


class Seleccion(NamedTuple):
    """Los ficheros de pruebas elegidos, o `None` para la suite entera, y por qué."""

    ficheros: tuple[str, ...] | None
    motivo: str


def _bajo(ruta: str, prefijo: str) -> bool:
    return ruta == prefijo.rstrip("/") or ruta.startswith(prefijo.rstrip("/") + "/")


def _es_prueba(ruta: str) -> bool:
    nombre = PurePosixPath(ruta).name
    return ruta.startswith("tests/") and nombre.endswith(".py") and (
        nombre.startswith("test_") or nombre.endswith("_test.py"))


def _paquete_que_lo_carga(ruta: str, g: dict[str, Aristas]) -> str | None:
    """El `__init__.py` del paquete más cercano a un fichero que no es Python."""
    for carpeta in PurePosixPath(ruta).parents:
        if f"{carpeta}/__init__.py" in g:
            return f"{carpeta}/__init__.py"
    return None


def decidir(cambiados: Sequence[str], g: dict[str, Aristas]) -> Seleccion:
    """Qué ficheros de pruebas corre un cambio de `cambiados`, sobre el grafo `g`."""
    pruebas = sorted(r for r in g if _es_prueba(r))
    elegidos = {p for p in pruebas if any(_bajo(p, guarda) for guarda in GUARDAS_DE_DOCS)}
    objetivos = set()
    for ruta in cambiados:
        if any(_bajo(ruta, prefijo) for prefijo in TODA_LA_SUITE):
            return Seleccion(None, f"toda la suite: el grafo no ve qué alcanza {ruta}")
        if any(_bajo(ruta, prefijo) for prefijo in SOLO_POR_RUTA) or (
                ruta.endswith(".md") and not ruta.startswith(("src/", "tests/"))):
            continue
        if _es_prueba(ruta):
            # Otros ficheros de pruebas importan de este; también son suyos.
            elegidos |= {ruta} & set(pruebas)
            objetivos.add(ruta)
        elif ruta.startswith("src/boe_agent/") or (ruta.startswith("tests/") and ruta.endswith(".py")):
            objetivos.add(ruta)
            if not ruta.endswith(".py") and (paquete := _paquete_que_lo_carga(ruta, g)):
                objetivos.add(paquete)
        elif ruta.startswith("tests/") and ruta.count("/") > 1:
            carpeta = "/".join(ruta.split("/")[:2])
            elegidos |= {p for p in pruebas if _bajo(p, carpeta)}
        else:
            return Seleccion(None, f"toda la suite: {ruta} está fuera de las zonas que conoce")
    for prueba in pruebas:
        llega = alcance(g, prueba)
        if objetivos & llega.ficheros or any(
                _bajo(ruta, prefijo) for ruta in cambiados for prefijo in llega.prefijos):
            elegidos.add(prueba)
    motivo = f"{len(elegidos)} de {len(pruebas)} ficheros de pruebas"
    if any(_bajo(ruta, AWS) for ruta in cambiados):
        motivo += f"; {AWS} cambió, corre también: uv --directory {AWS.rstrip('/')} run pytest"
    return Seleccion(tuple(sorted(elegidos)), motivo)


def elegir(raiz: Path, cambiados: Sequence[str]) -> Seleccion:
    """`decidir` sobre el grafo de `raiz`, o la suite entera si un fichero no se deja leer:
    justo antes de un commit, un fichero a medio escribir es corriente."""
    try:
        g = grafo(raiz)
    except ValueError as error:
        return Seleccion(None, f"toda la suite: {error}")
    return decidir(cambiados, g)


def _git(raiz: Path, *argumentos: str) -> list[str]:
    salida = subprocess.run(["git", "-C", str(raiz), *argumentos], capture_output=True, text=True)
    if salida.returncode != 0:
        raise ValueError(f"git {' '.join(argumentos)}: {salida.stderr.strip()}")
    return salida.stdout.splitlines()


def cambios(raiz: Path, base: str) -> list[str]:
    """Las rutas cambiadas desde la base de fusión con `base`, con el índice, el árbol de
    trabajo, los ficheros nuevos y los borrados. Lanza `ValueError` si git falla."""
    [fusion] = _git(raiz, "merge-base", base, "HEAD")
    rutas = _git(raiz, "diff", "--name-only", "--no-renames", fusion)
    rutas += _git(raiz, "ls-files", "--others", "--exclude-standard")
    return sorted(set(rutas))


def orden_de_pytest(seleccion: Seleccion, argumentos: Sequence[str]) -> list[str]:
    return [sys.executable, "-m", "pytest", *(seleccion.ficheros or ()), *argumentos]


def main(argv: Sequence[str] | None = None) -> int:
    propios, de_pytest = partir(list(sys.argv[1:] if argv is None else argv))
    analizador = argparse.ArgumentParser(prog="python -m tests.apoyo.seleccion")
    analizador.add_argument("base", nargs="?", default="main")
    analizador.add_argument("--lista", action="store_true", help="escribe los ficheros y no corre nada")
    analizador.add_argument("--raiz", type=Path, default=_RAIZ)
    args = analizador.parse_args(propios)
    try:
        cambiados = cambios(args.raiz, args.base)
    except ValueError as error:
        print(f"seleccion: {error}", file=sys.stderr)
        return 2
    seleccion = elegir(args.raiz, cambiados)
    print(f"seleccion: {seleccion.motivo}", file=sys.stderr)
    if args.lista:
        print("\n".join(seleccion.ficheros) if seleccion.ficheros is not None else "tests")
        return 0
    return subprocess.call(orden_de_pytest(seleccion, de_pytest), cwd=args.raiz)


if __name__ == "__main__":
    sys.exit(main())
