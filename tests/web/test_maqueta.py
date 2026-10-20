"""`web/maqueta.py` y las plantillas de bloques, sin base (diseño de la
interfaz §1, §3): cada bloque sale una vez y en su orden, y la página pintada
tiene un `.ln` por línea con su texto exacto, con las líneas sintéticas de
`test_forma` y con líneas al azar, en cada reparto de tarjetas."""

import random
import re

import pytest

from boe_agent.web import maqueta
from boe_agent.web.app import PLANTILLAS, contexto_de_pagina
from boe_agent.web.forma import formar
from tests.web.conftest import lineas_de, partido
from tests.web.test_forma import _paginas_sinteticas

#: Las claves de página con su propio reparto, más la de error y una sin reparto.
CLAVES = ("inicio", "cobertura", "metricas", "ficha", "buscar", "retrasos", "error")

_TROZOS = ["# ", "## ", "   ", "  ", " · ", ": ", "/", " = ", "%", "  [", "]", "(", ")",
           "sin filas", "sin clave", "sin denominador", "AVISO: ", "… y 3 filas más",
           " (4 filas)", "(ninguna)", "2025-01", " p50 ", '"', "nif:Q2866001G", "A08435356",
           "concesiones/", "contratos/", "12.500", "abc", "\n", " ", "eje", "_", "<b>", "&amp;"]


def _al_azar(semilla: int, veces: int) -> list[list[str]]:
    azar = random.Random(semilla)
    return [["".join(azar.choice(_TROZOS) for _ in range(azar.randint(0, 8)))
             for _ in range(azar.randint(1, 14))] for _ in range(veces)]


def _pintar(lineas, clave, **resto) -> str:
    contexto = contexto_de_pagina(
        "t", lineas, clave=clave, sin_enlace=frozenset(),
        estado=503 if clave == "error" else 200, **resto)
    return PLANTILLAS.env.get_template("lineas.html").render(**contexto)


# --- la maqueta ---------------------------------------------------------------------


@pytest.mark.parametrize("reparto", (
    maqueta.por_libro,
    lambda b: maqueta.por_cabecera(b, frozenset({"seccion"})),
    lambda b: maqueta.por_cabecera(b, frozenset({"grupo"})),
    lambda b: maqueta.por_cabecera(b, frozenset()),
))
def test_cada_bloque_sale_una_vez_y_en_orden(reparto):
    paginas = list(_paginas_sinteticas().values()) + _al_azar(20261008, 200)
    for lineas in paginas:
        bloques = formar(lineas)
        assert maqueta.bloques_de(reparto(bloques)) == bloques


def test_cobertura_va_en_una_tarjeta_por_libro_y_sin_rotulos():
    tarjetas = maqueta.por_libro(formar(_paginas_sinteticas()["cobertura"]))
    assert [t.libro for t in tarjetas] == ["concesiones", "contratos"]
    tramos = [tr for t in tarjetas for tr in t.tramos]
    assert {tr.tipo for tr in tramos} == {"medidas"}
    assert all(tr.rotulo is None for tr in tramos)


def test_las_companeras_de_la_ficha_llevan_el_rotulo_de_su_libro():
    """`compañeras:` no nombra libro: cada tramo de medidas seguidas de un libro
    lo nombra encima; bajo `periodo barrido [concesiones]:` no hace falta."""
    lineas = [
        "## cobertura",
        "periodo barrido [concesiones]:",
        "concesiones/ventanas del mes barridas/2025-01: 31/31 = 100.000%  [dias]",
        "compañeras:",
        "concesiones/cuarentena: 3/41178 = 0.007%  [concesiones]",
        "contratos/cuarentena: 0/1238 = 0.000%  [anuncios]",
    ]
    (tarjeta,) = maqueta.por_cabecera(formar(lineas), frozenset({"seccion"}))
    periodo, companeras = tarjeta.tramos
    assert periodo.tipo == companeras.tipo == "panel"
    assert [h.rotulo for h in periodo.hijos] == [None]
    assert [h.rotulo for h in companeras.hijos] == ["concesiones", "contratos"]


# --- la página pintada ------------------------------------------------------------------


@pytest.mark.parametrize("clave", CLAVES)
def test_cada_linea_es_un_elemento_con_su_texto_exacto(clave):
    paginas = list(_paginas_sinteticas().values()) + _al_azar(7, 120)
    for lineas in paginas:
        html = _pintar(lineas, clave)
        assert lineas_de(html) == partido(lineas)
        assert html.count('class="ln') == len(partido(lineas))


