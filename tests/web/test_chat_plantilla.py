"""La plantilla del chat, sin base ni modelo (diseño de la interfaz §3): cada
salida con su llamada y su texto de hoy, las compañeras por `forma` con su
línea exacta, las cifras a la derecha y las preguntas de ejemplo."""

import re
from decimal import Decimal
from html import unescape
from urllib.parse import parse_qs, urlparse

import pytest

from boe_agent.comandos import metricas
from boe_agent.dominio.periodo import LINEA_DE_FECHAS
from boe_agent.pregunta import flujo, instrucciones
from boe_agent.pregunta.evaluacion import cargar_preguntas
from boe_agent.web.app import (
    AVISO_DOS_LIBROS, AVISO_LIBROS_EN_UNA_COLUMNA, AVISO_SIN_FILAS, AVISO_SOLO_CEROS,
    EJEMPLOS_DE_PREGUNTA, MENSAJE_PREGUNTA_LARGA, PLANTILLAS, ROTULO_ADVERTENCIA,
    TITULO_DEL_RESULTADO, contexto_del_chat,
)
from tests.web.conftest import lineas_de, partido

_COBERTURA = (
    ("concesiones", "bandera blanda", 0, 91236, "concesiones vigentes"),
    ("concesiones", "beneficiario sin tipo de entidad", 2058, 58584, "entidades con NIF"),
    ("contratos", "adjudicatario sin clave", 165, 1648, "contratos vigentes"),
    ("contratos", "cuarentena con contrato vigente", 0, 0, "anuncios en cuarentena abierta"),
)


def _companeras(libros):
    lineas = []
    for libro in sorted(libros):
        lineas.extend(metricas.lineas_companeras(libro, list(_COBERTURA)))
    return lineas


#: Las filas con ventana de `v_cobertura` de una copia de dos meses
#: (`db.ficha.CONSULTA_PERIODO`), de las que sale el bloque del periodo (B8).
_DEL_PERIODO = (
    ("concesiones", "ventanas del mes barridas", "2025-01", Decimal(31), Decimal(31), "dias del mes"),
    ("concesiones", "ventanas del mes barridas", "2025-02", Decimal(28), Decimal(28), "dias del mes"),
    ("contratos", "completitud del sumario", "2025-01-02", Decimal(1), Decimal(1), "sumarios"),
    ("contratos", "completitud del sumario", "2025-02-28", Decimal(1), Decimal(1), "sumarios"),
)

#: El bloque que imprime `metricas` sin periodo, y el que la tarjeta pinta al final.
PERIODO = tuple(metricas.lineas_del_periodo(_DEL_PERIODO, None))


def _pintar(r=None, valor="", lineas=None, periodo=(), sin_enlace=frozenset()):
    if lineas is None:
        lineas = _companeras(r.libros) if r is not None else []
    contexto = contexto_del_chat(valor, r, lineas, sin_enlace=sin_enlace, periodo=periodo)
    return PLANTILLAS.env.get_template("preguntar.html").render(**contexto)


def _filas(**resto):
    datos = {"pregunta": "¿cuántas?", "resultado": "filas", "explicacion": "cuenta las filas",
             "sql": "SELECT count(*) AS n FROM concesion", "columnas": ("n",), "filas": ((7,),),
             "libros": frozenset({"concesiones"}), "intento": 1, "segundos": 2.31,
             "modelo": f"boe-demo-gemma4:{instrucciones.HUELLA}"}
    datos.update(resto)
    return flujo.Respuesta(**datos)


def _texto(fragmento: str) -> str:
    """El texto visible de un trozo de HTML, con los espacios juntados."""
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", fragmento)).split())


def _entre(html: str, abre: str, cierra: str) -> str:
    return html.split(abre, 1)[1].split(cierra, 1)[0]


# --- sin pregunta ---------------------------------------------------------------------


def test_sin_pregunta_la_caja_los_ejemplos_y_ninguna_respuesta():
    html = _pintar()
    assert 'id="pregunta-q" name="q"' in html and 'action="/preguntar"' in html
    assert re.search(r'<p id="pensando"[^>]* hidden>pensando…</p>', html)
    assert "<table" not in html and 'class="tarjeta respuesta"' not in html
    assert lineas_de(html) == []


