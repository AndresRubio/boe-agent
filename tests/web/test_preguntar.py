"""La página del chat (diseño §5.1, 8 y §9), con un traductor falso."""

import json
from itertools import takewhile

import psycopg
import pytest
from fastapi.testclient import TestClient

from boe_agent.comandos import metricas
from boe_agent.db.conexion import conectar
from boe_agent.pregunta import flujo
from boe_agent.pregunta.traductor import SalidaNoValida, Traduccion
from boe_agent.web import app as web_app
from boe_agent.web import cupo as cupo_mod
from boe_agent.web.recarga import Cargado
from boe_agent.web.app import (
    AVISO_DOS_LIBROS, AVISO_SIN_FILAS, AVISO_SOLO_CEROS, ROTULO_ADVERTENCIA, Configuracion,
    crear_app,
)
from tests.apoyo.registro import capturado
from tests.pregunta.test_revision import LISTAS
from tests.web.conftest import DNI, lineas_de, partido

pytestmark = pytest.mark.db


class Falso:
    nombre = "falso"

    def __init__(self, sql, explicacion="cuenta algo"):
        self.sql = sql
        self.explicacion = explicacion

    def traducir(self, mensajes, *, timeout):
        if isinstance(self.sql, Exception):
            raise self.sql
        return Traduccion(self.sql, self.explicacion, json.dumps({"sql": self.sql}), 10)


def _cliente(demo, sql, *, periodo=(), listas_cerradas=None, **resto):
    traductor = sql if hasattr(sql, "traducir") else Falso(sql)
    cargado = Cargado(sello=None, periodo=periodo, listas_cerradas=listas_cerradas or {})
    config = Configuracion(dsn_paginas=demo["dsn_paginas"], dsn_chat=demo["dsn_chat"],
                           traductor=traductor, esquema_texto="E", ejemplos=(),
                           cargado=cargado, **resto)
    return TestClient(crear_app(config))


def _preguntar(demo, sql, q="¿qué?", **resto):
    return _cliente(demo, sql, **resto).get("/preguntar", params={"q": q}).text


def test_sin_pregunta_es_el_formulario(demo):
    html = _cliente(demo, "SELECT 1").get("/preguntar").text
    assert 'name="q"' in html and "pensando…" in html and "<table" not in html
    assert lineas_de(html) == []                       # ninguna compañera sin pregunta
    assert 'class="tarjeta respuesta"' not in html


def test_una_respuesta(demo):
    with capturado() as eventos:
        html = _cliente(demo, "SELECT nif_adjudicatario, importe_propio FROM v_adjudicacion").get(
            "/preguntar", params={"q": "¿quién?"}).text
    assert '<span class="chip-modelo">El modelo</span><span>cuenta algo</span>' in html
    assert "SELECT nif_adjudicatario, importe_propio FROM v_adjudicacion" in html
    assert 'href="/ficha/A08435356"' in html            # un CIF se enlaza
    assert "12345678Z" not in html and "****5678*" in html   # una persona, enmascarada (DW-16)
    # Las compañeras, por `forma`: cada una un `.ln` con su línea exacta, en su tarjeta.
    lineas = lineas_de(html)
    assert lineas[0] == "compañeras [contratos]:" and len(lineas) > 1
    assert all(linea.startswith("   ") and "  [" in linea for linea in lineas[1:])
    assert "compañeras [concesiones]:" not in lineas
    assert html.count('class="ln') == len(lineas)
    assert "Calidad de los datos" in html
    assert AVISO_DOS_LIBROS not in html
    [registro] = eventos.de("chat.pregunta")
    assert registro["resultado"] == "filas" and registro["level"] == "INFO"
    assert registro["libros"] == ["contratos"] and registro["revisiones"] == 0


