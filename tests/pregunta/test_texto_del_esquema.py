"""El esquema que lee el modelo sale del catálogo, como lo ve el rol del chat (§5.2)."""

import pytest
from psycopg.sql import SQL, Literal

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.pregunta import ejecucion, esquema, instrucciones
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol

pytestmark = pytest.mark.db


@pytest.mark.usefixtures("conexion_migrada")
def test_el_texto(conexion_bd, dsn_contenedor):
    aplicar_roles(conexion_bd)
    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
    try:
        texto = esquema.texto_del_esquema(conn)
    finally:
        conn.close()
    for relacion in esquema.RELACIONES_CHAT:
        assert f"\n{relacion} — " in f"\n{texto}", relacion
    assert "\nl0_documentos — " not in f"\n{texto}"     # B10: el día va en v_anuncio_publicado
    assert "importe_propio" in texto and "ayuda_equivalente" in texto
    assert "contenido" not in texto                   # el texto de un anuncio no
    assert "\ncontrato — " not in f"\n{texto}"        # la tabla que sólo lee el rol
    # C2: las dos columnas trampa no están en las columnas de su relación.
    lineas = texto.split("\n")
    for relacion, fuera in esquema.COLUMNAS_FUERA_DEL_CHAT.items():
        (i,) = [n for n, linea in enumerate(lineas) if linea.startswith(f"{relacion} — ")]
        columnas = {c.split(" ")[0] for c in lineas[i + 1].strip().split(", ")}
        assert columnas and columnas.isdisjoint(fuera), relacion


def test_sin_esquema_lo_dice(conexion_bd):
    with pytest.raises(EsquemaIncompleto):
        esquema.texto_del_esquema(conexion_bd)


@pytest.mark.usefixtures("conexion_migrada")
def test_la_huella_es_la_fijada(conexion_bd, dsn_contenedor):
    # La huella del prompt, fijada (diseño C1 a C8, «Two pins»): el texto del esquema como
    # lo lee el chat sobre la plantilla migrada con los roles, y los ejemplos. Cambiar una
    # regla, una descripción, una columna de una vista del chat o un ejemplo cambia la
    # huella, y esto falla en el mismo cambio: hay que fijar el valor nuevo en HUELLA, y
    # el modelo horneado con la vieja deja de servir (DW-19).
    aplicar_roles(conexion_bd)
    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
    try:
        texto = esquema.texto_del_esquema(conn)
    finally:
        conn.close()
    assert instrucciones.huella(texto, instrucciones.cargar_ejemplos()) == instrucciones.HUELLA


@pytest.mark.usefixtures("conexion_migrada")
def test_la_regla_del_mes_nombra_cada_columna_mes_del_chat(conexion_bd, dsn_contenedor):
    # C9: la regla del formato 'AAAA-MM' nombra cada relación del chat con una columna mes,
    # y todas son de texto; ventana de v_cobertura también lo es.
    aplicar_roles(conexion_bd)
    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
    try:
        texto = esquema.texto_del_esquema(conn)
    finally:
        conn.close()
    lineas = texto.split("\n")
    columnas = {
        lineas[i].split(" — ")[0]: lineas[i + 1].strip().split(", ")
        for i in range(0, len(lineas), 2)
    }
    (regla,) = [r for r in instrucciones.REGLAS if r.startswith("Un mes en texto")]
    con_mes = {r for r, cs in columnas.items() if any(c.split(" ")[0] == "mes" for c in cs)}
    assert con_mes == {"v_retraso_publicacion", "v_metrica_fin_de_mes", "v_ventanas_barridas"}
    for relacion in con_mes:
        assert "mes text" in columnas[relacion], relacion
        assert relacion in regla, relacion
    assert "ventana text" in columnas["v_cobertura"] and "v_cobertura" in regla


# --- Las listas cerradas salen de la copia (diseño 2026-10-25, D4) ------------------------


@pytest.mark.usefixtures("conexion_migrada")
def test_las_listas_cerradas_salen_de_la_copia(conexion_bd, dsn_contenedor):
    from boe_agent.pregunta import revision
    from tests.db.test_vistas import _sembrar_contratos

    _sembrar_contratos(conexion_bd, [
        {"procedimiento_raw": "Abierto", "tipo_contrato_raw": "Obras"},
        {"documento_id": "BOE-B-2025-9001", "procedimiento_raw": None, "tipo_contrato_raw": "Obras"},
    ])
    conexion_bd.commit()
    aplicar_roles(conexion_bd)
    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
    try:
        listas = esquema.listas_cerradas(conn)
        assert conn.info.transaction_status == conn.info.transaction_status.IDLE
    finally:
        conn.close()
    assert list(listas) == list(esquema.LISTAS_CERRADAS) == [
        "nivel1", "procedimiento_raw", "procedimientos_raw", "tipo_contrato_raw"]
    assert listas["procedimiento_raw"] == {"v_adjudicacion": frozenset({"Abierto"})}  # sin el NULL
    assert listas["procedimientos_raw"] == {"v_metrica_procedimiento": frozenset({"Abierto"})}
    assert listas["tipo_contrato_raw"] == {"v_adjudicacion": frozenset({"Obras"})}
    assert set(listas["nivel1"]) == {"concesion", "v_concesion_rollup", "convocante"}
    # Y la revisión las usa tal cual: un tipo que la copia no tiene vuelve al modelo.
    r = revision.revisar("SELECT 1 FROM v_adjudicacion WHERE tipo_contrato_raw = 'Servicios'",
                         listas=listas)
    assert r.disparadas == (revision.VALOR_FUERA_DE_LISTA,) and "Obras" in r.problemas[0]


