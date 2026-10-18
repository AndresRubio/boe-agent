"""Cada SQL que el prompt enseña o el evaluador compara se planifica como el rol del chat
sobre la plantilla migrada con los roles de la demo (diseño C1 a C8, «Two pins»). Hasta
ahora sólo se corrían a mano contra 5434 (§44): una columna escondida (C2), una relación
quitada (B10) o una figura renombrada se veían en una puntuación, no en la suite."""

import pytest
from psycopg import errors

from boe_agent.db.conexion import conectar
from boe_agent.pregunta import esquema, evaluacion, instrucciones
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol
from tests.db.test_vistas import _sembrar_contratos

pytestmark = pytest.mark.db


@pytest.fixture
def chat(conexion_migrada, dsn_contenedor):
    _sembrar_contratos(conexion_migrada, [
        {"adjudicatario_raw": "TELEFÓNICA DE ESPAÑA, S.A.U."},
        {"adjudicatario_raw": "UTE ACCIONA-INDRA", "nif_adjudicatario": "U12345678"},
    ])
    conexion_migrada.commit()
    aplicar_roles(conexion_migrada)
    conn = conectar(dsn_de_rol(dsn_contenedor, conexion_migrada.info.dbname, esquema.ROL_CHAT))
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def _consultas() -> list[tuple[str, str]]:
    """`(nombre, sql)` de cada ejemplo del prompt con SQL, cada referencia y cada consulta
    prohibida del evaluador (`sql_prohibida`, la tarea 1, si la fila la trae)."""
    salida = [(f"ejemplo {i}", e.sql) for i, e in enumerate(instrucciones.cargar_ejemplos(), 1)
              if e.sql]
    for p in evaluacion.cargar_preguntas():
        if p.sql_referencia:
            salida.append((f"{p.id} referencia", p.sql_referencia))
        prohibida = getattr(p, "sql_prohibida", None)
        if prohibida:
            salida.append((f"{p.id} prohibida", prohibida))
    return salida


def test_cada_consulta_se_planifica_como_el_chat(chat):
    consultas = _consultas()
    assert len(consultas) >= 30
    fallos = []
    for nombre, sql in consultas:
        try:
            chat.execute(f"EXPLAIN {sql}")
        except errors.Error as e:
            fallos.append((nombre, str(e).splitlines()[0]))
        finally:
            chat.rollback()
    assert fallos == []


@pytest.mark.parametrize("sql", (
    "SELECT sum(importe) FROM concesion",
    "SELECT sum(importe_adjudicacion) FROM v_adjudicacion",
    "SELECT ventana FROM l0_documentos",
))
def test_la_prueba_ve_lo_que_el_chat_no_ve(chat, sql):
    # Si EXPLAIN no fallara con una columna o una relación que el chat no tiene, la prueba
    # de arriba no probaría nada.
    with pytest.raises(errors.Error):
        chat.execute(f"EXPLAIN {sql}")
    chat.rollback()


def test_el_predicado_del_adjudicatario_no_distingue_tildes_ni_mayusculas(chat):
    # C3: la regla, tal cual, como consulta del chat sobre v_adjudicacion.
    consulta = ("SELECT adjudicatario_raw FROM v_adjudicacion WHERE "
                + instrucciones.PREDICADO_ADJUDICATARIO.replace("%", "%%")
                .replace("'texto'", "%s"))
    chat.execute(f"EXPLAIN {consulta}", ("telefonica",))
    for texto in ("telefonica", "TELEFÓNICA", "Telefónica de España", "indra"):
        filas = chat.execute(consulta, (texto,)).fetchall()
        assert len(filas) == 1, texto
    # La forma de antes no encuentra «telefonica» sin tilde.
    assert chat.execute("SELECT count(*) FROM v_adjudicacion"
                        " WHERE adjudicatario_raw ILIKE '%telefonica%'").fetchone() == (0,)
    chat.rollback()
