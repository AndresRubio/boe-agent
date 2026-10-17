"""El prompt (diseño §5.1, 2 y §5.3) y los ejemplos que lo acompañan."""

import json
import re

import pytest

from boe_agent.pregunta import esquema, instrucciones
from boe_agent.pregunta.guarda import comprobar
from boe_agent.pregunta.traductor import Mensaje


def test_los_ejemplos_cargan_y_pasan_la_guarda():
    ejemplos = instrucciones.cargar_ejemplos()
    assert 6 <= len(ejemplos) <= 12
    assert any(e.sql is None for e in ejemplos)       # uno que los datos no contestan
    for e in ejemplos:
        assert e.pregunta.strip() and e.explicacion.strip()
        if e.sql is not None:
            comprobar(e.sql)


def test_los_mensajes():
    ejemplos = instrucciones.cargar_ejemplos()
    m = instrucciones.mensajes("ESQUEMA", ejemplos, "¿pregunta?")
    assert m[0].rol == "system"
    assert "ESQUEMA" in m[0].contenido
    for regla in instrucciones.REGLAS:
        assert regla in m[0].contenido
    assert [x.rol for x in m[1:-1]] == ["user", "assistant"] * len(ejemplos)
    assert json.loads(m[2].contenido) == {"sql": ejemplos[0].sql,
                                          "explicacion": ejemplos[0].explicacion}
    assert (m[-1].rol, m[-1].contenido) == ("user", "¿pregunta?")


def test_las_reglas_del_dinero_y_las_fechas():
    texto = "\n".join(instrucciones.REGLAS)
    for palabra in ("ayuda_equivalente", "importe_propio", "importe_lote", "representa_al_lote",
                    "l0_documentos.ventana", "valid_to IS NULL"):
        assert palabra in texto, palabra


def test_ninguna_regla_nombra_una_columna_que_el_chat_no_ve():
    # C2: importe e importe_adjudicacion ya no están en las vistas del chat; nombrarlas
    # en una regla, aunque sea para prohibirlas, invita a escribirlas.
    texto = "\n".join(instrucciones.REGLAS)
    for columnas in esquema.COLUMNAS_FUERA_DEL_CHAT.values():
        for columna in columnas:
            assert not re.search(rf"(?<!\w){columna}(?!\w)", texto), columna
    assert "El dinero de una concesión es ayuda_equivalente." in texto


def test_la_huella_cambia_con_el_prompt():
    ejemplos = instrucciones.cargar_ejemplos()
    a = instrucciones.huella("ESQUEMA", ejemplos)
    assert len(a) == 12 and a == instrucciones.huella("ESQUEMA", ejemplos)
    assert a != instrucciones.huella("OTRO", ejemplos)
    assert a != instrucciones.huella("ESQUEMA", ejemplos[1:])


def test_el_reintento_lleva_la_salida_y_el_error():
    m = instrucciones.reintento('{"sql": "x"}', "syntax error")
    assert [x.rol for x in m] == ["assistant", "user"]
    assert m[0].contenido == '{"sql": "x"}' and "syntax error" in m[1].contenido


def test_el_error_del_reintento_se_corta():
    # G1 §2.2: lo que vuelve al modelo es su propia salida y un error acotado, nunca más.
    largo = "x" * 1000
    m = instrucciones.reintento('{"sql": "x"}', largo)
    assert "x" * instrucciones.LARGO_MAXIMO_ERROR + "…" in m[1].contenido
    assert "x" * (instrucciones.LARGO_MAXIMO_ERROR + 1) not in m[1].contenido
    assert instrucciones.LARGO_MAXIMO_ERROR == 400
    corto = instrucciones.reintento('{"sql": "x"}', "syntax error")
    assert "…" not in corto[1].contenido


def test_la_fecha_de_un_contrato_se_une_sin_duplicar_descargas():
    union = "(SELECT DISTINCT documento_id, ventana FROM l0_documentos)"
    assert union in " ".join(instrucciones.REGLAS)
    assert union in esquema.DESCRIPCIONES["l0_documentos"]
    ejemplo = next(e for e in instrucciones.cargar_ejemplos() if "semana" in e.pregunta)
    assert union in ejemplo.sql


