"""La línea `chat.pregunta` tapada (`app.linea_de_registro_tapada`), sin base: lo que un
visitante teclea no llega entero al registro, y la línea sigue siendo JSON."""

import json

import pytest

from boe_agent.pregunta import flujo
from boe_agent.web.app import linea_de_registro_tapada


@pytest.mark.parametrize("separador", (" ", "\n", "\t", "\r\n"))
@pytest.mark.parametrize("crudo, tapado", (
    ("ana.garcia@gmail.com", "[correo]"),
    ("612345678", "[teléfono]"),
    ("ES9121000418450200051332", "[IBAN]"),
))
def test_la_pregunta_y_el_sql_salen_tapados(separador, crudo, tapado):
    r = flujo.Respuesta(f"avisad a{separador}{crudo}", "filas",
                        sql=f"SELECT 1 WHERE 'a{separador}{crudo}' <> ''")
    linea = linea_de_registro_tapada(r)
    campos = json.loads(linea)
    assert crudo not in linea
    assert tapado in campos["pregunta"] and tapado in campos["sql"]


@pytest.mark.parametrize("texto", (
    "a\n@x.es", "a\t@x.es", "a\x07@x.es",              # un escape de JSON pegado a la arroba
    "a\nS91 2100 0418 4502 0005 1332",                 # ...o a lo que parece un IBAN
))
def test_un_escape_de_json_no_lo_parte_la_mascara(texto):
    # Revisión del 2026-11-03: tapada la línea ya escrita, `\n@x.es` se leía como el correo
    # `n@x.es` y quedaba `\[correo]`, que no es JSON. Se tapan los valores, nunca el texto.
    r = flujo.Respuesta(texto, "filas", sql=f"SELECT '{texto}'")
    campos = json.loads(linea_de_registro_tapada(r))
    assert campos["pregunta"] == texto and campos["sql"] == f"SELECT '{texto}'"


def test_un_campo_sin_tapar_por_su_cuenta_sale_tapado_por_la_pasada_de_la_linea():
    r = flujo.Respuesta("¿y?", "filas", sql="SELECT 1", modelo="falso de ana@x.es")
    campos = json.loads(linea_de_registro_tapada(r))
    assert campos["modelo"] == "falso de [correo]"


def test_un_campo_nuevo_en_una_lista_o_un_objeto_sale_tapado(monkeypatch):
    linea = json.dumps({"n": 3, "x": ["ana@x.es", {"y": "12345678Z", "z": None}]})
    monkeypatch.setattr(flujo, "linea_de_registro", lambda r: linea)
    campos = json.loads(linea_de_registro_tapada(flujo.Respuesta("", "filas")))
    assert campos == {"n": 3, "x": ["[correo]", {"y": "****5678*", "z": None}]}


def test_los_numeros_de_la_linea_no_se_tocan():
    # Un número no pasa por la máscara aunque su parte decimal parezca un teléfono: se
    # tapan los valores de texto, y `segundos` no lo es.
    r = flujo.Respuesta("mi móvil es 612345678", "filas", sql="SELECT 1",
                        segundos=1.612345678, modelo="boe-demo-gemma4:612345678abc", intento=2)
    campos = json.loads(linea_de_registro_tapada(r))
    assert campos["pregunta"] == "mi móvil es [teléfono]"
    assert (campos["segundos"], campos["modelo"], campos["intento"]) == (
        1.612345678, "boe-demo-gemma4:612345678abc", 2)
