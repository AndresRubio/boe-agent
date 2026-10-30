"""La composición de la demo en AWS: el fichero base más `compose.aws.yml`
(diseño 2026-10-13-demo-aws §4, §9). Sólo `docker compose config`: lee y funde
los ficheros, no arranca nada ni descarga ninguna imagen."""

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


@pytest.fixture(scope="module")
def servicios(tmp_path_factory):
    entorno = tmp_path_factory.mktemp("compose") / "claves.env"
    entorno.write_text(f"BOE_DEMO_MODELO={infra.MODELO}\nBOE_DEMO_BASE=base.prueba\n"
                       "BOE_DEMO_CLAVE_PAGINAS=cp\nBOE_DEMO_CLAVE_CHAT=cc\n")
    salida = subprocess.run(
        ["docker", "compose", "--env-file", str(entorno),
         "-f", str(DESPLIEGUE / "docker-compose.demo.yml"),
         "-f", str(DESPLIEGUE / "compose.aws.yml"), "config", "--format", "json"],
        check=True, capture_output=True, text=True).stdout
    return json.loads(salida)["services"]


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
