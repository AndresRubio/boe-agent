"""Tests de esquema de las tres vistas de servicio (`migraciones/0014_vistas.sql`):
conjuntos cerrados de columnas, con el mismo patrón que
`tests/db/test_convocantes_esquema.py` y `tests/db/test_organos_esquema.py`
-- donde el criterio es "la columna no está", el test lee
`information_schema.columns` y compara el conjunto entero, no busca una
palabra.

`importe` en `v_concesion_rollup` y `porcentaje` en `v_cobertura` se
comprueban además por separado del conjunto cerrado, para que el mensaje de
fallo nombre la regla ("no lleva importe") y no una diferencia de tuplas.
"""

import re
from decimal import Decimal

import psycopg
import pytest

from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.apoyo.migracion_texto import (
    cuerpo_de_columna_generada,
    cuerpo_de_vista,
    ultima_que_define_vista,
)


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0014)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _columnas(conn, vista: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = %s",
            (vista,),
        )
        return {fila[0] for fila in cur.fetchall()}


#: Diseño §3.1: toda columna de dominio de `concesion` salvo `importe`, más
#: `convocante_id` -- DS8-6.
COLUMNAS_ROLLUP = {
    "id",
    "cod_concesion",
    "fecha_concesion",
    "fecha_alta",
    "nif_beneficiario",
    "beneficiario_raw",
    "id_persona",
    "ayuda_equivalente",
    "ayuda_supera_importe",
    "instrumento",
    "instrumento_raw",
    "id_convocatoria",
    "numero_convocatoria",
    "convocatoria",
    "descripcion_cooficial",
    "nivel1",
    "nivel2",
    "nivel3",
    "codigo_invente",
    "convocante_id",
    "tiene_proyecto",
    "url_br",
}

#: Diseño §3.2, más las cuatro del procedimiento (`0026`, S6b) y las cinco
#: del lote (`0029`, S9c: el dinero de un lote compartido cuenta una vez).
COLUMNAS_ADJUDICACION = {
    "documento_id",
    "lote",
    "adjudicatario_raw",
    "nif_adjudicatario",
    "adjudicatario_sin_clave",
    "importe_adjudicacion",
    "nif_organo",
    "organo_raw",
    "nuts_organo",
    "departamento_codigo",
    "departamento_raw",
    "dominio_politica",
    "procedimiento_codigo",
    "procedimiento_raw",
    "tipo_contrato_codigo",
    "tipo_contrato_raw",
    "adjudicatarios_del_lote",
    "importe_lote",
    "representa_al_lote",
    "lote_sin_clave",
    "importe_propio",
}

#: Diseño P2 §3.2 (`0017`), en el orden de la vista.
COLUMNAS_RETRASO = [
    "mes",
    "concesiones",
    "retraso_min",
    "retraso_p50",
    "retraso_p90",
    "retraso_max",
    "ventanas_barridas",
    "dias_del_mes",
    "horizonte_dias",
    "p90_censurado",
]

#: Revisión de P2 (`0017`): el agregado de ventanas de `v_retraso_publicacion`
#: partido en su propia vista, en su orden.
COLUMNAS_VENTANAS = [
    "mes",
    "ventanas_barridas",
    "dias_del_mes",
    "horizonte_dias",
]

#: Diseño §3.3.
COLUMNAS_COBERTURA = {
    "libro",
    "figura",
    "ventana",
    "numerador",
    "denominador",
    "poblacion",
}


@pytest.mark.db
class TestVConcesionRollupColumnas:
    def test_el_conjunto_de_columnas_es_exactamente_el_del_diseno(self, conn):
        assert _columnas(conn, "v_concesion_rollup") == COLUMNAS_ROLLUP

    def test_no_lleva_importe(self, conn):
        # C1, separado del conjunto cerrado: el mensaje de este test tiene
        # que nombrar la regla ("importe no puede estar"), no una diferencia
        # de tuplas que alguien tendría que interpretar.
        assert "importe" not in _columnas(conn, "v_concesion_rollup")

    def test_seleccionar_importe_revienta(self, conn):
        with pytest.raises(psycopg.errors.UndefinedColumn):
            with conn.cursor() as cur:
                cur.execute("SELECT importe FROM v_concesion_rollup")
        conn.rollback()


@pytest.mark.db
class TestVAdjudicacionColumnas:
    def test_el_conjunto_de_columnas_es_exactamente_el_del_diseno(self, conn):
        assert _columnas(conn, "v_adjudicacion") == COLUMNAS_ADJUDICACION

    def test_lleva_adjudicatario_sin_clave(self, conn):
        assert "adjudicatario_sin_clave" in _columnas(conn, "v_adjudicacion")


