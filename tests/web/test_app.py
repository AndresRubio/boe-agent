"""Las páginas de la demo (diseño §4.1): un esquema a medias o una copia que no
responde son un 503 sin traza, y las relaciones que leen son la unión de las
de sus comandos. Que cada página pinta las líneas de su comando lo fija
`tests/web/test_paginas.py::test_cada_linea_del_comando_es_un_elemento_con_su_texto_exacto`."""

import shutil

import pytest
from fastapi.testclient import TestClient

from boe_agent.comandos import buscar, cobertura, ficha, metricas, retrasos
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.pregunta import esquema
from boe_agent.web.app import Configuracion, crear_app
from tests.apoyo.base_demo import RELACIONES_DE_0039, VISTAS_DE_0038, aplicar_roles, dsn_de_rol
from tests.apoyo.conexiones import dsn_de_la_base
from tests.web.conftest import lineas_de

pytestmark = pytest.mark.db


def test_un_esquema_a_medias_es_un_503_que_lo_nombra(conexion_bd, dsn_contenedor):
    vacia = dsn_de_la_base(dsn_contenedor, conexion_bd.info.dbname)
    cliente = TestClient(crear_app(Configuracion(dsn_paginas=vacia, dsn_chat=vacia)))
    respuesta = cliente.get("/cobertura")
    assert respuesta.status_code == 503
    assert "v_cobertura" in respuesta.text
    assert "Traceback" not in respuesta.text


def test_la_cobertura_con_periodo_en_una_base_sin_0036_es_un_503_que_la_nombra(
    conexion_bd, dsn_contenedor, tmp_path
):
    # A8b (DA8b-6): sin `0036`, `v_cobertura` no lee el periodo, y sus cifras
    # saldrían de todo lo cargado bajo la cabecera de un mes. La página lo dice
    # con el rol de las páginas. `/metricas` lo decía igual hasta A2b+A3b; una
    # base sin `0036` tampoco tiene `0039`, y desde entonces su 503 nombra las
    # relaciones de `0039` (DAb-5). Sin periodo, las dos páginas piden las
    # cifras guardadas, y su 503 nombra las de `0048`.
    anteriores = tmp_path / "migraciones"
    anteriores.mkdir()
    for fichero in sorted(DIRECTORIO_POR_DEFECTO.glob("*.sql")):
        if fichero.name < "0036":
            shutil.copy(fichero, anteriores / fichero.name)
    aplicar(conexion_bd, anteriores)
    conexion_bd.commit()
    # La base no llega a `0038` (A6) ni a `0039` (A2b+A3b).
    aplicar_roles(conexion_bd, sin=VISTAS_DE_0038 + RELACIONES_DE_0039)
    paginas = dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_PAGINAS)
    cliente = TestClient(crear_app(Configuracion(dsn_paginas=paginas, dsn_chat=paginas)))
    respuesta = cliente.get("/cobertura", params={"desde": "2025-01"})
    assert respuesta.status_code == 503
    assert "a la copia le falta esquema" in respuesta.text
    assert lineas_de(respuesta.text)[-1].endswith(cobertura.SIN_EL_PERIODO)
    for ruta, params, falta in (
        ("/cobertura", {}, "mv_cobertura (migración 0048)"),
        ("/metricas", {"desde": "2025-01"}, "v_metrica_cpv (migración 0039)"),
        ("/metricas", {}, "mv_metrica_cpv (migración 0048)"),
    ):
        respuesta = cliente.get(ruta, params=params)
        assert respuesta.status_code == 503, (ruta, params)
        assert "a la copia le falta esquema" in respuesta.text, (ruta, params)
        assert falta in respuesta.text, (ruta, params)


def test_la_lista_de_las_paginas_es_la_union_de_sus_comandos():
    union = set()
    for modulo in (cobertura, retrasos, buscar, metricas, ficha):
        union |= set(modulo.TABLAS_EXIGIDAS)
    for modulo in (cobertura, metricas):
        union |= set(modulo.TABLAS_EXIGIDAS_GUARDADAS)
    concedidas = set(esquema.RELACIONES_PAGINAS) | set(esquema.RELACIONES_PAGINAS_GUARDADAS)
    assert concedidas == union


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


def test_una_url_desconocida_es_la_pagina_de_error_y_no_json(demo):
    # RV-6: sin el manejador, FastAPI contesta `{"detail":"Not Found"}`.
    respuesta = demo["cliente"].get("/no-existe-esta-pagina")
    assert respuesta.status_code == 404
    assert respuesta.headers["content-type"].startswith("text/html")
    assert "404: ninguna página tiene esa dirección" in respuesta.text
    assert "Not Found" not in respuesta.text


def test_la_ruta_tecleada_no_se_repite_en_la_pagina_del_404(demo):
    respuesta = demo["cliente"].get("/zyx-tecleado-raro")
    assert respuesta.status_code == 404
    assert "zyx-tecleado-raro" not in respuesta.text


def test_un_metodo_que_no_vale_tambien_es_la_pagina_de_error(demo):
    # La otra rama del manejador: un POST a una ruta de GET es un 405.
    respuesta = demo["cliente"].post("/cobertura")
    assert respuesta.status_code == 405
    assert respuesta.headers["content-type"].startswith("text/html")
    assert "la petición no se puede atender" in respuesta.text
