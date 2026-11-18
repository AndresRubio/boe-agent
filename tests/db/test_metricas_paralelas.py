"""Las siete métricas de concesiones con el predicado de dos brazos
(`migraciones/0041_metricas_paralelas.sql`).

`0041` reescribe el predicado del periodo en las siete vistas que leen
`v_concesion_rollup` (la forma de `0033` (c) en dos brazos, cada uno como
subconsulta escalar) y une `ruta_convocatoria` directamente en
`v_metrica_ruta` (pendientes R-7). Aquí se fija lo que promete su cabecera:

- cada una de las siete da las mismas filas antes y después de `0041`, sin
  periodo, con un mes, con un mes sin datos y con un solo ajuste puesto
  (la siembra `dos_meses` de `tests/db/test_periodo.py`, la misma de
  `tests/db/test_periodo_rapido.py`);
- el texto del esquema que lee el chat es el mismo antes y después, y su
  huella sigue siendo `instrucciones.HUELLA`;
- el plan de `v_metrica_concentracion_convocante` sin periodo ya no estima la
  lectura de `concesion` en una fracción mínima de la tabla, que es lo que
  hacía elegir siempre el Index Scan en serie (el `/metricas` de 51 s sobre
  2025 y enero-octubre de 2026, medido el 2026-10-28 en el diseño de la
  unidad).
"""

from __future__ import annotations

import shutil
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest
from psycopg import sql

from boe_agent.db.conexion import conectar
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.pregunta import esquema, instrucciones
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol
from tests.db.test_metricas import _g
from tests.db.test_periodo import sembrar_dos_meses
from tests.db.test_periodo_rapido import PERIODOS, _nodos_de_la_lectura
from tests.db.test_vistas import _sembrar_concesiones

pytestmark = pytest.mark.db

MIGRACION = "0041_metricas_paralelas.sql"

#: Las siete que reescribe `0041`: las que leen `v_concesion_rollup`. Las
#: cinco que sólo leen contratos se quedan como las dejó `0037`.
METRICAS_DE_0041 = (
    "v_metrica_concentracion_convocante",
    "v_metrica_dependencia_beneficiario",
    "v_metrica_pares_repetidos",
    "v_metrica_composicion",
    "v_metrica_fin_de_mes",
    "v_metrica_solapamiento",
    "v_metrica_ruta",
)


def _antes_de_0041(conn, tmp_path: Path) -> Path:
    """`conn` (vacía) con todas las migraciones anteriores a `0041`; devuelve
    el directorio, al que `_aplicar_0041` añade la nueva."""
    anteriores = tmp_path / "migraciones"
    anteriores.mkdir()
    for fichero in sorted(DIRECTORIO_POR_DEFECTO.glob("*.sql")):
        if fichero.name < MIGRACION[:4]:
            shutil.copy(fichero, anteriores / fichero.name)
    aplicar(conn, anteriores)
    conn.commit()
    return anteriores


def _aplicar_0041(conn, anteriores: Path) -> None:
    shutil.copy(DIRECTORIO_POR_DEFECTO / MIGRACION, anteriores)
    assert aplicar(conn, anteriores) == [MIGRACION.removesuffix(".sql")]
    conn.commit()


def _leer(conn, vista: str, desde: str | None, hasta: str | None) -> Counter:
    """Las filas de `vista` en una transacción propia, con los ajustes que no
    son `None` puestos como los pone el lector (`SET LOCAL`), y deshecha."""
    try:
        for ajuste, valor in (("boe.periodo_desde", desde), ("boe.periodo_hasta", hasta)):
            if valor is not None:
                conn.execute(sql.SQL("SET LOCAL {} = {}").format(sql.SQL(ajuste), sql.Literal(valor)))
        return Counter(conn.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(vista))).fetchall())
    finally:
        conn.rollback()


def _todas(conn) -> dict[tuple[str, str], Counter]:
    return {
        (vista, nombre): _leer(conn, vista, desde, hasta)
        for vista in METRICAS_DE_0041
        for nombre, (desde, hasta) in PERIODOS.items()
    }


