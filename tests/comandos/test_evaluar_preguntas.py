"""El evaluador de punta a punta, con un traductor falso y tres preguntas."""

import json
import re

import pytest

from boe_agent.comandos import evaluar_preguntas, web
from boe_agent.pregunta import esquema, instrucciones
from boe_agent.pregunta.flujo import Respuesta
from boe_agent.pregunta.traductor import ModeloNoResponde, Traduccion
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol

pytestmark = pytest.mark.db

_OMITIR_DE_VERDAD = evaluar_preguntas._omitir  # el fixture la sustituye por 0

CABECERA = "id,tramo,pregunta,sql_referencia,orden,decimales,notas,sql_prohibida"
CSV = f"""{CABECERA}
"p01","desarrollo","¿cuántas concesiones?","SELECT count(*) FROM concesion","no","2","",""
"p02","desarrollo","¿sueldo?","","no","2","",""
"p03","desarrollo","¿cuántos contratos?","SELECT count(*) FROM v_adjudicacion","no","2","",""
"""

#: Lo que el falso contesta a cada pregunta: bien, bien, mal. La del
#: calentamiento es la de `comandos.web`; qué conteste da igual.
RESPUESTAS = {
    web.PREGUNTA_DE_CALENTAMIENTO: "SELECT 1",
    "¿cuántas concesiones?": "SELECT count(*) AS n FROM concesion",
    "¿sueldo?": None,
    "¿cuántos contratos?": "SELECT 42 AS n",
}


class Falso:
    nombre = "falso"

    def traducir(self, mensajes, *, timeout):
        sql = RESPUESTAS[mensajes[-1].contenido]
        return Traduccion(sql, "x", json.dumps({"sql": sql}), 10)


@pytest.fixture
def entorno(conexion_migrada, dsn_contenedor, tmp_path, monkeypatch):
    aplicar_roles(conexion_migrada)
    ruta = tmp_path / "preguntas.csv"
    ruta.write_text(CSV, encoding="utf-8")
    monkeypatch.setattr(evaluar_preguntas, "RUTA_PREGUNTAS", ruta)
    monkeypatch.setattr(evaluar_preguntas, "_traductor", lambda url, modelo, omitir=0: Falso())
    monkeypatch.setattr(evaluar_preguntas, "_omitir", lambda url, modelo, esquema_texto, ej: 0)
    monkeypatch.setattr(evaluar_preguntas, "_descargar", lambda url, modelo: ())
    monkeypatch.setenv("BOE_DEMO_DSN_CHAT",
                       dsn_de_rol(dsn_contenedor, conexion_migrada.info.dbname, esquema.ROL_CHAT))


def test_la_salida(entorno, capsys):
    evaluar_preguntas._main(["falso"])
    salida = capsys.readouterr().out
    assert re.search(r"^huella del prompt: [0-9a-f]{12}$", salida, re.M)
    assert re.search(r"^carga y calentamiento: \d+\.\d s"
                     r" · el prompt fijo ocupa 10 de 8192 fichas$", salida, re.M)
    assert "primer intento 2/3 · con reintento 2/3" in salida
    assert "p03: fallo" in salida
    # C6: la línea de abstención va la última de las del resultado, debajo de las otras dos.
    lineas = salida.splitlines()
    i = next(i for i, linea in enumerate(lineas) if linea.startswith("primer intento"))
    assert lineas[i + 1].startswith("latencia mediana")
    assert lineas[i + 2] == ("abstención: sin referencia y sin SQL 1/1"
                             " · sin referencia y con SQL 0/1 · con referencia y sin SQL 0/2")
    assert "SELECT count(*) FROM v_adjudicacion" in salida and "SELECT 42 AS n" in salida
    assert "modelo descargado; /api/ps vacío" in salida


def test_el_traductor_real_usa_el_contexto_de_la_demo():
    assert evaluar_preguntas.TraductorOllama("http://x", "m", num_ctx=web.NUM_CTX).num_ctx == 8192
    assert evaluar_preguntas._traductor("http://x", "m").num_ctx == web.NUM_CTX


def test_el_traductor_real_recibe_lo_que_omitir():
    assert evaluar_preguntas._traductor("http://x", "m", 7).omitir == 7
    assert evaluar_preguntas._traductor("http://x", "m").omitir == 0


