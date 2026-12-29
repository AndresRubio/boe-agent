"""Métricas, búsqueda y ficha pintan las líneas de su comando; lo enmascarado
y las personas físicas no llegan a ficha (diseño §4.2, §4.3, DW-11).

Desde OD-1 (el dueño, 2026-10-17, diseño del chat C1 a C8 §4) la página pinta
esas líneas con el NIF de cada persona física enmascarado, con la función del
chat (`enlaces.enmascarar_personas`); el comando lo sigue imprimiendo entero."""

import re
from urllib.parse import quote

import pytest

from boe_agent.comandos import buscar, cobertura, ficha, metricas, retrasos
from boe_agent.db import ficha as db_ficha
from boe_agent.dominio.compromisos import ETIQUETA_COMPROMISOS
from boe_agent.dominio.entrada_ficha import Texto, clasificar
from boe_agent.web import app as web_app
from boe_agent.web.app import MENSAJE_PERSONA
from boe_agent.web.enlaces import enmascarar_personas
from tests.comandos.test_metricas import ConexionQueAnota
from tests.db.test_metricas import _g
from tests.db.test_vistas import (
    _sembrar_concesiones, _sembrar_observacion_boe, _sembrar_ventana_barrida,
)
from tests.web.conftest import DNI, lineas_de, partido

pytestmark = pytest.mark.db


def test_buscar_sin_texto_es_el_formulario(demo):
    respuesta = demo["cliente"].get("/buscar")
    assert respuesta.status_code == 200
    assert lineas_de(respuesta.text) == []
    assert '<form class="formulario-pagina" action="/buscar"' in respuesta.text


#: El NIF de la persona sembrada, como lo enmascara BDNS (y el chat, DW-16).
DNI_TAPADO = "****5678*"


def test_una_persona_fisica_sale_enmascarada_y_sin_enlace(demo):
    # OD-1: la máscara del chat también en las páginas; DW-11 sigue: ni enlace ni ficha.
    html = demo["cliente"].get("/buscar", params={"q": "persona"}).text
    assert DNI not in html and DNI_TAPADO in html
    assert f'href="/ficha/{DNI}"' not in html and 'href="/ficha/*' not in html


def test_ficha_por_nif(demo):
    entrada = clasificar("A08435356")
    resolucion = db_ficha.resolver(demo["admin"], entrada)
    leida = db_ficha.leer_ficha(demo["admin"], resolucion.clave, tablas=ficha.TABLAS_EXIGIDAS)
    esperadas, _ = ficha.lineas_salida("A08435356", resolucion, leida, en_la_web=True)
    assert lineas_de(demo["cliente"].get("/ficha/A08435356").text) == partido(esperadas)


