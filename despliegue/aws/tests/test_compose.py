"""La composición de la demo en AWS: el fichero base más `compose.aws.yml`, con y sin
`compose.cloudwatch.yml` (diseño 2026-10-13-demo-aws §4, §9; diseño 2026-10-29-registro-cloudwatch
§5, §8). Sólo `docker compose config`: lee y funde los ficheros, no arranca nada ni descarga
ninguna imagen."""

import json
import re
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
#: Lo que el arranque escribe en claves.env, menos la región, que CloudWatch pide.
CLAVES = (f"BOE_DEMO_MODELO={infra.MODELO}\nBOE_DEMO_BASE=base.prueba\n"
          "BOE_DEMO_CLAVE_PAGINAS=cp\nBOE_DEMO_CLAVE_CHAT=cc\n")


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
    entorno.write_text(CLAVES + "BOE_DEMO_REGION=eu-west-1\n")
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


def test_ollama_y_web_se_reinician_solos(servicios):
    # `db` sigue en el fichero base para el Mac; en AWS no arranca (el arranque usa --no-deps).
    assert {n: servicios[n].get("restart") for n in ("ollama", "web")} == {
        "ollama": "unless-stopped", "web": "unless-stopped"}


def test_lo_que_corre_en_aws_cabe_en_7_gib(servicios):
    limites = {n: int(servicios[n]["mem_limit"]) for n in ("ollama", "web")}
    assert limites == {"ollama": 4 * GIB, "web": 1 * GIB}
    assert sum(limites.values()) <= 7 * GIB


def test_la_web_habla_con_el_ollama_de_la_instancia_y_lo_espera(servicios):
    web = servicios["web"]
    assert web["environment"]["BOE_DEMO_MODELO_URL"] == "http://ollama:11434"
    assert web["environment"]["BOE_DEMO_MODELO"] == infra.MODELO
    assert web["depends_on"]["ollama"]["condition"] == "service_healthy"


def test_la_web_habla_con_rds_por_tls_comprobando_el_certificado(servicios):
    web = servicios["web"]
    tls = "sslmode=verify-full&sslrootcert=/certificados/rds-ca.pem"
    assert web["environment"]["BOE_DEMO_DSN_PAGINAS"] == (
        f"postgresql://boe_demo_paginas:cp@base.prueba:5432/boe?{tls}")
    assert web["environment"]["BOE_DEMO_DSN_CHAT"] == (
        f"postgresql://boe_demo_chat:cc@base.prueba:5432/boe?{tls}")
    assert [(v["type"], v["source"], v["target"], v.get("read_only")) for v in web["volumes"]] == [
        ("bind", "/opt/boe-demo/rds-ca.pem", "/certificados/rds-ca.pem", True)]


def test_ollama_es_la_version_medida_y_guarda_sus_modelos(servicios):
    ollama = servicios["ollama"]
    assert ollama["image"] == "ollama/ollama:0.35.1"
    # El volumen con nombre, no uno anónimo ni una carpeta: sobrevive a `up` y a `rm`.
    assert [(v["type"], v["source"], v["target"]) for v in ollama["volumes"]] == [
        ("volume", "ollama_modelos", "/root/.ollama")]


def test_ollama_esta_sano_cuando_contesta_ollama_list(servicios):
    # La web lo espera (`service_healthy`) y `up --wait` también.
    assert servicios["ollama"]["healthcheck"]["test"] == ["CMD", "ollama", "list"]


def test_el_leeme_nunca_levanta_la_web_con_su_base(servicios):
    # El fichero base hace que la web dependa de `db`, y compose.aws.yml no puede quitarlo: un
    # `up` de la web sin --no-deps arrancaría en la instancia el contenedor de la base vieja.
    assert "db" in servicios["web"]["depends_on"]
    texto = (DESPLIEGUE / "aws" / "LEEME.md").read_text(encoding="utf-8")
    ups = re.findall(r"\bup\b[^\n`]*\bweb\b", texto)
    assert ups
    assert all("--no-deps" in up for up in ups), ups


def test_sin_cloudwatch_ollama_y_web_rotan_su_registro(claves):
    # `db` no corre en AWS (la base es la de RDS), y compose.aws.yml no le pone nada.
    r = componer(claves)
    assert r.returncode == 0, r.stderr
    servicios = json.loads(r.stdout)["services"]
    assert {n: servicios[n].get("logging") for n in ("ollama", "web")} == {
        "ollama": ROTADO, "web": ROTADO}


def test_con_cloudwatch_la_web_escribe_en_el_grupo_y_ollama_rota(claves):
    r = componer(claves, "compose.cloudwatch.yml")
    assert r.returncode == 0, r.stderr
    servicios = json.loads(r.stdout)["services"]
    # Con otro driver, Compose no funde las opciones de compose.aws.yml: llegan sólo estas.
    assert servicios["web"]["logging"] == {"driver": "awslogs", "options": {
        "awslogs-group": infra.GRUPO_REGISTRO, "awslogs-region": "eu-west-1",
        "mode": "non-blocking", "max-buffer-size": "1m"}}
    assert servicios["ollama"]["logging"] == ROTADO


def test_con_cloudwatch_y_sin_region_compose_se_niega_y_la_nombra(tmp_path):
    entorno = tmp_path / "claves.env"
    entorno.write_text(CLAVES)
    r = componer(entorno, "compose.cloudwatch.yml")
    assert r.returncode != 0
    assert "falta BOE_DEMO_REGION en claves.env" in r.stderr


def test_sin_cloudwatch_la_region_no_hace_falta(tmp_path):
    entorno = tmp_path / "claves.env"
    entorno.write_text(CLAVES)
    r = componer(entorno)
    assert r.returncode == 0, r.stderr