def test_los_dos_libros_llevan_el_aviso(demo):
    sql = ("SELECT (SELECT count(*) FROM concesion) AS c,"
           " (SELECT count(*) FROM v_adjudicacion) AS k")
    html = _cliente(demo, sql).get("/preguntar", params={"q": "¿y?"}).text
    assert AVISO_DOS_LIBROS in html
    grupos = [linea for linea in lineas_de(html) if not linea.startswith("   ")]
    assert grupos == ["compañeras [concesiones]:", "compañeras [contratos]:"]


#: DEM-2: una columna `libro` que dice un solo libro no recorta lo que el texto nombra.
COLUMNA_LIBRO_INVENTADA = (
    "SELECT 'concesiones' AS libro, (SELECT sum(ayuda_equivalente) FROM concesion)"
    " + (SELECT sum(importe_propio) FROM v_adjudicacion) AS total")
VISTA_CON_TOTAL_AJENO = (
    "SELECT p.*, g.ayuda FROM v_metrica_procedimiento p CROSS JOIN"
    " (SELECT sum(ayuda_equivalente) AS ayuda FROM concesion WHERE valid_to IS NULL) g")


@pytest.mark.parametrize("sql", (COLUMNA_LIBRO_INVENTADA, VISTA_CON_TOTAL_AJENO),
                         ids=("libro inventado", "cross join"))
def test_una_columna_libro_no_esconde_el_aviso_de_los_dos_libros(demo, sql):
    with capturado() as eventos:
        html = _cliente(demo, sql).get("/preguntar", params={"q": "¿y?"}).text
    assert AVISO_DOS_LIBROS in html
    grupos = [linea for linea in lineas_de(html) if not linea.startswith("   ")]
    assert grupos == ["compañeras [concesiones]:", "compañeras [contratos]:"]
    [registro] = eventos.de("chat.pregunta")
    assert registro["libros"] == ["concesiones", "contratos"]


def test_mas_de_doscientas(demo):
    html = _cliente(demo, "SELECT g FROM generate_series(1, 300) AS g").get(
        "/preguntar", params={"q": "¿muchas?"}).text
    assert "más de 200 filas" in html


def test_una_consulta_rechazada_se_ensena_con_su_regla(demo):
    html = _cliente(demo, "DELETE FROM concesion").get("/preguntar", params={"q": "borra"}).text
    assert "DELETE FROM concesion" in html and "no empieza por SELECT, WITH ni (" in html


def test_el_sql_del_modelo_se_escapa(demo):
    html = _cliente(demo, "SELECT '<script>' AS x").get("/preguntar", params={"q": "x"}).text
    # El marco trae su propio `<script>`; lo que se vigila es el texto del modelo.
    assert "'<script>'" not in html and "&#39;&lt;script&gt;&#39;" in html


def test_sin_modelo_lo_dice(demo):
    html = demo["cliente"].get("/preguntar", params={"q": "¿hola?"}).text
    assert "la demo arrancó sin modelo" in html


# --- A5: lo que el modelo o Postgres escriben se enmascara -----------------------------


def test_el_error_de_postgres_con_un_dato_sale_enmascarado(demo):
    # `invalid input syntax for type integer: "12345678Z"` repite el dato (A5). La pregunta
    # da el DNI: si no, la revisión del NIF devolvería la consulta antes de que Postgres hable.
    html = _preguntar(demo, f"SELECT '{DNI}'::int", q=f"¿{DNI}?", presupuesto=15.0)
    assert "Postgres la rechazó" in html
    assert DNI not in html and "****5678*" in html


def test_el_sql_se_enmascara_pero_no_se_enlaza(demo):
    html = _preguntar(demo, f"SELECT '{DNI}' AS a, 'A08435356' AS b")
    assert DNI not in html
    pre = html.split('<pre class="informe-sql">')[1].split("</pre>")[0]
    assert "****5678*" in pre and "A08435356" in pre and "<a " not in pre


def test_la_explicacion_se_enmascara_y_enlaza_un_cif(demo):
    traductor = Falso("SELECT 1", explicacion=f"lista {DNI} y A08435356")
    html = _preguntar(demo, traductor)
    assert DNI not in html and "****5678*" in html
    assert 'href="/ficha/A08435356"' in html