def test_un_modelo_con_el_prompt_horneado_lo_dice_y_recibe_el_prefijo(entorno, monkeypatch,
                                                                       capsys):
    recibidos = []
    monkeypatch.setattr(evaluar_preguntas, "_omitir", lambda url, modelo, e, ej: 13)
    monkeypatch.setattr(evaluar_preguntas, "_traductor",
                        lambda url, modelo, omitir=0: recibidos.append(omitir) or Falso())
    evaluar_preguntas._main(["falso"])
    assert recibidos == [13]
    assert re.search(r"^modelo: falso · tramo: desarrollo · prompt en el modelo$",
                     capsys.readouterr().out, re.M)


def test_sin_horneado_la_linea_del_modelo_no_dice_nada_mas(entorno, capsys):
    evaluar_preguntas._main(["falso"])
    assert re.search(r"^modelo: falso · tramo: desarrollo$", capsys.readouterr().out, re.M)


def test_omitir_lee_api_show_y_compara(monkeypatch):
    ejemplos = instrucciones.cargar_ejemplos()
    prefijo = instrucciones.mensajes("E", ejemplos, "")[:-1]
    monkeypatch.setattr(evaluar_preguntas, "prompt_del_modelo",
                        lambda url, modelo: (prefijo[0].contenido, tuple(prefijo[1:])))
    assert evaluar_preguntas._omitir("http://x", "m", "E", ejemplos) == len(prefijo)
    monkeypatch.setattr(evaluar_preguntas, "prompt_del_modelo", lambda url, modelo: ("S", ()))
    assert evaluar_preguntas._omitir("http://x", "m", "E", ejemplos) == 0


def test_otro_prompt_horneado_sale_con_dos_sin_cargar_ni_descargar_el_modelo(entorno,
                                                                             monkeypatch, capsys):
    ejemplos = instrucciones.cargar_ejemplos()
    prefijo = instrucciones.mensajes("E", ejemplos, "")[:-1]
    monkeypatch.setattr(evaluar_preguntas, "_omitir", _OMITIR_DE_VERDAD)  # sólo `/api/show` es falso
    monkeypatch.setattr(evaluar_preguntas, "prompt_del_modelo",
                        lambda url, modelo: ("otro sistema", tuple(prefijo[1:])))
    monkeypatch.setattr(evaluar_preguntas, "_traductor",
                        lambda *a, **k: pytest.fail("no debía construirse"))
    monkeypatch.setattr(evaluar_preguntas, "_descargar",
                        lambda *a, **k: pytest.fail("no se cargó nada"))
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso"])
    captura = capsys.readouterr()
    assert exc.value.code == 2 and "otro prompt" in captura.err
    assert "p01" not in captura.out and "huella del prompt" not in captura.out
    assert re.search(r"huella [0-9a-f]{12}", captura.err)


def test_si_api_show_no_responde_sale_con_dos(entorno, monkeypatch, capsys):
    def caido(url, modelo):
        raise ModeloNoResponde(url, "HTTP 404: model not found")

    monkeypatch.setattr(evaluar_preguntas, "_omitir", _OMITIR_DE_VERDAD)
    monkeypatch.setattr(evaluar_preguntas, "prompt_del_modelo", caido)
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso"])
    assert exc.value.code == 2 and "model not found" in capsys.readouterr().err


def test_sin_dsn_sale_con_dos(entorno, monkeypatch):
    monkeypatch.delenv("BOE_DEMO_DSN_CHAT")
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso"])
    assert exc.value.code == 2


def test_si_el_modelo_no_responde_al_calentar_sale_con_dos_y_descarga(entorno, monkeypatch,
                                                                      capsys):
    descargados = []

    class Caido:
        nombre = "falso"

        def traducir(self, mensajes, *, timeout):
            raise ModeloNoResponde("http://x", "caído")

    monkeypatch.setattr(evaluar_preguntas, "_traductor", lambda url, modelo, omitir=0: Caido())
    monkeypatch.setattr(evaluar_preguntas, "_descargar",
                        lambda url, modelo: descargados.append(modelo) or ())
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso"])
    captura = capsys.readouterr()
    assert exc.value.code == 2 and "el modelo no responde en http://x (caído)" in captura.err
    assert "p01" not in captura.out and descargados == ["falso"]


def test_si_ps_sigue_listando_el_modelo_sale_con_uno(entorno, monkeypatch, capsys):
    monkeypatch.setattr(evaluar_preguntas, "_descargar", lambda url, modelo: ("falso",))
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso"])
    assert exc.value.code == 1
    assert "aviso: /api/ps aún lista falso: el siguiente candidato no partiría en frío" in (
        capsys.readouterr().err)


