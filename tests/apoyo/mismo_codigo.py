"""Comprueba que un cambio sólo tocó comentarios y docstrings.

    uv run python -m tests.apoyo.mismo_codigo BASE [RUTA ...]

Compara cada RUTA del árbol de trabajo con la de la revisión BASE; sin RUTA,
todos los `.py` que cambian frente a BASE, los nuevos también. Salida 0 si el
código es el mismo, 1 si alguno difiere (se nombra) y 2 si no había nada que
comparar.

Código es el texto de cada línea hasta su último token, sin las cadenas sueltas
(que es lo que son los docstrings) ni los comentarios, más las marcas `# noqa`
y `# type: ignore` con sus códigos. Un espacio cambiado en una línea de código
difiere, y añadir o quitar una marca también. Un programa que lea `__doc__`
queda fuera de lo que esto prueba. Sólo biblioteca estándar.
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


#: Los tokens que no son código: comentarios, saltos dentro de una sentencia y sangrías.
_SIN_PESO = frozenset(
    {tokenize.COMMENT, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
)


def _tokens(texto: str) -> list[tokenize.TokenInfo]:
    return list(tokenize.generate_tokens(io.StringIO(texto).readline))


def _marcas(tokens: list[tokenize.TokenInfo]) -> list[str]:
    """Las marcas `noqa` y `type: ignore` de los comentarios, ordenadas."""
    comentarios = (t.string for t in tokens if t.type == tokenize.COMMENT)
    return sorted(marca for comentario in comentarios for marca in _MARCA.findall(comentario))


def _sentencias(tokens: list[tokenize.TokenInfo]) -> list[list[tokenize.TokenInfo]]:
    """Los tokens con peso de cada línea lógica."""
    sentencias: list[list[tokenize.TokenInfo]] = [[]]
    for token in tokens:
        if token.type == tokenize.NEWLINE:
            sentencias.append([])
        elif token.type not in _SIN_PESO:
            sentencias[-1].append(token)
    return sentencias


def codigo(texto: str) -> str:
    """El texto de las líneas de código de `texto`, cada una hasta su último
    token, y tras él sus marcas. Lanza `SyntaxError`.

    Una sentencia hecha sólo de cadenas no se ejecuta: es un docstring o una
    cadena suelta, y se salta."""
    ast.parse(texto)
    # Las líneas que ve `tokenize`: `str.splitlines` parte también en `\x0c` y
    # en ` `, y las columnas dejarían de casar.
    lineas = [linea.rstrip("\n") for linea in io.StringIO(texto).readlines()]
    tokens = _tokens(texto)
    hasta: dict[int, int] = {}
    for sentencia in _sentencias(tokens):
        if all(token.type == tokenize.STRING for token in sentencia):
            continue
        for token in sentencia:
            (fila, _), (ultima, columna) = token.start, token.end
            for intermedia in range(fila, ultima):
                hasta[intermedia] = len(lineas[intermedia - 1])
            hasta[ultima] = max(hasta.get(ultima, 0), columna)
    de_codigo = [lineas[fila - 1][: hasta[fila]] for fila in sorted(hasta)]
    return "\n".join([*de_codigo, *_marcas(tokens)])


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
