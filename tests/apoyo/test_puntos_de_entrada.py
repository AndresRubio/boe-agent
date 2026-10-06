"""Los puntos de entrada `python -m` viven todos en `comandos/` y son los que
`AGENTS.md` dice.

Dos hechos comprobables, no una lista copiada: la orden que `AGENTS.md`
ofrece (`grep -rn 'if __name__ == "__main__"' src/`) devuelve sólo ficheros
de `comandos/` y ninguno de `db/`, y la cifra que `AGENTS.md` afirma es la
real.
"""

from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).parents[2]
FUENTE = RAIZ / "src"

#: El `== "__main__"` literal evita casar una docstring que cite la orden.
PATRON_ESTRICTO = re.compile(r'^if __name__ == "__main__":$', re.MULTILINE)

NUMEROS = {
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "twenty-one": 21, "twenty-two": 22,
}


def _puntos_de_entrada() -> list[Path]:
    return sorted(
        p for p in FUENTE.rglob("*.py")
        if PATRON_ESTRICTO.search(p.read_text(encoding="utf-8"))
    )


def test_hay_puntos_de_entrada_que_contar():
    # Control positivo: sin él, un patrón roto pondría verde el resto
    # comparando cero contra cero.
    assert len(_puntos_de_entrada()) >= 6


def test_todos_viven_en_comandos_y_ninguno_en_db():
    for ruta in _puntos_de_entrada():
        assert ruta.parent.name == "comandos", ruta


def test_agents_md_afirma_la_cifra_real():
    texto = (RAIZ / "AGENTS.md").read_text(encoding="utf-8")
    m = re.search(r"\*\*([\w-]+) entry points\*\*", texto)
    assert m is not None, "AGENTS.md ya no afirma cuántos puntos de entrada hay"
    assert NUMEROS[m.group(1).lower()] == len(_puntos_de_entrada()), (
        f"AGENTS.md dice {m.group(1)} y hay {[p.stem for p in _puntos_de_entrada()]}"
    )