def test_sin_esquema_las_listas_lo_dicen(conexion_bd):
    with pytest.raises(EsquemaIncompleto):
        esquema.listas_cerradas(conexion_bd)


# --- Las listas son lectura nuestra, con su propio límite (2026-11-03) ----------------------


#: Una lectura de lista con 0,3 s de espera: más que el límite que el test pone a la sesión,
#: menos que el de las listas. Por qué un `UNION` y no el `CROSS JOIN` de la cobertura: las
#: tablas de la plantilla están vacías, y un `CROSS JOIN` con una tabla vacía puede no llegar
#: a correr la espera. La fila de la espera vuelve en el resultado, así que el test sabe que
#: corrió.
_LISTA_LENTA = SQL("SELECT {c}::text FROM {e}.{r} UNION SELECT 'esperó' FROM pg_sleep(0.3)")


@pytest.fixture
def chat(conexion_migrada, dsn_contenedor):
    """El rol del chat con un límite de sesión de 200 ms, en lugar de sus 10 s."""
    aplicar_roles(conexion_migrada)
    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_migrada.info.dbname, esquema.ROL_CHAT))
    conn.execute("SET statement_timeout = '200ms'")
    conn.commit()
    yield conn
    conn.close()


def test_las_listas_cerradas_tienen_su_propio_limite(chat, monkeypatch):
    # 2026-11-03: tras un rato sin uso, `concesion.nivel1` pasa de los 10 s del rol y la web
    # no arrancaba. Es lectura nuestra y fija, no SQL del modelo: lleva su límite.
    monkeypatch.setattr(esquema, "CONSULTA_LISTA", _LISTA_LENTA)
    listas = esquema.listas_cerradas(chat)
    assert listas["nivel1"]["concesion"] == frozenset({"esperó"})
    assert chat.info.transaction_status == chat.info.transaction_status.IDLE


def test_el_limite_de_las_listas_no_llega_al_sql_del_modelo(chat):
    esquema.listas_cerradas(chat)
    assert chat.execute("SHOW statement_timeout").fetchone() == ("200ms",)
    chat.rollback()
    with pytest.raises(ejecucion.ErrorDeConsulta) as exc:
        ejecucion.ejecutar(chat, "SELECT pg_sleep(0.5)")
    assert exc.value.tipo == "tiempo"


def test_el_limite_de_las_listas_tampoco_queda_si_la_lectura_falla(chat, monkeypatch):
    monkeypatch.setitem(esquema.LISTAS_CERRADAS, "nivel1", ("relacion_que_no_existe",))
    with pytest.raises(EsquemaIncompleto):
        esquema.listas_cerradas(chat)
    assert chat.execute("SHOW statement_timeout").fetchone() == ("200ms",)


#: `concesion.nivel1` con la caché fría a 11 MiB/s y 1 GiB, la lectura de lista más lenta que se
#: ha medido (`hechos-medidos.md`), en milisegundos como `pg_settings`.
_LISTA_MAS_LENTA_MS = 119_660

_LEER_LIMITE = "SELECT setting::int FROM pg_settings WHERE name = 'statement_timeout'"


@pytest.mark.parametrize(("limite", "suelo_ms"), [
    pytest.param(esquema.LIMITE_LISTAS, _LISTA_MAS_LENTA_MS, id="listas"),
    pytest.param(ejecucion.LIMITE_COBERTURA, 0, id="cobertura"),
])
def test_un_limite_propio_pasa_del_del_rol(limite, suelo_ms, conexion_migrada, dsn_contenedor):
    # Los tests de arriba y el de la cobertura sólo piden más que sus esperas de décimas de
    # segundo: los dos límites seguían en verde vueltos a "10s", el valor del rol con el que
    # el arranque fallaba.
    aplicar_roles(conexion_migrada)
    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_migrada.info.dbname, esquema.ROL_CHAT))
    try:
        (del_rol,) = conn.execute(_LEER_LIMITE).fetchone()
        conn.execute(SQL("SET LOCAL statement_timeout = {}").format(Literal(limite)))
        (propio,) = conn.execute(_LEER_LIMITE).fetchone()
    finally:
        conn.close()
    assert propio > max(del_rol, suelo_ms)