def test_la_salida_cruda_del_modelo_se_escapa_y_se_enmascara(demo):
    html = _preguntar(demo, SalidaNoValida(f"<b>{DNI}</b>", 5))
    assert "la salida del modelo no es el JSON pedido" in html
    assert "<b>" not in html and "&lt;b&gt;" in html
    assert DNI not in html and "****5678*" in html


def test_las_columnas_se_enmascaran(demo):
    html = _preguntar(demo, f'SELECT 1 AS "{DNI}"')
    assert DNI not in html and "****5678*" in html


# --- A14: una celda larga se corta a 500 caracteres, sin partir una máscara -------------


def test_una_celda_se_corta_a_500_con_puntos_suspensivos(demo):
    html = _preguntar(demo, "SELECT repeat('a', 600) AS x")
    assert "a" * 500 + "…" in html and "a" * 501 not in html


def test_una_celda_corta_no_se_toca(demo):
    html = _preguntar(demo, "SELECT repeat('a', 500) AS x")
    assert "a" * 500 in html and "…" not in _tabla(html)


def _tabla(html):
    return html.split("<table")[1].split("</table>")[0]


def test_el_corte_no_deja_un_dni_a_medias(demo):
    # El corte parte la máscara (`****5678*`): sólo queda lo ya enmascarado, nunca el DNI.
    tabla = _tabla(_preguntar(demo, f"SELECT repeat('x', 494) || ' {DNI}' AS x"))
    assert "5678" not in tabla and "1234" not in tabla and "****5…" in tabla


def test_el_corte_no_crea_un_dni_donde_no_lo_habia(demo):
    # `12345678Z999` es una sola palabra de 12; cortada a 500 quedaría `12345678Z`.
    tabla = _tabla(_preguntar(demo, f"SELECT repeat('y', 490) || ' {DNI}999' AS x"))
    assert DNI not in tabla and "****5678*" in tabla


# --- A8: el aviso sale en cada rama -------------------------------------------------------


def test_un_primer_intento_sin_tiempo_para_reintentar_muestra_el_aviso(demo):
    # Un error de Postgres con 15 s de presupuesto: quedan menos de 20 s y no hay segundo.
    html = _preguntar(demo, "SELECT 1/0", presupuesto=15.0)
    assert flujo.MENSAJE_SIN_TIEMPO.format(segundos=15) in html
    assert "Postgres la rechazó" in html


def test_el_aviso_de_los_libros_no_sabidos_sale_con_las_filas(demo, monkeypatch):
    aviso = f"no se sabe qué libros leyó: valor {DNI}"
    monkeypatch.setattr(web_app.flujo, "preguntar", lambda *a, **k: flujo.Respuesta(
        "q", "filas", sql="SELECT 1", columnas=("x",), filas=((1,),), aviso=aviso))
    html = _cliente(demo, "SELECT 1").get("/preguntar", params={"q": "q"}).text
    assert "no se sabe qué libros leyó" in html
    assert DNI not in html and "****5678*" in html
    assert "compañeras" not in html


def test_la_cobertura_lenta_enseña_las_filas_con_su_aviso_y_sin_companeras(demo, monkeypatch):
    # CH-2: sin cobertura la tarjeta no pinta una cabecera `compañeras [...]:` vacía.
    def lenta(conn, libros_):
        raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")

    monkeypatch.setattr(flujo.ejecucion, "cobertura_de", lenta)
    html = _preguntar(demo, "SELECT nif_adjudicatario FROM v_adjudicacion LIMIT 1")
    assert flujo.MENSAJE_COBERTURA_LENTA.format(limite="30s") in html
    assert "A08435356" in html and "no responde" not in html
    assert lineas_de(html) == []


# --- La pregunta tiene un largo máximo (fuera del contexto del modelo se trunca el esquema) ---


