"""El prompt (diseño §5.1, 2 y §5.3) y los ejemplos que lo acompañan."""

import json
import re

import pytest

from boe_agent.db import ficha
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
                    "v_anuncio_publicado.fecha", "fecha_concesion", "valid_to IS NULL"):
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


def test_la_fecha_de_un_contrato_es_la_de_v_anuncio_publicado():
    # B10: los dos libros se fechan por sucesos distintos, y la regla lo dice. El chat
    # lee el día del anuncio en v_anuncio_publicado (0033), no en l0_documentos.
    texto = "\n".join(instrucciones.REGLAS)
    assert (
        "Una concesión se fecha por fecha_concesion, el día en que se concedió; un contrato, por"
        " el día en que el BOE publicó su anuncio (v_anuncio_publicado.fecha, unida por"
        " documento_id), porque el anuncio no trae el día de la adjudicación: el mismo mes no es"
        " el mismo hecho en los dos libros.") in instrucciones.REGLAS
    ejemplo = next(e for e in instrucciones.cargar_ejemplos() if "semana" in e.pregunta)
    assert "JOIN v_anuncio_publicado" in ejemplo.sql
    assert "l0_documentos" not in texto
    assert all("l0_documentos" not in (e.sql or "") for e in instrucciones.cargar_ejemplos())


#: Un GROUP BY u ORDER BY que nombra una columna por su posición, en cualquier lugar de su lista.
_POSICIONAL = re.compile(r"\b(?:GROUP|ORDER)\s+BY\s+(?:[^,()]+,\s*)*\d+\b", re.IGNORECASE)


def test_ningun_ejemplo_agrupa_ni_ordena_por_posicion():
    # C9: el ejemplo de las semanas acababa en GROUP BY 1 ORDER BY 1, y el modelo copió esa
    # cola en consultas donde la primera columna era un agregado (p01, i07, i10).
    assert _POSICIONAL.search("SELECT a, count(*) FROM t GROUP BY 1 ORDER BY 1")
    assert _POSICIONAL.search("SELECT a, b FROM t GROUP BY a, 2")
    assert not _POSICIONAL.search("SELECT a FROM t GROUP BY a ORDER BY a DESC LIMIT 10")
    for e in instrucciones.cargar_ejemplos():
        assert not _POSICIONAL.search(e.sql or ""), e.pregunta
    ejemplo = next(e for e in instrucciones.cargar_ejemplos() if "semana" in e.pregunta)
    assert (ejemplo.sql or "").endswith(" GROUP BY semana ORDER BY semana")


def test_el_importe_de_un_lote_solo_se_suma_con_representa_al_lote():
    # C9: sin el filtro, un lote con varios adjudicatarios cuenta una vez por cada uno
    # (en la copia de puntuación, 10.466 M€ contra los 2.030 M€ de la regla del lote; p11).
    assert ("El dinero de contratos de un adjudicatario es sum(importe_propio); el de un"
            " conjunto de lotes (por órgano, procedimiento, tipo o fecha) es sum(importe_lote)"
            " FILTER (WHERE representa_al_lote), o con WHERE representa_al_lote. Sin ese filtro"
            " importe_lote nunca se suma: se repite en cada adjudicatario del lote, y un lote"
            " compartido contaría una vez por cada uno.") in instrucciones.REGLAS
    assert sum("importe_lote" in r for r in instrucciones.REGLAS) == 1


def test_un_mes_en_texto_es_anio_y_mes_en_cifras():
    # C9: el formato no estaba en ninguna parte, y p08 escribió el mes como 'Feb-2025'.
    # Sin un año de ejemplo: el sistema no nombra un periodo (B8). Un test de base
    # comprueba que la regla nombra cada columna mes de texto del chat.
    assert ("Un mes en texto se escribe 'AAAA-MM', año y mes en cifras: mes de"
            " v_retraso_publicacion, v_metrica_fin_de_mes y v_ventanas_barridas, y ventana de"
            " v_cobertura en ventanas del mes barridas; las demás ventanas son días,"
            " 'AAAA-MM-DD'.") in instrucciones.REGLAS


