"""Una pregunta de principio a fin, con un traductor falso (diseño §5.1, §5.4, §9)."""

import json
from decimal import Decimal

import psycopg
import pytest

from boe_agent.db.conexion import conectar
from boe_agent.pregunta import esquema, flujo, revision
from boe_agent.pregunta.traductor import ModeloNoResponde, SalidaNoValida, Traduccion
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol
from tests.pregunta.test_revision import LISTAS

pytestmark = pytest.mark.db


class Falso:
    """Devuelve, llamada a llamada, lo que se le dio; una excepción se lanza."""

    nombre = "falso"

    def __init__(self, *salidas):
        self.salidas = list(salidas)
        self.llamadas = []

    def traducir(self, mensajes, *, timeout):
        self.llamadas.append((mensajes, timeout))
        salida = self.salidas.pop(0)
        if isinstance(salida, Exception):
            raise salida
        return salida


def _t(sql, explicacion="hace algo"):
    return Traduccion(sql, explicacion, json.dumps({"sql": sql}), 1000)


@pytest.fixture
def preguntar(conexion_migrada, dsn_contenedor):
    aplicar_roles(conexion_migrada)
    dsn = dsn_de_rol(dsn_contenedor, conexion_migrada.info.dbname, esquema.ROL_CHAT)

    def _preguntar(traductor, **extra):
        # `conectar_chat` se puede cambiar por una que falle, como la base caída; `pregunta`,
        # por una que dé el NIF que el SQL usa (la revisión del NIF la lee).
        conectar_chat = extra.pop("conectar_chat", None) or (lambda: conectar(dsn))
        return flujo.preguntar(extra.pop("pregunta", "¿pregunta?"), traductor=traductor,
                               conectar_chat=conectar_chat,
                               esquema_texto="ESQUEMA", ejemplos=(), **extra)
    _preguntar.dsn = dsn
    return _preguntar


def _reloj(*horas):
    """Un reloj que da cada hora una vez; si `flujo` lo lee de más, falla con StopIteration."""
    it = iter(horas)
    return lambda: next(it)


def _primer_intento_con_prisa(dsn):
    """Un `conectar_chat` cuya primera conexión corta a los 200 ms. `flujo` abre una por
    intento, así que el segundo conserva los 10 s del rol, y sólo una espera así de larga en
    una máquina cargada lo cortaría también (sin medir). Esos 10 s los fija `TestLosAjustes`
    en `test_roles_demo.py`."""
    abiertas = []

    def conectar_chat():
        conn = conectar(dsn)
        if not abiertas:
            conn.execute("SET statement_timeout = '200ms'")
            conn.commit()
        abiertas.append(conn)
        return conn
    return conectar_chat


def test_una_respuesta_con_filas(preguntar):
    r = preguntar(Falso(_t("SELECT 'contratos' AS libro, 1 AS n")))
    assert (r.resultado, r.intento, r.filas, r.libros) == ("filas", 1, (("contratos", 1),),
                                                         {"contratos"})
    assert r.cobertura and {f[0] for f in r.cobertura} == {"contratos"}


def test_una_columna_libro_que_no_es_texto_no_escapa(preguntar):
    # Un array de Postgres llega como lista, que no es hashable: la respuesta
    # sale igual, y los libros se leen del texto o del plan.
    r = preguntar(Falso(_t("SELECT ARRAY['contratos'] AS libro")))
    assert r.resultado == "filas"


def test_sin_sql(preguntar):
    r = preguntar(Falso(_t(None, "no se puede")))
    assert (r.resultado, r.explicacion, r.sql) == ("sin_sql", "no se puede", None)


def test_rechazada_sin_reintento(preguntar):
    falso = Falso(_t("DELETE FROM concesion"))
    r = preguntar(falso)
    assert (r.resultado, r.error) == ("rechazada", "no empieza por SELECT, WITH ni (")
    assert len(falso.llamadas) == 1


def test_un_error_de_postgres_y_un_buen_reintento(preguntar):
    falso = Falso(_t("SELECT nada FROM concesion"), _t("SELECT count(*) AS n FROM concesion"))
    r = preguntar(falso)
    assert (r.resultado, r.intento) == ("filas", 2)
    segundo = falso.llamadas[1][0]
    assert "nada" in segundo[-1].contenido            # el error vuelve al modelo
    assert r.libros == {"concesiones"}