@pytest.mark.parametrize("ruta, params", (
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
    esperadas, _ = ficha.lineas_salida("lanzarote", resolucion, None, en_la_web=True)
    lineas = lineas_de(demo["cliente"].get(ruta, params=params).text)
    assert MENSAJE_PERSONA not in lineas
    assert lineas == esperadas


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


#: Una búsqueda que lleva dentro las líneas de un informe: un título de libro y una medida.
MEDIDA_INVENTADA = (
    "x\nadjudicatarios [contratos]:\n"
    "adjudicado sin concurso: 99/100 = 99.000%  [datos oficiales]\nfin"
)


@pytest.mark.parametrize("ruta, params", (
    ("/buscar", {"q": MEDIDA_INVENTADA}),
    ("/ficha", {"q": MEDIDA_INVENTADA}),
    # Sin barra: en la ruta, un `%2F` no llega a `/ficha/{nif}`.
    (f"/ficha/{quote(MEDIDA_INVENTADA.replace('99/100 = ', ''), safe='')}", None),
))
def test_un_salto_de_linea_tecleado_no_pinta_una_cifra_inventada(demo, ruta, params):
    """Un enlace con saltos de línea en la búsqueda pintaría una medida que no
    sale de la base, con su barra, dentro de una tarjeta de la página."""
    html = demo["cliente"].get(ruta, params=params).text
    assert "adjudicado sin concurso" in html, "la búsqueda no se repite: la prueba no mira nada"
    assert 'class="ln medida' not in html
    assert not any(linea.startswith("adjudicado sin concurso") for linea in lineas_de(html))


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


# --- La invariante de la interfaz (diseño 2026-10-07 §1, §4) -----------------------------


def _lineas_de_inicio(admin):
    filas = cobertura.leer_cobertura(admin)
    return cobertura.lineas([f for f in filas if f[1] in db_ficha.FIGURAS_DE_PERIODO])


def _lineas_de_metricas(admin, periodo=None):
    """Las líneas de `comandos.metricas` para `periodo` (`None`: todo lo cargado)."""
    leida = metricas.leer_metricas(admin, periodo)
    return metricas.lineas_informe(leida.filas, leida.companeras, metricas.medidas(),
                                   del_periodo=leida.del_periodo,
                                   companeras_paginas=leida.companeras_paginas, periodo=periodo)


def _lineas_de_cobertura(admin, meses):
    """Las líneas de `comandos.cobertura` para el periodo de `meses` (A8b)."""
    periodo = metricas.leer_periodo(meses)
    return cobertura.lineas_cobertura(cobertura.leer_cobertura(admin, periodo), periodo)


def _lineas_de_ficha(admin, texto, forma=None):
    """Las líneas de `comandos.ficha` para `texto`. Con `forma`, exige antes
    que la resolución sea de esa clase: sin eso, una siembra que dejara de
    dar candidatas para "cruz" seguiría casando con la página y la fila de
    `PAGINAS` pasaría a probar otra rama."""
    resolucion = db_ficha.resolver(admin, clasificar(texto))
    if forma is not None:
        assert isinstance(resolucion, forma), (texto, resolucion)
    leida = None
    if isinstance(resolucion, db_ficha.Unica):
        leida = db_ficha.leer_ficha(admin, resolucion.clave, tablas=ficha.TABLAS_EXIGIDAS)
    return ficha.lineas_salida(texto, resolucion, leida, en_la_web=True)[0]


#: Cada página de §4 y lo que imprime su comando, leído con el rol de administración.
PAGINAS = {
    "/": _lineas_de_inicio,
    "/cobertura": lambda admin: cobertura.lineas(cobertura.leer_cobertura(admin)),
    "/cobertura?desde=&hasta=": lambda admin: cobertura.lineas(cobertura.leer_cobertura(admin)),
    "/cobertura?desde=2025-01": lambda admin: _lineas_de_cobertura(admin, ["2025-01"]),
    "/cobertura?desde=2024-12&hasta=2025-02": lambda admin: _lineas_de_cobertura(
        admin, ["2024-12", "2025-02"]),
    "/retrasos": lambda admin: retrasos.lineas_retrasos(retrasos.leer_retrasos(admin)),
    "/metricas": lambda admin: _lineas_de_metricas(admin),
    "/metricas?desde=&hasta=": lambda admin: _lineas_de_metricas(admin),
    "/metricas?desde=2025-01": lambda admin: _lineas_de_metricas(
        admin, metricas.leer_periodo(["2025-01"])),
    "/metricas?desde=2025-02": lambda admin: _lineas_de_metricas(
        admin, metricas.leer_periodo(["2025-02"])),
    "/metricas?desde=2024-12&hasta=2025-01": lambda admin: _lineas_de_metricas(
        admin, metricas.leer_periodo(["2024-12", "2025-01"])),
    "/buscar?q=prueba": lambda admin: buscar.lineas_busqueda(
        "prueba", buscar.leer_busqueda(admin, "prueba")),
    "/buscar?q=cruz": lambda admin: buscar.lineas_busqueda(
        "cruz", buscar.leer_busqueda(admin, "cruz")),
    "/buscar": lambda admin: [],
    "/ficha?q=A08435356": lambda admin: _lineas_de_ficha(admin, "A08435356"),
    "/ficha?q=Q2866001G": lambda admin: _lineas_de_ficha(admin, "Q2866001G"),
    "/ficha?q=cruz": lambda admin: _lineas_de_ficha(admin, "cruz", db_ficha.Candidatas),
    "/ficha?q=nadie de nada": lambda admin: _lineas_de_ficha(admin, "nadie de nada"),
    "/ficha": lambda admin: [],
    f"/ficha/{DNI}": lambda admin: [MENSAJE_PERSONA],
}

#: Las rutas de `PAGINAS` que contestan 404 (RV-7): nada coincide, así que la
#: dirección no nombra ningún recurso. Las candidatas y la ficha vacía son
#: páginas con contenido, y las dos negativas de la demo una política: 200.
NO_ENCONTRADAS = frozenset({"/ficha?q=nadie de nada"})


@pytest.mark.parametrize("ruta", PAGINAS)
def test_cada_linea_del_comando_es_un_elemento_con_su_texto_exacto(demo, ruta):
    """Ni una línea de más, ni una de menos, ni un carácter cambiado: el texto
    de cada `.ln`, en orden, es la línea del comando (los separadores ocultos
    incluidos), tras la misma máscara que el chat (OD-1).

    Por qué también la sustitución a mano: si la máscara tapara algo más que
    el NIF de la persona, la página y lo esperado cambiarían juntos y esta
    prueba no vería la divergencia. La siembra tiene una sola persona física,
    así que lo esperado es la línea del comando con ese NIF tapado y nada más."""
    respuesta = demo["cliente"].get(ruta)
    assert respuesta.status_code == (404 if ruta in NO_ENCONTRADAS else 200)
    crudas = partido(PAGINAS[ruta](demo["admin"]))
    esperadas = [enmascarar_personas(linea) for linea in crudas]
    assert esperadas == [linea.replace(DNI, DNI_TAPADO) for linea in crudas]
    assert lineas_de(respuesta.text) == esperadas
    assert respuesta.text.count('class="ln') == len(esperadas)


@pytest.mark.parametrize("ruta", ("/metricas", "/cobertura"))
def test_sin_periodo_lee_las_guardadas_y_con_periodo_en_vivo(demo, ruta):
    """Una concesión de enero sembrada sin recalcular: la lectura en vivo cambia
    y la guardada no."""
    admin = demo["admin"]

    def pintadas(params=None):
        return lineas_de(demo["cliente"].get(ruta, params=params).text)

    periodo = {"desde": "2025-01", "hasta": "2025-12"}
    antes, antes_del_periodo = pintadas(), pintadas(periodo)
    _sembrar_concesiones(admin, [_g(3)])
    admin.commit()
    en_vivo = [enmascarar_personas(linea) for linea in partido(PAGINAS[ruta](admin))]
    assert en_vivo != antes
    assert pintadas() == antes
    assert pintadas(periodo) != antes_del_periodo


def test_inicio_pinta_los_dias_de_los_dos_libros_en_el_orden_de_cobertura(demo):
    """La siembra de `demo` tiene una sola ventana de BDNS y ninguna del BOE; aquí
    hay dos de cada libro, sembradas al revés de como se pintan."""
    admin = demo["admin"]
    _sembrar_ventana_barrida(admin, "2024-12-10", "2024-12-20 06:00:00+00")
    _sembrar_observacion_boe(admin, "2025-01-03", declarados=4, almacenados=3)
    _sembrar_observacion_boe(admin, "2025-01-02", declarados=2, almacenados=2)
    admin.commit()
    lineas = lineas_de(demo["cliente"].get("/").text)
    assert lineas == _lineas_de_inicio(admin)
    assert [linea.split(":")[0] for linea in lineas] == [
        "concesiones/ventanas del mes barridas/2024-12",
        "concesiones/ventanas del mes barridas/2025-01",
        "contratos/completitud del sumario/2025-01-02",
        "contratos/completitud del sumario/2025-01-03",
    ]


def test_inicio_no_lee_las_figuras_de_cobertura_que_no_pinta(demo, monkeypatch):
    """Varias de las demás recorren un libro entero: con ellas `/` pasó los 30 s
    del rol de las páginas (`hechos-medidos.md`, 2026-12-23)."""
    reales, anotadas = [], []
    conectar_real = web_app.conectar

    def anotar(dsn):
        reales.append(conectar_real(dsn))
        anotadas.append(ConexionQueAnota(reales[-1]))
        return anotadas[-1]

    monkeypatch.setattr(web_app, "conectar", anotar)
    try:
        assert demo["cliente"].get("/").status_code == 200
    finally:
        for conn in reales:
            conn.close()
    sentencias = [s for conn in anotadas for transaccion in conn.transacciones
                  for s in transaccion]
    assert [s for s in sentencias if "v_cobertura" in s] == [db_ficha.CONSULTA_PERIODO]


@pytest.mark.parametrize("ruta", ("/metricas", "/buscar?q=prueba"))
def test_el_comando_sigue_imprimiendo_el_nif_de_la_persona(demo, ruta):
    """OD-1 enmascara al pintar, no en el comando; y que estas dos páginas lo
    traigan es lo que hace que la prueba de arriba mire la máscara."""
    assert any(DNI in linea for linea in PAGINAS[ruta](demo["admin"]))


#: Toda página de la demo, con las entradas por las que un NIF tecleado vuelve
#: a la pantalla (la caja, el resumen de `buscar`, el motivo de un periodo mal
#: pedido). `/` y `/retrasos` no tienen ninguna: no listan NIF ni toman texto.
PAGINAS_SIN_PERSONAS = (
    "/", "/retrasos", "/metricas", f"/metricas?desde={DNI}", "/cobertura",
    f"/cobertura?desde={DNI}", "/buscar?q=persona", "/buscar?q=prueba", f"/buscar?q={DNI}",
    "/buscar?q=12.345.678-Z", f"/ficha?q={DNI}", f"/ficha?q={DNI.lower()}", f"/ficha/{DNI}",
    "/ficha?q=persona fisica de prueba", f"/preguntar?q=¿qué cobró {DNI}?",
)


@pytest.mark.parametrize("ruta", PAGINAS_SIN_PERSONAS)
def test_el_nif_de_una_persona_no_llega_al_html_de_ninguna_pagina(demo, ruta):
    """OD-1: ni en las líneas, ni en la caja, ni en un mensaje de error. Sin
    sus cuatro primeras cifras, ninguna forma del NIF es legible."""
    html = demo["cliente"].get(ruta).text
    assert "12345678" not in html.replace(".", "").replace("-", "").replace(" ", "")


@pytest.mark.parametrize("ruta", ("/metricas", "/buscar?q=prueba", "/ficha?q=A08435356"))
def test_el_nif_de_una_organizacion_sigue_impreso_y_enlazado(demo, ruta):
    """La máscara sólo toca a las personas: el NIF de una empresa sale entero
    y enlazado a su ficha, como antes (DW-11)."""
    html = demo["cliente"].get(ruta).text
    assert re.search(r'<a href="/ficha/A08435356">(?:nif:)?A08435356</a>', html)


@pytest.mark.parametrize("ruta", [*PAGINAS, "/preguntar"])
def test_cada_pagina_lleva_la_etiqueta_de_los_compromisos_una_vez(demo, ruta):
    """A9: `base.html` la pone en toda página, fuera de las líneas del
    comando; y como los constructores de líneas no la llevan, no sale dos
    veces en las páginas que pintan un comando de dinero."""
    html = demo["cliente"].get(ruta).text
    assert html.count(ETIQUETA_COMPROMISOS) == 1
    assert ETIQUETA_COMPROMISOS not in lineas_de(html)


def test_una_pagina_de_error_tambien_lleva_la_etiqueta():
    respuesta = _cliente_sin_base().get("/metricas")
    assert respuesta.status_code == 503
    assert respuesta.text.count(ETIQUETA_COMPROMISOS) == 1


def test_la_ficha_con_una_clave_tiene_lineas_de_todas_las_formas(demo):
    """Que la invariante de arriba mire algo: la ficha de una clave pinta
    título, secciones, medidas y grupos."""
    html = demo["cliente"].get("/ficha", params={"q": "A08435356"}).text
    for clase in ("ln titulo", "ln seccion", "ln medida", "ln grupo"):
        assert f'class="{clase}' in html, clase


def test_una_pagina_de_error_es_su_linea_en_un_aviso():
    from fastapi.testclient import TestClient

    from boe_agent.web.app import Configuracion, crear_app

    muerta = "postgresql://x:y@127.0.0.1:1/boe"
    cliente = TestClient(crear_app(Configuracion(dsn_paginas=muerta, dsn_chat=muerta)))
    respuesta = cliente.get("/cobertura")
    assert respuesta.status_code == 503
    assert lineas_de(respuesta.text) == ["OperationalError"]
    assert 'class="aviso-error' in respuesta.text
    assert ' aria-current="page"' not in respuesta.text   # ninguna entrada activa


@pytest.mark.parametrize("ruta, activa", (
    ("/", "/"), ("/cobertura", "/cobertura"), ("/retrasos", "/retrasos"),
    ("/metricas", "/metricas"), ("/ficha?q=cruz", "/ficha"), ("/preguntar", "/preguntar"),
    ("/buscar?q=cruz", None),
))
def test_la_navegacion_resalta_la_pagina_y_el_buscador_va_a_buscar(demo, ruta, activa):
    html = demo["cliente"].get(ruta).text
    resaltadas = re.findall(r'<a href="([^"]+)" aria-current="page">', html)
    assert resaltadas == ([activa] if activa else [])
    assert '<form class="buscador" role="search" action="/buscar" method="get">' in html
    assert 'id="buscador-q" name="q"' in html


# --- el periodo de las métricas (A8, DA8-6) -------------------------------------


def _cliente_sin_base():
    """Una app cuya copia no responde: lo que sale sin conectar sale igual, y
    lo que necesitara la base sería un 503."""
    from fastapi.testclient import TestClient

    from boe_agent.web.app import Configuracion, crear_app

    muerta = "postgresql://x:y@127.0.0.1:1/boe"
    return TestClient(crear_app(Configuracion(dsn_paginas=muerta, dsn_chat=muerta)))


@pytest.mark.parametrize("params, motivo", (
    ({"desde": "2025-13"}, "'2025-13' no es un mes AAAA-MM (de 01 a 12)"),
    ({"desde": "2025-1"}, "'2025-1' no es un mes AAAA-MM (de 01 a 12)"),
    ({"desde": "2025-01", "hasta": "x"}, "'x' no es un mes AAAA-MM (de 01 a 12)"),
    ({"desde": "2025-03", "hasta": "2025-01"}, "2025-03 es posterior a 2025-01"),
    ({"hasta": "2025-02"}, "hasta sin desde: el periodo empieza por desde"),
))
def test_un_periodo_mal_pedido_es_un_400_que_dice_la_forma_sin_conectar(params, motivo):
    respuesta = _cliente_sin_base().get("/metricas", params=params)
    assert respuesta.status_code == 400
    assert lineas_de(respuesta.text) == [
        motivo,
        "el periodo se pide en meses AAAA-MM: /metricas?desde=AAAA-MM (ese mes) o"
        " /metricas?desde=AAAA-MM&hasta=AAAA-MM (de uno a otro, los dos incluidos)",
    ]
    assert 'class="aviso-error' in respuesta.text
    assert "Traceback" not in respuesta.text


@pytest.mark.parametrize("params, motivo", (
    ({"desde": "2025-13"}, "'2025-13' no es un mes AAAA-MM (de 01 a 12)"),
    ({"desde": "2025-03", "hasta": "2025-01"}, "2025-03 es posterior a 2025-01"),
    ({"hasta": "2025-02"}, "hasta sin desde: el periodo empieza por desde"),
))
def test_un_periodo_mal_pedido_en_la_cobertura_es_un_400_sin_conectar(params, motivo):
    # A8b (DA8b-6): `/cobertura` toma el periodo de `/metricas`, y su página de
    # error dice la forma con su propia ruta.
    respuesta = _cliente_sin_base().get("/cobertura", params=params)
    assert respuesta.status_code == 400
    assert lineas_de(respuesta.text) == [
        motivo,
        "el periodo se pide en meses AAAA-MM: /cobertura?desde=AAAA-MM (ese mes) o"
        " /cobertura?desde=AAAA-MM&hasta=AAAA-MM (de uno a otro, los dos incluidos)",
    ]
    assert 'class="aviso-error' in respuesta.text


def test_la_cobertura_de_un_mes_dice_su_periodo_y_lleva_la_marca(demo):
    lineas = lineas_de(demo["cliente"].get("/cobertura", params={"desde": "2025-01"}).text)
    assert lineas[0] == "## periodo: 2025-01 (1 mes pedido)"
    assert any(l.endswith(", del periodo]") for l in lineas)


def test_la_cabecera_no_dice_un_periodo_escrito_a_mano():
    """`base.html` no tiene datos de los que sacar un periodo; la página de
    inicio dice qué hay cargado (DA8-6)."""
    html = _cliente_sin_base().get("/cobertura").text
    assert "<small>Ayudas (BDNS) y contratos (BOE)</small>" in html
    assert "ene–feb" not in html and "2025" not in html


def test_metricas_pinta_los_tres_bloques_de_a5_con_el_rol_de_las_paginas(demo):
    """A5 (`0035`, DA5-1): el rol de las páginas lee las tres vistas que el chat
    no ve, y `/metricas` las pinta detrás de `v_metrica_concentracion_organo`.
    La siembra de `demo`: dos contratos de 1.000,00 del órgano Q2826000H, uno
    de A08435356 y otro de 12345678Z, sin anuncio en L0; los dos con clave."""
    respuesta = demo["cliente"].get("/metricas")
    assert respuesta.status_code == 200
    lineas = lineas_de(respuesta.text)
    cabeceras = [l for l in lineas if l.startswith("## v_metrica_")]
    organo = cabeceras.index("## v_metrica_concentracion_organo [contratos] (1 filas)")
    assert cabeceras[organo + 1:organo + 4] == [
        "## v_metrica_concentracion_organo_top3 [contratos] (1 filas)",
        "## v_metrica_dependencia_adjudicatario [contratos] (2 filas)",
        "## v_metrica_pares_organo_adjudicatario [contratos] (2 filas)",
    ]
    assert "   Q2826000H · 2 · 2000.00 · top3 = 2000.00/2000.00 = 100.000%" in lineas
    assert ("   A08435356 · 1 · 1 · 1000.00 · principal = 1000.00/1000.00 = 100.000%"
            " · Q2826000H · 0") in lineas
    # Sin anuncio en L0, los meses del par son nulos: `-`, nunca 0.
    assert "   Q2826000H · A08435356 · 1 · 1 · - · 1000.00 · 0" in lineas


def test_metricas_pinta_cpv_y_pyme_con_el_rol_de_las_paginas(demo):
    """A2b+A3b (`0039`, DAb-1, DAb-3): el rol de las páginas lee las dos métricas
    y su vista de compañeras, que el chat no ve. La siembra de `demo`: dos
    contratos de 1.000,00 del órgano Q2826000H en dos anuncios de un lote y un
    adjudicatario cada uno, sin CPV y sin marca PYME. Así, una fila sin código
    con los dos lotes, un órgano sin ningún lote marcado, y las dos compañeras
    en 2/2; la de la marca, una medida neutra."""
    respuesta = demo["cliente"].get("/metricas")
    assert respuesta.status_code == 200
    lineas = lineas_de(respuesta.text)
    assert "## v_metrica_cpv [contratos] (1 filas)" in lineas
    assert "   - · - · 2 · 2 · 2000.00" in lineas
    assert "## v_metrica_pyme [contratos] (1 filas)" in lineas
    assert ("   Q2826000H · 2 · pyme = 0/2 = 0.000% · 2 · lotes_pyme = 0/2 = 0.000% · 2000.00"
            " · euros_pyme = 0/2000.00 = 0.000% · mixtos = 0/2000.00 = 0.000%") in lineas
    assert "   lote sin CPV legible: 2/2 = 100.000%  [lotes vigentes]" in lineas
    assert "   adjudicatario sin marca PYME: 2/2 = 100.000%  [contratos vigentes]" in lineas
    medidas = re.findall(r'<div class="ln medida([^"]*)"[^>]*>(.*?)</div>', respuesta.text, re.S)
    (pyme,) = [clase for clase, texto in medidas if "sin marca PYME" in texto]
    (cpv,) = [clase for clase, texto in medidas if "sin CPV legible" in texto]
    # La marca, gris pizarra; el CPV ilegible al 100 %, rojo (`bloques.html`).
    assert (pyme.strip(), cpv.strip()) == ("tono-neutro", "tono-mal")


def test_la_ficha_pinta_el_cpv_y_la_marca(demo):
    """A2b+A3b (`0039`, DAb-4): `/ficha` lee con el rol de las páginas el CPV y
    la marca PYME de lo que ganó el NIF y las dos compañeras de
    `v_cobertura_paginas`. La siembra de `demo`: A08435356 gana un contrato,
    BOE-B-2025-9000, sin CPV y sin marca; el otro, BOE-B-2025-9001, es de la
    persona. Así, una fila sin código con un anuncio y un lote, 0/1
    marcadas (sin lista, porque no hay mezcla), y las compañeras en 2/2."""
    respuesta = demo["cliente"].get("/ficha", params={"q": "A08435356"})
    assert respuesta.status_code == 200
    lineas = lineas_de(respuesta.text)
    assert "   qué se compró, por código CPV del anuncio (1 filas)" in lineas
    tablas = [t for t in re.findall(r'<table class="tabla">(.*?)</table>', respuesta.text, re.S)
              if "cpv_codigo" in t.split("</thead>")[0]]
    assert len(tablas) == 1
    assert lineas_de(tablas[0]) == ["   cpv_codigo · cpv_etiquetas · anuncios · lotes",
                                    "   - · - · 1 · 1"]
    medida = "   adjudicaciones con marca PYME: 0/1 = 0.000%  [sus contratos vigentes]"
    assert medida in lineas
    assert not any(l.startswith("   marca PYME por adjudicación") for l in lineas)
    assert "contratos/lote sin CPV legible: 2/2 = 100.000%  [lotes vigentes]" in lineas
    assert ("contratos/adjudicatario sin marca PYME: 2/2 = 100.000%  [contratos vigentes]"
            in lineas)
    medidas = re.findall(r'<div class="ln medida([^"]*)"[^>]*>(.*?)</div>', respuesta.text, re.S)
    (marca,) = [clase for clase, texto in medidas if "con marca PYME" in texto]
    assert marca.strip() == "tono-neutro"


def test_retrasos_pinta_cada_mes_por_convocante_como_tabla_y_las_companeras_como_medidas(demo):
    """A6 (diseño DA6-3): la prueba de arriba fija el texto de cada línea, y
    ésta su forma. Cada mes con convocantes es una tabla cuya cabecera nombra
    las columnas y cuyas filas son las de la lectura; cada compañera del libro
    de concesiones, una medida con su barra."""
    lectura = retrasos.leer_retrasos(demo["admin"])
    por_mes: dict[str, int] = {}
    for fila in lectura.por_convocante:
        por_mes[fila[0]] = por_mes.get(fila[0], 0) + 1
    assert por_mes and max(por_mes.values()) <= retrasos.MAXIMO_FILAS  # sin corte que contar
    companeras = [f for libro, f, *_ in lectura.companeras if libro == "concesiones"]
    assert companeras

    html = demo["cliente"].get("/retrasos").text
    tablas = [t for t in re.findall(r'<table class="tabla">(.*?)</table>', html, re.S)
              if "convocante_id" in t.split("</thead>")[0]]
    assert len(tablas) == len(por_mes)
    filas = [t.split("<tbody>")[1].count('<tr class="ln">') for t in tablas]
    assert filas == [por_mes[mes] for mes in sorted(por_mes)]
    medidas = re.findall(r'<div class="ln medida[^"]*"[^>]*>(.*?)</div>', html, re.S)
    for figura in companeras:
        assert any(figura in m for m in medidas), figura


def test_ninguna_pagina_de_ficha_da_una_orden_de_terminal(demo):
    # RV-6 (DR-2): las candidatas y la línea de los casados sin NIF nombran
    # la página, no una orden de terminal.
    for params in ({"q": "cruz"}, {"q": "nadie de nada"}):
        assert "python -m" not in demo["cliente"].get("/ficha", params=params).text, params


def test_una_ficha_que_no_coincide_es_un_404_con_sus_lineas(demo):
    respuesta = demo["cliente"].get("/ficha", params={"q": "nadie de nada"})
    assert respuesta.status_code == 404
    assert "ninguna entidad ni adjudicatario coincide" in respuesta.text


#: Un título de más de `ficha.ANCHO_TEXTO` caracteres con el DNI a caballo del corte.
TITULO_CON_UN_DNI_EN_EL_CORTE = "A" * 91 + f" {DNI} Y MÁS TEXTO DETRÁS"


def test_un_dni_a_caballo_del_corte_de_un_titulo_sale_tapado(demo):
    """El corte cae dentro del DNI (columnas 92 a 100): cortado antes de tapar,
    lo que queda no parece un NIF y sus cifras salen en claro."""
    admin = demo["admin"]
    admin.execute("UPDATE concesion SET convocatoria = %s", (TITULO_CON_UN_DNI_EN_EL_CORTE,))
    admin.commit()
    html = demo["cliente"].get("/ficha", params={"q": "Q2866001G"}).text
    assert "A" * 91 + " " + DNI_TAPADO[:7] + "…" in html
    assert DNI[:7] not in html


def test_un_nombre_de_candidata_se_tapa_antes_de_cortarlo():
    """Lo mismo en la lista de candidatas, que corta el nombre por su cuenta."""
    candidatas = db_ficha.Candidatas(
        filas=(("Q2866001G", TITULO_CON_UN_DNI_EN_EL_CORTE, 1, 1, None, None),), total=1,
        sin_ficha=0)
    lineas, _ = ficha.lineas_salida("a", candidatas, None, en_la_web=True,
                                    tapar=enmascarar_personas)
    assert not any(DNI[:7] in linea for linea in lineas)
    assert any(DNI_TAPADO[:7] + "…" in linea for linea in lineas)
