"""Los eventos de la web (diseño 2026-10-20-registro): `web.peticion` por cada
petición, `web.error` por cada página de error, `chat.rechazo` por cada pregunta
que no llega al modelo. Casi todo sin base: la copia está muerta a propósito."""

import pytest
from fastapi.testclient import TestClient

from boe_agent.web import cupo as cupo_mod
from boe_agent.web.app import LARGO_MAXIMO_PREGUNTA, Configuracion, crear_app
from tests.apoyo.registro import capturado
from tests.web.conftest import DNI, lineas_de

MUERTA = "postgresql://x:y@127.0.0.1:1/boe"


class Mudo:
    nombre = "mudo"

    def traducir(self, mensajes, *, timeout):
        raise AssertionError("ninguna de estas preguntas llega al modelo")


def _cliente(**resto):
    return TestClient(crear_app(Configuracion(dsn_paginas=MUERTA, dsn_chat=MUERTA, **resto)))


def test_la_ruta_es_la_de_la_plantilla_y_no_la_pedida():
    with capturado() as eventos:
        respuesta = _cliente().get("/ficha/A08435356")
    assert respuesta.status_code == 503
    [peticion] = eventos.de("web.peticion")
    assert peticion["ruta"] == "/ficha/{nif}" and peticion["metodo"] == "GET"
    assert peticion["estado"] == 503 and peticion["level"] == "ERROR"
    assert isinstance(peticion["ms"], int)
    assert "A08435356" not in eventos.texto


def test_la_consulta_de_la_url_no_llega_al_registro():
    with capturado() as eventos:
        _cliente().get("/buscar", params={"q": f"cobros de {DNI}"})
    [peticion] = eventos.de("web.peticion")
    assert peticion["ruta"] == "/buscar"
    assert DNI not in eventos.texto and "cobros" not in eventos.texto


def test_una_pagina_de_error_deja_su_clase():
    with capturado() as eventos:
        _cliente().get("/cobertura")
    [error] = eventos.de("web.error")
    assert error["excepcion"] == "OperationalError" and error["ruta"] == "/cobertura"
    assert error["level"] == "ERROR" and "127.0.0.1" not in eventos.texto


def test_una_ruta_que_no_existe():
    with capturado() as eventos:
        assert _cliente().get("/no-existe").status_code == 404
    [peticion] = eventos.de("web.peticion")
    assert peticion["ruta"] == "sin_ruta" and peticion["level"] == "INFO"


def test_las_preguntas_que_no_llegan_al_modelo_dicen_por_que():
    c = cupo_mod.Cupo(por_minuto=6, por_dia=500, reloj=lambda: 1000.0)
    cliente = _cliente(traductor=Mudo(), esquema_texto="E", ejemplos=(), cupo=c)
    with capturado() as eventos:
        cliente.get("/preguntar", params={"q": "x" * (LARGO_MAXIMO_PREGUNTA + 1)})
        with c.plaza():
            assert cliente.get("/preguntar", params={"q": f"¿{DNI}?"}).status_code == 503
        _cliente().get("/preguntar", params={"q": "¿y?"})       # sin modelo
    rechazos = [(e["motivo"], e["estado"]) for e in eventos.de("chat.rechazo")]
    assert rechazos == [("pregunta_larga", 200), ("ocupado", 503), ("sin_modelo", 200)]
    assert eventos.de("chat.pregunta") == [] and DNI not in eventos.texto


@pytest.mark.parametrize("estropear, clase", (
    ("REVOKE SELECT ON mv_cobertura FROM boe_demo_paginas", "InsufficientPrivilege"),
    ("ALTER TABLE organo RENAME COLUMN nif_organo TO otro", "UndefinedColumn"),
))
def test_un_permiso_o_una_columna_que_falta_tiene_su_pagina(demo, estropear, clase):
    """Una copia a medio reconstruir: la página dice la clase y nada del mensaje
    de psycopg, que nombra la relación o la columna."""
    demo["admin"].execute(estropear)
    demo["admin"].commit()
    with capturado() as eventos:
        respuesta = demo["cliente"].get("/cobertura")
    assert respuesta.status_code == 503
    assert lineas_de(respuesta.text) == [clase]
    [error] = eventos.de("web.error")
    assert error["excepcion"] == clase and error["ruta"] == "/cobertura"
    for texto in (respuesta.text, eventos.texto):
        assert "permission denied" not in texto and "nif_organo" not in texto