def test_un_separador_se_oculta_y_no_se_pierde():
    html = _pintar(["   a · b · 12.5"], "metricas")
    assert '<span class="oculto"> · </span>' in html
    assert '<span class="sangria">   </span>' in html


def test_el_libro_de_una_medida_va_oculto_bajo_su_rotulo():
    html = _pintar(["concesiones/cuarentena: 3/41178 = 0.007%  [concesiones]"], "cobertura")
    assert '<span class="libro oculto">concesiones/</span>' in html
    assert '<h2>Concesiones</h2>' in html


def _tono(linea: str) -> str:
    html = _pintar([linea], "cobertura")
    tono = re.search(r'class="ln medida (tono-[a-z]+)"', html)
    assert tono is not None, html
    return tono.group(1)


@pytest.mark.parametrize("pct, tono", (
    ("0.000%", "tono-bien"), ("0.999%", "tono-bien"), ("1.000%", "tono-regular"),
    ("9.999%", "tono-regular"), ("10.000%", "tono-mal"), ("97.736%", "tono-mal"),
))
def test_el_color_de_la_barra_cuando_lo_bajo_es_lo_bueno(pct, tono):
    assert _tono(f"concesiones/cuarentena: 1/2 = {pct}  [x]") == tono


@pytest.mark.parametrize("pct, tono", (
    ("100.000%", "tono-bien"), ("99.500%", "tono-bien"), ("95.000%", "tono-regular"),
    ("90.000%", "tono-mal"), ("10.000%", "tono-mal"),
))
def test_el_color_de_la_barra_cuando_lo_alto_es_lo_bueno(pct, tono):
    linea = f"concesiones/ventanas del mes barridas/2025-01: 1/2 = {pct}  [dias]"
    assert _tono(linea) == tono


@pytest.mark.parametrize("linea", (
    "concesiones/descartes de L0: 3962781/4054597 = 97.736%  [registros recibidos de BDNS]",
    "concesiones/descartes de L0/2025-01-08: 539315/542458 = 99.421%  [registros en la ventana]",
    "   descartes de L0: 1/2 = 0.500%  [registros recibidos de BDNS]",
))
def test_los_descartes_de_l0_van_en_un_tono_neutro_a_cualquier_porcentaje(linea):
    assert _tono(linea) == "tono-neutro"


@pytest.mark.parametrize("linea", (
    "   dinero en lotes compartidos: 705232174.00/2029756308.06 = 34.745%  [euros adjudicados]",
    "   lote con varios adjudicatarios: 21/1541 = 1.363%  [lotes vigentes]",
    "contratos/dinero en lotes compartidos: 1/2 = 50.000%  [euros adjudicados]",
))
def test_los_lotes_compartidos_van_en_un_tono_neutro(linea):
    assert _tono(linea) == "tono-neutro"


@pytest.mark.parametrize("linea", (
    "contratos/cuarentena con contrato vigente: 0/0 = sin denominador  [anuncios]",
    "   sin clave: -/26 = sin clave  [concesiones]",
))
def test_sin_porcentaje_la_barra_es_neutra_y_vacia(linea):
    html = _pintar([linea], "cobertura")
    assert "tono-nulo" in html and 'style="width: 0"' in html


def test_la_barra_no_pasa_del_cien():
    html = _pintar(["concesiones/x: 3/2 = 150.000%  [y]"], "cobertura")
    assert "max(3px, 100.000%)" in html


def _alineacion(html: str) -> list[list[bool]]:
    """Por fila de la tabla (cabecera incluida), qué celdas llevan `class="num"`."""
    return [[clase == ' class="num"' for clase in re.findall(r"<t[hd]( class=\"[a-z]+\")?>", fila)]
            for fila in re.findall(r"<tr class=\"ln\">.*?</tr>", html, re.S)]


def test_las_celdas_de_cifras_se_alinean_a_la_derecha():
    lineas = ["## v_metrica_x [concesiones] (2 filas)",
              "   eje · euros · cuota",
              "   instrumento · 4743402561.50 · 12,5%",
              "   - · -3 · top1 = 1/2 = 50.000%"]
    html = _pintar(lineas, "metricas")
    assert '<th class="num"><span class="columna">euros</span>' in html
    assert '<td class="num"><span class="celda">4743402561.50</span>' in html
    assert '<td class="num"><span class="celda">12,5%</span>' in html
    # `12,5%` y la razón `top1 = 1/2 = 50.000%` son cifras: la columna entera va a la derecha.
    assert '<th class="num"><span class="columna">cuota</span>' in html
    assert '<td class="num"><span class="celda">top1 = 1/2 = 50.000%</span>' in html
    # La de `eje` mezcla un texto y un `-`: a la izquierda, con su cabecera.
    assert [fila[0] for fila in _alineacion(html)] == [False, False, False]