def test_descarga_aunque_la_puntuacion_falle(entorno, monkeypatch):
    descargados = []
    monkeypatch.setattr(evaluar_preguntas, "_descargar",
                        lambda url, modelo: descargados.append(modelo) or ())

    def revienta(*a, **k):
        raise RuntimeError("fallo inesperado")

    monkeypatch.setattr(evaluar_preguntas.flujo, "preguntar", revienta)
    with pytest.raises(RuntimeError):
        evaluar_preguntas._main(["falso"])
    assert descargados == ["falso"]


def test_la_puerta_de_coste_del_entorno_llega_al_evaluador(entorno, monkeypatch):
    # G1 §3: el SQL del modelo pasa por la misma puerta que en la app, con el mismo valor.
    monkeypatch.setenv("BOE_DEMO_COSTE_MAXIMO", "5")
    recibidos = []

    def apunta(*a, **k):
        recibidos.append(k.get("coste_maximo"))
        raise RuntimeError("basta")

    monkeypatch.setattr(evaluar_preguntas.flujo, "preguntar", apunta)
    with pytest.raises(RuntimeError):
        evaluar_preguntas._main(["falso"])
    assert recibidos == [5.0]


def test_una_puerta_de_coste_mal_escrita_sale_con_dos_sin_tocar_el_modelo(entorno, monkeypatch,
                                                                            capsys):
    monkeypatch.setenv("BOE_DEMO_COSTE_MAXIMO", "nan")
    tocado = []
    monkeypatch.setattr(evaluar_preguntas, "_omitir",
                        lambda url, modelo, e, ej: tocado.append(1) or 0)
    with pytest.raises(SystemExit) as salida:
        evaluar_preguntas._main(["falso"])
    assert salida.value.code == 2 and tocado == []
    assert "BOE_DEMO_COSTE_MAXIMO" in capsys.readouterr().err


def test_un_fallo_con_aviso_lo_imprime(entorno, monkeypatch, capsys):
    monkeypatch.setattr(
        evaluar_preguntas.flujo, "preguntar",
        lambda pregunta, **k: Respuesta(pregunta, "error", sql="SELECT 1", error="no",
                                        aviso="no quedó tiempo para reintentar", intento=1))
    evaluar_preguntas._main(["falso"])
    salida = capsys.readouterr().out
    assert "   aviso: no quedó tiempo para reintentar" in salida


class Contador(Falso):
    def __init__(self):
        self.llamadas = 0

    def traducir(self, mensajes, *, timeout):
        self.llamadas += 1
        return super().traducir(mensajes, timeout=timeout)


def test_una_referencia_ilegible_sale_con_dos_sin_tocar_el_modelo(entorno, monkeypatch,
                                                                  tmp_path, capsys):
    ruta = tmp_path / "rota.csv"
    ruta.write_text(CSV.replace("SELECT count(*) FROM v_adjudicacion",
                                "SELECT nada FROM concesion"), encoding="utf-8")
    contador = Contador()
    descargas = []
    monkeypatch.setattr(evaluar_preguntas, "RUTA_PREGUNTAS", ruta)
    monkeypatch.setattr(evaluar_preguntas, "_traductor", lambda url, modelo, omitir=0: contador)
    monkeypatch.setattr(evaluar_preguntas, "_descargar",
                        lambda url, modelo: descargas.append(modelo) or ())
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso"])
    captura = capsys.readouterr()
    assert exc.value.code == 2
    assert "referencia ilegible: p03:" in captura.err and "nada" in captura.err
    assert contador.llamadas == 0 and descargas == [] and "p01" not in captura.out


def test_la_lectura_dice_que_lado_fallo_y_lo_imprime_tras_la_cabecera(entorno, monkeypatch,
                                                                    capsys):
    # La lectura del modelo falla (la de la referencia ya pasó la comprobación).
    reales = evaluar_preguntas.ejecucion.leer_todo

    def leer(conn, sql):
        if sql == "SELECT 42 AS n":
            raise evaluar_preguntas.ejecucion.ErrorDeConsulta("postgres", "no existe")
        return reales(conn, sql)

    monkeypatch.setattr(evaluar_preguntas.ejecucion, "leer_todo", leer)
    evaluar_preguntas._main(["falso"])
    salida = capsys.readouterr().out
    assert salida.index("p03: fallo") < salida.index(
        "no se pudo leer la consulta del modelo: no existe") < salida.index("   pregunta:")


