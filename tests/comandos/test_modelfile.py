"""`python -m boe_agent.comandos.modelfile` (diseño de la demo §5.4, DW-19), contra la base
de prueba con el rol del chat: ni Ollama ni escritura."""

import re

import pytest

from boe_agent.comandos import modelfile, web
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.pregunta import esquema, instrucciones
from boe_agent.pregunta.traductor import NUM_PREDICT
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol

pytestmark = pytest.mark.db


@pytest.fixture
def entorno(conexion_bd, dsn_contenedor, monkeypatch):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    aplicar_roles(conexion_bd)
    monkeypatch.setenv("BOE_DEMO_DSN_CHAT",
                       dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))


def test_imprime_el_modelfile_y_la_orden_de_ollama(entorno, capsys):
    modelfile._main(["gemma4:latest"])
    captura = capsys.readouterr()
    lineas = captura.out.split("\n")
    assert lineas[0].startswith("# ") and lineas[1].startswith("# ")
    assert lineas[2] == "FROM gemma4:latest"
    assert lineas[3:6] == [f"PARAMETER num_ctx {web.NUM_CTX}", "PARAMETER temperature 0",
                           f"PARAMETER num_predict {NUM_PREDICT}"]
    assert len(re.findall(r"^SYSTEM \"\"\"", captura.out, re.M)) == 1
    assert len(re.findall(r"^MESSAGE ", captura.out, re.M)) == \
        2 * len(instrucciones.cargar_ejemplos())
    huella = re.search(r"huella ([0-9a-f]{12})", lineas[0]).group(1)
    assert captura.err.strip() == (
        f"ollama create boe-demo-gemma4:{huella} -f <fichero>"
        "   # guarda la salida en <fichero> antes")


def test_la_huella_es_la_de_la_app(entorno, capsys, conexion_bd, dsn_contenedor):
    from boe_agent.db.conexion import conectar

    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
    try:
        esperada = instrucciones.huella(esquema.texto_del_esquema(conn),
                                        instrucciones.cargar_ejemplos())
    finally:
        conn.close()
    modelfile._main(["qwen2.5-coder:3b"])
    captura = capsys.readouterr()
    assert f"huella {esperada}" in captura.out
    assert f"ollama create boe-demo-qwen25coder3b:{esperada} " in captura.err


def test_sin_dsn_sale_con_dos_y_lo_nombra(monkeypatch, capsys):
    monkeypatch.delenv("BOE_DEMO_DSN_CHAT", raising=False)
    with pytest.raises(SystemExit) as exc:
        modelfile._main(["gemma4:latest"])
    captura = capsys.readouterr()
    assert exc.value.code == 2 and "BOE_DEMO_DSN_CHAT" in captura.err and captura.out == ""


def test_sin_modelo_base_sale_con_dos(monkeypatch, capsys):
    monkeypatch.setenv("BOE_DEMO_DSN_CHAT", "x")
    with pytest.raises(SystemExit) as exc:
        modelfile._main([])
    assert exc.value.code == 2 and "uso:" in capsys.readouterr().err


def test_una_copia_que_no_responde_sale_con_dos(monkeypatch, capsys):
    # El puerto 1 de localhost no tiene a nadie.
    monkeypatch.setenv("BOE_DEMO_DSN_CHAT", "postgresql://u:p@127.0.0.1:1/boe")
    with pytest.raises(SystemExit) as exc:
        modelfile._main(["gemma4:latest"])
    captura = capsys.readouterr()
    assert exc.value.code == 2 and "copia de la demo" in captura.err and captura.out == ""


def test_una_copia_sin_el_esquema_sale_con_dos(conexion_bd, dsn_contenedor, monkeypatch, capsys):
    # Base sin migraciones ni roles de la demo: el chat no ve nada. Se entra como superusuario,
    # que sí conecta; lo que falta es el esquema.
    monkeypatch.setenv("BOE_DEMO_DSN_CHAT", dsn_contenedor)
    with pytest.raises(SystemExit) as exc:
        modelfile._main(["gemma4:latest"])
    captura = capsys.readouterr()
    assert exc.value.code == 2 and captura.out == ""
    assert "no tiene el esquema" in captura.err
