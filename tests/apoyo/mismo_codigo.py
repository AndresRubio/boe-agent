"""Comprueba que un cambio sólo tocó comentarios y docstrings.

    uv run python -m tests.apoyo.mismo_codigo BASE [RUTA ...]

Compara cada RUTA del árbol de trabajo con la de la revisión BASE; sin RUTA,
todos los `.py` que cambian frente a BASE, los nuevos también. Salida 0 si el
código es el mismo, 1 si alguno difiere (se nombra) y 2 si no había nada que
comparar o una RUTA no es un `.py`.

Código es el texto de cada línea hasta su último token, sin las cadenas sueltas
(que es lo que son los docstrings) ni los comentarios, más las marcas que
callan a ruff o a mypy, los comentarios de tipo y la declaración de
codificación, cada una en su línea.
Un espacio cambiado en una línea de código difiere, y añadir, quitar o mover
una marca también. Un programa que lea `__doc__` queda fuera de lo que esto
prueba, y un `# pragma: no cover` también: el repo no mide cobertura. Sólo
biblioteca estándar.
"""

from pathlib import Path
import argparse
import ast
import io
import os
import re
import subprocess
import sys
import tokenize

RAIZ = Path(__file__).resolve().parents[2]

#: Una marca tras su `#`, sin el motivo que la sigue: `noqa` (con `ruff:` o
#: `flake8:` delante calla el fichero entero), `type: ignore` y las órdenes
#: `mypy:`. Las mismas formas que reconoce `tests/guardas/test_supresiones.py`,
#: más las de mypy para el fichero.
_MARCA = re.compile(
    r"#\s*((?:(?:ruff|flake8):\s*)?(?i:noqa)(?::\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*)?"
    r"|type:\s*ignore(?:\[[^\]]*\])?"
    r"|mypy:\s*[a-z_-]+)"
)

#: Un comentario de tipo, que mypy lee como una anotación: `Any` calla lo que
#: venga de la variable. Sólo lo es el que abre el comentario, y cuenta hasta
#: el final de la línea, porque el tipo puede llevar un `#` dentro.
_DE_TIPO = re.compile(r"#\s*type:\s*(?!ignore\b)(\S.*)")

#: La declaración de codificación de PEP 263. Sólo vale en las dos primeras
#: líneas, y cambia cómo se leen los bytes del fichero.
_CODIFICACION = re.compile(r"#.*?coding[:=][ \t]*([-\w.]+)")

#: Los tokens que no son código: comentarios, saltos dentro de una sentencia y sangrías.
_SIN_PESO = frozenset(
    {tokenize.COMMENT, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
)

#: Separa una línea de código de las marcas de su comentario. No puede estar
#: en un fichero que `ast.parse` acepta.
_NULO = "\x00"


def _tokens(texto: str) -> list[tokenize.TokenInfo]:
    return list(tokenize.generate_tokens(io.StringIO(texto).readline))


def _marcas_por_fila(tokens: list[tokenize.TokenInfo]) -> dict[int, list[str]]:
    """Las marcas de cada línea que lleva alguna en su comentario. Un
    comentario de tipo y una declaración de codificación cuentan como marcas
    de su línea."""
    por_fila: dict[int, list[str]] = {}
    for token in tokens:
        if token.type != tokenize.COMMENT:
            continue
        marcas = _MARCA.findall(token.string)
        if de_tipo := _DE_TIPO.match(token.string):
            marcas.append(f"type: {de_tipo.group(1).rstrip()}")
        if token.start[0] <= 2 and (declarada := _CODIFICACION.match(token.string)):
            marcas.append(f"coding={declarada.group(1)}")
        if marcas:
            por_fila[token.start[0]] = marcas
    return por_fila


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
    token y con las marcas de su comentario, y al final las marcas de las
    líneas sin código. Lanza `SyntaxError`.

    Una sentencia hecha sólo de cadenas no se ejecuta: es un docstring o una
    cadena suelta, y se salta."""
    ast.parse(texto)
    # Las líneas que ve `tokenize`: `str.splitlines` parte también en `\x0c` y
    # en `\u2028`, y las columnas dejarían de casar.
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
    marcas = _marcas_por_fila(tokens)
    de_codigo = [
        _NULO.join([lineas[fila - 1][: hasta[fila]], *marcas.get(fila, [])])
        for fila in sorted(hasta)
    ]
    sueltas = sorted(marca for fila in marcas if fila not in hasta for marca in marcas[fila])
    return "\n".join([*de_codigo, *sueltas])


def entorno_sin_git() -> dict[str, str]:
    """El entorno sin las variables `GIT_*`. Bajo un gancho de git, `GIT_DIR`
    manda sobre `-C` y la orden miraría el repositorio del gancho."""
    return {nombre: valor for nombre, valor in os.environ.items() if not nombre.startswith("GIT_")}


def _git(raiz: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(raiz), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=entorno_sin_git(),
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
    analizador.add_argument("rutas", nargs="*", help="ficheros `.py`, relativos a la raíz del repo")
    analizador.add_argument("--raiz", type=Path, default=RAIZ, help=argparse.SUPPRESS)
    args = analizador.parse_args(argv)

    revision = _git(args.raiz, "rev-parse", "--verify", "--quiet", f"{args.base}^{{commit}}")
    if revision.returncode != 0:
        print(f"no existe la revisión {args.base}")
        return 2
    ajenas = [ruta for ruta in args.rutas if not ruta.endswith(".py")]
    if ajenas:
        for ruta in ajenas:
            print(f"no es un .py: {ruta}")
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