def test_salida_no_valida_y_un_buen_reintento(preguntar):
    r = preguntar(Falso(SalidaNoValida("basura", 10), _t("SELECT 1 AS n")))
    assert (r.resultado, r.intento) == ("filas", 2)


def test_dos_fallos(preguntar):
    r = preguntar(Falso(_t("SELECT nada"), _t("SELECT tampoco")))
    assert (r.resultado, r.intento, r.sql) == ("error", 2, "SELECT tampoco")
    assert "tampoco" in r.error


def test_dos_salidas_no_validas(preguntar):
    r = preguntar(Falso(SalidaNoValida("a", 1), SalidaNoValida("b", 1)))
    assert (r.resultado, r.error) == ("salida_no_valida", "b")


def test_el_tiempo_de_postgres_se_reintenta(preguntar):
    r = preguntar(Falso(_t("SELECT pg_sleep(0.5)"), _t("SELECT 1 AS n")),
                  conectar_chat=_primer_intento_con_prisa(preguntar.dsn))
    assert (r.resultado, r.intento) == ("filas", 2)


def test_el_modelo_no_responde(preguntar):
    r = preguntar(Falso(ModeloNoResponde("http://x:1", "ConnectError")))
    assert (r.resultado, r.error) == ("modelo", "el modelo no responde en http://x:1")


def test_el_presupuesto_se_reparte_y_se_acaba(preguntar):
    # Tres lecturas del reloj hasta el segundo intento: inicio, antes de cada llamada; la
    # última es el final. A 125 s ya no queda nada (ni siquiera `MINIMO_REINTENTO`).
    falso = Falso(_t("SELECT nada"), _t("SELECT 1"))
    r = preguntar(falso, presupuesto=120.0, reloj=_reloj(0.0, 0.0, 125.0, 125.0))
    assert falso.llamadas[0][1] == 120.0
    assert len(falso.llamadas) == 1                    # no queda tiempo para el reintento
    assert (r.resultado, r.sql) == ("error", "SELECT nada")   # el primer intento, tal cual
    assert r.aviso == flujo.MENSAJE_SIN_TIEMPO.format(segundos=120.0)


def test_el_presupuesto_gastado_antes_del_primer_intento(preguntar):
    falso = Falso(_t("SELECT 1"))
    r = preguntar(falso, presupuesto=120.0, reloj=_reloj(0.0, 121.0, 121.0))
    assert (falso.llamadas, r.resultado, r.sql) == ([], "modelo", None)
    assert r.error == flujo.MENSAJE_SIN_TIEMPO.format(segundos=120.0)


def test_quedan_15_s_no_hay_segundo_intento(preguntar):
    # A8: con menos de MINIMO_REINTENTO (20 s) un segundo intento no tiene con qué.
    falso = Falso(_t("SELECT nada"), _t("SELECT 1 AS n"))
    r = preguntar(falso, presupuesto=120.0, reloj=_reloj(0.0, 0.0, 105.0, 105.0))
    assert len(falso.llamadas) == 1
    assert (r.resultado, r.intento, r.sql) == ("error", 1, "SELECT nada")
    assert "nada" in r.error
    assert r.aviso == flujo.MENSAJE_SIN_TIEMPO.format(segundos=120.0)


def test_quedan_justo_20_s_si_hay_segundo_intento(preguntar):
    falso = Falso(_t("SELECT nada"), _t("SELECT 1 AS n"))
    r = preguntar(falso, presupuesto=120.0, reloj=_reloj(0.0, 0.0, 100.0, 100.0))
    assert [timeout for _, timeout in falso.llamadas] == [120.0, 20.0]
    assert (r.resultado, r.intento, r.aviso) == ("filas", 2, None)


