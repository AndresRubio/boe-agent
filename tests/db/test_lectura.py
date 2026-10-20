"""`db.lectura`: el conductor de sólo lectura que comparten
`comandos/cobertura.py`, `comandos/retrasos.py` (revisión de P2),
`comandos/buscar.py` (P3, primero en pasarle parámetros) y
`comandos/ficha.py` (F1, primero en pedir varias consultas en una sola
instantánea vía `leer_varias`).

Lo que se fija es lo que los `_main` necesitan de él y no pueden ver desde
fuera: que comprueba el esquema ANTES de consultar, que no deja la
transacción abierta, y que no cierra la conexión -- cerrarla es del
llamante, que la abrió. `leer_varias` añade una instantánea compartida
entre varias consultas: criterio F1-C8 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.2, §5).
"""

import psycopg
import pytest
from psycopg.pq import TransactionStatus

from boe_agent.db.lectura import leer, leer_varias
from boe_agent.db.migraciones import EsquemaIncompleto

pytestmark = pytest.mark.db


def test_devuelve_las_filas_y_deja_la_conexion_abierta_y_sin_transaccion(conexion_bd):
    filas = leer(
        conexion_bd,
        tablas=("pg_class",),
        consulta="SELECT n FROM generate_series(1, 3) AS n ORDER BY n",
    )
    assert filas == [(1,), (2,), (3,)]
    assert not conexion_bd.closed
    assert conexion_bd.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_pasa_los_parametros_a_la_consulta_sin_interpolarlos(conexion_bd):
    # `comandos/buscar.py` (P3) le pasa el texto del usuario: tiene que ir
    # como parámetro de `execute`, nunca pegado en el SQL. Una comilla
    # simple en el valor rompería una consulta interpolada.
    filas = leer(
        conexion_bd,
        tablas=("pg_class",),
        consulta="SELECT %s::text, %s::int + 1",
        parametros=("D'ONOFRIO", 41),
    )
    assert filas == [("D'ONOFRIO", 42)]
    assert conexion_bd.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_un_esquema_a_medias_lanza_antes_de_consultar(conexion_bd):
    with pytest.raises(EsquemaIncompleto, match="v_que_no_existe"):
        leer(
            conexion_bd,
            tablas=("v_que_no_existe",),
            # Si se consultara, esto lanzaría `UndefinedTable` y no
            # `EsquemaIncompleto`: el orden es lo que se prueba.
            consulta="SELECT * FROM v_que_no_existe",
        )
    assert not conexion_bd.closed


def test_no_importa_comandos():
    from pathlib import Path

    import boe_agent.db.lectura as lectura

    codigo = Path(lectura.__file__).read_text(encoding="utf-8")
    assert "comandos" not in "".join(
        linea for linea in codigo.splitlines() if linea.startswith(("import", "from"))
    )


@pytest.fixture
def conn(conexion_migrada):
    return conexion_migrada


class TestUnaSolaInstantanea:
    def test_lee_en_repeatable_read_y_solo_lectura(self, conn):
        filas = leer_varias(
            conn,
            tablas=("concesion",),
            consultas={
                "aislamiento": ("SHOW transaction_isolation", None),
                "solo_lectura": ("SHOW transaction_read_only", None),
            },
        )
        assert filas == {"aislamiento": [("repeatable read",)], "solo_lectura": [("on",)]}

    def test_deja_la_conexion_sin_transaccion(self, conn):
        leer_varias(conn, tablas=("concesion",), consultas={"uno": ("SELECT 1", None)})
        assert conn.info.transaction_status == TransactionStatus.IDLE

    def test_deshace_tambien_cuando_lanza(self, conn):
        with pytest.raises(psycopg.errors.UndefinedColumn):
            leer_varias(
                conn, tablas=("concesion",), consultas={"mal": ("SELECT no_existe FROM concesion", None)}
            )
        assert conn.info.transaction_status == TransactionStatus.IDLE

    def test_una_escritura_confirmada_entre_dos_consultas_no_se_ve(self, conn, conexion_bd):
        conn.execute("CREATE TABLE prueba_instantanea (x int)")
        conn.commit()
        otra = psycopg.connect(
            conexion_bd.info.dsn, password=conexion_bd.info.password, autocommit=True
        )

        class ConsultasQueEscribenEnMedio(dict):
            """Al pedir la segunda consulta, otra conexión ya ha confirmado una fila."""

            def items(self):
                primera, segunda = list(super().items())
                yield primera
                otra.execute("INSERT INTO prueba_instantanea VALUES (1)")
                yield segunda

        try:
            resultado = leer_varias(
                conn,
                tablas=("prueba_instantanea",),
                consultas=ConsultasQueEscribenEnMedio(
                    antes=("SELECT count(*) FROM prueba_instantanea", None),
                    despues=("SELECT count(*) FROM prueba_instantanea", None),
                ),
            )
            assert resultado == {"antes": [(0,)], "despues": [(0,)]}
            # Y fuera de la lectura la fila sí está: la escritura ocurrió.
            assert conn.execute("SELECT count(*) FROM prueba_instantanea").fetchone() == (1,)
            conn.rollback()
        finally:
            otra.close()