class Contador(Falso):
    llamadas = 0

    def traducir(self, mensajes, *, timeout):
        self.llamadas += 1
        return super().traducir(mensajes, timeout=timeout)


def test_una_pregunta_de_501_caracteres_no_llega_al_modelo(demo):
    traductor = Contador("SELECT 1")
    q = "a" * 501
    html = _preguntar(demo, traductor, q=q)
    assert "la pregunta es demasiado larga: como mucho 500 caracteres" in html
    assert traductor.llamadas == 0
    assert f'value="{q}"' in html                       # el texto sigue en la caja


# --- G1: la puerta de coste, el cupo, la plaza y la pregunta tapada ------------------------

CARA = "SELECT count(*) AS n FROM concesion a, concesion b"


def test_una_consulta_cara_se_ensena_con_su_titulo(demo):
    html = _preguntar(demo, CARA, coste_maximo=1.0)
    assert web_app.TITULO_DEL_RESULTADO["cara"] in html
    assert "coste estimado" in html and "el máximo es 1" in html and "<table" not in html


def _con_cupo(demo, c, sql="SELECT 1 AS n", **resto):
    return _cliente(demo, sql, cupo=c, **resto)


def test_la_tercera_pregunta_de_un_minuto_es_un_429_con_retry_after(demo):
    c = cupo_mod.Cupo(por_minuto=2, por_dia=500, reloj=lambda: 1000.0)
    cliente = _con_cupo(demo, c)
    for _ in range(2):
        assert cliente.get("/preguntar", params={"q": "¿n?"}).status_code == 200
    r = cliente.get("/preguntar", params={"q": "¿n?"})
    assert r.status_code == 429 and r.headers["retry-after"] == "60"
    assert web_app.MENSAJE_CUPO_MINUTO.format(segundos=60) in r.text
    assert 'value="¿n?"' in r.text and "<table" not in r.text


def test_el_dia_agotado_es_un_429_que_lo_dice(demo):
    c = cupo_mod.Cupo(por_minuto=100, por_dia=1, reloj=lambda: 1000.0)
    cliente = _con_cupo(demo, c)
    assert cliente.get("/preguntar", params={"q": "¿n?"}).status_code == 200
    r = cliente.get("/preguntar", params={"q": "¿n?"})
    assert r.status_code == 429 and r.headers["retry-after"] == str(86_400 - 1000)
    assert web_app.MENSAJE_CUPO_DIA in r.text


def test_lo_que_no_llega_al_modelo_no_gasta_cupo(demo):
    c = cupo_mod.Cupo(por_minuto=1, por_dia=500, reloj=lambda: 1000.0)
    cliente = _con_cupo(demo, c)
    cliente.get("/preguntar")                                   # el formulario vacío
    cliente.get("/preguntar", params={"q": "a" * 501})          # demasiado larga
    assert cliente.get("/preguntar", params={"q": "¿n?"}).status_code == 200
    sin_modelo = TestClient(crear_app(Configuracion(
        dsn_paginas=demo["dsn_paginas"], dsn_chat=demo["dsn_chat"],
        cupo=cupo_mod.Cupo(por_minuto=1, por_dia=500, reloj=lambda: 1000.0))))
    for _ in range(2):
        r = sin_modelo.get("/preguntar", params={"q": "¿n?"})
        assert r.status_code == 200 and "la demo arrancó sin modelo" in r.text


def test_la_plaza_ocupada_es_un_503_sin_esperar(demo):
    c = cupo_mod.Cupo(por_minuto=6, por_dia=500, reloj=lambda: 1000.0)
    traductor = Contador("SELECT 1 AS n")
    cliente = _con_cupo(demo, c, traductor)
    with c.plaza():
        r = cliente.get("/preguntar", params={"q": "¿n?"})
    assert r.status_code == 503 and r.headers["retry-after"] == "5"
    assert web_app.MENSAJE_OCUPADO in r.text and traductor.llamadas == 0
    assert cliente.get("/preguntar", params={"q": "¿n?"}).status_code == 200