def test_una_columna_de_cifras_con_guiones_va_entera_a_la_derecha_con_su_cabecera():
    # Los `-` son el hueco que imprime el comando: no deciden la columna (como un NULL en
    # el chat), pero se alinean con ella (revisión final, M1).
    lineas = ["## v_metrica_x [concesiones] (3 filas)",
              "   procedimiento_codigo · lotes · euros",
              "   - · 4 · 12.5",
              "   P1 · - · -",
              "   P2 · 7 · 3"]
    html = _pintar(lineas, "metricas")
    assert _alineacion(html) == [[False, True, True]] * 4


def test_una_columna_de_texto_con_numeros_sueltos_va_entera_a_la_izquierda():
    # `eje · valor`: `1`, `2`, `AUTONOMICA` (M1).
    lineas = ["## v_metrica_x [concesiones] (3 filas)",
              "   eje · valor",
              "   a · 1",
              "   b · 2",
              "   c · AUTONOMICA"]
    assert _alineacion(_pintar(lineas, "metricas")) == [[False, False]] * 4


def test_una_columna_de_razones_va_entera_a_la_derecha():
    # `top1 = 28223.34/28223.34 = 100.000%` es una cifra, aunque no sea sólo un número (M2).
    lineas = ["## v_metrica_x [concesiones] (2 filas)",
              "   nif · razon",
              "   A1 · top1 = 28223.34/28223.34 = 100.000%",
              "   A2 · principal = 25000/50000 = 50.000%"]
    assert _alineacion(_pintar(lineas, "metricas")) == [[False, True]] * 3


def test_un_nif_de_una_parte_se_enlaza_y_el_html_se_escapa():
    html = _pintar(['"<b>": 1 entidades · 0 órganos', "entidades:",
                    "  nif:A08435356  A08435356 EMPRESA  (1)"], "buscar")
    assert 'href="/ficha/A08435356"' in html
    assert "&lt;b&gt;" in html and '"<b>"' not in html
    assert '<span class="contador cero">0 órganos</span>' in html


# --- OD-1: la persona física sale enmascarada (diseño del chat C1 a C8, §3 C4) ----------


def test_la_pagina_tapa_a_una_persona_en_la_linea_entera_antes_de_partirla():
    """`forma` parte `## 12345678 Z` en `12345678` y ` Z`, y ninguna de las dos
    partes, sola, es un NIF: por eso la máscara va sobre la línea entera, antes
    de `formar`, y no sólo parte a parte."""
    html = _pintar(["## 12345678 Z", "## 12 345 678-Z", "   12345678Z · A08435356 · 3"],
                   "metricas")
    assert lineas_de(html) == ["## ****5678*", "## ****5678*", "   ****5678* · A08435356 · 3"]
    assert "12345678" not in html and 'href="/ficha/A08435356"' in html


def test_el_filtro_enlazar_tambien_tapa_a_una_persona():
    """La segunda capa: un texto que una plantilla pase por `enlazar` sin venir
    de las líneas de la página sale tapado igual, con la empresa enlazada."""
    pintado = PLANTILLAS.env.from_string("{{ t | enlazar(s) }}").render(
        t="12345678Z y A08435356", s=frozenset())
    assert pintado == '****5678* y <a href="/ficha/A08435356">A08435356</a>'


def test_la_hoja_de_estilo_no_cambia_la_mayuscula_de_ninguna_linea_de_comando():
    # Lo que se ve es lo que el comando imprime (revisión final, M3): ni `::first-letter` ni
    # `text-transform` sobre títulos de sección o de grupo, leyendas ni cabeceras de tabla.
    # Quedan los textos fijos de la página, que no son línea de ningún comando.
    from pathlib import Path

    import boe_agent.web

    css = (Path(boe_agent.web.__file__).parent / "plantillas" / "demo.css").read_text()
    reglas = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    con_cambio = [selector.strip() for selector, cuerpo in reglas if "text-transform" in cuerpo]
    assert con_cambio == [
        "h1::first-letter", ".titulo-de-bloque h2::first-letter", ".rotulo-libro",
        ".ejemplos-rotulo", ".chip-modelo"]
