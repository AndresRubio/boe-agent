"""Las vistas de `0027` (unidad P5b, criterios P5b-C3 y P5b-C4 del diseño
`docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`).

La siembra: tres convocatorias de ESTADO (R2 con dos concesiones de 100 y
50, R5 de 30, sin determinar de 1.000), tres de LOCAL (convenio de 20, R7
de 7, R6 de 3) y una lápida de LOCAL de 900 que no cuenta en nada; se
clasifica, y DESPUÉS se siembra una de AUTONOMICA de 5, que queda sin ruta:
fuera de la horquilla y dentro de las compañeras.
"""

from decimal import Decimal

import psycopg
import pytest

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.rutas import clasificar_rutas
from boe_agent.dominio.clasificador_ruta import VERSION
from tests.db.test_rutas import ABIERTA, DIRECTA, GRUPOS, ICO, _g
from tests.db.test_vistas import _sembrar_concesiones, _todo

pytestmark = pytest.mark.db

#: Títulos cuya clase con `regex-v1` está comprobada: R1, R6 y R3.
CONVENIO = "CONVENIO DE COLABORACION CON LA ENTIDAD Y"
ASOCIACION = "SUBVENCION A LA ASOCIACION DE VECINOS SAN ROQUE"
PREMIOS = "CONVOCATORIA DE PREMIOS 2025"

COLUMNAS = (
    "libro", "version", "nivel1", "convocatorias", "euros",
    "convocatorias_concesion_directa", "euros_concesion_directa",
    "convocatorias_r5", "euros_r5", "convocatorias_r6", "euros_r6",
    "convocatorias_concurrencia_competitiva", "euros_concurrencia_competitiva",
    "convocatorias_convenio", "euros_convenio",
    "convocatorias_sin_determinar", "euros_sin_determinar",
)
CERO = Decimal("0")


def _e(euros: str) -> dict:
    return {"importe": Decimal(euros), "ayuda_equivalente": Decimal(euros)}


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


@pytest.fixture
def sembrada(conn):
    _sembrar_concesiones(conn, [
        _g(0, 1, DIRECTA, **_e("100.00")),
        _g(1, 1, DIRECTA, **_e("50.00")),
        _g(2, 2, GRUPOS, **_e("30.00")),
        _g(3, 3, ICO, **_e("1000.00")),
        _g(4, 4, CONVENIO, nivel1="LOCAL", **_e("20.00")),
        _g(5, 5, ABIERTA, nivel1="LOCAL", **_e("7.00")),
        _g(6, 6, ASOCIACION, nivel1="LOCAL", **_e("3.00")),
        _g(7, 7, ABIERTA, nivel1="LOCAL", valid_to="2025-01-20 00:00:00+00", **_e("900.00")),
    ])
    clasificar_rutas(conn)
    _sembrar_concesiones(conn, [_g(8, 8, PREMIOS, nivel1="AUTONOMICA", **_e("5.00"))])
    conn.commit()
    return conn


def _metrica(conn) -> dict[str, dict]:
    return {
        fila[2]: dict(zip(COLUMNAS, fila))
        for fila in _todo(conn, f"SELECT {', '.join(COLUMNAS)} FROM v_metrica_ruta")
    }


class TestLaVersionServida:
    def test_una_fila_por_convocatoria_vigente_y_otra_version_no_clasifica(self, sembrada):
        sembrada.execute(
            "INSERT INTO ruta_convocatoria (id_convocatoria, version, clase, regla, metodo)"
            " VALUES (8, 'regex-prueba', 'convenio', 'R1', 'prueba')"
        )
        filas = _todo(
            sembrada,
            "SELECT id_convocatoria, nivel1, concesiones, euros, clase, regla, version"
            " FROM v_ruta_convocatoria ORDER BY id_convocatoria",
        )
        assert filas == [
            (1, "ESTADO", 2, Decimal("150.00"), "concesion_directa", "R2", VERSION),
            (2, "ESTADO", 1, Decimal("30.00"), "concesion_directa", "R5", VERSION),
            (3, "ESTADO", 1, Decimal("1000.00"), "sin_determinar", "ninguna", VERSION),
            (4, "LOCAL", 1, Decimal("20.00"), "convenio", "R1", VERSION),
            (5, "LOCAL", 1, Decimal("7.00"), "concurrencia_competitiva", "R7", VERSION),
            (6, "LOCAL", 1, Decimal("3.00"), "concesion_directa", "R6", VERSION),
            (8, "AUTONOMICA", 1, Decimal("5.00"), None, None, None),
        ]
        sembrada.rollback()


