"""El evaluador de punta a punta, con un traductor falso y tres preguntas."""

import json
import re

import pytest

from boe_agent.comandos import evaluar_preguntas, web
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.pregunta import esquema
from boe_agent.pregunta.flujo import Respuesta
from boe_agent.pregunta.traductor import ModeloNoResponde, Traduccion
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol

pytestmark = pytest.mark.db

CSV = """id,tramo,pregunta,sql_referencia,orden,decimales,notas
"p01","desarrollo","¿cuántas concesiones?","SELECT count(*) FROM concesion","no","2",""
"p02","desarrollo","¿sueldo?","","no","2",""
"p03","desarrollo","¿cuántos contratos?","SELECT count(*) FROM v_adjudicacion","no","2",""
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
def entorno(conexion_bd, dsn_contenedor, tmp_path, monkeypatch):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    aplicar_roles(conexion_bd)
    ruta = tmp_path / "preguntas.csv"
    ruta.write_text(CSV, encoding="utf-8")
    monkeypatch.setattr(evaluar_preguntas, "RUTA_PREGUNTAS", ruta)
    monkeypatch.setattr(evaluar_preguntas, "_traductor", lambda url, modelo: Falso())
    monkeypatch.setattr(evaluar_preguntas, "_descargar", lambda url, modelo: ())
    monkeypatch.setenv("BOE_DEMO_DSN_CHAT",
                       dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))


def test_la_salida(entorno, capsys):
    evaluar_preguntas._main(["falso"])
    salida = capsys.readouterr().out
    assert re.search(r"^huella del prompt: [0-9a-f]{12}$", salida, re.M)
    assert re.search(r"^carga y calentamiento: \d+\.\d s"
                     r" · el prompt fijo ocupa 10 de 8192 fichas$", salida, re.M)
    assert "primer intento 2/3 · con reintento 2/3" in salida
    assert "p03: fallo" in salida
    assert "SELECT count(*) FROM v_adjudicacion" in salida and "SELECT 42 AS n" in salida
    assert "modelo descargado; /api/ps vacío" in salida


def test_el_traductor_real_usa_el_contexto_de_la_demo():
    assert evaluar_preguntas.TraductorOllama("http://x", "m", num_ctx=web.NUM_CTX).num_ctx == 8192
    assert evaluar_preguntas._traductor("http://x", "m").num_ctx == web.NUM_CTX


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

    monkeypatch.setattr(evaluar_preguntas, "_traductor", lambda url, modelo: Caido())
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
    monkeypatch.setattr(evaluar_preguntas, "_traductor", lambda url, modelo: contador)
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