def test_el_modelo_no_responde_en_el_segundo_intento(preguntar):
    # A8: el primer intento se enseña tal cual, con el aviso, no un error "modelo" sin SQL.
    falso = Falso(_t("SELECT nada"), ModeloNoResponde("http://x:1", "ReadTimeout"))
    r = preguntar(falso)
    assert len(falso.llamadas) == 2
    assert (r.resultado, r.intento, r.sql) == ("error", 1, "SELECT nada")
    assert "nada" in r.error
    assert r.aviso == flujo.MENSAJE_REINTENTO_FALLIDO.format(
        causa="el modelo no responde en http://x:1 (ReadTimeout)")
    assert "ReadTimeout" in r.aviso and "presupuesto" not in r.aviso


def test_la_base_caida_al_conectar_no_se_reintenta(preguntar):
    def caida():
        raise psycopg.OperationalError("connection refused")

    falso = Falso(_t("SELECT 1 AS n"), _t("SELECT 2 AS n"))
    r = preguntar(falso, conectar_chat=caida)
    assert (r.resultado, r.error) == ("error", "la base de la demo no responde")
    assert r.sql == "SELECT 1 AS n"
    assert len(falso.llamadas) == 1


def test_la_conexion_perdida_al_ejecutar_no_se_reintenta(preguntar):
    def cerrada():
        conn = conectar(preguntar.dsn)
        conn.close()                  # execute y los dos rollback fallan con OperationalError
        return conn

    falso = Falso(_t("SELECT 1 AS n"), _t("SELECT 2 AS n"))
    r = preguntar(falso, conectar_chat=cerrada)
    assert (r.resultado, r.error) == ("error", "la base de la demo no responde")
    assert len(falso.llamadas) == 1


def test_el_reintento_tras_el_tiempo_pide_una_consulta_mas_barata(preguntar):
    falso = Falso(_t("SELECT pg_sleep(0.5)"), _t("SELECT 1 AS n"))
    preguntar(falso, conectar_chat=_primer_intento_con_prisa(preguntar.dsn))
    assert "escribe una más barata" in falso.llamadas[1][0][-1].contenido


def test_mas_de_doscientas(preguntar):
    r = preguntar(Falso(_t("SELECT g FROM generate_series(1, 500) AS g")))
    assert (len(r.filas), r.hay_mas) == (200, True)


def test_los_dos_libros(preguntar):
    r = preguntar(Falso(_t("SELECT (SELECT count(*) FROM concesion) AS c,"
                           " (SELECT count(*) FROM v_adjudicacion) AS k")))
    assert r.libros == {"concesiones", "contratos"}


CARA = "SELECT count(*) AS n FROM concesion a, concesion b"


def test_una_consulta_cara_se_reintenta_con_la_pista(preguntar):
    # La puerta de coste (G1 §2.1): con un máximo diminuto el producto cartesiano no corre.
    falso = Falso(_t(CARA), _t("SELECT 1 AS n"))
    r = preguntar(falso, coste_maximo=1.0)
    assert (r.resultado, r.intento) == ("filas", 2)
    pista = falso.llamadas[1][0][-1].contenido
    assert "demasiado cara" in pista and "escribe una más barata" in pista


def test_dos_consultas_caras(preguntar):
    r = preguntar(Falso(_t(CARA), _t(CARA)), coste_maximo=1.0)
    assert (r.resultado, r.intento, r.sql) == ("cara", 2, CARA)
    assert "coste estimado" in r.error and "el máximo es 1" in r.error


def test_el_maximo_por_defecto_deja_pasar_las_consultas_de_la_demo(preguntar):
    r = preguntar(Falso(_t("SELECT count(*) AS n FROM concesion")))
    assert r.resultado == "filas"


def test_un_plan_ilegible_es_un_error_sin_reintento(preguntar, monkeypatch):
    from boe_agent.pregunta import ejecucion
    monkeypatch.setattr(ejecucion, "plan", lambda conn, sql: [{"Plan": {}}])
    falso = Falso(_t("SELECT 1 AS n"), _t("SELECT 2 AS n"))
    r = preguntar(falso)
    assert (r.resultado, r.intento) == ("error", 1) and "Total Cost" in r.error
    assert len(falso.llamadas) == 1