def test_las_siete_dan_las_mismas_filas_antes_y_despues(conexion_bd, tmp_path):
    anteriores = _antes_de_0041(conexion_bd, tmp_path)
    sembrar_dos_meses(conexion_bd)
    antes = _todas(conexion_bd)
    # Que la comparación mire algo: cada vista tiene filas sin periodo, y el
    # periodo la cambia (ninguna da lo mismo en los seis).
    vacias = [v for v in METRICAS_DE_0041 if not antes[(v, "sin periodo")]]
    assert not vacias, f"vistas sin filas en la siembra: {vacias}"
    ciegas = [v for v in METRICAS_DE_0041 if len({frozenset(antes[(v, n)].items()) for n in PERIODOS}) == 1]
    assert not ciegas, f"vistas que dan lo mismo con cualquier periodo: {ciegas}"

    _aplicar_0041(conexion_bd, anteriores)
    despues = _todas(conexion_bd)

    infractores = [
        f"{vista}, {nombre}: sobran {dict(despues[(vista, nombre)] - antes[(vista, nombre)])},"
        f" faltan {dict(antes[(vista, nombre)] - despues[(vista, nombre)])}"
        for vista, nombre in antes
        if despues[(vista, nombre)] != antes[(vista, nombre)]
    ]
    assert not infractores, "filas que cambian con `0041`:\n  " + "\n  ".join(infractores)


def test_el_texto_del_esquema_del_chat_no_cambia(conexion_bd, dsn_contenedor, tmp_path):
    # `0041` no cambia ninguna columna ni crea ninguna relación: el texto que
    # lee el chat y la huella de su prompt son los mismos. A diferencia de la
    # prueba homónima de `0037`, la base anterior acaba en `0040` y tiene las
    # vistas de `0038` y `0039`: los roles se aplican enteros sin excepción.
    def texto() -> str:
        aplicar_roles(conexion_bd)
        chat = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
        try:
            return esquema.texto_del_esquema(chat)
        finally:
            chat.close()

    anteriores = _antes_de_0041(conexion_bd, tmp_path)
    antes = texto()
    _aplicar_0041(conexion_bd, anteriores)
    despues = texto()
    assert despues == antes
    assert instrucciones.huella(despues, instrucciones.cargar_ejemplos()) == instrucciones.HUELLA


class TestElPlanDeLaConcentracionPorConvocante:
    """Lo que midió la unidad el 2026-10-28 en una copia de `boe_demo.dump`
    (1.476.545 concesiones vigentes): con el predicado de `0037` (b), el
    planificador estima la lectura de `concesion` en casi ninguna fila
    (`rows=2`), elige el Index Scan en serie también sin periodo, y las siete
    vistas de concesiones ponen 24 de los 51 s de `metricas`. Con los dos
    brazos de `0041` (b), un `OR` con un parámetro, la estimación es una
    lectura grande y el plan sin periodo es el Seq Scan, paralelo donde el rol
    lo permite (el de las páginas; el del chat lo apaga, G1, y para él nada
    empeora).

    Aquí, 3.000 concesiones de 20 convocantes, `ANALYZE` y
    `max_parallel_workers_per_gather = 0` (lo que mira es la estimación, no el
    Gather), sin periodo puesto. `0037` estima 15 filas (0,5 %,
    `DEFAULT_RANGE_INEQ_SEL`); `0041`, cientos. El umbral, un 5 %, queda lejos
    de los dos: con 3.000 filas, 150."""

    FILAS = 3_000
    UMBRAL = Decimal("0.05")

    @pytest.fixture
    def sembrada(self, conexion_migrada):
        conn = conexion_migrada
        _sembrar_concesiones(
            conn,
            [
                _g(i, nif_beneficiario=f"A{i % 300:08d}",
                   fecha_concesion=f"2025-0{1 + i % 2}-{1 + i % 28:02d}",
                   nivel2=f"MINISTERIO {i % 20}")
                for i in range(self.FILAS)
            ],
        )
        proyectar_convocantes(conn)
        conn.commit()
        conn.execute("ANALYZE")
        return conn

    def test_estima_concesion_como_una_lectura_grande(self, sembrada):
        conn = sembrada
        try:
            conn.execute("SET LOCAL max_parallel_workers_per_gather = 0")
            fila = conn.execute(
                "EXPLAIN (FORMAT JSON) SELECT * FROM v_metrica_concentracion_convocante"
            ).fetchone()
        finally:
            conn.rollback()
        assert fila is not None
        lecturas = [n for n in _nodos_de_la_lectura(fila[0][0]["Plan"])
                    if n.get("Relation Name") == "concesion"]
        assert lecturas, "el plan no lee `concesion`"
        bajas = [
            f"{n['Node Type']}: {n['Plan Rows']} de {self.FILAS}"
            for n in lecturas
            if Decimal(n["Plan Rows"]) < self.UMBRAL * self.FILAS
        ]
        assert not bajas, (
            "el plan estima la lectura de `concesion` en una fracción mínima, la "
            "que hacía elegir el Index Scan en serie antes de `0041`: " + "; ".join(bajas)
        )
