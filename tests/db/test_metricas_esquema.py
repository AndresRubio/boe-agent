"""Tests de esquema de las nueve vistas de métrica
(`migraciones/0019_metricas.sql`, `0026_procedimiento.sql` y
`0027_ruta_convocatoria.sql`, criterio
P7-C4 del diseño `2026-09-23-unidad-p7-metricas-design.md` §2.1 punto 1).

La enumeración sale de `information_schema.views` con el prefijo
`v_metrica_`, NO de una lista escrita aquí: una décima vista que se olvide
de `libro` tiene que poner esto rojo sin que nadie la añada a ninguna
lista. La lista `COLUMNAS` fija además el conjunto cerrado y su orden, y
la comparación de nombres la hace saltar si aparece una vista que no está.

Para que "cada `libro` servido tiene compañeras" no pase en vacío, la
fixture siembra una fila en cada libro y clasifica su ruta, de modo que las
nueve vistas devuelvan al menos una fila -- y un test lo comprueba.
"""

from decimal import Decimal

import psycopg
import pytest

from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.organos import proyectar_organos
from boe_agent.db.rutas import clasificar_rutas
from tests.db.test_vistas import (
    _sembrar_concesiones,
    _sembrar_contratos,
    _sembrar_entidad,
    _todo,
)

pytestmark = pytest.mark.db

#: Diseño §2, columnas en orden, `libro` primero.
COLUMNAS = {
    "v_metrica_concentracion_convocante": [
        "libro", "convocante_id", "concesiones", "beneficiarios", "euros",
        "euros_top1", "euros_top3", "hhi",
    ],
    "v_metrica_dependencia_beneficiario": [
        "libro", "clave", "concesiones", "convocantes", "euros",
        "euros_convocante_principal", "convocante_principal",
    ],
    "v_metrica_pares_repetidos": [
        "libro", "convocante_id", "clave", "concesiones", "meses_distintos", "euros",
    ],
    "v_metrica_composicion": ["libro", "eje", "valor", "filas", "euros"],
    "v_metrica_fin_de_mes": [
        "libro", "mes", "concesiones", "euros", "euros_ultimo_dia",
        "euros_ultimos_3_dias",
    ],
    # `euros_compartidos` (`0029`, S9c), al final: el dinero de los lotes
    # con varios adjudicatarios, una vez por lote.
    "v_metrica_concentracion_organo": [
        "libro", "nif_organo", "contratos", "adjudicatarios", "euros",
        "euros_sin_clave", "euros_top1", "hhi", "euros_compartidos",
    ],
    "v_metrica_solapamiento": [
        "libro", "nif", "contratos", "euros_contratos", "concesiones",
        "euros_concesiones", "euros_compartidos",
    ],
    "v_metrica_procedimiento": [
        "libro", "procedimiento_codigo", "procedimientos_raw", "anuncios", "lotes",
        "euros", "euros_sin_clave",
    ],
    "v_metrica_ruta": [
        "libro", "version", "nivel1", "convocatorias", "euros",
        "convocatorias_concesion_directa", "euros_concesion_directa",
        "convocatorias_r5", "euros_r5", "convocatorias_r6", "euros_r6",
        "convocatorias_concurrencia_competitiva", "euros_concurrencia_competitiva",
        "convocatorias_convenio", "euros_convenio",
        "convocatorias_sin_determinar", "euros_sin_determinar",
    ],
}

#: Formas de nombrar un porcentaje que ninguna columna puede llevar.
PALABRAS_DE_PORCENTAJE = ("%", "porcentaje", "cuota", "share", "pct", "ratio")


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


