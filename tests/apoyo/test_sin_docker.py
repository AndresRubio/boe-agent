"""La suite en una máquina sin Docker: lo que necesita la base se salta, y la
capa que no la necesita no la pide.

Cada prueba corre pytest en un proceso con `DOCKER_HOST` apuntando a un puerto
donde no escucha nadie, que es lo que ve quien clona el repositorio sin Docker."""

import os
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).parents[2]


def _pytest_sin_docker(*argumentos: str) -> subprocess.CompletedProcess[str]:
    entorno = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "BOE_"))}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *argumentos],
        cwd=RAIZ, env={**entorno, "DOCKER_HOST": "tcp://127.0.0.1:1"},
        capture_output=True, text=True, timeout=120, check=False)


def test_lo_que_pide_la_base_se_salta():
    hecho = _pytest_sin_docker("tests/db/test_cerrojo.py")
    assert hecho.returncode == 0, hecho.stdout[-2000:]
    assert re.search(r"\d+ skipped", hecho.stdout), hecho.stdout[-2000:]
    assert "passed" not in hecho.stdout and "error" not in hecho.stdout, hecho.stdout[-2000:]


def test_la_capa_sin_base_no_pide_la_base():
    """`-m "not db"` deja fuera lo que llega al contenedor aunque su prueba no
    lleve la marca: `test_registro_web.py` mezcla las dos clases."""
    hecho = _pytest_sin_docker("-m", "not db", "tests/web/test_registro_web.py")
    assert hecho.returncode == 0, hecho.stdout[-2000:]
    assert re.search(r"\d+ passed, \d+ deselected", hecho.stdout), hecho.stdout[-2000:]
    assert "skipped" not in hecho.stdout, hecho.stdout[-2000:]
