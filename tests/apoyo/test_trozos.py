"""Cada test cae en un solo trozo: los trabajos del CI suman la suite entera, sin perder ninguno."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.apoyo.trozos import VARIABLE, leer_trozo, pertenece

RAIZ = Path(__file__).resolve().parents[2]
MUESTRA = "tests/guardas"
IDS = [f"tests/x.py::test_{i}" for i in range(4000)]


def test_sin_variable_no_hay_trozo() -> None:
    assert leer_trozo(None) is None


@pytest.mark.parametrize("valor, trozo", (("1/1", (1, 1)), ("2/4", (2, 4)), ("4/4", (4, 4)),
                                          ("10/12", (10, 12))))
def test_lee_el_numero_y_el_total(valor: str, trozo: tuple[int, int]) -> None:
    assert leer_trozo(valor) == trozo


@pytest.mark.parametrize("malo", ("", "4", "/4", "2/", "0/4", "5/4", "1/0", "a/b", "1/4 ", " 1/4",
                                  "-1/4", "1/4/4", "01/4", "1/04"))
def test_un_valor_mal_escrito_se_rechaza_nombrando_la_variable(malo: str) -> None:
    with pytest.raises(ValueError, match=VARIABLE):
        leer_trozo(malo)


def test_cada_test_cae_en_un_solo_trozo() -> None:
    for nodeid in IDS:
        assert sum(pertenece(nodeid, n, 4) for n in (1, 2, 3, 4)) == 1, nodeid


def test_el_trozo_de_un_test_es_el_mismo_en_cualquier_proceso() -> None:
    """Fijado a mano: `hash()` cambia de un proceso a otro, y entonces cada worker de xdist y
    cada trabajo del CI repartiría distinto, con tests en ningún trozo o en dos."""
    assert [n for n in (1, 2, 3, 4) if pertenece("tests/x.py::test_0", n, 4)] == [1]


def test_los_trozos_salen_parejos() -> None:
    """Para eso se parte la suite: un trozo con casi todo no acortaría nada."""
    for n in (1, 2, 3, 4):
        assert 900 < sum(pertenece(nodeid, n, 4) for nodeid in IDS) < 1100


def _pytest(trozo: str | None, *argumentos: str) -> subprocess.CompletedProcess[str]:
    """pytest de verdad, sin la variable salvo que se pida: en un trabajo del CI este proceso
    ya la lleva."""
    entorno = {clave: valor for clave, valor in os.environ.items() if clave != VARIABLE}
    if trozo is not None:
        entorno[VARIABLE] = trozo
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *argumentos, MUESTRA],
        cwd=RAIZ, env=entorno, capture_output=True, text=True,
    )


def _ids(trozo: str | None) -> set[str]:
    salida = _pytest(trozo, "--collect-only", "-q").stdout
    return {linea for linea in salida.splitlines() if "::" in linea}


def test_los_trozos_suman_la_coleccion_entera_sin_repetir() -> None:
    entera = _ids(None)
    uno, dos = _ids("1/2"), _ids("2/2")
    assert entera, "la muestra no recogió ningún test"
    assert uno | dos == entera
    assert not uno & dos


def test_un_trozo_dice_cuantos_tests_deja_fuera() -> None:
    """Sin workers, para quien repite un trozo en local. Con workers, xdist no lo cuenta: lo
    que dice cuántos corren es su cabecera, `2 workers [1295 items]`."""
    fuera = len(_ids(None)) - len(_ids("1/2"))
    assert f"({fuera} deselected)" in _pytest("1/2", "--collect-only", "-q").stdout


@pytest.mark.parametrize("workers", ((), ("-n", "2")), ids=("sin_workers", "con_workers"))
def test_un_trozo_mal_escrito_para_la_corrida_con_su_mensaje(workers: tuple[str, ...]) -> None:
    """Con workers también: fallando sólo al recoger, xdist acababa en un `INTERNALERROR` tras
    14 s, con código 3 (medido el 2026-11-04)."""
    corrida = _pytest("5/4", *workers)
    assert corrida.returncode == pytest.ExitCode.USAGE_ERROR
    assert VARIABLE in corrida.stderr