def test_los_ejemplos_son_p16_p14_y_p25_del_tramo_de_desarrollo():
    preguntas = {p.id: p for p in cargar_preguntas()}
    assert EJEMPLOS_DE_PREGUNTA == tuple(preguntas[i].pregunta for i in ("p16", "p14", "p25"))
    assert all(preguntas[i].tramo == "desarrollo" for i in ("p16", "p14", "p25"))


def test_cada_ejemplo_es_un_enlace_que_funciona_sin_javascript():
    html = _pintar()
    enlaces = re.findall(r'<a class="ejemplo" href="([^"]+)" data-pregunta="([^"]+)">([^<]+)</a>', html)
    assert len(enlaces) == len(EJEMPLOS_DE_PREGUNTA)
    for (href, dato, texto), pregunta in zip(enlaces, EJEMPLOS_DE_PREGUNTA):
        url = urlparse(unescape(href))
        assert url.path == "/preguntar" and parse_qs(url.query) == {"q": [pregunta]}
        assert unescape(dato) == unescape(texto) == pregunta


def test_el_javascript_es_corto_y_el_boton_de_copiar_nace_oculto():
    html = _pintar(_filas())
    guion = html.split('<script>\n(function () {')[1].split("</script>")[0]
    assert len(guion.strip().splitlines()) <= 40
    assert '<button class="copiar" type="button" hidden>' in html


# --- la tarjeta de la respuesta ----------------------------------------------------------


def test_la_respuesta_lleva_pregunta_explicacion_sql_tabla_y_pie():
    html = _pintar(_filas())
    tarjeta = _entre(html, '<article class="tarjeta respuesta">', "</article>")
    assert '<h2 class="r-pregunta">¿cuántas?</h2>' in tarjeta
    assert '<span class="chip-modelo">El modelo</span><span>cuenta las filas</span>' in tarjeta
    assert '<details class="r-sql" open>' in tarjeta
    assert '<pre class="informe-sql">SELECT count(*) AS n FROM concesion</pre>' in tarjeta
    assert '<div class="tabla-desliza"><table class="tabla resultado">' in tarjeta
    pie = _texto(_entre(tarjeta, '<footer class="r-pie">', "</footer>"))
    assert pie == f"boe-demo-gemma4:{instrucciones.HUELLA} · intento 1 · 2.31 s"
    assert "más de 200 filas" not in html


def test_mas_de_doscientas_filas_va_en_el_pie():
    html = _pintar(_filas(hay_mas=True))
    pie = _texto(_entre(html, '<footer class="r-pie">', "</footer>"))
    assert pie.endswith("· 2.31 s más de 200 filas")


def test_sin_modelo_el_pie_no_deja_un_separador_suelto():
    html = _pintar(flujo.Respuesta("¿hola?", "modelo", error="la demo arrancó sin modelo"))
    assert _texto(_entre(html, '<footer class="r-pie">', "</footer>")) == "intento 1 · 0.0 s"


def _alineacion(tabla: str) -> list[list[bool]]:
    """Por cada fila (la cabecera primero), si cada celda va a la derecha."""
    return [[clase == ' class="num"' for clase in re.findall(r"<t[hd]( class=\"[a-z]+\")?>", fila)]
            for fila in re.findall(r"<tr>(.*?)</tr>", tabla)]


def test_una_columna_de_cifras_va_entera_a_la_derecha_con_su_cabecera():
    # La de cifras, en medio (p14: procedimiento · lotes · euros) y al principio y al final.
    r = _filas(columnas=("n", "nombre", "euros", "fecha", "total"),
               filas=((1, "uno", Decimal("2.50"), "2025-01-02", 7),
                      (None, "12", Decimal("-3"), "2025-01-03", 8)))
    tabla = _entre(_pintar(r), "<table", "</table>")
    columnas = [True, False, True, False, True]
    assert _alineacion(tabla) == [columnas, columnas, columnas]
    filas = re.findall(r"<tr>(.*?)</tr>", tabla.split("<tbody>")[1])
    # El NULL sale vacío y alineado con su columna; un `12` en una columna de texto, no.
    assert filas[1].startswith('<td class="num"></td><td>12</td><td class="num">-3</td>')


