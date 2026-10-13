"""El script del primer arranque (diseño 2026-10-13-demo-aws §4, §9)."""

import re
import subprocess

import pytest

import infra

VALORES = {"bucket": "boe-demo-x", "region": "eu-west-1", "modelo": infra.MODELO,
           "modelo_base": infra.MODELO_BASE, "revision": "abc123"}


def test_no_queda_ninguna_marca_y_bash_lo_acepta(tmp_path):
    script = infra.renderizar_arranque(**VALORES)
    assert "@@" not in script
    fichero = tmp_path / "arranque.sh"
    fichero.write_text(script)
    subprocess.run(["bash", "-n", str(fichero)], check=True)


def test_una_marca_sin_rellenar_es_un_error(monkeypatch, tmp_path):
    plantilla = tmp_path / "p.sh"
    plantilla.write_text(infra.PLANTILLA.read_text() + "\n# @@OTRA@@\n")
    monkeypatch.setattr(infra, "PLANTILLA", plantilla)
    with pytest.raises(ValueError, match="marca"):
        infra.renderizar_arranque(**VALORES)


def test_ninguna_clave_viaja_en_el_script():
    script = infra.renderizar_arranque(**VALORES)
    # Las tres claves salen de openssl en la instancia; ningún valor fijo las precede.
    for clave in ("BOE_DEMO_CLAVE_ADMIN", "BOE_DEMO_CLAVE_PAGINAS", "BOE_DEMO_CLAVE_CHAT"):
        assert re.findall(rf"{clave}=(\S+)", script) == ["$(openssl"]


def test_la_web_arranca_despues_del_modelo_horneado():
    script = infra.renderizar_arranque(**VALORES)
    orden = [script.index(paso) for paso in (
        "up -d --wait --wait-timeout 900 db ollama", "ollama pull", "ollama create",
        "up -d web", 'touch "$RAIZ/LISTO"')]
    assert orden == sorted(orden)


def test_para_si_el_prompt_cambio():
    script = infra.renderizar_arranque(**VALORES)
    assert 'if [ "$NOMBRE" != "$MODELO" ]; then' in script
