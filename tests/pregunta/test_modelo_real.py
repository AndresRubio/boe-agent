"""Una pregunta a un Ollama de verdad (marca `modelo`, fuera por defecto).

    BOE_DEMO_MODELO=qwen2.5-coder:7b uv run pytest -m "modelo" tests/pregunta/test_modelo_real.py
"""

import os

import pytest

from boe_agent.comandos.web import calentar
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.pregunta import esquema, flujo, instrucciones
from boe_agent.pregunta.traductor import TraductorOllama
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol

pytestmark = [pytest.mark.db, pytest.mark.modelo]


def test_una_pregunta_de_verdad(conexion_bd, dsn_contenedor):
    modelo = os.environ.get("BOE_DEMO_MODELO")
    if not modelo:
        pytest.skip("sin BOE_DEMO_MODELO")
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    aplicar_roles(conexion_bd)
    dsn = dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT)
    conn = conectar(dsn)
    try:
        texto = esquema.texto_del_esquema(conn)
    finally:
        conn.close()
    ejemplos = instrucciones.cargar_ejemplos()
    traductor = TraductorOllama(os.environ.get("BOE_DEMO_MODELO_URL", "http://localhost:11434"),
                                modelo)
    assert calentar(traductor, texto, ejemplos) > 0
    r = flujo.preguntar("¿Cuántas concesiones vigentes hay?", traductor=traductor,
                        conectar_chat=lambda: conectar(dsn), esquema_texto=texto,
                        ejemplos=ejemplos)
    assert r.resultado in {"filas", "sin_sql"}, r