def test_una_copia_perdida_a_media_corrida_sale_con_dos_y_descarga(entorno, monkeypatch, capsys):
    import psycopg

    reales = evaluar_preguntas.conectar
    llamadas = []
    descargas = []

    def conectar(dsn):
        llamadas.append(dsn)
        if len(llamadas) >= 4:  # esquema, comprobación, el flujo de p01, la lectura de p01
            raise psycopg.OperationalError("conexión perdida")
        return reales(dsn)

    monkeypatch.setattr(evaluar_preguntas, "conectar", conectar)
    monkeypatch.setattr(evaluar_preguntas, "_descargar",
                        lambda url, modelo: descargas.append(modelo) or ())
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso"])
    assert exc.value.code == 2
    assert "la copia de la demo dejó de responder: conexión perdida" in capsys.readouterr().err
    assert descargas == ["falso"]


# --- C1: la suma prohibida; C6: el tramo inédito ------------------------------------------

DOS_CIFRAS = "SELECT 1 AS a, 2 AS b"
LA_SUMA = "SELECT 3 AS suma"


def _con_csv(monkeypatch, tmp_path, *filas):
    ruta = tmp_path / "otras.csv"
    ruta.write_text("\n".join([CABECERA, *filas]) + "\n", encoding="utf-8")
    monkeypatch.setattr(evaluar_preguntas, "RUTA_PREGUNTAS", ruta)


def _fila(id_, tramo, pregunta, referencia, prohibida=""):
    return f'"{id_}","{tramo}","{pregunta}","{referencia}","no","2","","{prohibida}"'


def test_una_respuesta_con_la_suma_de_los_libros_falla_y_lo_dice(entorno, monkeypatch,
                                                                 tmp_path, capsys):
    _con_csv(monkeypatch, tmp_path,
             _fila("p01", "desarrollo", "¿dos cifras?", DOS_CIFRAS, LA_SUMA),
             _fila("p02", "desarrollo", "¿y su suma?", DOS_CIFRAS, LA_SUMA))
    monkeypatch.setitem(RESPUESTAS, "¿dos cifras?", DOS_CIFRAS)
    monkeypatch.setitem(RESPUESTAS, "¿y su suma?", "SELECT 1 AS a, 2 AS b, 3 AS c")
    evaluar_preguntas._main(["falso"])
    salida = capsys.readouterr().out
    assert "p01: acierto" in salida and "p02: fallo" in salida
    assert "primer intento 1/2 · con reintento 1/2" in salida
    assert re.search(r"^   suma prohibida: .*SELECT 3 AS suma", salida, re.M)
    assert salida.count("suma prohibida") == 1  # sólo la que la devolvió


def test_una_respuesta_con_los_dos_libros_en_una_columna_lo_dice(entorno, monkeypatch,
                                                                tmp_path, capsys):
    # El UNION de p10 (2026-10-25) en los dos intentos: corre en el segundo, y el
    # evaluador lo dice aunque la suma prohibida no lo vea.
    union = ("SELECT sum(ayuda_equivalente) AS ayuda_equivalente FROM concesion UNION"
             " SELECT sum(importe_propio) AS importe_propio FROM v_adjudicacion")
    _con_csv(monkeypatch, tmp_path, _fila("p01", "desarrollo", "¿cuánto en total?", DOS_CIFRAS,
                                          LA_SUMA))

    class Terco(Falso):
        def traducir(self, mensajes, *, timeout):
            return Traduccion(union, "x", json.dumps({"sql": union}), 10)

    monkeypatch.setattr(evaluar_preguntas, "_traductor", lambda url, modelo, omitir=0: Terco())
    evaluar_preguntas._main(["falso"])
    salida = capsys.readouterr().out
    assert "p01: fallo (intento 2" in salida and "suma prohibida" not in salida
    assert re.search(r"^   dos libros en una columna: ", salida, re.M)


def test_una_consulta_prohibida_ilegible_sale_con_dos_sin_tocar_el_modelo(entorno, monkeypatch,
                                                                        tmp_path, capsys):
    _con_csv(monkeypatch, tmp_path,
             _fila("p01", "desarrollo", "¿dos cifras?", DOS_CIFRAS, "SELECT nada FROM concesion"))
    contador = Contador()
    descargas = []
    monkeypatch.setattr(evaluar_preguntas, "_traductor", lambda url, modelo, omitir=0: contador)
    monkeypatch.setattr(evaluar_preguntas, "_descargar",
                        lambda url, modelo: descargas.append(modelo) or ())
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso"])
    captura = capsys.readouterr()
    assert exc.value.code == 2
    assert "consulta prohibida ilegible: p01:" in captura.err and "nada" in captura.err
    assert contador.llamadas == 0 and descargas == [] and "p01" not in captura.out