def test_un_solo_explain_por_pregunta(preguntar, monkeypatch):
    # El plan de la puerta es el que `libros` usa: no hay un segundo EXPLAIN.
    from boe_agent.pregunta import ejecucion
    original, veces = ejecucion.plan, []

    def contado(conn, sql):
        veces.append(sql)
        return original(conn, sql)
    monkeypatch.setattr(ejecucion, "plan", contado)
    r = preguntar(Falso(_t("SELECT 1 AS n")))   # ni columna `libro` ni nombre: va al plan
    assert r.resultado == "filas" and len(veces) == 1


def test_la_linea_de_registro(preguntar):
    r = preguntar(Falso(_t("SELECT 1 AS n")))
    linea = json.loads(flujo.linea_de_registro(r))
    assert set(linea) == {"pregunta", "sql", "resultado", "filas", "segundos", "modelo", "intento",
                          "vacia"}
    assert linea["vacia"] is False


def test_un_error_de_postgres_fuera_de_la_ejecucion_no_escapa(preguntar, monkeypatch):
    """`preguntar` nunca lanza: un fallo en la cobertura (la vista quitada o sin
    permiso mientras la app corre) acaba en `error` con sólo la clase."""
    def sin_vista(conn, libros_):
        raise psycopg.errors.UndefinedTable("relation \"v_cobertura\" does not exist")

    monkeypatch.setattr(flujo.ejecucion, "cobertura_de", sin_vista)
    falso = Falso(_t("SELECT 1 AS n FROM v_adjudicacion LIMIT 1"))
    r = preguntar(falso)
    assert (r.resultado, r.error) == ("error", "UndefinedTable")
    assert len(falso.llamadas) == 1


def test_la_cobertura_que_se_pasa_del_limite_conserva_las_filas(preguntar, monkeypatch):
    """CH-2: `QueryCanceled` es un `OperationalError`, y la cobertura lenta se leía como
    "la base no responde" y tiraba una respuesta correcta. Las filas se quedan, sin
    cobertura, y el aviso dice el límite que no alcanzó."""
    def lenta(conn, libros_):
        raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")

    monkeypatch.setattr(flujo.ejecucion, "cobertura_de", lenta)
    falso = Falso(_t("SELECT 'concesiones' AS libro, 1 AS n"), _t("SELECT 2 AS n"))
    r = preguntar(falso)
    assert (r.resultado, r.filas, r.cobertura) == ("filas", (("concesiones", 1),), ())
    assert r.libros == {"concesiones"} and r.error is None
    assert r.aviso == flujo.MENSAJE_COBERTURA_LENTA.format(limite=flujo.ejecucion.LIMITE_COBERTURA)
    assert flujo.ejecucion.LIMITE_COBERTURA in r.aviso and "no responde" not in r.aviso
    assert len(falso.llamadas) == 1


def test_una_conexion_perdida_en_la_cobertura_sigue_siendo_la_base_caida(preguntar, monkeypatch):
    def perdida(conn, libros_):
        raise psycopg.OperationalError("server closed the connection unexpectedly")

    monkeypatch.setattr(flujo.ejecucion, "cobertura_de", perdida)
    falso = Falso(_t("SELECT 'concesiones' AS libro, 1 AS n"), _t("SELECT 2 AS n"))
    r = preguntar(falso)
    assert (r.resultado, r.error, r.aviso) == ("error", flujo.MENSAJE_BASE_CAIDA, None)
    assert len(falso.llamadas) == 1


# --- C12: la revisión del SQL antes de correrlo ---------------------------------------------

LOTE = "SELECT sum(importe_lote) AS s FROM v_adjudicacion"
LOTE_BIEN = "SELECT sum(importe_lote) FILTER (WHERE representa_al_lote) AS s FROM v_adjudicacion"


def test_un_group_by_de_solo_agregados_se_quita_y_corre_al_primer_intento(preguntar):
    falso = Falso(_t("SELECT count(*) AS n FROM concesion GROUP BY 1"))
    r = preguntar(falso)
    assert (r.resultado, r.intento, r.sql) == ("filas", 1, "SELECT count(*) AS n FROM concesion")
    assert r.revisiones == ("intento 1: group by quitado",)
    assert len(falso.llamadas) == 1