def test_la_de_p14_con_la_columna_de_cifras_en_medio():
    r = _filas(columnas=("procedimientos_raw", "lotes_adjudicados", "total_dinero"),
               filas=(("Negociado sin publicidad", 161, Decimal("273642389.37")),))
    tabla = _entre(_pintar(r), "<table", "</table>")
    assert _alineacion(tabla) == [[False, True, True], [False, True, True]]


def test_una_columna_de_cifras_con_un_texto_va_entera_a_la_izquierda():
    r = _filas(columnas=("a",), filas=((1,), ("dos",), (None,)))
    assert _alineacion(_entre(_pintar(r), "<table", "</table>")) == [[False]] * 4


def test_una_celda_larga_se_parte_y_una_corta_no():
    r = _filas(columnas=("a", "b"), filas=(("x" * 49, "y" * 48),))
    tabla = _entre(_pintar(r), "<tbody>", "</tbody>")
    assert f'<td class="largo">{"x" * 49}</td><td>{"y" * 48}</td>' in tabla


def test_sin_filas_la_tabla_queda_vacia_y_la_llamada_lo_dice():
    # D1: `vacia` lo pone `flujo`; la tabla se pinta vacía y la llamada dice por qué.
    html = _pintar(_filas(filas=(), vacia=True))
    assert "<tbody>\n    </tbody>" in html and "La consulta no devolvió ninguna fila" not in html
    tarjeta = _entre(html, '<article class="tarjeta respuesta">', "</article>")
    assert '<div class="llamada aviso r-vacia" role="note">' in tarjeta
    assert AVISO_SIN_FILAS in tarjeta and AVISO_SOLO_CEROS not in tarjeta
    assert '<span class="punto vacia" aria-hidden="true"></span>' in tarjeta
    assert "Calidad de los datos" in html                 # la cobertura sigue debajo


def test_una_fila_de_ceros_lleva_la_llamada_de_los_ceros_y_la_tabla():
    html = _pintar(_filas(columnas=("n", "s"), filas=((0, None),), vacia=True))
    assert AVISO_SOLO_CEROS in html and AVISO_SIN_FILAS not in html
    assert "<td class=\"num\">0</td>" in html and 'class="punto vacia"' in html


def test_una_respuesta_con_algo_no_lleva_la_llamada_ni_el_punto_ambar():
    html = _pintar(_filas())
    assert "r-vacia" not in html and 'class="punto"' in html
    assert AVISO_SIN_FILAS not in html and AVISO_SOLO_CEROS not in html


def test_las_advertencias_del_segundo_intento_van_una_a_una_con_su_rotulo():
    r = _filas(intento=2, advertencias=("importe_lote se repite: suma con <filtro>", "otra"))
    tarjeta = _entre(_pintar(r), '<article class="tarjeta respuesta">', "</article>")
    llamadas = re.findall(r'<div class="llamada aviso r-advertencia" role="note">.*?</div>', tarjeta)
    assert len(llamadas) == 2
    assert f"{ROTULO_ADVERTENCIA}: importe_lote se repite: suma con &lt;filtro&gt;" in llamadas[0]
    assert f"{ROTULO_ADVERTENCIA}: otra" in llamadas[1]
    # Van en la caja de las llamadas, antes de la tabla.
    assert tarjeta.index("r-advertencia") < tarjeta.index("<table")


# --- las compañeras, por `forma` ------------------------------------------------------


@pytest.mark.parametrize("libros", [{"concesiones"}, {"contratos"}, {"concesiones", "contratos"}])
def test_cada_companera_es_un_ln_con_su_linea_exacta(libros):
    r = _filas(libros=frozenset(libros))
    html = _pintar(r)
    assert lineas_de(html) == partido(_companeras(libros))
    assert html.count('class="ln') == len(lineas_de(html))
    calidad = _entre(html, '<section class="tarjeta calidad"', "</section>")
    assert "<h2 id=\"calidad-titulo\">Calidad de los datos</h2>" in calidad
    assert calidad.count('class="ln') == len(lineas_de(html))   # todas en su tarjeta


def test_sin_libros_no_hay_tarjeta_de_calidad():
    html = _pintar(_filas(libros=frozenset()))
    assert lineas_de(html) == [] and "Calidad de los datos" not in html