@pytest.mark.db
class TestVRetrasoPublicacionColumnas:
    def test_las_columnas_son_las_del_diseno_y_en_su_orden(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'v_retraso_publicacion'"
                " ORDER BY ordinal_position"
            )
            assert [f[0] for f in cur.fetchall()] == COLUMNAS_RETRASO

    def test_no_lleva_porcentaje(self, conn):
        assert not any("porcentaje" in c for c in _columnas(conn, "v_retraso_publicacion"))


@pytest.mark.db
class TestVVentanasBarridasColumnas:
    def test_las_columnas_son_las_de_la_revision_y_en_su_orden(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'v_ventanas_barridas'"
                " ORDER BY ordinal_position"
            )
            assert [f[0] for f in cur.fetchall()] == COLUMNAS_VENTANAS

    def test_no_lleva_porcentaje(self, conn):
        assert not any("porcentaje" in c for c in _columnas(conn, "v_ventanas_barridas"))


@pytest.mark.db
class TestVCoberturaColumnas:
    def test_el_conjunto_de_columnas_es_exactamente_el_del_diseno(self, conn):
        assert _columnas(conn, "v_cobertura") == COLUMNAS_COBERTURA

    def test_no_lleva_porcentaje(self, conn):
        # DS8-4, C5: separado del conjunto cerrado por la misma razón que
        # `test_no_lleva_importe` -- el nombre de la regla en el fallo.
        assert "porcentaje" not in _columnas(conn, "v_cobertura")

    def test_ventana_es_text(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT data_type FROM information_schema.columns"
                " WHERE table_name = 'v_cobertura' AND column_name = 'ventana'"
            )
            (tipo,) = cur.fetchone()
        assert tipo == "text"

    def test_numerador_y_denominador_son_numeric(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name, data_type FROM information_schema.columns"
                " WHERE table_name = 'v_cobertura'"
                "   AND column_name IN ('numerador', 'denominador')"
            )
            tipos = dict(cur.fetchall())
        assert tipos == {"numerador": "numeric", "denominador": "numeric"}


#: Las tres columnas del triple crudo, en el orden en que la clave las
#: concatena. Sirven para reescribir la expresión GENERADA de
#: `convocante_grafia.clave_grafia` sobre las columnas de `concesion`, que
#: es literalmente lo que el join del rollup afirma: que el triple de una
#: concesión, codificado igual, ES la clave de su grafía.
_NIVELES = (("nivel1_raw", "c.nivel1"), ("nivel2_raw", "c.nivel2"),
            ("nivel3_raw", "c.nivel3"))


def _expresion_del_join_del_rollup() -> str:
    """El lado izquierdo del `ON ... = g.clave_grafia` de
    `v_concesion_rollup`, leído del `.sql`.

    Se lee el texto en vez de escribirlo aquí por el motivo de
    `tests/apoyo/migracion_texto.py`: una tercera copia de la codificación
    se comporta igual que las otras dos hasta el día en que diverge."""
    camino = ultima_que_define_vista("v_concesion_rollup")
    cuerpo = cuerpo_de_vista(camino.read_text(encoding="utf-8"), "v_concesion_rollup")
    coincidencia = re.search(r"\bON\s+(.*?)=\s*g\.clave_grafia", cuerpo, re.DOTALL)
    assert coincidencia is not None, (
        "el join de `v_concesion_rollup` a `convocante_grafia` ya no es una "
        "igualdad contra `g.clave_grafia`: esta atadura compara la "
        "codificación de la vista contra la de la columna generada de "
        "`0012`, y sin esa igualdad no hay nada que comparar"
    )
    return coincidencia.group(1).strip()


def _expresion_de_la_clave_generada() -> str:
    """La expresión de `convocante_grafia.clave_grafia` (`0012`),
    reescrita sobre las columnas de `concesion`."""
    sql = (DIRECTORIO_POR_DEFECTO / "0012_convocantes.sql").read_text(encoding="utf-8")
    expresion = cuerpo_de_columna_generada(sql, "clave_grafia")
    for crudo, columna in _NIVELES:
        expresion = re.sub(rf"\b{crudo}\b", columna, expresion)
    return expresion.strip()