class TestLaHorquilla:
    def test_estado(self, sembrada):
        assert _metrica(sembrada)["ESTADO"] == {
            "libro": "concesiones", "version": VERSION, "nivel1": "ESTADO",
            "convocatorias": 3, "euros": Decimal("1180.00"),
            "convocatorias_concesion_directa": 2, "euros_concesion_directa": Decimal("180.00"),
            "convocatorias_r5": 1, "euros_r5": Decimal("30.00"),
            "convocatorias_r6": 0, "euros_r6": CERO,
            "convocatorias_concurrencia_competitiva": 0, "euros_concurrencia_competitiva": CERO,
            "convocatorias_convenio": 0, "euros_convenio": CERO,
            "convocatorias_sin_determinar": 1, "euros_sin_determinar": Decimal("1000.00"),
        }

    def test_local(self, sembrada):
        assert _metrica(sembrada)["LOCAL"] == {
            "libro": "concesiones", "version": VERSION, "nivel1": "LOCAL",
            "convocatorias": 3, "euros": Decimal("30.00"),
            "convocatorias_concesion_directa": 1, "euros_concesion_directa": Decimal("3.00"),
            "convocatorias_r5": 0, "euros_r5": CERO,
            "convocatorias_r6": 1, "euros_r6": Decimal("3.00"),
            "convocatorias_concurrencia_competitiva": 1,
            "euros_concurrencia_competitiva": Decimal("7.00"),
            "convocatorias_convenio": 1, "euros_convenio": Decimal("20.00"),
            "convocatorias_sin_determinar": 0, "euros_sin_determinar": CERO,
        }

    def test_la_convocatoria_sin_ruta_no_esta(self, sembrada):
        assert set(_metrica(sembrada)) == {"ESTADO", "LOCAL"}

    def test_las_cuatro_clases_suman_el_total(self, sembrada):
        clases = ("concesion_directa", "concurrencia_competitiva", "convenio", "sin_determinar")
        for fila in _metrica(sembrada).values():
            assert sum(fila[f"convocatorias_{c}"] for c in clases) == fila["convocatorias"]
            assert sum(fila[f"euros_{c}"] for c in clases) == fila["euros"]


class TestLasCompanerasDeLaRuta:
    def _par(self, conn, figura):
        return _todo(
            conn,
            "SELECT numerador, denominador, poblacion FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = %s AND ventana IS NULL",
            (figura,),
        )

    def test_la_convocatoria_sin_ruta_se_cuenta(self, sembrada):
        assert self._par(sembrada, "convocatoria sin ruta clasificada") == [
            (Decimal("1"), Decimal("7"), "convocatorias con concesiones vigentes")
        ]
        assert self._par(sembrada, "dinero de convocatoria sin ruta") == [
            (Decimal("5.00"), Decimal("1215.00"), "euros de ayuda_equivalente vigentes")
        ]

    def test_una_base_vacia_da_cero_sobre_cero(self, conn):
        assert self._par(conn, "convocatoria sin ruta clasificada") == [
            (CERO, CERO, "convocatorias con concesiones vigentes")
        ]
        assert self._par(conn, "dinero de convocatoria sin ruta") == [
            (CERO, CERO, "euros de ayuda_equivalente vigentes")
        ]


class TestNoSonActualizables:
    @pytest.mark.parametrize(
        "vista, columna, valor",
        [("v_ruta_convocatoria", "id_convocatoria", 1), ("v_metrica_ruta", "libro", "x")],
    )
    def test_insert_falla(self, conn, vista, columna, valor):
        with pytest.raises(psycopg.Error):
            conn.execute(f"INSERT INTO {vista} ({columna}) VALUES (%s)", (valor,))
        conn.rollback()
