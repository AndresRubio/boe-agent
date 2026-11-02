"""`compose.sh`, la orden de compose de la instancia (diseño 2026-10-29-registro-cloudwatch
§5, §8): qué ficheros pasa a `docker compose` según el interruptor de CloudWatch. Un
`docker` de mentira apunta su carpeta y sus argumentos, uno por línea, y una carpeta
temporal hace de /opt/boe-demo (`BOE_DEMO_RAIZ`)."""

import os
import subprocess
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parents[1]
BASE = ["-f", "despliegue/docker-compose.demo.yml", "-f", "despliegue/compose.aws.yml"]
CLOUDWATCH = ["-f", "despliegue/compose.cloudwatch.yml"]


@pytest.fixture
def instancia(tmp_path):
    """Corre `compose.sh` con `cloudwatch` según `interruptor` (None: sin fichero) y
    devuelve el proceso y lo que vio `docker` (None si no lo llamó): su carpeta y sus
    argumentos."""
    raiz = tmp_path / "boe-demo"
    (raiz / "repo").mkdir(parents=True)
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    docker = stubs / "docker"
    docker.write_text('#!/bin/bash\nprintf "%s\\n" "$PWD" "$@" >"$LLAMADAS"\n')
    docker.chmod(0o755)
    llamadas = tmp_path / "llamadas"

    def correr(*argumentos, interruptor=None):
        if interruptor is not None:
            (raiz / "cloudwatch").write_text(interruptor)
        entorno = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}",
                   "LLAMADAS": str(llamadas), "BOE_DEMO_RAIZ": str(raiz)}
        r = subprocess.run([str(AQUI / "compose.sh"), *argumentos], capture_output=True,
                           text=True, env=entorno, timeout=30)
        vistos = llamadas.read_text().splitlines() if llamadas.exists() else None
        return r, vistos

    correr.raiz = raiz
    return correr


def test_bash_acepta_la_sintaxis():
    subprocess.run(["bash", "-n", str(AQUI / "compose.sh")], check=True)


def test_git_lo_guarda_ejecutable():
    # La instancia lo recibe en un clon del bundle, con el modo que git guardó.
    salida = subprocess.run(["git", "-C", str(AQUI), "ls-files", "-s", "compose.sh"],
                            check=True, capture_output=True, text=True).stdout
    assert salida.startswith("100755 ")


@pytest.mark.parametrize(("interruptor", "ficheros"), [
    ("si\n", BASE + CLOUDWATCH), (None, BASE + CLOUDWATCH), ("no\n", BASE)])
def test_el_interruptor_decide_los_ficheros(instancia, interruptor, ficheros):
    r, vistos = instancia("ps", interruptor=interruptor)
    assert r.returncode == 0, r.stderr
    assert Path(vistos[0]).resolve() == (instancia.raiz / "repo").resolve()
    assert vistos[1:] == ["compose", "--env-file", f"{instancia.raiz}/claves.env",
                          *ficheros, "ps"]


@pytest.mark.parametrize("interruptor", ["", "sí\n", "SI\n", "si no\n", "quiza\n"])
def test_un_interruptor_que_no_dice_si_ni_no_sale_con_2_sin_llamar_a_docker(
        instancia, interruptor):
    r, vistos = instancia("up", "-d", "web", interruptor=interruptor)
    assert r.returncode == 2
    assert "sólo vale si o no" in r.stderr
    assert vistos is None


def test_los_argumentos_llegan_tal_cual(instancia):
    r, vistos = instancia("exec", "-T", "web", "echo", "dos palabras", "", interruptor="no\n")
    assert r.returncode == 0, r.stderr
    assert vistos[-5:] == ["-T", "web", "echo", "dos palabras", ""]
