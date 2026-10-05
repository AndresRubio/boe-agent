"""Métricas, búsqueda y ficha pintan las líneas de su comando; lo enmascarado
y las personas físicas no llegan a ficha (diseño §4.2, §4.3, DW-11)."""

import pytest

from boe_agent.comandos import buscar, ficha, metricas
from boe_agent.db import ficha as db_ficha
from boe_agent.dominio.entrada_ficha import Texto, clasificar
from boe_agent.web.app import MENSAJE_PERSONA
from tests.web.conftest import DNI, lineas_de, partido

pytestmark = pytest.mark.db


def test_metricas(demo):
    filas, companeras = metricas.leer_metricas(demo["admin"])
    esperadas = metricas.lineas_informe(filas, companeras, metricas.medidas())
    respuesta = demo["cliente"].get("/metricas")
    assert respuesta.status_code == 200
    assert lineas_de(respuesta.text) == partido(esperadas)


def test_buscar(demo):
    esperadas = buscar.lineas_busqueda("prueba", buscar.leer_busqueda(demo["admin"], "prueba"))
    assert lineas_de(demo["cliente"].get("/buscar", params={"q": "prueba"}).text) == esperadas


def test_buscar_sin_texto_es_el_formulario(demo):
    respuesta = demo["cliente"].get("/buscar")
    assert respuesta.status_code == 200
    assert 'class="informe"' not in respuesta.text


def test_una_persona_fisica_sale_en_texto_y_sin_enlace(demo):
    html = demo["cliente"].get("/buscar", params={"q": "persona"}).text
    assert DNI in html
    assert f'href="/ficha/{DNI}"' not in html


def test_un_cif_sale_enlazado(demo):
    html = demo["cliente"].get("/buscar", params={"q": "prueba"}).text
    assert 'href="/ficha/A08435356"' in html


def test_ficha_por_nif(demo):
    entrada = clasificar("A08435356")
    resolucion = db_ficha.resolver(demo["admin"], entrada)
    leida = db_ficha.leer_ficha(demo["admin"], resolucion.clave, tablas=ficha.TABLAS_EXIGIDAS)
    esperadas, _ = ficha.lineas_salida("A08435356", resolucion, leida)
    assert lineas_de(demo["cliente"].get("/ficha/A08435356").text) == partido(esperadas)


def test_ficha_por_texto_con_candidatas_o_ninguna(demo):
    resolucion = db_ficha.resolver(demo["admin"], clasificar("nadie de nada"))
    esperadas, _ = ficha.lineas_salida("nadie de nada", resolucion, None)
    html = demo["cliente"].get("/ficha", params={"q": "nadie de nada"}).text
    assert lineas_de(html) == esperadas


@pytest.mark.parametrize("ruta, params", (
    (f"/ficha/{DNI}", None),
    ("/ficha", {"q": DNI}),
    ("/ficha", {"q": "persona fisica de prueba"}),  # resuelve por texto a nif:12345678Z
))
def test_ninguna_ficha_de_persona_fisica(demo, ruta, params):
    assert lineas_de(demo["cliente"].get(ruta, params=params).text) == [MENSAJE_PERSONA]


@pytest.mark.parametrize("ruta, params", (
    ("/ficha/lanzarote", None),
    ("/ficha", {"q": "lanzarote"}),
))
def test_una_palabra_con_forma_de_persona_pero_sin_digitos_se_busca_como_texto(
        demo, ruta, params):
    """`clasificar("LANZAROTE")` es un `Nif` (A1): sin dígito no es una persona,
    y tampoco un NIF; se busca como un nombre."""
    resolucion = db_ficha.resolver(demo["admin"], Texto("lanzarote"))
    esperadas, _ = ficha.lineas_salida("lanzarote", resolucion, None)
    lineas = lineas_de(demo["cliente"].get(ruta, params=params).text)
    assert MENSAJE_PERSONA not in lineas
    assert lineas == esperadas


def test_ficha_con_candidatas(demo):
    resolucion = db_ficha.resolver(demo["admin"], clasificar("cruz"))
    assert isinstance(resolucion, db_ficha.Candidatas)
    esperadas, _ = ficha.lineas_salida("cruz", resolucion, None)
    assert lineas_de(demo["cliente"].get("/ficha", params={"q": "cruz"}).text) == esperadas


def test_un_nif_vacio_es_el_formulario(demo):
    assert demo["cliente"].get("/ficha/%20").status_code == 200


def test_lo_enmascarado_no_se_busca(demo):
    html = demo["cliente"].get("/ficha", params={"q": "****1234*"}).text
    assert lineas_de(html) == [ficha.MENSAJE_ENMASCARADO]


@pytest.mark.parametrize("ruta, params", (
    ("/buscar", {"q": "cruz\x00roja"}),
    ("/ficha", {"q": "cruz\x00roja"}),
))
def test_un_nul_en_la_entrada_es_un_400_y_no_un_500(demo, ruta, params):
    r = demo["cliente"].get(ruta, params=params)
    assert r.status_code == 400
    assert "la entrada no es válida" in r.text


