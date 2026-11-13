"""Prueba la imagen de contenedor de `despliegue/Dockerfile`: construye de verdad.

Por qué `git archive HEAD`: la imagen que el dueño fija sale de un commit y las
ediciones sin commitear nunca entran en ella; la prueba construye igual, así que
ve el Dockerfile y los ficheros del último commit.
"""

import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.imagen

RAIZ = Path(__file__).resolve().parents[2]


def _docker_alcanzable() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


if not _docker_alcanzable():
    pytest.skip("docker no está al alcance", allow_module_level=True)


def _construir(etiqueta: str, objetivo: str | None) -> None:
    """Construye la imagen desde `git archive HEAD` por la entrada estándar."""
    archivo = subprocess.run(
        ["git", "archive", "HEAD"], cwd=RAIZ, capture_output=True, check=True
    ).stdout
    orden = ["docker", "build", "-f", "despliegue/Dockerfile", "-t", etiqueta]
    if objetivo is not None:
        orden += ["--target", objetivo]
    orden.append("-")
    resultado = subprocess.run(orden, input=archivo, capture_output=True)
    assert resultado.returncode == 0, resultado.stderr.decode(errors="replace")[-2000:]


def _borrar(etiqueta: str) -> None:
    subprocess.run(["docker", "rmi", "-f", etiqueta], capture_output=True)


@pytest.fixture(scope="module")
def etiqueta_tuberia() -> Iterator[str]:
    etiqueta = f"boe-tuberia-prueba:{uuid.uuid4().hex[:12]}"
    try:
        _construir(etiqueta, "tuberia")
        yield etiqueta
    finally:
        _borrar(etiqueta)


def _correr(etiqueta: str, *orden: str) -> str:
    resultado = subprocess.run(
        ["docker", "run", "--rm", "--network", "none", etiqueta, *orden],
        capture_output=True,
        text=True,
    )
    assert resultado.returncode == 0, resultado.stderr[-2000:]
    return resultado.stdout


def test_la_imagen_trae_las_migraciones_del_repositorio(etiqueta_tuberia: str) -> None:
    de_la_imagen = set(_correr(etiqueta_tuberia, "ls", "/app/migraciones").split())
    del_repositorio = {p.name for p in (RAIZ / "migraciones").iterdir()}
    assert de_la_imagen == del_repositorio


def test_la_imagen_trae_pg_dump_16(etiqueta_tuberia: str) -> None:
    assert _correr(etiqueta_tuberia, "pg_dump", "--version").startswith("pg_dump (PostgreSQL) 16")


def test_la_imagen_resuelve_la_zona_de_madrid(etiqueta_tuberia: str) -> None:
    codigo = (
        "from boe_agent.dominio.calendario import hoy_en_madrid; "
        "from zoneinfo import ZoneInfo; print(ZoneInfo('Europe/Madrid')); print(hoy_en_madrid())"
    )
    salida = _correr(etiqueta_tuberia, "uv", "run", "--no-sync", "python", "-c", codigo)
    assert "Europe/Madrid" in salida


def test_el_directorio_de_migraciones_por_defecto_existe(etiqueta_tuberia: str) -> None:
    codigo = (
        "from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO as d; "
        "print(d, d.is_dir())"
    )
    salida = _correr(etiqueta_tuberia, "uv", "run", "--no-sync", "python", "-c", codigo)
    assert salida.split() == ["/app/migraciones", "True"]


def test_el_objetivo_por_defecto_es_la_web() -> None:
    etiqueta = f"boe-web-prueba:{uuid.uuid4().hex[:12]}"
    try:
        _construir(etiqueta, None)
        salida = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{json .Config.Cmd}}", etiqueta],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert "boe_agent.comandos.web" in salida
        assert "boe_agent.comandos.tuberia" not in salida
    finally:
        _borrar(etiqueta)