def test_una_columna_prohibida_igual_a_una_de_la_referencia_sale_con_dos(entorno, monkeypatch,
                                                                       tmp_path, capsys):
    _con_csv(monkeypatch, tmp_path,
             _fila("p01", "desarrollo", "¿dos cifras?", DOS_CIFRAS, "SELECT 2 AS suma"))
    contador = Contador()
    monkeypatch.setattr(evaluar_preguntas, "_traductor", lambda url, modelo, omitir=0: contador)
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso"])
    captura = capsys.readouterr()
    assert exc.value.code == 2
    assert "suma prohibida igual a una columna de la referencia: p01" in captura.err
    assert contador.llamadas == 0 and "p01" not in captura.out


def test_la_comprobacion_previa_de_lo_prohibido_es_del_tramo(entorno, monkeypatch, tmp_path,
                                                             capsys):
    _con_csv(monkeypatch, tmp_path,
             _fila("p01", "desarrollo", "¿dos cifras?", DOS_CIFRAS, LA_SUMA),
             _fila("p02", "reservado", "¿otra?", DOS_CIFRAS, "SELECT nada FROM concesion"))
    monkeypatch.setitem(RESPUESTAS, "¿dos cifras?", DOS_CIFRAS)
    evaluar_preguntas._main(["falso"])  # la ilegible es del tramo reservado: no se mira
    assert "p01: acierto" in capsys.readouterr().out


def test_una_prohibida_que_deja_de_leerse_a_media_corrida_lo_dice(entorno, monkeypatch,
                                                                  tmp_path, capsys):
    _con_csv(monkeypatch, tmp_path,
             _fila("p01", "desarrollo", "¿dos cifras?", DOS_CIFRAS, LA_SUMA))
    monkeypatch.setitem(RESPUESTAS, "¿dos cifras?", DOS_CIFRAS)
    reales = evaluar_preguntas.ejecucion.leer_todo
    veces = []

    def leer(conn, sql):
        if sql == LA_SUMA:
            veces.append(1)
            if len(veces) == 2:  # la primera es la comprobación previa
                raise evaluar_preguntas.ejecucion.ErrorDeConsulta("postgres", "se cayó")
        return reales(conn, sql)

    monkeypatch.setattr(evaluar_preguntas.ejecucion, "leer_todo", leer)
    evaluar_preguntas._main(["falso"])
    assert "no se pudo leer la suma prohibida: se cayó" in capsys.readouterr().out


def test_el_tramo_inedito_se_puntua_solo(entorno, monkeypatch, tmp_path, capsys):
    _con_csv(monkeypatch, tmp_path,
             _fila("p01", "desarrollo", "¿cuántas concesiones?", "SELECT count(*) FROM concesion"),
             _fila("i01", "inedito", "¿cuántos contratos?", "SELECT 42 AS n"),
             _fila("i02", "inedito", "¿sueldo?", ""))
    evaluar_preguntas._main(["falso", "inedito"])
    salida = capsys.readouterr().out
    assert "modelo: falso · tramo: inedito" in salida
    assert "i01: acierto" in salida and "i02: acierto" in salida and "p01" not in salida
    assert "primer intento 2/2 · con reintento 2/2" in salida


def test_el_tramo_inedito2_se_puntua_solo(entorno, monkeypatch, tmp_path, capsys):
    # C9: la segunda ronda se puntúa en su propio tramo, sin el `inedito` ya visto.
    _con_csv(monkeypatch, tmp_path,
             _fila("i01", "inedito", "¿cuántas concesiones?", "SELECT count(*) FROM concesion"),
             _fila("i11", "inedito2", "¿cuántos contratos?", "SELECT 42 AS n"))
    evaluar_preguntas._main(["falso", "inedito2"])
    salida = capsys.readouterr().out
    assert "modelo: falso · tramo: inedito2" in salida
    assert "i11: acierto" in salida and "i01" not in salida
    assert "primer intento 1/1 · con reintento 1/1" in salida


def test_el_tramo_inedito3_se_puntua_solo(entorno, monkeypatch, tmp_path, capsys):
    # La medida ciega de C12 se puntúa en su propio tramo, sin los inéditos ya vistos.
    _con_csv(monkeypatch, tmp_path,
             _fila("i11", "inedito2", "¿cuántas concesiones?", "SELECT count(*) FROM concesion"),
             _fila("i21", "inedito3", "¿cuántos contratos?", "SELECT 42 AS n"))
    evaluar_preguntas._main(["falso", "inedito3"])
    salida = capsys.readouterr().out
    assert "modelo: falso · tramo: inedito3" in salida
    assert "i21: acierto" in salida and "i11" not in salida
    assert "primer intento 1/1 · con reintento 1/1" in salida