def test_un_503_por_la_plaza_no_gasta_el_cupo(demo):
    c = cupo_mod.Cupo(por_minuto=1, por_dia=1, reloj=lambda: 1000.0)
    cliente = _con_cupo(demo, c)
    with c.plaza():
        for _ in range(3):
            assert cliente.get("/preguntar", params={"q": "¿n?"}).status_code == 503
    assert cliente.get("/preguntar", params={"q": "¿n?"}).status_code == 200   # la única entra


def test_la_copia_caida_es_un_503_que_no_gasta_el_cupo(demo):
    # Sólo cuenta lo que llegaría al modelo: con la copia caída, el 503 sale antes del cupo.
    c = cupo_mod.Cupo(por_minuto=1, por_dia=1, reloj=lambda: 1000.0)
    caida = TestClient(crear_app(Configuracion(
        dsn_paginas="postgresql://x:x@127.0.0.1:1/x", dsn_chat="postgresql://x:x@127.0.0.1:1/x",
        traductor=Falso("SELECT 1 AS n"), esquema_texto="E", ejemplos=(), cupo=c)))
    for _ in range(2):
        assert caida.get("/preguntar", params={"q": "¿n?"}).status_code == 503
    assert _con_cupo(demo, c).get("/preguntar", params={"q": "¿n?"}).status_code == 200


def test_un_429_deja_su_rechazo_con_el_motivo_del_cupo(demo):
    c = cupo_mod.Cupo(por_minuto=1, por_dia=500, reloj=lambda: 1000.0)
    cliente = _con_cupo(demo, c)
    with capturado() as eventos:
        assert cliente.get("/preguntar", params={"q": "¿n?"}).status_code == 200
        assert cliente.get("/preguntar", params={"q": "¿n?"}).status_code == 429
    assert [(e["motivo"], e["estado"]) for e in eventos.de("chat.rechazo")] == [("cupo_minuto", 429)]
    assert len(eventos.de("chat.pregunta")) == 1
    assert "testclient" not in eventos.texto            # la dirección del visitante no se registra


def test_la_direccion_puede_venir_de_una_cabecera(demo):
    c = cupo_mod.Cupo(por_minuto=1, por_dia=500, reloj=lambda: 1000.0)
    cliente = _con_cupo(demo, c, cabecera_ip="X-Forwarded-For")

    def desde(valor):
        return cliente.get("/preguntar", params={"q": "¿n?"},
                           headers={"X-Forwarded-For": valor}).status_code
    assert desde("1.1.1.1, 9.9.9.9") == 200
    assert desde("2.2.2.2") == 200
    assert desde("1.1.1.1") == 429


