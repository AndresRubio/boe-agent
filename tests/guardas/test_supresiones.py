"""Cada `noqa` y cada `type: ignore` nombra su código y dice por qué (`AGENTS.md`).

La regla estaba escrita y nadie la comprobaba: en T2a dos `# noqa: S608` sin
razón pasaron las dos revisiones de la unidad (retro del 2026-11-13). Ruff, con
RUF100, ya rechaza un `noqa` que no suprime nada, y mypy, con
`warn_unused_ignores`, un `type: ignore` sobrante; esta guarda pide la razón.

Las dos formas que acepta, en la misma línea que la supresión:

- `# noqa: B023 -- la razón`, como las que ya había;
- `# type: ignore[arg-type]  # la razón`, en un comentario aparte, porque mypy
  da por inválido un `type: ignore` seguido de otra cosa que no sea `#`.

Sólo cuentan los comentarios de verdad (`tokenize`), así que un `noqa` dentro de
una cadena, como los ejemplos de abajo, no la dispara. Recorre lo mismo que
ruff: todo el árbol menos `docs/` y los directorios ocultos.
"""

from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
FUERA = {"docs"}

#: Dónde empieza una supresión dentro de un comentario.
SUPRESION = re.compile(r"#\s*(?:(?:ruff|flake8):\s*)?(?i:noqa)\b|#\s*type:\s*ignore\b")
#: Una supresión bien escrita, leída desde su `#`.
_CODIGOS_RUFF = r"[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*"
_CODIGOS_MYPY = r"[a-z0-9-]+(?:\s*,\s*[a-z0-9-]+)*"
BIEN_ESCRITA = re.compile(
    rf"#\s*(?:(?:ruff|flake8):\s*)?(?i:noqa):\s*{_CODIGOS_RUFF}\s+--\s+\S"
    rf"|#\s*type:\s*ignore\[{_CODIGOS_MYPY}\]\s*#\s*(?!(?i:noqa)\b|type:)\S"
)


def mal_escritas(comentario: str) -> list[str]:
    """Las supresiones de `comentario` sin código o sin razón, desde su `#`."""
    return [
        comentario[m.start():]
        for m in SUPRESION.finditer(comentario)
        if not BIEN_ESCRITA.match(comentario, m.start())
    ]


def _comentarios(texto: str) -> list[tuple[int, str]]:
    return [
        (token.start[0], token.string)
        for token in tokenize.generate_tokens(io.StringIO(texto).readline)
        if token.type == tokenize.COMMENT
    ]


def _ficheros() -> list[Path]:
    return sorted(
        ruta
        for carpeta in RAIZ.iterdir()
        if carpeta.is_dir() and not carpeta.name.startswith(".") and carpeta.name not in FUERA
        for ruta in carpeta.rglob("*.py")
        if not any(parte.startswith(".") for parte in ruta.relative_to(RAIZ).parts)
    )


def _supresiones() -> list[tuple[str, int, str]]:
    return [
        (ruta.relative_to(RAIZ).as_posix(), linea, comentario)
        for ruta in _ficheros()
        for linea, comentario in _comentarios(ruta.read_text(encoding="utf-8"))
        if SUPRESION.search(comentario)
    ]


@pytest.mark.parametrize("comentario", [
    "# noqa: F401 -- `conn` es una fixture",
    "# noqa: B023, E501 -- ídem",
    "# noqa:E402 -- tras FIXTURES",
    "# type: ignore[arg-type]  # `object()` hace de conexión y nunca se usa",
    "# type: ignore[call-overload, arg-type]  # la razón",
    "# type: ignore[arg-type]  # la razón  # noqa: E501 -- otra razón",
    "# un comentario que habla del noqa de arriba",
])
def test_una_supresion_con_codigo_y_razon_pasa(comentario):
    assert mal_escritas(comentario) == []


@pytest.mark.parametrize("comentario", [
    "# noqa",
    "# noqa: F401",
    "# noqa: F401 --",
    "# noqa: F401 (mutación)",
    "# NOQA: F401",
    "# ruff: noqa",
    "# ruff: noqa: E501",
    "# type: ignore",
    "# type: ignore[arg-type]",
    "# type: ignore[arg-type] -- mypy no lee esto como supresión",
    "# type: ignore[arg-type]  # noqa: F401 -- la razón es de otra",
])
def test_una_supresion_sin_codigo_o_sin_razon_no_pasa(comentario):
    assert mal_escritas(comentario) != []


def test_el_recorrido_llega_a_las_supresiones_de_src_y_de_tests():
    """Control positivo: con la ruta o la expresión mal puestas no se leería
    ninguna, y la prueba de abajo pasaría sin mirar nada."""
    rutas = {ruta for ruta, _, _ in _supresiones()}
    assert {
        "src/boe_agent/comandos/evaluar_preguntas.py",
        "src/boe_agent/db/concesiones_versionadas.py",
        "tests/fixtures/test_poblaciones.py",
    } <= rutas
    assert not any(ruta.startswith("docs/") for ruta in rutas)


def test_cada_supresion_nombra_su_codigo_y_dice_por_que():
    faltas = [
        f"{ruta}:{linea}: {mal}"
        for ruta, linea, comentario in _supresiones()
        for mal in mal_escritas(comentario)
    ]
    assert faltas == [], (
        "Escribe `# noqa: CODIGO -- razón`, o `# type: ignore[codigo]  # razón`:\n"
        + "\n".join(faltas)
    )