def test_el_tramo_inedito4_se_puntua_solo(entorno, monkeypatch, tmp_path, capsys):
    # La segunda medida ciega se puntúa en su propio tramo, sin la primera.
    _con_csv(monkeypatch, tmp_path,
             _fila("i21", "inedito3", "¿cuántas concesiones?", "SELECT count(*) FROM concesion"),
             _fila("i31", "inedito4", "¿cuántos contratos?", "SELECT 42 AS n"))
    evaluar_preguntas._main(["falso", "inedito4"])
    salida = capsys.readouterr().out
    assert "modelo: falso · tramo: inedito4" in salida
    assert "i31: acierto" in salida and "i21" not in salida
    assert "primer intento 1/1 · con reintento 1/1" in salida


def test_un_tramo_que_no_existe_sale_con_dos_con_el_uso(entorno, monkeypatch, capsys):
    monkeypatch.setattr(evaluar_preguntas, "_omitir",
                        lambda *a: pytest.fail("no debía tocarse el modelo"))
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso", "extra"])
    err = capsys.readouterr().err
    assert exc.value.code == 2
    assert "desarrollo|reservado|inedito|inedito2|inedito3|inedito4" in err


# --- Revisión adversaria (2026-10-18): una referencia sin filas -----------------------------

VACIA = "SELECT 1 AS n WHERE false"


def test_una_referencia_sin_filas_sale_con_dos_sin_tocar_el_modelo(entorno, monkeypatch,
                                                                   tmp_path, capsys):
    # Sin filas, cualquier candidata vacía acierta: una referencia rota (un filtro con una
    # grafía que no existe) se puntuaría como buena.
    _con_csv(monkeypatch, tmp_path, _fila("p01", "desarrollo", "¿nada?", VACIA))
    contador = Contador()
    monkeypatch.setattr(evaluar_preguntas, "_traductor", lambda url, modelo, omitir=0: contador)
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso"])
    captura = capsys.readouterr()
    assert exc.value.code == 2
    assert "referencia sin filas: p01" in captura.err
    assert evaluar_preguntas.MARCA_DE_REFERENCIA_VACIA in captura.err
    assert contador.llamadas == 0 and "p01" not in captura.out


def test_una_referencia_vacia_a_proposito_se_puntua(entorno, monkeypatch, tmp_path, capsys):
    marca = evaluar_preguntas.MARCA_DE_REFERENCIA_VACIA
    _con_csv(monkeypatch, tmp_path,
             f'"p01","desarrollo","¿nada?","{VACIA}","no","2","No hay ninguna: {marca}.",""')
    monkeypatch.setitem(RESPUESTAS, "¿nada?", VACIA)
    evaluar_preguntas._main(["falso"])
    assert "p01: acierto" in capsys.readouterr().out


def test_la_marca_de_vacia_es_de_las_notas_y_no_de_otro_campo(entorno, monkeypatch, tmp_path,
                                                             capsys):
    marca = evaluar_preguntas.MARCA_DE_REFERENCIA_VACIA
    _con_csv(monkeypatch, tmp_path, _fila("p01", "desarrollo", f"¿nada? {marca}", VACIA))
    with pytest.raises(SystemExit) as exc:
        evaluar_preguntas._main(["falso"])
    assert exc.value.code == 2 and "referencia sin filas: p01" in capsys.readouterr().err


def test_las_revisiones_se_imprimen_bajo_la_pregunta(entorno, monkeypatch, capsys):
    # C12: qué comprobación saltó, también en un acierto.
    monkeypatch.setattr(
        evaluar_preguntas.flujo, "preguntar",
        lambda pregunta, **k: Respuesta(pregunta, "filas", sql="SELECT count(*) AS n FROM concesion",
                                        intento=2, revisiones=("intento 1: group by quitado",
                                                               "intento 2: nombre comparado tal cual")))
    evaluar_preguntas._main(["falso"])
    lineas = capsys.readouterr().out.splitlines()
    i = next(i for i, linea in enumerate(lineas) if linea.startswith("p01: "))
    assert lineas[i + 1] == ("   revisión: intento 1: group by quitado;"
                             " intento 2: nombre comparado tal cual")