def test_los_dos_libros_llevan_su_aviso_dentro_de_la_tarjeta():
    html = _pintar(_filas(libros=frozenset({"concesiones", "contratos"})))
    tarjeta = _entre(html, '<article class="tarjeta respuesta">', "</article>")
    assert '<div class="llamada aviso" role="note">' in tarjeta and AVISO_DOS_LIBROS in tarjeta
    assert AVISO_LIBROS_EN_UNA_COLUMNA not in tarjeta


#: La respuesta de qwen2.5-coder 3b a p10 el 2026-10-25: dos libros bajo una cabecera.
P10_UNION = ("SELECT sum(ayuda_equivalente) AS ayuda_equivalente FROM concesion WHERE"
             " nif_beneficiario = 'A28006104' AND valid_to IS NULL UNION SELECT sum(importe_propio)"
             " AS importe_propio FROM v_adjudicacion WHERE nif_adjudicatario = 'A28006104'")


@pytest.mark.parametrize("libros", (
    frozenset({"concesiones", "contratos"}),
    # La tarjeta lleva el aviso de la columna aunque `libros` traiga uno solo: no lo lee de ahí.
    frozenset({"concesiones"}),
))
def test_los_dos_libros_en_una_columna_llevan_su_propio_aviso(libros):
    r = _filas(sql=P10_UNION, columnas=("ayuda_equivalente",),
               filas=((Decimal("2800552.21"),), (Decimal("16100000.00"),)),
               libros=libros, intento=2)
    tarjeta = _entre(_pintar(r), '<article class="tarjeta respuesta">', "</article>")
    llamadas = _entre(tarjeta, '<div class="r-llamadas">', '<div class="tabla-desliza">')
    assert _texto(llamadas) == AVISO_LIBROS_EN_UNA_COLUMNA
    assert AVISO_DOS_LIBROS not in tarjeta      # el suyo lo dice ya, y más claro
    # La columna sigue en la tarjeta: el aviso no quita la respuesta (C12, diseño §3, 5).
    assert "16100000" in _texto(tarjeta).replace(".", "").replace(",", "")


def test_sin_filas_el_union_no_lleva_el_aviso_de_la_columna():
    r = flujo.Respuesta("¿?", "revisada", sql=P10_UNION, error="UNION…", modelo="falso")
    assert AVISO_LIBROS_EN_UNA_COLUMNA not in _pintar(r)


# --- B8 y B10: la tarjeta acaba con el periodo de los datos ----------------------------


@pytest.mark.parametrize("r", (
    _filas(),
    _filas(filas=(), vacia=True),
    flujo.Respuesta("¿y?", "sin_sql", explicacion="no hay datos de eso", modelo="falso"),
    flujo.Respuesta("¿y?", "error", sql="SELECT 1/0", error="division by zero", modelo="falso"),
), ids=("filas", "cero filas", "sin_sql", "error"))
def test_la_tarjeta_acaba_con_el_bloque_del_periodo_de_metricas(r):
    """B8: el chat no dice el periodo en el prompt; la tarjeta lo pinta de los
    datos, con las líneas que imprime `metricas` (cada una un `.ln` exacto, por
    `forma`), y bajo un cero también. B10: una de ellas dice que los dos libros
    se fechan por sucesos distintos."""
    html = _pintar(r, lineas=[], periodo=PERIODO)
    tarjeta = _entre(html, '<article class="tarjeta respuesta">', "</article>")
    assert lineas_de(tarjeta) == partido(PERIODO)
    assert LINEA_DE_FECHAS in lineas_de(tarjeta)
    # Al final de la tarjeta: tras la tabla y las llamadas, y después sólo el pie, que no
    # es línea de ningún comando.
    for antes in ("</table>", '<div class="r-llamadas">'):
        if antes in tarjeta:
            assert tarjeta.index(antes) < tarjeta.index('class="ln'), antes
    assert tarjeta.rindex('class="ln') < tarjeta.index('<footer class="r-pie">')
    assert 'class="ln' not in tarjeta.split('<footer class="r-pie">')[1]


def test_el_periodo_va_en_la_tarjeta_y_las_companeras_en_la_suya():
    r = _filas(libros=frozenset({"contratos"}))
    html = _pintar(r, periodo=PERIODO)
    assert lineas_de(html) == partido([*PERIODO, *_companeras({"contratos"})])
    assert html.count('class="ln') == len(lineas_de(html))


