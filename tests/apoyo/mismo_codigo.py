"""Comprueba que un cambio sólo tocó comentarios y docstrings.

    uv run python -m tests.apoyo.mismo_codigo BASE [RUTA ...]

Compara cada RUTA del árbol de trabajo con la de la revisión BASE; sin RUTA,
todos los `.py` que cambian frente a BASE, los nuevos también. Salida 0 si el
código es el mismo, 1 si alguno difiere (se nombra) y 2 si no había nada que
comparar.

Código es el `ast` sin las cadenas sueltas, que es lo que son los docstrings,
más las marcas `# noqa` y `# type: ignore` con sus códigos: añadir o quitar una
difiere. Un programa que lea `__doc__` queda fuera de lo que esto prueba. Sólo
biblioteca estándar.
"""

from pathlib import Path
import argparse
import ast
import io
import re
import subprocess
import sys
import tokenize

RAIZ = Path(__file__).resolve().parents[2]

#: Una marca tras su `#`, sin el motivo que la sigue.
_MARCA = re.compile(
    r"#\s*(noqa(?::\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*)?|type:\s*ignore(?:\[[^\]]*\])?)"
)


def _es_cadena_suelta(sentencia: ast.stmt) -> bool:
    return (
        isinstance(sentencia, ast.Expr)
        and isinstance(sentencia.value, ast.Constant)
        and isinstance(sentencia.value.value, str)
    )


def _marcas(texto: str) -> list[str]:
    """Las marcas `noqa` y `type: ignore` de `texto`, ordenadas."""
    comentarios = (
        t.string
        for t in tokenize.generate_tokens(io.StringIO(texto).readline)
        if t.type == tokenize.COMMENT
    )
    return sorted(marca for comentario in comentarios for marca in _MARCA.findall(comentario))


def codigo(texto: str) -> str:
    """El `ast` de `texto` sin cadenas sueltas, volcado, y tras él sus marcas.
    Lanza `SyntaxError`.

    Un cuerpo que se queda vacío pasa a ser `pass`: una clase con sólo su
    docstring no cambia si alguien lo sustituye por `pass`."""
    arbol = ast.parse(texto)
    for nodo in ast.walk(arbol):
        cuerpo = getattr(nodo, "body", None)
        if isinstance(cuerpo, list):
            cuerpo[:] = [s for s in cuerpo if not _es_cadena_suelta(s)] or [ast.Pass()]
    return "\n".join([ast.dump(arbol), *_marcas(texto)])


def _git(raiz: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(raiz), *args], capture_output=True, text=True, encoding="utf-8"
    )


def _cambiados(raiz: Path, base: str) -> list[str]:
    """Los `.py` que difieren de `base` o que git aún no sigue."""
    seguidos = _git(raiz, "diff", "--name-only", base, "--", "*.py")
    nuevos = _git(raiz, "ls-files", "--others", "--exclude-standard", "--", "*.py")
    return sorted(set(seguidos.stdout.splitlines()) | set(nuevos.stdout.splitlines()))


def _es_el_mismo(raiz: Path, base: str, ruta: str) -> bool:
    antes = _git(raiz, "show", f"{base}:{ruta}")
    fichero = raiz / ruta
    if antes.returncode != 0 or not fichero.is_file():
        return False
    try:
        return codigo(antes.stdout) == codigo(fichero.read_text(encoding="utf-8"))
    except SyntaxError:
        return False


def main(argv: list[str] | None = None) -> int:
    analizador = argparse.ArgumentParser(prog="python -m tests.apoyo.mismo_codigo")
    analizador.add_argument("base", help="la revisión con la que se compara, p. ej. HEAD")
    analizador.add_argument("rutas", nargs="*", help="ficheros, relativos a la raíz del repo")
    analizador.add_argument("--raiz", type=Path, default=RAIZ, help=argparse.SUPPRESS)
    args = analizador.parse_args(argv)

    revision = _git(args.raiz, "rev-parse", "--verify", "--quiet", f"{args.base}^{{commit}}")
    if revision.returncode != 0:
        print(f"no existe la revisión {args.base}")
        return 2
    rutas = args.rutas or _cambiados(args.raiz, args.base)
    if not rutas:
        print("nada que comparar")
        return 2
    distintos = [ruta for ruta in rutas if not _es_el_mismo(args.raiz, args.base, ruta)]
    for ruta in distintos:
        print(f"difiere: {ruta}")
    print(f"mismo código: {len(rutas) - len(distintos)} de {len(rutas)}")
    return 1 if distintos else 0


if __name__ == "__main__":
    sys.exit(main())