class TestLoQueRechaza:
    def test_rechaza_autocommit(self, conn):
        conn.autocommit = True
        try:
            with pytest.raises(ValueError, match="autocommit"):
                leer_varias(conn, tablas=("concesion",), consultas={"uno": ("SELECT 1", None)})
        finally:
            conn.autocommit = False

    def test_rechaza_una_transaccion_abierta(self, conn):
        conn.execute("SELECT 1")
        with pytest.raises(ValueError, match="sin transacción abierta"):
            leer_varias(conn, tablas=("concesion",), consultas={"uno": ("SELECT 1", None)})
        conn.rollback()

    def test_esquema_incompleto_sin_envolver_y_sin_transaccion(self, conn):
        with pytest.raises(EsquemaIncompleto):
            leer_varias(conn, tablas=("no_existe",), consultas={"uno": ("SELECT 1", None)})
        assert conn.info.transaction_status == TransactionStatus.IDLE


class TestNombrarAusentes:
    def test_cada_funcion_con_su_migracion_en_el_orden_recibido(self):
        from boe_agent.db.lectura import nombrar_ausentes

        assert nombrar_ausentes([("buscar_adjudicatarios(text)",), ("buscar_entidades(text)",)]) == (
            "buscar_adjudicatarios(text) (migración 0024),"
            " buscar_entidades(text) (migración 0018)"
        )

    def test_cada_funcion_exigida_tiene_su_migracion(self):
        from boe_agent.db.lectura import MIGRACION_DE_FUNCION

        assert MIGRACION_DE_FUNCION == {
            "buscar_entidades(text)": "0018",
            "buscar_convocantes(text)": "0018",
            "buscar_organos(text)": "0018",
            "buscar_convocatorias(text)": "0018",
            "buscar_adjudicatarios(text)": "0024",
            "clave_adjudicatario(text,text)": "0029",
        }

    def test_toda_funcion_exigida_por_buscar_o_ficha_tiene_migracion(self):
        # `MIGRACION_DE_FUNCION[fila[0]]` en `nombrar_ausentes` lanzaría
        # `KeyError` para cualquier función exigida que faltara en el
        # diccionario: una lista de `FUNCIONES_EXIGIDAS` que crece sin
        # tocar `MIGRACION_DE_FUNCION` rompería el mensaje de esquema
        # incompleto en vez de nombrarlo.
        import boe_agent.comandos.buscar
        import boe_agent.db.ficha
        from boe_agent.db.lectura import MIGRACION_DE_FUNCION

        exigidas = set(boe_agent.comandos.buscar.FUNCIONES_EXIGIDAS) | set(
            boe_agent.db.ficha.FUNCIONES_EXIGIDAS
        )
        assert exigidas <= set(MIGRACION_DE_FUNCION)


def test_exigir_funciones_nombra_la_de_0029(conexion_bd, tmp_path):
    """Una base en `0028` tiene `v_adjudicacion` y `contrato` pero no la función
    de `0029`, y la falta se nombra con su migración. Lo fijaba la ficha sobre
    esa base hasta A2b+A3b, cuando las relaciones de `0039` pasaron a nombrarse
    antes (diseño DAb-5)."""
    import shutil

    from boe_agent.db.lectura import FUNCION_DE_0029, exigir_funciones
    from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

    hasta_0028 = tmp_path / "migraciones"
    hasta_0028.mkdir()
    for fichero in DIRECTORIO_POR_DEFECTO.glob("*.sql"):
        if fichero.name[:4] < "0029":
            shutil.copy(fichero, hasta_0028 / fichero.name)
    aplicar(conexion_bd, hasta_0028)
    conexion_bd.commit()

    with pytest.raises(EsquemaIncompleto) as error:
        exigir_funciones(
            conexion_bd, tablas=("v_adjudicacion", "contrato"), firmas=(FUNCION_DE_0029,))
    assert "clave_adjudicatario(text,text) (migración 0029)" in str(error.value)
    assert conexion_bd.execute(
        "SELECT to_regprocedure('clave_adjudicatario(text,text)') IS NULL"
    ).fetchone() == (True,)