def test_las_lineas_del_chat_tambien_se_tapan():
    """OD-1, una regla en toda la pantalla: las compañeras y el periodo se tapan
    como las páginas, la línea entera antes de `forma` (`## 12345678 Z` se
    parte en dos piezas que, solas, no son un NIF)."""
    html = _pintar(_filas(), lineas=["## 12345678 Z", "   12345678Z: 1/2 = 50.000%  [x]"],
                   periodo=("## periodo: 12 345 678-Z",))
    assert lineas_de(html) == ["## periodo: ****5678*", "## ****5678*",
                               "   ****5678*: 1/2 = 50.000%  [x]"]
    assert "12345678" not in html


@pytest.mark.parametrize("r", (
    None,
    flujo.Respuesta("", "pregunta_larga", error=MENSAJE_PREGUNTA_LARGA),
    flujo.Respuesta("", "cupo", error="demasiadas"),
    flujo.Respuesta("", "ocupado", error="otra en marcha"),
), ids=("sin pregunta", "larga", "cupo", "ocupado"))
def test_sin_tarjeta_no_hay_bloque_del_periodo(r):
    assert lineas_de(_pintar(r, lineas=[], periodo=PERIODO)) == []


# --- las demás salidas, cada una su llamada con el texto de hoy -----------------------


@pytest.mark.parametrize("resultado", sorted(TITULO_DEL_RESULTADO))
def test_cada_salida_sin_tabla_es_una_llamada_con_su_titulo_y_su_error(resultado):
    r = flujo.Respuesta("¿y?", resultado, sql="SELECT <x>", error="falló <b>&",
                        modelo="falso", intento=2, segundos=1.5)
    html = _pintar(r, lineas=[])
    llamada = _entre(html, '<div class="llamada mal" role="alert">', "</div></div>")
    assert f"<p>{TITULO_DEL_RESULTADO[resultado]}: </p>" in llamada   # el texto de hoy, tal cual
    assert '<pre class="salida">falló &lt;b&gt;&amp;</pre>' in llamada
    assert "<table" not in html
    assert _texto(_entre(html, '<footer class="r-pie">', "</footer>")) == "falso · intento 2 · 1.5 s"


def test_la_revision_del_sql_tiene_su_titulo():
    # C12: un primer intento revisado que no tuvo reintento se enseña como las demás salidas.
    assert TITULO_DEL_RESULTADO["revisada"] == "la revisión del SQL la devolvió al modelo"


def test_sin_sql_es_una_llamada_informativa():
    html = _pintar(flujo.Respuesta("¿y?", "sin_sql", explicacion="no hay datos de eso",
                                   modelo="falso"))
    assert '<div class="llamada info" role="note">' in html
    assert "<p>los datos no pueden contestar esta pregunta</p>" in html
    assert "<table" not in html and '<details class="r-sql"' not in html


def test_el_aviso_del_flujo_sale_en_cada_rama_y_se_escapa():
    for r in (_filas(aviso="aviso <i>"), flujo.Respuesta("q", "error", error="e", aviso="aviso <i>")):
        html = _pintar(r, lineas=[])
        assert '<div class="llamada aviso" role="note">' in html and "aviso &lt;i&gt;" in html


def test_la_pregunta_larga_es_una_llamada_sin_tarjeta():
    r = flujo.Respuesta("", "pregunta_larga", error=MENSAJE_PREGUNTA_LARGA)
    html = _pintar(r, valor="a" * 501)
    assert '<div class="llamada aviso" role="alert">' in html and MENSAJE_PREGUNTA_LARGA in html
    assert 'class="tarjeta respuesta"' not in html and "<table" not in html
    assert f'value="{"a" * 501}"' in html


# --- C13: la respuesta es un borrador, y las páginas están al lado --------------------

CHIP_BORRADOR = '<span class="chip-borrador">Borrador</span>'
PAGINAS_DE_COMPROBAR = ("/ficha", "/buscar", "/metricas", "/cobertura")


def _comprobar(html: str) -> str:
    return _entre(html, '<aside class="r-comprobar"', "</aside>")