def test_el_adjudicatario_se_busca_sin_mayusculas_ni_tildes():
    # C3: ILIKE '%texto%' no encuentra «telefónica» si se escribe sin tilde.
    texto = "\n".join(instrucciones.REGLAS)
    assert instrucciones.PREDICADO_ADJUDICATARIO == (
        "normalizar_busqueda(adjudicatario_raw) LIKE '%' || normalizar_busqueda('texto') || '%'")
    assert (f"Adjudicatario: {instrucciones.PREDICADO_ADJUDICATARIO}, que no distingue"
            " mayúsculas ni tildes.") in texto
    assert "adjudicatario_raw ILIKE" not in texto


def test_una_proporcion_lleva_sus_dos_cifras():
    # C5: nunca un cociente solo.
    assert ("Una proporción se da con sus dos cifras, la parte y el total; el cociente va al"
            " lado si se pide, nunca solo.") in instrucciones.REGLAS


def test_las_figuras_de_cobertura():
    # C8: la lista sale de FIGURAS_DE_COBERTURA, que un test de base compara con la vista.
    figuras = instrucciones.FIGURAS_DE_COBERTURA
    assert set(figuras) == {"concesiones", "contratos"}
    assert sum(len(v) for v in figuras.values()) == 36
    assert "contrato sin fecha de publicación" in figuras["contratos"]
    sistema = instrucciones.mensajes("ESQUEMA", (), "")[0].contenido
    (regla,) = [r for r in instrucciones.REGLAS if r.startswith("Cuántos de un total")]
    for libro, lista in figuras.items():
        assert list(lista) == sorted(lista), libro
        for figura in lista:
            assert figura in sistema, figura
        assert "; ".join(lista) in regla, libro
    # El total es la fila sin ventana, salvo las dos que sólo vienen por ventana.
    assert ("el total es la fila con ventana IS NULL, salvo ventanas del mes barridas y"
            " completitud del sumario, que sólo vienen por ventana") in regla
    assert set(ficha.FIGURAS_DE_PERIODO) <= set(figuras["concesiones"] + figuras["contratos"])


def test_las_listas_cerradas_se_comparan_con_igual():
    # C8: los dos valores no cambian de mayúscula (5 y 6 valores, una grafía cada uno).
    texto = "\n".join(instrucciones.REGLAS)
    assert ("procedimiento_raw (y procedimientos_raw de v_metrica_procedimiento) y"
            " tipo_contrato_raw son listas cerradas: se comparan con = y su valor exacto"
            " ('Abierto', 'Negociado sin publicidad', 'Servicios'…).") in texto
    assert "porque su mayúscula varía" not in texto


_MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
          "septiembre", "octubre", "noviembre", "diciembre")


def test_el_sistema_no_nombra_un_periodo():
    # B8: el periodo cargado lo dicen los datos, no el prompt; si no, cada carga nueva
    # pediría hornear otra vez.
    descripciones = "\n".join(esquema.DESCRIPCIONES.values())
    sistema = instrucciones.mensajes(descripciones, (), "")[0].contenido
    assert not re.search(r"\b(19|20)[0-9]{2}\b", sistema)
    assert not [m for m in _MESES if re.search(rf"\b{m}\b", sistema, re.IGNORECASE)]
    assert ("Qué meses hay cargados lo dicen las filas con ventana de v_cobertura"
            " (ventanas del mes barridas, completitud del sumario).") in sistema


def test_la_huella_fijada_tiene_su_forma():
    # El valor lo fija la prueba de base de test_texto_del_esquema.py.
    assert re.fullmatch(r"[0-9a-f]{12}", instrucciones.HUELLA)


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