def test_una_suma_de_lotes_sin_filtro_vuelve_al_modelo_sin_tocar_la_base(preguntar):
    falso = Falso(_t(LOTE), _t(LOTE_BIEN))
    abiertas = []

    def contada():
        abiertas.append(1)
        return conectar(preguntar.dsn)
    r = preguntar(falso, conectar_chat=contada)
    assert (r.resultado, r.intento, r.sql) == ("filas", 2, LOTE_BIEN)
    assert len(abiertas) == 1                         # sólo el segundo intento abrió
    pista = falso.llamadas[1][0][-1].contenido
    assert "representa_al_lote" in pista
    assert r.revisiones == ("intento 1: importe_lote sin representa_al_lote",)


def test_en_el_segundo_intento_lo_revisado_corre_igual(preguntar):
    falso = Falso(_t(LOTE), _t(LOTE))
    r = preguntar(falso)
    assert (r.resultado, r.intento, r.sql) == ("filas", 2, LOTE)
    assert r.revisiones == ("intento 1: importe_lote sin representa_al_lote",
                            "intento 2: importe_lote sin representa_al_lote")


def test_sin_tiempo_para_el_reintento_se_ensena_la_revision(preguntar):
    falso = Falso(_t(LOTE), _t(LOTE_BIEN))
    r = preguntar(falso, presupuesto=120.0, reloj=_reloj(0.0, 0.0, 105.0, 105.0))
    assert len(falso.llamadas) == 1
    assert (r.resultado, r.intento, r.sql) == ("revisada", 1, LOTE)
    assert "representa_al_lote" in r.error
    assert r.aviso == flujo.MENSAJE_SIN_TIEMPO.format(segundos=120.0)


def test_si_el_modelo_no_responde_al_reintento_se_ensena_la_revision(preguntar):
    falso = Falso(_t(LOTE), ModeloNoResponde("http://x:1", "ReadTimeout"))
    r = preguntar(falso)
    assert (r.resultado, r.intento, r.sql) == ("revisada", 1, LOTE)
    assert r.aviso == flujo.MENSAJE_REINTENTO_FALLIDO.format(
        causa="el modelo no responde en http://x:1 (ReadTimeout)")


#: p10 el 2026-10-25 (qwen2.5-coder 3b), y la referencia de p10.
P10_UNION = ("SELECT sum(ayuda_equivalente) AS ayuda_equivalente FROM concesion WHERE"
             " nif_beneficiario = 'A28006104' AND valid_to IS NULL UNION SELECT sum(importe_propio)"
             " AS importe_propio FROM v_adjudicacion WHERE nif_adjudicatario = 'A28006104'")
P10_BIEN = ("SELECT euros_concesiones, euros_contratos FROM v_metrica_solapamiento"
            " WHERE nif = 'A28006104'")


def test_el_union_de_los_dos_libros_vuelve_al_modelo_una_vez(preguntar):
    falso = Falso(_t(P10_UNION), _t(P10_BIEN))
    r = preguntar(falso, pregunta="¿y A28006104?")
    assert (r.resultado, r.intento, r.sql) == ("filas", 2, P10_BIEN)
    assert "CROSS JOIN" in falso.llamadas[1][0][-1].contenido
    assert r.revisiones == ("intento 1: dos libros en una columna",)


def test_sin_nada_que_revisar_no_hay_revisiones(preguntar):
    assert preguntar(Falso(_t("SELECT 1 AS n"))).revisiones == ()


# --- Lo que no encuentra nada, y lo que el reintento no arregla (diseño 2026-10-25) --------


def test_sin_filas_la_respuesta_es_vacia(preguntar):
    r = preguntar(Falso(_t("SELECT 1 AS n WHERE false")))
    assert (r.resultado, r.filas, r.vacia) == ("filas", (), True)
    assert json.loads(flujo.linea_de_registro(r))["vacia"] is True


def test_una_fila_de_ceros_y_nulos_es_vacia(preguntar):
    # Lo que un `count` y un `sum` dan cuando el filtro no casa con nada: i41 en inedito4.
    r = preguntar(Falso(_t("SELECT count(*) AS n, sum(ayuda_equivalente) AS s, 0.0::numeric AS d"
                           " FROM concesion WHERE false")))
    assert (r.resultado, r.filas, r.vacia) == ("filas", ((0, None, Decimal("0.0")),), True)


