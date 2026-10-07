"""Las tres primeras páginas pintan las líneas de su comando (diseño §4.1)."""

import pytest
from fastapi.testclient import TestClient

from boe_agent.comandos import buscar, cobertura, ficha, metricas, retrasos
from boe_agent.db import ficha as db_ficha
from boe_agent.pregunta import esquema
from boe_agent.web.app import Configuracion, crear_app
from tests.conftest import _con_base_de_datos
from tests.web.conftest import lineas_de, partido

pytestmark = pytest.mark.db


def test_cobertura(demo):
    esperadas = cobertura.lineas(cobertura.leer_cobertura(demo["admin"]))
    respuesta = demo["cliente"].get("/cobertura")
    assert respuesta.status_code == 200
    assert lineas_de(respuesta.text) == partido(esperadas)


def test_retrasos(demo):
    esperadas = retrasos.lineas_retrasos(retrasos.leer_retrasos(demo["admin"]))
    assert lineas_de(demo["cliente"].get("/retrasos").text) == partido(esperadas)


def test_inicio_son_las_filas_de_periodo_de_la_cobertura(demo):
    filas = cobertura.leer_cobertura(demo["admin"])
    periodo = [f for f in filas if f[1] in db_ficha.FIGURAS_DE_PERIODO]
    assert lineas_de(demo["cliente"].get("/").text) == cobertura.lineas(periodo)


def test_un_esquema_a_medias_es_un_503_que_lo_nombra(conexion_bd, dsn_contenedor):
    vacia = _con_base_de_datos(dsn_contenedor, conexion_bd.info.dbname)
    cliente = TestClient(crear_app(Configuracion(dsn_paginas=vacia, dsn_chat=vacia)))
    respuesta = cliente.get("/cobertura")
    assert respuesta.status_code == 503
    assert "v_cobertura" in respuesta.text
    assert "Traceback" not in respuesta.text


def test_la_lista_de_las_paginas_es_la_union_de_sus_comandos():
    union = set()
    for modulo in (cobertura, retrasos, buscar, metricas, ficha):
        union |= set(modulo.TABLAS_EXIGIDAS)
    assert set(esquema.RELACIONES_PAGINAS) == union


def test_una_copia_que_no_responde_es_un_503_sin_traza():
    # Un puerto cerrado: la conexión falla con `psycopg.OperationalError`.
    muerta = "postgresql://x:y@127.0.0.1:1/boe"
    cliente = TestClient(crear_app(Configuracion(dsn_paginas=muerta, dsn_chat=muerta)))
    respuesta = cliente.get("/cobertura")
    assert respuesta.status_code == 503
    assert "la base de la demo no responde" in respuesta.text
    assert "OperationalError" in respuesta.text
    assert "Traceback" not in respuesta.text
    assert "127.0.0.1" not in respuesta.text and "x:y" not in respuesta.text