@pytest.mark.parametrize("r", (
    _filas(),
    flujo.Respuesta("¿y?", "sin_sql", explicacion="no hay datos de eso", modelo="falso"),
    *(flujo.Respuesta("¿y?", resultado, sql="SELECT 1", error="e") for resultado in
      sorted(TITULO_DEL_RESULTADO)),
), ids=lambda r: r.resultado)
def test_cada_tarjeta_lleva_el_chip_de_borrador_en_su_cabecera(r):
    cabecera = _entre(_pintar(r, lineas=[]), '<header class="r-cab">', "</header>")
    assert cabecera.count(CHIP_BORRADOR) == 1


@pytest.mark.parametrize("r", (
    None,
    flujo.Respuesta("", "pregunta_larga", error=MENSAJE_PREGUNTA_LARGA),
    flujo.Respuesta("", "cupo", error="demasiadas"),
    flujo.Respuesta("", "ocupado", error="otra en marcha"),
), ids=("sin pregunta", "larga", "cupo", "ocupado"))
def test_sin_tarjeta_no_hay_chip_ni_paginas_para_comprobar(r):
    html = _pintar(r, lineas=[])
    assert CHIP_BORRADOR not in html and 'class="r-comprobar"' not in html


@pytest.mark.parametrize("r", (
    _filas(),
    *(flujo.Respuesta("¿y?", resultado, sql="SELECT 1", error="e") for resultado in
      sorted(TITULO_DEL_RESULTADO)),
), ids=lambda r: r.resultado)
def test_la_tarjeta_acaba_con_las_paginas_para_comprobar(r):
    html = _pintar(r, lineas=[])
    tarjeta = _entre(html, '<article class="tarjeta respuesta">', "</article>")
    bloque = _comprobar(tarjeta)
    assert re.findall(r'<a href="(/[a-z]+)"', bloque) == list(PAGINAS_DE_COMPROBAR)
    # Antes del pie: es parte de la respuesta, no una nota al margen de la página.
    assert tarjeta.index('class="r-comprobar"') < tarjeta.index('<footer class="r-pie">')


def test_si_el_modelo_declina_no_hay_paginas_para_comprobar():
    # Lo que los datos no tienen tampoco lo tiene una página.
    html = _pintar(flujo.Respuesta("¿y?", "sin_sql", explicacion="no hay datos de eso"))
    assert 'class="r-comprobar"' not in html


def test_el_nif_de_una_empresa_en_la_pregunta_lleva_a_su_ficha():
    html = _pintar(_filas(pregunta="¿Qué organismos dieron ayudas a Q3918001C y a A08435356?"))
    fichas = re.findall(r'<a class="r-ficha" href="([^"]+)">([^<]+)</a>', _comprobar(html))
    assert fichas == [("/ficha/Q3918001C", "Ficha de Q3918001C"),
                      ("/ficha/A08435356", "Ficha de A08435356")]


def test_ni_una_persona_ni_un_organo_de_contratacion_llevan_a_una_ficha():
    # DW-11 y DW-17, aunque la pregunta llegue sin tapar (la app la tapa antes, G1 §2.6).
    r = _filas(pregunta="¿Cuánto ganaron 12345678Z, Q2826000H y A08435356?")
    bloque = _comprobar(_pintar(r, sin_enlace=frozenset({"Q2826000H"})))
    assert re.findall(r'class="r-ficha" href="([^"]+)"', bloque) == ["/ficha/A08435356"]
    assert "12345678Z" not in bloque and "5678" not in bloque


def test_sin_nif_en_la_pregunta_no_hay_enlace_directo_a_una_ficha():
    assert 'class="r-ficha"' not in _comprobar(_pintar(_filas()))


def test_la_pagina_dice_que_la_respuesta_es_un_borrador_sin_dar_una_cifra():
    # El pie promete "sin cifras añadidas": ningún texto fijo nuevo lleva un número.
    html = _pintar(_filas(pregunta="¿cuántas?"), lineas=[])
    sub = _texto(_entre(html, '<p class="sub">', "</p>"))
    assert "borrador" in sub and "a menudo" in sub
    fijos = sub + _texto(_comprobar(html)) + _texto(_entre(_pintar(), '<ol class="pasos"', "</ol>"))
    assert not re.search(r"\d", fijos)
