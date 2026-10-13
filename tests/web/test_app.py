"""Las páginas de la demo (diseño §4.1): un esquema a medias o una copia que no
responde son un 503 sin traza, y las relaciones que leen son la unión de las
de sus comandos. Que cada página pinta las líneas de su comando lo fija
`tests/web/test_paginas.py::test_cada_linea_del_comando_es_un_elemento_con_su_texto_exacto`."""

import pytest
from fastapi.testclient import TestClient

from boe_agent.comandos import buscar, cobertura, ficha, metricas, retrasos
from boe_agent.pregunta import esquema
from boe_agent.web.app import Configuracion, crear_app
from tests.conftest import _con_base_de_datos

pytestmark = pytest.mark.db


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
