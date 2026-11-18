"""El periodo de las doce métricas, leído una vez por lectura
(`migraciones/0037_periodo_rapido.sql`).

`0037` reescribe el predicado de `0033` (c) en las nueve métricas de `0033` y
las tres de `0035` con la forma de `0036` (d): subconsultas escalares sobre
`v_periodo` en vez del `CROSS JOIN v_periodo`. Aquí se fija lo que promete su
cabecera:

- cada una de las doce da las mismas filas antes y después de `0037`, sin
  periodo, con un mes, con un mes sin datos y con un solo ajuste puesto
  (la siembra `dos_meses` de `tests/db/test_periodo.py`, con concesiones y
  anuncios el día 1 de cada mes en los bordes del semiabierto);
- el texto del esquema que lee el chat es el mismo antes y después, y su
  huella sigue siendo `instrucciones.HUELLA`;
- el plan de `v_metrica_concentracion_convocante`, con
  `max_parallel_workers_per_gather = 0` como el rol del chat (G1), ya no
  estima la lectura de `concesion` en una o dos filas.

Que ninguna vista vuelva a unirse a `v_periodo` lo ata el catálogo
(`tests/db/test_definiciones_vigentes.py::TestElPeriodoSeLeeUnaVez`).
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
from tests.apoyo.base_demo import RELACIONES_DE_0039, VISTAS_DE_0038, aplicar_roles, dsn_de_rol
from tests.db.test_metricas import _g
from tests.db.test_periodo import ENERO, FEBRERO, METRICAS, SIN_DATOS, sembrar_dos_meses
from tests.db.test_vistas import _sembrar_concesiones

pytestmark = pytest.mark.db

MIGRACION = "0037_periodo_rapido.sql"

#: Las doce que reescribe `0037`. Las dos de `0039` (A2b+A3b) no existen en una
#: base que acaba en `0037`, y nacen ya con su forma escalar.
METRICAS_DE_0037 = tuple(v for v in METRICAS if v not in ("v_metrica_cpv", "v_metrica_pyme"))
assert len(METRICAS_DE_0037) == 12

#: `(desde, hasta)`, `None` el ajuste que no se pone. El 1 de febrero tiene una
#: concesión (BETA, 500) y un anuncio (8104): con sólo `desde` entran, con sólo
#: `hasta` no.
PERIODOS: dict[str, tuple[str | None, str | None]] = {
    "sin periodo": (None, None),
    "enero": ENERO,
    "febrero": FEBRERO,
    "un mes sin datos": SIN_DATOS,
    "sólo desde": ("2025-02-01", None),
    "sólo hasta": (None, "2025-02-01"),
}


def _antes_de_0037(conn, tmp_path: Path) -> Path:
    """`conn` (vacía) con todas las migraciones anteriores a `0037`; devuelve
    el directorio, al que `_aplicar_0037` añade la nueva."""
    anteriores = tmp_path / "migraciones"
    anteriores.mkdir()
    for fichero in sorted(DIRECTORIO_POR_DEFECTO.glob("*.sql")):
        if fichero.name < MIGRACION[:4]:
            shutil.copy(fichero, anteriores / fichero.name)
    aplicar(conn, anteriores)
    conn.commit()
    return anteriores


def _aplicar_0037(conn, anteriores: Path) -> None:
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
        for vista in METRICAS_DE_0037
        for nombre, (desde, hasta) in PERIODOS.items()
    }


def test_las_doce_dan_las_mismas_filas_antes_y_despues(conexion_bd, tmp_path):
    anteriores = _antes_de_0037(conexion_bd, tmp_path)
    sembrar_dos_meses(conexion_bd)
    antes = _todas(conexion_bd)
    # Que la comparación mire algo: cada vista tiene filas sin periodo, y el
    # periodo la cambia (ninguna da lo mismo en los seis).
    vacias = [v for v in METRICAS_DE_0037 if not antes[(v, "sin periodo")]]
    assert not vacias, f"vistas sin filas en la siembra: {vacias}"
    ciegas = [v for v in METRICAS_DE_0037 if len({frozenset(antes[(v, n)].items()) for n in PERIODOS}) == 1]
    assert not ciegas, f"vistas que dan lo mismo con cualquier periodo: {ciegas}"

    _aplicar_0037(conexion_bd, anteriores)
    despues = _todas(conexion_bd)

    infractores = [
        f"{vista}, {nombre}: sobran {dict(despues[(vista, nombre)] - antes[(vista, nombre)])},"
        f" faltan {dict(antes[(vista, nombre)] - despues[(vista, nombre)])}"
        for vista, nombre in antes
        if despues[(vista, nombre)] != antes[(vista, nombre)]
    ]
    assert not infractores, "filas que cambian con `0037`:\n  " + "\n  ".join(infractores)


def test_el_texto_del_esquema_del_chat_no_cambia(conexion_bd, dsn_contenedor, tmp_path):
    # `0037` no cambia ninguna columna ni crea ninguna relación: el texto que
    # lee el chat y la huella de su prompt son los mismos, y los roles se
    # aplican enteros las dos veces, salvo las vistas de `0038` y `0039`, que
    # la base no tiene.
    def texto() -> str:
        aplicar_roles(conexion_bd, sin=VISTAS_DE_0038 + RELACIONES_DE_0039)
        chat = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
        try:
            return esquema.texto_del_esquema(chat)
        finally:
            chat.close()

    anteriores = _antes_de_0037(conexion_bd, tmp_path)
    antes = texto()
    _aplicar_0037(conexion_bd, anteriores)
    despues = texto()
    assert despues == antes
    assert instrucciones.huella(despues, instrucciones.cargar_ejemplos()) == instrucciones.HUELLA


def _nodos_de_la_lectura(plan: dict):
    """Los nodos de `plan` fuera de sus `InitPlan` y `SubPlan`. Desde `0046`
    (ALM-3) las métricas de concesiones llevan un `InitPlan` que lee por su
    índice parcial las pocas vigentes sin NIF (`v_concesion_clave`): esa
    lectura es pequeña a propósito y no es la de la vista."""
    yield plan
    for hijo in plan.get("Plans", []):
        if hijo.get("Parent Relationship") not in ("InitPlan", "SubPlan"):
            yield from _nodos_de_la_lectura(hijo)


class TestElPlanDeLaConcentracionPorConvocante:
    """Lo que midió el controlador el 2026-10-17 en una copia de la demo
    (91.236 concesiones vigentes): con el `CROSS JOIN v_periodo` de `0033`,
    el planificador ve el predicado como expresiones de `current_setting` por
    fila, estima `rows=2` para `concesion` y elige un Nested Loop sobre
    `convocante_grafia` (11 s con el rol del chat, más que su
    `statement_timeout`). Con las subconsultas escalares de `0037` la
    estimación es la de un rango con dos extremos desconocidos (un 0,5 % de
    las filas, `DEFAULT_RANGE_INEQ_SEL`) y el plan, un Hash Join.

    Aquí, 3.000 concesiones de 20 convocantes, `ANALYZE` y
    `max_parallel_workers_per_gather = 0` (el ajuste del rol del chat, G1),
    sin periodo puesto. `0033` estima 1 fila (0,03 %); `0037`, 15 (0,5 %). El
    umbral, 0,2 %, queda lejos de los dos: con 3.000 filas, 6."""

    FILAS = 3_000
    UMBRAL = Decimal("0.002")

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

    def test_no_estima_concesion_en_casi_ninguna_fila(self, sembrada):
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
            "el plan estima la lectura de `concesion` en casi ninguna fila, la "
            "forma por fila de `0033` (c): " + "; ".join(bajas)
        )
