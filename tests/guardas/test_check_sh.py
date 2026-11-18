"""`scripts/check.sh` guarda la salida entera de cada corrida, y una que falla dice dónde.

El script corre de verdad contra un `uv` falso delante en el PATH, que imprime una línea y
falla en el paso cuyo texto contiene `UV_FALSO_FALLA` (`mypy`, `pytest`). Se copia a un
repositorio de `tmp_path` porque se sitúa por su propia ruta y apunta en el directorio de git
de ese repositorio. También se comprueba el sello por árbol, porque la salida al registro
reescribió sus dos caminos de salida.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None or shutil.which("git") is None,
                                reason="hacen falta bash y git")

UV_FALSO = """#!/bin/sh
case "$*" in
  *"${UV_FALSO_FALLA:-ningún paso falla}"*)
    echo "FAILED tests/x/test_y.py::test_z - assert 1 == 2"
    exit 1 ;;
esac
echo "uv falso: $*"
"""


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy2(RAIZ / "scripts" / "check.sh", repo / "scripts" / "check.sh")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    # Sin índice el script no puede calcular el árbol y no deja sello.
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    uv = tmp_path / "bin" / "uv"
    uv.parent.mkdir()
    uv.write_text(UV_FALSO, encoding="utf-8")
    uv.chmod(0o755)
    return repo


def correr(repo: Path, falla: str | None, forzar: bool = True) -> subprocess.CompletedProcess[str]:
    # Sin las `GIT_*` de fuera: dentro de un gancho de git apuntarían al repositorio de verdad.
    entorno = {k: v for k, v in os.environ.items()
               if not k.startswith("GIT_") and k != "UV_FALSO_FALLA"}
    entorno["PATH"] = f"{repo.parent / 'bin'}{os.pathsep}{os.environ['PATH']}"
    if falla:
        entorno["UV_FALSO_FALLA"] = falla
    assert BASH is not None
    orden = [BASH, str(repo / "scripts" / "check.sh")] + (["--force"] if forzar else [])
    return subprocess.run(orden, env=entorno, capture_output=True, text=True, timeout=60)


def registro(repo: Path) -> str:
    return (repo / ".git" / "boe-agent-check.log").read_text(encoding="utf-8")


def sellos(repo: Path) -> list[Path]:
    carpeta = repo / ".git" / "boe-agent-checked"
    return list(carpeta.iterdir()) if carpeta.exists() else []


def test_una_corrida_que_falla_dice_al_final_donde_esta_su_salida(repo):
    r = correr(repo, falla="pytest")
    assert r.returncode == 1
    ultima = r.stdout.splitlines()[-1]
    assert ultima.startswith("==> full output: ")
    ruta = Path(ultima.removeprefix("==> full output: "))
    assert ruta.resolve() == (repo / ".git" / "boe-agent-check.log").resolve()
    texto = registro(repo)
    assert texto.startswith("==> tree ")
    assert "FAILED tests/x/test_y.py::test_z" in texto
    assert "==> failed:" in texto


def test_tras_un_paso_que_falla_corren_los_demas(repo):
    r = correr(repo, falla="mypy")
    assert r.returncode == 1
    assert "uv falso: run --locked --extra dev pytest" in registro(repo)


def test_una_corrida_que_pasa_deja_su_salida_y_su_sello(repo):
    r = correr(repo, falla=None)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "full output" not in r.stdout
    texto = registro(repo)
    assert "uv falso: run --locked --extra dev mypy" in texto
    assert "==> all checks passed" in texto
    assert len(sellos(repo)) == 1


def test_un_arbol_que_ya_paso_no_vuelve_a_correr(repo):
    correr(repo, falla=None)
    r = correr(repo, falla="pytest", forzar=False)
    assert r.returncode == 0
    assert r.stdout.startswith("==> already checked")
    assert "FAILED" not in registro(repo)


def test_una_corrida_forzada_que_falla_retira_el_sello(repo):
    correr(repo, falla=None)
    assert len(sellos(repo)) == 1
    assert correr(repo, falla="pytest").returncode == 1
    assert sellos(repo) == []


def test_cada_corrida_empieza_su_registro(repo):
    """El registro es el de la última corrida, no la suma de todas."""
    correr(repo, falla="pytest")
    correr(repo, falla=None)
    texto = registro(repo)
    assert "FAILED" not in texto
    assert texto.count("==> tree ") == 1