def _sembrar_dos_concesiones(conn) -> None:
    """Una fila con los tres niveles y otra con `nivel3` NULO -- los dos
    casos que la codificación tiene que tratar distinto (`E'\\x1E'` marca
    el nivel que la fuente no publicó). 251 de 41.170 filas de enero
    traen `nivel3` NULO (`0012`); aquí una sola, sintética."""
    base = {
        "fecha_concesion": "2025-01-15",
        "fecha_alta": "2025-01-16",
        "nif_beneficiario": "Q2866001G",
        "beneficiario_raw": "ENTIDAD BENEFICIARIA",
        "id_persona": 5_543_201,
        "importe": Decimal("100.00"),
        "ayuda_equivalente": Decimal("100.00"),
        "ayuda_supera_importe": False,
        "instrumento": 1,
        "instrumento_raw": "SUBVENCION",
        "id_convocatoria": 1,
        "numero_convocatoria": "NC1",
        "convocatoria": "CONVOCATORIA",
        "descripcion_cooficial": None,
        "nivel1": "ESTADO",
        "nivel2": "MINISTERIO DE X",
        "codigo_invente": None,
        "url_br": None,
        "tiene_proyecto": False,
        "source_url": "https://fixture/vistas-esquema",
        "parser_version": "test-vistas-esquema",
    }
    filas = []
    for indice, nivel3 in enumerate(["DIRECCION GENERAL DE Y", None]):
        fila = dict(base)
        fila.update(
            {
                "id": 960_000 + indice,
                "cod_concesion": f"V{960_000 + indice}",
                "nivel3": nivel3,
                "content_hash": f"{960_000 + indice:064x}",
                "fila_hash": f"{960_000 + indice:064x}",
            }
        )
        filas.append(fila)
    columnas = list(filas[0].keys())
    marcadores = ", ".join(f"%({c})s" for c in columnas)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(columnas)}) VALUES ({marcadores})",
            filas,
        )


@pytest.mark.db
class TestLaClaveDelJoinEsLaDeLaColumnaGenerada:
    """El join del rollup dejó de ser tres `IS NOT DISTINCT FROM` sobre
    `nivel1/2/3` y pasó a ser UNA igualdad contra `clave_grafia`, el
    índice UNIQUE `convocante_grafia_por_triple`. Las dos formas sólo
    significan lo mismo mientras la codificación de la vista sea byte a
    byte la de la columna generada de `0012`: un separador distinto, o un
    `coalesce` olvidado, y el join deja de encontrar pareja **en
    silencio**, justo sobre las filas con un nivel NULO."""

    def test_las_dos_expresiones_dan_lo_mismo_sobre_las_dos_formas(self, conn):
        _sembrar_dos_concesiones(conn)
        consulta = (
            f"SELECT bool_and(({_expresion_del_join_del_rollup()})"
            f" IS NOT DISTINCT FROM ({_expresion_de_la_clave_generada()})),"
            f" count(*) FROM concesion AS c"
        )
        with conn.cursor() as cur:
            cur.execute(consulta)
            coinciden, cuantas = cur.fetchone()
        assert (coinciden, cuantas) == (True, 2)

    def test_las_dos_formas_encuentran_su_convocante(self, conn):
        _sembrar_dos_concesiones(conn)
        proyectar_convocantes(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM v_concesion_rollup"
                " WHERE convocante_id IS NULL"
            )
            (huerfanas,) = cur.fetchone()
            cur.execute("SELECT count(*) FROM v_concesion_rollup")
            (todas,) = cur.fetchone()
        assert (huerfanas, todas) == (0, 2)


@pytest.mark.db
class TestLasTresSonVistasPlanas:
    """Ninguna es materializada -- C11: una vista materializada no puede
    reflejar una escritura de la misma transacción, que es justo lo que
    Task 2 comprueba con comportamiento."""

    @pytest.mark.parametrize(
        "vista",
        ["v_concesion_rollup", "v_adjudicacion", "v_cobertura", "v_retraso_publicacion",
         "v_ventanas_barridas"],
    )
    def test_aparece_en_information_schema_views(self, conn, vista):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM information_schema.views"
                " WHERE table_name = %s",
                (vista,),
            )
            (n,) = cur.fetchone()
        assert n == 1

    @pytest.mark.parametrize(
        "vista",
        ["v_concesion_rollup", "v_adjudicacion", "v_cobertura", "v_retraso_publicacion",
         "v_ventanas_barridas"],
    )
    def test_no_aparece_en_pg_matviews(self, conn, vista):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM pg_matviews WHERE matviewname = %s", (vista,)
            )
            (n,) = cur.fetchone()
        assert n == 0


@pytest.mark.db
class TestNingunaEsActualizable:
    """Ninguna de las tres es una tabla, y un INSERT contra ella tiene que
    fallar -- para que nadie la confunda con una y le escriba encima."""

    @pytest.mark.parametrize(
        "vista, columnas",
        [
            ("v_concesion_rollup", "id"),
            ("v_adjudicacion", "documento_id"),
            ("v_cobertura", "libro"),
            ("v_retraso_publicacion", "mes"),
            ("v_ventanas_barridas", "mes"),
        ],
    )
    def test_insert_falla(self, conn, vista, columnas):
        with pytest.raises(psycopg.Error):
            with conn.cursor() as cur:
                cur.execute(f"INSERT INTO {vista} ({columnas}) VALUES ('x')")
        conn.rollback()
