"""Qué se enlaza a una ficha y qué se queda en texto (diseño §4.2, DW-11)."""

import pytest

from boe_agent.web.enlaces import (
    enlazar, enmascarar_personas, es_enlazable, es_nif_de_persona, para_el_chat,
)


@pytest.mark.parametrize("valor, enlaza", (
    ("Q2866001G", True),      # CIF de un organismo
    ("A08435356", True),      # CIF de una sociedad
    ("q2866001g", True),      # se normaliza como en clasificar
    ("12345678Z", False),     # DNI: persona física
    ("X1234567L", False),     # NIE: persona física
    ("K1234567A", False),     # prefijo K del RGAT: persona física
    ("****1234*", False),     # enmascarado
    ("CONVENIOS", False),     # nueve letras, no un NIF
    ("MOVILIDAD", False),     # nueve letras con forma de prefijo M: una palabra
    ("", False),
))
def test_es_enlazable(valor, enlaza):
    assert es_enlazable(valor) is enlaza


@pytest.mark.parametrize("valor, persona", (
    ("12345678Z", True),
    ("X1234567L", True),
    ("K1234567A", True),
    ("M1234567A", True),
    ("x1234567l", True),
    ("Q2866001G", False),     # un CIF no es una persona
    ("MOVILIDAD", False),     # forma de persona (M + siete + letra), pero sin un dígito
    ("MUNICIPAL", False),
    ("LANZAROTE", False),
    ("****1234*", False),
    ("", False),
))
def test_es_nif_de_persona(valor, persona):
    assert es_nif_de_persona(valor) is persona


def test_un_cif_se_enlaza_y_un_dni_no():
    html = str(enlazar("A08435356 y 12345678Z"))
    assert '<a href="/ficha/A08435356">A08435356</a>' in html
    assert "12345678Z" in html and 'href="/ficha/12345678Z"' not in html


def test_el_prefijo_nif_queda_dentro_del_enlace():
    assert str(enlazar("nif:Q2866001G")) == '<a href="/ficha/Q2866001G">nif:Q2866001G</a>'


def test_lo_demas_se_escapa():
    assert str(enlazar("<b>Q2866001G</b>")) == (
        '&lt;b&gt;<a href="/ficha/Q2866001G">Q2866001G</a>&lt;/b&gt;'
    )


def test_no_corta_un_token_mas_largo():
    # Un hash de 64 caracteres no contiene "NIF" de nueve dentro.
    assert "href" not in str(enlazar("a" * 30 + "Q2866001G" + "b" * 25))


def test_none_es_texto_vacio():
    assert str(enlazar(None)) == ""


def test_una_palabra_con_forma_de_prefijo_sale_como_texto():
    for palabra in ("MOVILIDAD", "MUNICIPAL", "LANZAROTE"):
        assert str(enlazar(f"plan de {palabra} 2025")) == f"plan de {palabra} 2025"
        assert enmascarar_personas(f"plan de {palabra} 2025") == f"plan de {palabra} 2025"


@pytest.mark.parametrize("entrada, salida", (
    ("12345678Z", "****5678*"),                  # DNI
    ("nif:X1234567L", "nif:****4567*"),          # NIE con el prefijo de las claves
    ("K1234567A gana", "****4567* gana"),        # prefijo K del RGAT
    ("A08435356", "A08435356"),                  # un CIF no se toca
    ("****1234*", "****1234*"),                  # lo ya enmascarado tampoco
    ("MOVILIDAD MUNICIPAL LANZAROTE", "MOVILIDAD MUNICIPAL LANZAROTE"),  # palabras
    (None, ""),
))
def test_enmascarar_personas(entrada, salida):
    assert enmascarar_personas(entrada) == salida


def test_en_el_chat_una_persona_sale_enmascarada_y_sin_enlace():
    html = str(para_el_chat("12345678Z y A08435356"))
    assert "12345678Z" not in html and "****5678*" in html
    assert '<a href="/ficha/A08435356">A08435356</a>' in html


@pytest.mark.parametrize("entrada, salida", (
    ("12345678-Z", "****5678*"),
    ("12.345.678-Z", "****5678*"),
    ("12.345.678Z", "****5678*"),
    ("12345678 Z", "****5678*"),
    ("X-1234567-L", "****4567*"),
    ("X1234567-L", "****4567*"),
    ("X-1234567 L", "****4567*"),
    ("nif:12.345.678-Z de", "nif:****5678* de"),
    ("a 12.345.678-Z y A08435356", "a ****5678* y A08435356"),
))
def test_enmascarar_personas_con_separadores(entrada, salida):
    assert enmascarar_personas(entrada) == salida


@pytest.mark.parametrize("texto", (
    "Q28.660.01G",            # forma de sociedad con puntos
    "A08.435.356",
    "12.345.678",             # un número sin letra
    "importe 12.345.678 euros",
    "12345678 Zaragoza",      # la letra es el comienzo de una palabra
    "2025-12345678Z4",        # pegado a otro alfanumérico
    "importe 12.345.678 y 11.000.000",   # una cifra y una conjunción
    "12345678 a 2025",
    "3 de 12345678 o más",
    "12.345.678 M",           # con puntos, el espacio no se admite
    "x1234567 y",
    "12345678 U",             # la U no cierra ningún DNI
))
def test_enmascarar_personas_deja_lo_que_no_es_una_persona(texto):
    assert enmascarar_personas(texto) == texto


def test_el_dni_con_separadores_no_se_enlaza_en_el_chat():
    html = str(para_el_chat("12.345.678-Z"))
    assert "12.345.678" not in html and "****5678*" in html and "href" not in html


def test_un_nif_de_sin_enlace_sale_como_texto_y_los_demas_se_enlazan():
    """DW-17: el NIF de un órgano de contratación no lleva a una ficha."""
    html = str(enlazar("Q2826000H compra a A08435356", sin_enlace=frozenset({"Q2826000H"})))
    assert "Q2826000H compra a" in html and 'href="/ficha/Q2826000H"' not in html
    assert '<a href="/ficha/A08435356">A08435356</a>' in html


def test_sin_enlace_vale_con_el_prefijo_nif_y_en_minusculas():
    sin = frozenset({"Q2826000H"})
    assert str(enlazar("nif:Q2826000H", sin_enlace=sin)) == "nif:Q2826000H"
    assert str(enlazar("q2826000h", sin_enlace=sin)) == "q2826000h"


def test_sin_enlace_sigue_escapando_el_texto():
    assert str(enlazar("<i>Q2826000H</i>", sin_enlace=frozenset({"Q2826000H"}))) == (
        "&lt;i&gt;Q2826000H&lt;/i&gt;"
    )


def test_por_defecto_sin_enlace_esta_vacio():
    assert 'href="/ficha/Q2826000H"' in str(enlazar("Q2826000H"))


def test_en_el_chat_un_nif_de_sin_enlace_es_texto_y_la_mascara_sigue_en_pie():
    html = str(para_el_chat(
        "Q2826000H, 12345678Z y A08435356", sin_enlace=frozenset({"Q2826000H"})))
    assert 'href="/ficha/Q2826000H"' not in html and "Q2826000H" in html
    assert "12345678Z" not in html and "****5678*" in html
    assert '<a href="/ficha/A08435356">A08435356</a>' in html
