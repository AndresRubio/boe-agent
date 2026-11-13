"""Las comprobaciones automáticas (gancho de git, trabajo de GitHub Actions y la
capa de humo que `AGENTS.md` y `pruebas.md` escriben en literal) siguen haciendo
lo que dicen: ruff, mypy y la suite sin red.

Los ficheros se leen como texto: el proyecto no depende de un lector de YAML, y
lo que se fija es una línea por comando, que el texto dice sin ambigüedad."""

import os
import re
import shlex
import tomllib
from pathlib import Path

from tests.apoyo.trozos import VARIABLE

RAIZ = Path(__file__).resolve().parents[2]
GANCHO = RAIZ / ".githooks" / "pre-commit"
FLUJO = RAIZ / ".github" / "workflows" / "comprobaciones.yml"
VERSION_PYTHON = RAIZ / ".python-version"
PYPROJECT = RAIZ / "pyproject.toml"
AGENTS = RAIZ / "AGENTS.md"
PRUEBAS = RAIZ / "docs" / "superpowers" / "specs" / "pruebas.md"


def lineas_de_comandos(texto: str) -> list[str]:
    """Las líneas sin comentarios, recortadas, para buscar comandos enteros."""
    return [linea.strip() for linea in texto.splitlines()
            if linea.strip() and not linea.strip().startswith("#")]


def test_el_gancho_existe_y_es_ejecutable() -> None:
    """Git sólo lanza un gancho que existe y tiene el bit de ejecución."""
    assert GANCHO.is_file()
    assert os.access(GANCHO, os.X_OK)


def test_el_gancho_empieza_con_shebang_y_corta_al_primer_fallo() -> None:
    """Sin `set -e`, un ruff que falla no impediría que mypy dejara pasar el commit."""
    lineas = lineas_de_comandos(GANCHO.read_text(encoding="utf-8"))
    assert GANCHO.read_text(encoding="utf-8").startswith("#!/bin/sh\n")
    assert "set -e" in lineas


def test_el_gancho_corre_ruff_y_mypy_y_no_la_suite() -> None:
    """Sólo lo rápido: la suite tarda y necesita Docker, va en el trabajo de CI."""
    lineas = lineas_de_comandos(GANCHO.read_text(encoding="utf-8"))
    assert "uv run --frozen ruff check" in lineas
    assert "uv run --frozen mypy" in lineas
    assert not any("pytest" in linea for linea in lineas)


def test_el_flujo_corre_ruff_mypy_y_la_suite_sin_red() -> None:
    """Los tres comandos que AGENTS.md pide que pasen antes de dar algo por hecho."""
    lineas = lineas_de_comandos(FLUJO.read_text(encoding="utf-8"))
    assert "- run: uv run ruff check" in lineas
    assert "- run: uv run mypy" in lineas
    assert "- run: uv run pytest -n auto" in lineas


def test_los_trabajos_del_flujo_cubren_todos_los_trozos() -> None:
    """Los trozos parten la suite por el nombre del test (`tests/apoyo/trozos.py`): si la lista
    no fuera de 1 a M, los tests de los trozos que faltan no correrían en ningún trabajo, y el
    flujo seguiría en verde. Con `fail-fast: false`, un fallo no cancela los otros trozos y
    se ven todos los tests rojos, como cuando la suite era un solo trabajo."""
    texto = FLUJO.read_text(encoding="utf-8")
    lista = re.search(r"^\s*trozo: \[([0-9, ]+)\]$", texto, re.MULTILINE)
    total = re.search(rf"^\s*{VARIABLE}: \$\{{\{{ matrix\.trozo \}}\}}/([0-9]+)$", texto, re.MULTILINE)
    assert lista and total, "el flujo ya no escribe la lista de trozos o su total"
    assert [int(n) for n in lista[1].split(",")] == list(range(1, int(total[1]) + 1))
    assert "fail-fast: false" in lineas_de_comandos(texto)


def test_el_flujo_instala_con_el_bloqueo_y_sin_fijar_otro_python() -> None:
    """`--locked` falla si `uv.lock` no casa con `pyproject.toml`; el Python sale de `.python-version`."""
    texto = FLUJO.read_text(encoding="utf-8")
    assert "- run: uv sync --extra dev --locked" in lineas_de_comandos(texto)
    assert "python-version:" not in texto
    assert "actions/setup-python" not in texto


