"""Los puntos de entrada `python -m` viven todos en `comandos/` y son los que
`AGENTS.md` dice.

Dos hechos comprobables, no una lista copiada: la orden que `AGENTS.md`
ofrece (`grep -rn 'if __name__ == "__main__"' src/`) devuelve sólo ficheros
de `comandos/` y ninguno de `db/`, y la cifra que `AGENTS.md` afirma es la
real.

Y uno más: todos contestan a `--help` sin hacer nada.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).parents[2]
FUENTE = RAIZ / "src"

#: El `== "__main__"` literal evita casar una docstring que cite la orden.
PATRON_ESTRICTO = re.compile(r'^if __name__ == "__main__":$', re.MULTILINE)

NUMEROS = {
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "twenty-one": 21, "twenty-two": 22,
    "twenty-three": 23,
}


def _puntos_de_entrada() -> list[Path]:
    return sorted(
        p for p in FUENTE.rglob("*.py")
        if PATRON_ESTRICTO.search(p.read_text(encoding="utf-8"))
    )


def _correr(comando: str, *argumentos: str) -> subprocess.CompletedProcess[str]:
    """`python -m boe_agent.comandos.<comando>` sin ninguna variable `BOE_*`: si
    la opción no parase el comando, moriría sin base a la que conectar y sin
    haber pedido nada a la fuente."""
    entorno = {k: v for k, v in os.environ.items() if not k.startswith("BOE_")}
    return subprocess.run(
        [sys.executable, "-m", f"boe_agent.comandos.{comando}", *argumentos],
        capture_output=True, text=True, timeout=120, check=False, env=entorno)


@pytest.mark.parametrize("comando", [p.stem for p in _puntos_de_entrada()])
def test_help_dice_el_uso_y_no_corre_el_comando(comando):
    hecho = _correr(comando, "--help")
    assert hecho.returncode == 0, hecho.stderr
    # `argparse`, que sólo usa `web`, escribe «usage:».
    assert hecho.stdout.startswith(("uso:", "usage:")), hecho.stdout
    assert f"python -m boe_agent.comandos.{comando}" in hecho.stdout


@pytest.mark.parametrize("comando", [
    "convocantes", "entidades", "organos", "rutas", "taxonomias"])
def test_un_comando_que_escribe_y_no_lleva_argumentos_rechaza_los_que_sobran(comando):
    """`entidades 2025-01` no recalcula enero: recalcularía la tabla entera."""
    hecho = _correr(comando, "2025-01")
    assert hecho.returncode == 1
    assert "uso:" in hecho.stderr and "DsnAusente" not in hecho.stderr, hecho.stderr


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