@pytest.fixture
def sembrada(conn):
    """Un NIF en los dos libros: basta para que las nueve vistas sirvan.
    `clasificar_rutas` da ruta al título por defecto de la siembra
    (`CONVOCATORIA`, R7), para que `v_metrica_ruta` sirva una fila."""
    _sembrar_entidad(conn, "A08435356", "EMPRESA EN LOS DOS LIBROS", "empresa")
    _sembrar_concesiones(conn, [{"nif_beneficiario": "A08435356"}])
    _sembrar_contratos(conn, [{"nif_adjudicatario": "A08435356"}])
    proyectar_convocantes(conn)
    proyectar_organos(conn)
    clasificar_rutas(conn)
    conn.commit()
    return conn


def _vistas(conn) -> list[str]:
    """Las `v_metrica_*` del esquema. Nunca vacía: un bucle sobre ninguna
    vista pasaría sin mirar nada."""
    vistas = [
        v
        for (v,) in _todo(
            conn,
            "SELECT table_name FROM information_schema.views"
            " WHERE table_name LIKE 'v\\_metrica\\_%%' ORDER BY table_name",
        )
    ]
    assert vistas, "no hay ninguna vista v_metrica_* en el esquema"
    return vistas


def _columnas(conn, vista: str) -> list[tuple[str, str]]:
    return _todo(
        conn,
        "SELECT column_name, data_type FROM information_schema.columns"
        " WHERE table_name = %s ORDER BY ordinal_position",
        (vista,),
    )


class TestLaEnumeracion:
    def test_son_exactamente_las_del_diseno(self, conn):
        assert _vistas(conn) == sorted(COLUMNAS)

    def test_cada_una_tiene_libro_primero_y_de_texto(self, conn):
        for vista in _vistas(conn):
            primera = _columnas(conn, vista)[0]
            assert primera == ("libro", "text"), f"{vista}: {primera}"

    def test_columnas_en_el_orden_del_diseno(self, conn):
        for vista in _vistas(conn):
            assert [c for c, _ in _columnas(conn, vista)] == COLUMNAS[vista], vista

    def test_ninguna_columna_se_llama_como_un_porcentaje(self, conn):
        for vista in _vistas(conn):
            for columna, _ in _columnas(conn, vista):
                assert not any(p in columna for p in PALABRAS_DE_PORCENTAJE), (
                    f"{vista}.{columna}"
                )

    def test_hhi_es_numeric(self, conn):
        for vista in ("v_metrica_concentracion_convocante", "v_metrica_concentracion_organo"):
            assert dict(_columnas(conn, vista))["hhi"] == "numeric"


class TestCadaLibroTieneCompaneras:
    def test_todas_sirven_filas_en_la_siembra(self, sembrada):
        for vista in _vistas(sembrada):
            assert _todo(sembrada, f"SELECT count(*) FROM {vista}")[0][0] > 0, vista

    def test_cada_libro_servido_esta_en_v_cobertura(self, sembrada):
        companeras = {
            libro
            for (libro,) in _todo(
                sembrada, "SELECT DISTINCT libro FROM v_cobertura WHERE ventana IS NULL"
            )
        }
        for vista in _vistas(sembrada):
            servidos = {l for (l,) in _todo(sembrada, f"SELECT DISTINCT libro FROM {vista}")}
            assert servidos, vista
            assert servidos <= companeras, f"{vista}: {servidos - companeras}"

    def test_el_solapamiento_se_sirve_bajo_contratos(self, sembrada):
        assert _todo(sembrada, "SELECT libro, euros_concesiones FROM v_metrica_solapamiento") == [
            ("contratos", Decimal("100.00"))
        ]


class TestSonVistasPlanas:
    def test_ninguna_es_materializada(self, conn):
        assert _todo(
            conn, "SELECT count(*) FROM pg_matviews WHERE matviewname LIKE 'v\\_metrica\\_%%'"
        ) == [(0,)]

    @pytest.mark.parametrize("vista", sorted(COLUMNAS))
    def test_insert_falla(self, conn, vista):
        assert vista in _vistas(conn)
        with pytest.raises(psycopg.Error):
            with conn.cursor() as cur:
                cur.execute(f"INSERT INTO {vista} (libro) VALUES ('x')")
        conn.rollback()