def test_sin_cabecera_configurada_la_cabecera_no_cuenta(demo):
    c = cupo_mod.Cupo(por_minuto=1, por_dia=500, reloj=lambda: 1000.0)
    cliente = _con_cupo(demo, c)
    assert cliente.get("/preguntar", params={"q": "¿n?"},
                       headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    assert cliente.get("/preguntar", params={"q": "¿n?"},
                       headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 429


def test_la_pregunta_tecleada_sale_tapada_y_no_se_registra_entera(demo):
    with capturado() as eventos:
        html = _preguntar(demo, "SELECT 1 AS n", q=f"¿qué cobró {DNI}?")
    assert DNI not in html and "****5678*" in html
    [registro] = eventos.de("chat.pregunta")          # la línea existe: no se calla
    assert DNI not in eventos.texto and "****5678*" in registro["pregunta"]
    assert "<table" in html                            # la respuesta sigue entera


def test_un_correo_un_telefono_y_un_iban_tecleados_no_llegan_al_registro(demo):
    q = "¿qué cobró ana@x.es, 612345678, ES9121000418450200051332?"
    with capturado() as eventos:
        html = _preguntar(demo, "SELECT 1 AS n", q=q)
    [registro] = eventos.de("chat.pregunta")
    for crudo in ("ana@x.es", "612345678", "ES9121000418450200051332"):
        assert crudo not in eventos.texto
    assert registro["pregunta"] == "¿qué cobró [correo], [teléfono], [IBAN]?"
    assert "<table" in html


@pytest.mark.parametrize("separador", ("\n", "\t", "\r", "\r\n"))
@pytest.mark.parametrize("forma, crudo", (
    ("12345678Z", "12345678"), ("X1234567L", "1234567"), ("12.345.678-Z", "12.345.678"),
))
def test_el_registro_tapa_antes_de_escapar_un_salto_de_linea(demo, separador, forma, crudo):
    # Revisión adversaria: `json.dumps` escribe un salto de línea como `\n`, y tapar la
    # línea ya escrita no veía el borde izquierdo de `\n12345678Z`. Se tapan la pregunta y
    # el SQL (que el modelo copia de ella) antes de escribir la línea.
    texto = f"concesiones de{separador}{forma}"
    traductor = Falso(f"SELECT 1 AS n WHERE 'de{separador}{forma}' <> ''")
    with capturado() as eventos:
        _preguntar(demo, traductor, q=texto)
    [registro] = eventos.de("chat.pregunta")
    assert crudo not in eventos.texto
    assert crudo not in registro["pregunta"] and "****" in registro["pregunta"]
    assert crudo not in registro["sql"] and "****" in registro["sql"]
    assert registro["resultado"] == "filas"


def test_una_pregunta_de_500_caracteres_llega_al_modelo(demo):
    traductor = Contador("SELECT 1")
    html = _preguntar(demo, traductor, q="a" * 500)
    assert traductor.llamadas == 1
    assert "demasiado larga" not in html and "<table" in html


# --- DW-17: el NIF de un órgano de contratación es texto, nunca un enlace --------------------


def test_un_organo_de_contratacion_no_se_enlaza_y_una_empresa_si(demo):
    traductor = Falso("SELECT nif_organo, 'A08435356' AS empresa FROM organo",
                      explicacion="el órgano Q2826000H y la empresa A08435356")
    html = _preguntar(demo, traductor)
    assert "Q2826000H" in html
    assert 'href="/ficha/Q2826000H"' not in html
    assert 'href="/ficha/A08435356"' in html


# --- B8: el periodo de los datos, leído una vez al arrancar --------------------------------


def _tarjeta(html):
    return html.split('<article class="tarjeta respuesta">')[1].split("</article>")[0]


def _bloque_del_periodo_de_metricas(admin):
    """Las primeras líneas de `comandos.metricas` sin periodo, hasta la primera vista."""
    leida = metricas.leer_metricas(admin)
    informe = metricas.lineas_informe(leida.filas, leida.companeras, metricas.medidas(),
                                      del_periodo=leida.del_periodo,
                                      companeras_paginas=leida.companeras_paginas)
    return list(takewhile(lambda linea: not linea.startswith("## v_metrica_"), informe))


def test_el_periodo_leido_al_arrancar_es_el_bloque_de_metricas_y_acaba_la_tarjeta(demo):
    conn = conectar(demo["dsn_paginas"])
    try:
        periodo = web_app.leer_periodo_cargado(conn)
    finally:
        conn.close()
    esperado = _bloque_del_periodo_de_metricas(demo["admin"])
    assert esperado[0] == "## periodo: todo lo cargado, sin filtro de meses"
    assert list(periodo) == esperado
    html = _preguntar(demo, "SELECT count(*) AS n FROM concesion", periodo=periodo)
    assert lineas_de(_tarjeta(html)) == partido(esperado)


def test_el_periodo_no_se_lee_en_cada_pregunta(demo, monkeypatch):
    """Se lee una vez, al arrancar (`comandos.web`), como el texto del esquema:
    cada tarjeta pinta el de `Configuracion`, no uno leído con la pregunta."""
    monkeypatch.setattr(web_app, "leer_periodo_cargado",
                        lambda conn: pytest.fail("el periodo se leyó con una pregunta"))
    cliente = _cliente(demo, "SELECT 1 AS n", periodo=("## periodo: el de la configuración",))
    for _ in range(2):
        html = cliente.get("/preguntar", params={"q": "¿n?"}).text
        assert lineas_de(_tarjeta(html)) == ["## periodo: el de la configuración"]


# --- Lo que no encuentra nada, y lo que el reintento no arregla (diseño 2026-10-25) --------


def test_una_fila_de_ceros_lleva_su_aviso_y_se_registra_como_aviso(demo):
    with capturado() as eventos:
        html = _preguntar(demo, "SELECT count(*) AS n, sum(ayuda_equivalente) AS s FROM concesion"
                                " WHERE nivel1 = 'MINISTERIO'")
    assert AVISO_SOLO_CEROS in html and AVISO_SIN_FILAS not in html
    assert 'class="punto vacia"' in html and "<table" in html
    [registro] = eventos.de("chat.pregunta")
    assert registro["level"] == "WARNING" and registro["vacia"] is True
    assert (registro["resultado"], registro["filas"]) == ("filas", 1)


def test_sin_filas_lleva_el_otro_aviso(demo):
    with capturado() as eventos:
        html = _preguntar(demo, "SELECT nif_beneficiario FROM concesion WHERE nivel1 = 'MINISTERIO'")
    assert AVISO_SIN_FILAS in html and "La consulta no devolvió ninguna fila" not in html
    [registro] = eventos.de("chat.pregunta")
    assert registro["level"] == "WARNING" and registro["vacia"] is True and registro["filas"] == 0


def test_una_respuesta_con_algo_sigue_en_info_y_sin_aviso(demo):
    with capturado() as eventos:
        html = _preguntar(demo, "SELECT count(*) AS n FROM concesion")
    assert AVISO_SOLO_CEROS not in html and 'class="punto"' in html
    [registro] = eventos.de("chat.pregunta")
    assert registro["level"] == "INFO" and registro["vacia"] is False
    assert registro["advertencias"] == 0


LOTE = "SELECT sum(importe_lote) AS s FROM v_adjudicacion"


def test_lo_revisado_que_corre_en_el_segundo_intento_lo_avisa_en_la_tarjeta(demo):
    # El falso contesta lo mismo las dos veces: la revisión lo devuelve y luego corre igual.
    with capturado() as eventos:
        html = _preguntar(demo, LOTE)
    assert f"{ROTULO_ADVERTENCIA}: importe_lote se repite" in html
    assert "representa_al_lote" in html and "intento 2" in html
    [registro] = eventos.de("chat.pregunta")
    assert registro["advertencias"] == 1 and registro["revisiones"] == 2


def test_las_listas_cerradas_de_la_configuracion_llegan_a_la_revision(demo):
    sql = "SELECT count(*) AS n FROM concesion WHERE nivel1 = 'MINISTERIO'"
    html = _preguntar(demo, sql, listas_cerradas=LISTAS)
    assert f"{ROTULO_ADVERTENCIA}: nivel1 no vale &#39;MINISTERIO&#39;" in html
    assert "AUTONOMICA, ESTADO, LOCAL u OTROS" in html and AVISO_SOLO_CEROS in html
    assert ROTULO_ADVERTENCIA not in _preguntar(demo, sql)   # sin listas, nada que avisar


def test_un_reintento_que_no_responde_dice_la_causa(demo):
    class Caido(Falso):
        llamadas = 0

        def traducir(self, mensajes, *, timeout):
            self.llamadas += 1
            if self.llamadas == 2:
                raise flujo.ModeloNoResponde("http://x:1", "ReadTimeout")
            return super().traducir(mensajes, timeout=timeout)

    html = _preguntar(demo, Caido("SELECT 1/0"))
    assert flujo.MENSAJE_REINTENTO_FALLIDO.format(
        causa="el modelo no responde en http://x:1 (ReadTimeout)") in html
    assert "Postgres la rechazó" in html and "presupuesto" not in html