@pytest.mark.parametrize("sql", (
    "SELECT 0 AS n, 'x' AS t",
    "SELECT false AS b",                       # un booleano no es un cero
    "SELECT 0 AS a UNION ALL SELECT 1",
    "SELECT '' AS t",                          # texto vacío: algo que ver
))
def test_una_fila_con_algo_no_es_vacia(preguntar, sql):
    r = preguntar(Falso(_t(sql)))
    assert (r.resultado, r.vacia) == ("filas", False)


def test_lo_revisado_que_corre_en_el_segundo_intento_lo_avisa(preguntar):
    r = preguntar(Falso(_t(LOTE), _t(LOTE)))
    assert (r.resultado, r.intento) == ("filas", 2)
    assert r.advertencias == revision.advertencias(revision.revisar(LOTE))
    assert len(r.advertencias) == 1 and "representa_al_lote" in r.advertencias[0]


def test_lo_que_corre_al_primer_intento_no_lleva_advertencias(preguntar):
    assert preguntar(Falso(_t(LOTE_BIEN))).advertencias == ()


def test_el_union_de_los_dos_libros_no_repite_su_aviso(preguntar):
    # C15 le dio el suyo en la tarjeta: aquí no va otra vez.
    r = preguntar(Falso(_t(P10_UNION), _t(P10_UNION)), pregunta="¿y A28006104?")
    assert (r.resultado, r.intento, r.advertencias) == ("filas", 2, ())


def test_si_el_modelo_declina_el_reintento_se_ensena_el_primer_intento(preguntar):
    falso = Falso(_t("SELECT nada"), _t(None, "los datos no lo dicen"))
    r = preguntar(falso)
    assert (r.resultado, r.intento, r.sql) == ("error", 1, "SELECT nada")
    assert r.aviso == flujo.MENSAJE_REINTENTO_FALLIDO.format(
        causa="el modelo declinó: los datos no lo dicen")
    assert len(falso.llamadas) == 2


def test_si_el_reintento_no_es_el_json_pedido_se_ensena_el_primer_intento(preguntar):
    r = preguntar(Falso(_t("SELECT nada"), SalidaNoValida("basura", 1)))
    assert (r.resultado, r.intento, r.sql) == ("error", 1, "SELECT nada")
    assert r.aviso == flujo.MENSAJE_REINTENTO_FALLIDO.format(causa="la salida no es el JSON pedido")


def test_un_reintento_declinado_tras_una_salida_no_valida_es_sin_sql(preguntar):
    # Sin consulta que conservar, lo que se enseña es el segundo intento, como antes.
    r = preguntar(Falso(SalidaNoValida("a", 1), _t(None, "no")))
    assert (r.resultado, r.intento, r.aviso) == ("sin_sql", 2, None)


def test_las_listas_cerradas_llegan_a_la_revision(preguntar):
    falso = Falso(_t("SELECT count(*) AS n FROM concesion WHERE nivel1 = 'MINISTERIO'"),
                  _t("SELECT count(*) AS n FROM concesion WHERE nivel1 = 'ESTADO'"))
    r = preguntar(falso, listas_cerradas=LISTAS)
    assert (r.resultado, r.intento) == ("filas", 2)
    assert r.revisiones == ("intento 1: valor fuera de la lista cerrada",)
    assert "AUTONOMICA, ESTADO, LOCAL u OTROS" in falso.llamadas[1][0][-1].contenido


def test_sin_listas_el_valor_no_se_comprueba(preguntar):
    falso = Falso(_t("SELECT count(*) AS n FROM concesion WHERE nivel1 = 'MINISTERIO'"))
    r = preguntar(falso)
    assert (r.resultado, r.intento, r.revisiones, r.vacia) == ("filas", 1, (), True)


def test_la_pregunta_llega_a_la_revision(preguntar):
    falso = Falso(_t("SELECT count(*) AS n FROM v_adjudicacion WHERE nif_adjudicatario = 'A08435356'"),
                  _t("SELECT 1 AS n"))
    r = preguntar(falso)
    assert r.revisiones == ("intento 1: nif que la pregunta no da",)
    assert "A08435356" in falso.llamadas[1][0][-1].contenido