def test_una_clave_enmascarada_cuenta_como_persona():
    from boe_agent.web.app import _es_de_persona
    assert _es_de_persona("nif:****5678*")
    assert not _es_de_persona("nif:Q2866001G")


def test_el_nif_de_un_organo_de_contratacion_es_texto_y_el_de_una_empresa_un_enlace(demo):
    """DW-17: `Q2826000H` es el órgano del contrato sembrado (sale en el bloque de
    órganos de `/buscar`) y `A08435356` su adjudicataria, en la misma página."""
    html = demo["cliente"].get("/buscar", params={"q": "prueba"}).text
    assert "Q2826000H" in html
    assert 'href="/ficha/Q2826000H"' not in html
    assert 'href="/ficha/A08435356"' in html


def test_los_organos_se_leen_una_vez_y_con_la_primera_pagina_que_pinta_lineas(
        demo, monkeypatch):
    from boe_agent.web import app as modulo_app

    lecturas = []
    leer_real = modulo_app.leer

    def contada(conn, **kwargs):
        lecturas.append(kwargs["tablas"])
        return leer_real(conn, **kwargs)

    monkeypatch.setattr(modulo_app, "leer", contada)
    cliente = demo["cliente"]
    cliente.get("/buscar")  # el formulario sin líneas no los necesita
    assert [t for t in lecturas if t == ("organo",)] == []
    cliente.get("/buscar", params={"q": "prueba"})
    cliente.get("/buscar", params={"q": "cruz"})
    assert [t for t in lecturas if t == ("organo",)] == [("organo",)]


def _sembrar_beneficiario_sin_nif(conn, id_persona: int, nombre: str) -> str:
    """Una entidad `idp:N`: un beneficiario cuyo NIF BDNS no publicó (DW-18)."""
    conn.execute(
        "INSERT INTO entidad (id_persona, nombre_preferido, nombre_preferido_fuente,"
        "                     tipo_entidad)"
        " VALUES (%s, %s, 'bdns', 'sin_clasificar')",
        (id_persona, nombre),
    )
    clave = f"idp:{id_persona}"
    conn.execute(
        "INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces)"
        " VALUES (%s, %s, 'bdns', 1)",
        (clave, nombre),
    )
    conn.commit()
    return clave


@pytest.mark.parametrize("ruta, params", (
    ("/ficha", {"q": "zzzquiroga"}),
    ("/ficha/zzzquiroga", None),
))
def test_una_entidad_idp_no_tiene_ficha(demo, ruta, params):
    """DW-18: un texto que resuelve a una sola entidad `idp:N` da el mensaje de
    las personas físicas y ninguna línea de expediente."""
    clave = _sembrar_beneficiario_sin_nif(demo["admin"], 7_777_001, "ZZZQUIROGA SIN NIF")
    resolucion = db_ficha.resolver(demo["admin"], clasificar("zzzquiroga"))
    assert isinstance(resolucion, db_ficha.Unica) and resolucion.clave == clave
    respuesta = demo["cliente"].get(ruta, params=params)
    assert respuesta.status_code == 200
    assert lineas_de(respuesta.text) == [MENSAJE_PERSONA]


def test_una_clave_idp_cuenta_como_sin_ficha():
    from boe_agent.web.app import _es_de_persona
    assert _es_de_persona("idp:7777001")


def test_un_organo_vacio_no_se_guarda(demo):
    """Si `organo` está vacío al pintar la primera página, la siguiente lo vuelve
    a leer: no se queda enlazando órganos mientras viva la app (DW-17)."""
    from boe_agent.db.organos import proyectar_organos

    admin = demo["admin"]
    admin.execute("DELETE FROM organo_grafia")
    admin.execute("DELETE FROM organo")
    admin.commit()
    cliente = demo["cliente"]
    # Con `organo` vacío la página se pinta (sin bloque de órganos) y lee un
    # conjunto vacío; si lo guardara, el órgano saldría enlazado después.
    assert "Q2826000H" not in cliente.get("/buscar", params={"q": "prueba"}).text
    proyectar_organos(admin)
    admin.commit()
    html = cliente.get("/buscar", params={"q": "prueba"}).text
    assert "Q2826000H" in html
    assert 'href="/ficha/Q2826000H"' not in html


@pytest.mark.parametrize("plantilla", (
    "{{ 'Q2826000H' | enlazar }}",
    "{{ 'Q2826000H' | enlazar(no_esta) }}",
    "{{ 'Q2826000H' | chat(no_esta) }}",
))
def test_un_filtro_sin_el_conjunto_de_organos_falla(plantilla):
    from boe_agent.web.app import PLANTILLAS
    with pytest.raises(TypeError):
        PLANTILLAS.env.from_string(plantilla).render()