def test_el_flujo_nunca_lanza_las_pruebas_contra_la_api_real() -> None:
    """`-m red` pega a BDNS y BOE, que son servicios públicos: sólo lo lanza la dueña."""
    texto = FLUJO.read_text(encoding="utf-8")
    assert "-m red" not in texto
    assert "-m modelo" not in texto


def test_el_flujo_corre_en_push_y_pull_request_con_permisos_minimos() -> None:
    """Lectura del repositorio y nada más; y una ejecución nueva cancela la anterior de la misma rama."""
    lineas = lineas_de_comandos(FLUJO.read_text(encoding="utf-8"))
    assert "push:" in lineas
    assert "pull_request:" in lineas
    assert "permissions:" in lineas
    assert "contents: read" in lineas
    assert "concurrency:" in lineas
    assert "cancel-in-progress: true" in lineas


def test_el_flujo_fija_cada_accion_a_una_version() -> None:
    """Un `@main` o sin versión cambiaría bajo los pies del repositorio. `actions/checkout`
    mantiene la etiqueta de su versión mayor. `setup-uv` dejó de publicarla en su v8.0.0 y
    sólo saca versiones inmutables, así que su línea lleva la versión entera. Se compara el
    conjunto de todos los `uses:`, abran el paso (`- uses:`) o vayan bajo un `- name:`: un
    trabajo que se quedara en una versión vieja, o una acción nueva que nadie ha aceptado,
    lo ponen en rojo."""
    lineas = lineas_de_comandos(FLUJO.read_text(encoding="utf-8"))
    usos = {uso[1].strip("\"'") for linea in lineas
            if (uso := re.match(r"(?:- )?uses:\s*(.+)$", linea))}
    assert usos == {"actions/checkout@v7", "astral-sh/setup-uv@v10.3.3"}


def test_python_version_es_3_12_y_casa_con_mypy_y_ruff() -> None:
    """El CI toma el Python de `.python-version`; mypy y ruff deben mirar a la misma versión."""
    version = VERSION_PYTHON.read_text(encoding="utf-8").strip()
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]
    assert version == "3.12"
    assert config["mypy"]["python_version"] == version
    assert config["ruff"]["target-version"] == "py" + version.replace(".", "")


def test_la_capa_de_humo_excluye_lo_de_addopts_mas_db() -> None:
    """`AGENTS.md` y `pruebas.md` escriben la capa de humo con sus marcas en
    literal, y un `-m` en la línea de órdenes sustituye al de `addopts`: si
    `addopts` ganara una marca nueva y los documentos no, la capa de humo
    documentada correría esos tests sin que nada lo delatara."""
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]
    addopts = shlex.split(config["pytest"]["ini_options"]["addopts"])
    esperada = "not db and " + addopts[addopts.index("-m") + 1]
    for doc in (AGENTS, PRUEBAS):
        expresiones = re.findall(r"-m ([\"'])(.+?)\1", doc.read_text(encoding="utf-8"))
        assert expresiones, f"{doc.name} ya no escribe la capa de humo"
        for _, expresion in expresiones:
            assert expresion == esperada, f"{doc.name}: {expresion!r} != {esperada!r}"


def test_los_tests_red_y_modelo_siguen_deseleccionados() -> None:
    """La confesión del 2026-10-28: `pytest -n auto -q` no imprime la cuenta de
    deseleccionados, así que si alguien quitara el `addopts` los tests `red`
    (BDNS y BOE en vivo) correrían sin que la salida lo delatara."""
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]
    addopts = config["pytest"]["ini_options"]["addopts"]
    assert "not red" in addopts and "not modelo" in addopts


def test_el_flujo_corre_tambien_la_suite_de_aws_con_su_bloqueo() -> None:
    """`despliegue/aws` es otro proyecto de uv (pulumi): la suite de la raíz no lo recoge.
    Con `ubuntu:latest` descargada, las pruebas del arranque corren en vez de saltarse."""
    lineas = lineas_de_comandos(FLUJO.read_text(encoding="utf-8"))
    pasos = [
        "- run: docker pull ubuntu:latest",
        "- run: uv --directory despliegue/aws sync --locked",
        "- run: uv --directory despliegue/aws run pytest",
    ]
    assert all(paso in lineas for paso in pasos), pasos
    assert [lineas.index(paso) for paso in pasos] == sorted(lineas.index(paso) for paso in pasos)
    assert "uv --directory despliegue/aws run pytest" in AGENTS.read_text(encoding="utf-8")