def test_un_ejemplo_con_campos_de_menos_no_carga(tmp_path):
    ruta = tmp_path / "ejemplos.csv"
    ruta.write_text('pregunta,sql,explicacion\n"¿una?","SELECT 1"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="faltan o sobran"):
        instrucciones.cargar_ejemplos(ruta=ruta)


# --- DW-19: el Modelfile y el prompt horneado ----------------------------------------------

def _esperado(esquema_texto="ESQUEMA"):
    ejemplos = instrucciones.cargar_ejemplos()
    return ejemplos, instrucciones.mensajes(esquema_texto, ejemplos, "")[:-1]


def test_prefijo_horneado_sin_mensajes_es_cero_aunque_el_sistema_sea_otro():
    ejemplos, _ = _esperado()
    assert instrucciones.prefijo_horneado("You are Qwen, created by Alibaba Cloud.", (),
                                          "ESQUEMA", ejemplos) == 0
    assert instrucciones.prefijo_horneado("", (), "ESQUEMA", ejemplos) == 0


def test_prefijo_horneado_con_el_mismo_prompt_es_uno_mas_dos_por_ejemplo():
    ejemplos, prefijo = _esperado()
    assert instrucciones.prefijo_horneado(prefijo[0].contenido, tuple(prefijo[1:]), "ESQUEMA",
                                          ejemplos) == 1 + 2 * len(ejemplos) == len(prefijo)


def test_prefijo_horneado_con_otro_prompt_lo_rechaza_nombrando_la_huella():
    ejemplos, prefijo = _esperado()
    huella = instrucciones.huella("ESQUEMA", ejemplos)
    pares = tuple(prefijo[1:])
    cambiado = list(pares)
    cambiado[2] = Mensaje(pares[2].rol, pares[2].contenido + " ")
    casos = {
        "un carácter del sistema": (prefijo[0].contenido + "x", pares),
        "un ejemplo cambiado": (prefijo[0].contenido, tuple(cambiado)),
        "mensajes bien, sistema ajeno": ("You are Qwen", pares),
        "mensajes bien, sin sistema": ("", pares),
        "un ejemplo de menos": (prefijo[0].contenido, pares[:-2]),
        "un ejemplo de más": (prefijo[0].contenido, pares + (Mensaje("user", "z"),)),
        "el rol cambiado": (prefijo[0].contenido,
                            (Mensaje("assistant", pares[0].contenido),) + pares[1:]),
        "el esquema ha cambiado": (instrucciones.mensajes("OTRO", ejemplos, "")[0].contenido,
                                   pares),
    }
    for nombre, (sistema, mensajes) in casos.items():
        with pytest.raises(instrucciones.PromptDistinto) as exc:
            instrucciones.prefijo_horneado(sistema, mensajes, "ESQUEMA", ejemplos)
        assert huella in str(exc.value), nombre
        assert "el modelo trae otro prompt" in str(exc.value), nombre
    assert issubclass(instrucciones.PromptDistinto, ValueError)


def _analizar(texto):
    """Lo que `ollama create` leería de un Modelfile: (parámetros, sistema, mensajes)."""
    bloque = r'"""(.*?)"""'
    sistema = re.findall(rf"^SYSTEM {bloque}$", texto, re.M | re.S)
    mensajes = [Mensaje(r, c) for r, c in
                re.findall(rf"^MESSAGE (user|assistant) {bloque}$", texto, re.M | re.S)]
    parametros = re.findall(r"^PARAMETER (\w+) (\S+)$", texto, re.M)
    return parametros, sistema, mensajes


def test_modelfile_orden_y_forma():
    ejemplos, _ = _esperado()
    texto = instrucciones.modelfile("gemma4:latest", "ESQUEMA", ejemplos, num_ctx=8192,
                                    num_predict=512)
    lineas = texto.split("\n")
    huella = instrucciones.huella("ESQUEMA", ejemplos)
    assert lineas[0].startswith("# ") and huella in lineas[0]
    assert lineas[1].startswith("# ") and "caché KV" in lineas[1]
    assert lineas[2:5] == ["FROM gemma4:latest", "PARAMETER num_ctx 8192",
                           "PARAMETER temperature 0"]
    assert lineas[5] == "PARAMETER num_predict 512"
    assert lineas[6].startswith('SYSTEM """')
    assert texto.endswith("\n") and not texto.endswith("\n\n")
    assert len(re.findall(r"^SYSTEM ", texto, re.M)) == 1
    assert len(re.findall(r"^MESSAGE ", texto, re.M)) == 2 * len(ejemplos)
    # el SYSTEM va antes de los MESSAGE
    assert texto.index("\nSYSTEM ") < texto.index("\nMESSAGE ")


def test_el_modelfile_se_lee_de_vuelta_como_el_prefijo():
    ejemplos, prefijo = _esperado()
    texto = instrucciones.modelfile("gemma4:latest", "ESQUEMA", ejemplos, num_ctx=8192,
                                    num_predict=512)
    parametros, sistema, mensajes = _analizar(texto)
    assert parametros == [("num_ctx", "8192"), ("temperature", "0"), ("num_predict", "512")]
    assert [Mensaje("system", sistema[0])] + mensajes == prefijo
    # y es exactamente lo que el arranque acepta
    assert instrucciones.prefijo_horneado(sistema[0], tuple(mensajes), "ESQUEMA",
                                          ejemplos) == len(prefijo)


def test_modelfile_rechaza_tres_comillas_en_cualquier_texto():
    ejemplos = instrucciones.cargar_ejemplos()
    with pytest.raises(ValueError):
        instrucciones.modelfile("m", 'ESQ """ UEMA', ejemplos, num_ctx=1, num_predict=1)
    malo = (instrucciones.Ejemplo('p """', "SELECT 1", "e"),)
    with pytest.raises(ValueError):
        instrucciones.modelfile("m", "E", malo, num_ctx=1, num_predict=1)


def test_nombre_horneado():
    assert instrucciones.nombre_horneado("gemma4:latest", "3ef39f777eb8") == \
        "boe-demo-gemma4:3ef39f777eb8"
    assert instrucciones.nombre_horneado("qwen2.5-coder:3b", "3ef39f777eb8") == \
        "boe-demo-qwen25coder3b:3ef39f777eb8"
    assert instrucciones.nombre_horneado("Qwen2.5-Coder:7B", "h") == "boe-demo-qwen25coder7b:h"
