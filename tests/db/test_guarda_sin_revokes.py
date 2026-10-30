"""`guarda.comprobar` en una base con el hueco de RDS (diseño 2026-10-29-demo-aws-rds §1.3,
§6, §7): `roles_demo.sql` aplicado como siempre y después devuelto a PUBLIC el EXECUTE de
cada función de `pg_catalog` que el fichero le quitó. Eso es lo que queda en RDS, donde el
administrador no es superusuario y esos REVOKE sólo avisan (medido el 2026-10-29).

Primero, que el hueco es de verdad: sin la comprobación, el rol ya no para ningún ataque.
Después, que la comprobación los rechaza todos. Y que su lista cubre todo lo que el fichero
revoca en `pg_catalog`, sin copiar los patrones del fichero: se mide qué perdió PUBLIC."""

import pytest
from psycopg import sql

from boe_agent.db.conexion import conectar
from boe_agent.pregunta import ejecucion, esquema, guarda
from tests.apoyo import ataques_demo as ataques
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol

pytestmark = pytest.mark.db

#: Las funciones de `pg_catalog` que PUBLIC no puede ejecutar, por firma.
SIN_EJECUCION_PUBLICA = """
    SELECT oid::regprocedure::text, proname FROM pg_proc
    WHERE pronamespace = 'pg_catalog'::regnamespace
      AND NOT has_function_privilege('public', oid, 'EXECUTE')
"""

#: Los ataques que se pueden correr enteros como el chat. Fuera queda
#: `schema_to_xml('public', …)`: el chat no tiene USAGE en `public`, y eso lo niega otro
#: permiso que en RDS sí se aplica.
ATAQUES = (
    *(c for c in ataques.VOLCADOS_A_XML if "'public'" not in c),
    ataques.ESCRITURA_EN_EL_WAL,
    *ataques.CANDADOS_DE_AVISO,
    ataques.CAMBIO_DE_AJUSTES,
    *ataques.SQL_EN_UNA_CADENA,
)


@pytest.fixture
def hueco(conexion_migrada, dsn_contenedor):
    """La base de la demo con los roles y el hueco de RDS abierto: el DSN del chat y, por
    firma, lo que `roles_demo.sql` le quitó a PUBLIC en `pg_catalog`."""
    antes = dict(conexion_migrada.execute(SIN_EJECUCION_PUBLICA).fetchall())
    aplicar_roles(conexion_migrada)
    despues = dict(conexion_migrada.execute(SIN_EJECUCION_PUBLICA).fetchall())
    revocadas = {firma: nombre for firma, nombre in despues.items() if firma not in antes}
    for firma in revocadas:
        # La firma sale del catálogo, no de fuera: componerla tal cual es seguro.
        conexion_migrada.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION {} TO PUBLIC").format(sql.SQL(firma)))
    conexion_migrada.commit()
    nombre = conexion_migrada.info.dbname
    return {"chat": dsn_de_rol(dsn_contenedor, nombre, esquema.ROL_CHAT),
            "revocadas": revocadas}


def _como_el_chat(dsn: str, consulta: str) -> None:
    conn = conectar(dsn)
    try:
        ejecucion.ejecutar(conn, consulta)
    finally:
        conn.close()


def test_el_hueco_es_el_medido_en_rds(hueco):
    # 40 firmas bajo 29 nombres, en PostgreSQL 16 (diseño §1.3).
    assert len(hueco["revocadas"]) == 40
    assert len(set(hueco["revocadas"].values())) == 29


def test_la_comprobacion_veta_todo_lo_que_el_fichero_revoca(hueco):
    revocadas = set(hueco["revocadas"].values())
    vetadas = set(guarda.FUNCIONES_VETADAS)
    assert revocadas <= vetadas
    assert vetadas - revocadas == {"ts_stat", "ts_rewrite"}


@pytest.mark.parametrize("consulta", ATAQUES)
def test_sin_la_comprobacion_el_rol_ya_no_lo_para(hueco, consulta):
    # Puede fallar por otra cosa (un SQL de prueba sin sentido para ts_rewrite), pero no
    # por el permiso que el fichero quitaba: ese es el hueco.
    try:
        _como_el_chat(hueco["chat"], consulta)
    except ejecucion.ErrorDeConsulta as exc:
        assert "permission denied for function" not in exc.mensaje


@pytest.mark.parametrize("consulta", (*ATAQUES, *(s % 12345 for s in ataques.SENALES)))
def test_con_la_comprobacion_no_llega_a_la_base(consulta):
    with pytest.raises(guarda.Rechazo):
        guarda.comprobar(consulta)
