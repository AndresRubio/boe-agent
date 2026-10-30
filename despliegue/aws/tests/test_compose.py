"""La composición de la demo en AWS: el fichero base más `compose.aws.yml`, con y sin
`compose.cloudwatch.yml` (diseño 2026-10-13-demo-aws §4, §9; diseño 2026-10-29-registro-cloudwatch
§5, §8). Sólo `docker compose config`: lee y funde los ficheros, no arranca nada ni descarga
ninguna imagen."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import infra

DESPLIEGUE = Path(__file__).resolve().parents[2]
GIB = 1024**3

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="sin docker")


#: El registro de Docker rotado: 5 ficheros de 10 MB por contenedor (DC-6).
ROTADO = {"driver": "json-file", "options": {"max-size": "10m", "max-file": "5"}}


def componer(entorno: Path, *ficheros: str) -> subprocess.CompletedProcess:
    """`docker compose config` sobre el fichero base, `compose.aws.yml` y `ficheros`."""
    rutas = ["docker-compose.demo.yml", "compose.aws.yml", *ficheros]
    return subprocess.run(
        ["docker", "compose", "--env-file", str(entorno),
         *[a for f in rutas for a in ("-f", str(DESPLIEGUE / f))], "config", "--format", "json"],
        capture_output=True, text=True)


@pytest.fixture(scope="module")
def claves(tmp_path_factory):
    entorno = tmp_path_factory.mktemp("compose") / "claves.env"
    entorno.write_text(f"BOE_DEMO_MODELO={infra.MODELO}\nBOE_DEMO_REGION=eu-west-1\n")
    return entorno


@pytest.fixture(scope="module", params=["sin_cloudwatch", "con_cloudwatch"])
def servicios(request, claves):
    """Las dos fusiones que corre la instancia: lo de abajo vale en las dos."""
    extra = ("compose.cloudwatch.yml",) if request.param == "con_cloudwatch" else ()
    r = componer(claves, *extra)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["services"]


def test_son_los_tres_servicios(servicios):
    assert sorted(servicios) == ["db", "ollama", "web"]


def test_ningun_puerto_sale_de_localhost(servicios):
    for nombre, servicio in servicios.items():
        for puerto in servicio.get("ports") or []:
            # `.get`: un puerto corto ("8000:8000") no trae host_ip y debe fallar con el nombre.
            assert puerto.get("host_ip") == "127.0.0.1", nombre
    assert not servicios["ollama"].get("ports")


def test_los_tres_se_reinician_solos(servicios):
    assert {n: s.get("restart") for n, s in servicios.items()} == {
        "db": "unless-stopped", "ollama": "unless-stopped", "web": "unless-stopped"}


def test_los_limites_de_memoria_caben_en_7_gib(servicios):
    limites = {n: int(s["mem_limit"]) for n, s in servicios.items()}
    assert limites == {"db": 2 * GIB, "ollama": 4 * GIB, "web": 1 * GIB}
    assert sum(limites.values()) <= 7 * GIB


def test_la_web_habla_con_el_ollama_de_la_instancia_y_lo_espera(servicios):
    web = servicios["web"]
    assert web["environment"]["BOE_DEMO_MODELO_URL"] == "http://ollama:11434"
    assert web["environment"]["BOE_DEMO_MODELO"] == infra.MODELO
    assert web["depends_on"]["ollama"]["condition"] == "service_healthy"
    assert web["depends_on"]["db"]["condition"] == "service_healthy"


def test_ollama_es_la_version_medida_y_guarda_sus_modelos(servicios):
    ollama = servicios["ollama"]
    assert ollama["image"] == "ollama/ollama:0.35.1"
    # El volumen con nombre, no uno anónimo ni una carpeta: sobrevive a `up` y a `rm`.
    assert [(v["type"], v["source"], v["target"]) for v in ollama["volumes"]] == [
        ("volume", "ollama_modelos", "/root/.ollama")]


def test_ollama_esta_sano_cuando_contesta_ollama_list(servicios):
    # La web lo espera (`service_healthy`) y `up --wait` también.
    assert servicios["ollama"]["healthcheck"]["test"] == ["CMD", "ollama", "list"]


def test_la_base_tiene_15_min_para_restaurar_la_copia(servicios):
    # `up --wait --wait-timeout 900` no puede esperar más de lo que el healthcheck aguante.
    salud = servicios["db"]["healthcheck"]
    assert salud["start_period"] == "15m0s"
    # Se funde con el del fichero base: su `test` sigue ahí.
    assert salud["test"] == ["CMD-SHELL", "pg_isready -h 127.0.0.1 -U boe -d boe"]


def test_sin_cloudwatch_los_tres_rotan_su_registro(claves):
    r = componer(claves)
    assert r.returncode == 0, r.stderr
    assert {n: s.get("logging") for n, s in json.loads(r.stdout)["services"].items()} == {
        "db": ROTADO, "ollama": ROTADO, "web": ROTADO}


def test_con_cloudwatch_la_web_escribe_en_el_grupo_y_las_otras_rotan(claves):
    r = componer(claves, "compose.cloudwatch.yml")
    assert r.returncode == 0, r.stderr
    servicios = json.loads(r.stdout)["services"]
    # Con otro driver, Compose no funde las opciones de compose.aws.yml: llegan sólo estas.
    assert servicios["web"]["logging"] == {"driver": "awslogs", "options": {
        "awslogs-group": infra.GRUPO_REGISTRO, "awslogs-region": "eu-west-1",
        "mode": "non-blocking", "max-buffer-size": "1m"}}
    assert servicios["db"]["logging"] == ROTADO
    assert servicios["ollama"]["logging"] == ROTADO


def test_con_cloudwatch_y_sin_region_compose_se_niega_y_la_nombra(tmp_path):
    entorno = tmp_path / "claves.env"
    entorno.write_text(f"BOE_DEMO_MODELO={infra.MODELO}\n")
    r = componer(entorno, "compose.cloudwatch.yml")
    assert r.returncode != 0
    assert "falta BOE_DEMO_REGION en claves.env" in r.stderr


def test_sin_cloudwatch_la_region_no_hace_falta(tmp_path):
    entorno = tmp_path / "claves.env"
    entorno.write_text(f"BOE_DEMO_MODELO={infra.MODELO}\n")
    r = componer(entorno)
    assert r.returncode == 0, r.stderr
