"""Los dos scripts del Mac (diseño 2026-10-13-demo-aws §5, §9): sintaxis, el uso
de `demo.sh` sin tocar Pulumi ni AWS, y las negativas de `preparar.sh`."""

import shutil
import subprocess
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("script", ["preparar.sh", "demo.sh"])
def test_bash_acepta_la_sintaxis(script):
    subprocess.run(["bash", "-n", str(AQUI / script)], check=True)


@pytest.mark.parametrize("argumentos", [[], ["volar"]])
def test_demo_sin_orden_valida_dice_el_uso_y_sale_con_2(argumentos):
    r = subprocess.run([str(AQUI / "demo.sh"), *argumentos], capture_output=True, text=True)
    assert r.returncode == 2
    assert r.stderr.startswith("uso: demo.sh encender | apagar | estado | tunel")


@pytest.fixture
def repo(tmp_path):
    """Un repositorio mínimo con `preparar.sh` en su sitio y una migración."""
    (tmp_path / "despliegue" / "aws").mkdir(parents=True)
    shutil.copy(AQUI / "preparar.sh", tmp_path / "despliegue" / "aws" / "preparar.sh")
    (tmp_path / "migraciones").mkdir()
    (tmp_path / "migraciones" / "0001_base.sql").write_text("SELECT 1;\n")
    git = ["git", "-C", str(tmp_path), "-c", "user.name=prueba", "-c", "user.email=p@example.org"]
    subprocess.run(git[:3] + ["init", "-q"], check=True)
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-qm", "base"], check=True)
    return tmp_path


def preparar(repo):
    return subprocess.run(["bash", str(repo / "despliegue" / "aws" / "preparar.sh")],
                          capture_output=True, text=True)


def test_preparar_se_niega_con_cambios_sin_confirmar(repo):
    (repo / "migraciones" / "0001_base.sql").write_text("SELECT 2;\n")
    r = preparar(repo)
    assert r.returncode == 2
    assert "sin confirmar" in r.stderr
    assert not (repo / "despliegue" / "aws" / "salida").exists()


def test_preparar_sin_volcado_dice_como_hacerlo(repo):
    r = preparar(repo)
    assert r.returncode == 2
    assert "pg_dump -Fc --exclude-table=chunk" in r.stderr
    assert not (repo / "despliegue" / "aws" / "salida").exists()
