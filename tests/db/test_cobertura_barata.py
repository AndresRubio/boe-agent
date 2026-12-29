"""`v_cobertura` leída de una vez (`migraciones/0040_cobertura_barata.sql`, CH-2).

`0040` reescribe cómo se calculan diez figuras de concesiones y promete las
mismas filas que `0036`. Aquí se fija lo que dice su cabecera:

- sobre la siembra de `tests/db/test_cobertura_periodo.py` (cada rama en enero y
  febrero, con cuarentenas que solapan vigentes, versiones cerradas y un
  retirado), el cuerpo de `0036`, creado como vista temporal, y la vista viva
  dan las mismas filas como texto (`numeric` con su escala), sin periodo, con
  cada periodo de ese fichero y con un solo ajuste puesto;
- el índice de (d) sigue el orden del `DISTINCT ON` de lo retirado y lleva las
  columnas que lee;
- un filtro por `libro` o por `figura` no ejecuta las lecturas compartidas de
  las otras (los `WITH ... MATERIALIZED` sólo corren si una rama que los lee
  se ejecuta).

Las cifras de cada figura, a mano, las fija `test_cobertura_periodo.py`.
"""

from __future__ import annotations

from collections import Counter

import pytest
from psycopg import sql

from tests.apoyo.migracion_texto import RAIZ, cuerpo_de_vista
from tests.db.test_cobertura_periodo import (  # noqa: F401 -- `sembrada` y `con_un_contrato_sin_anuncio` son fixtures
    CONSULTA_TEXTO,
    ENERO,
    FEBRERO,
    SEPTIEMBRE_DE_2026,
    SIN_DATOS,
    TODO_LO_SEMBRADO,
    con_la_poblacion_de_0043,
    con_un_contrato_sin_anuncio,
    sembrada,
)
from tests.apoyo.periodo import leer_con_periodo

pytestmark = pytest.mark.db

PERIODOS = {
    "sin periodo": None,
    "enero": ENERO,
    "febrero": FEBRERO,
    "septiembre de 2026": SEPTIEMBRE_DE_2026,
    "todo lo sembrado": TODO_LO_SEMBRADO,
    "un mes sin datos": SIN_DATOS,
    "desde el 1 de febrero": ("2025-02-01", "9999-12-31"),
}


def _crear_la_de_0036(conn) -> None:
    """`v_cobertura_0036`: el cuerpo de `0036` como vista temporal de la sesión."""
    texto = (RAIZ / "migraciones" / "0036_cobertura_periodo.sql").read_text(encoding="utf-8")
    conn.execute(f"CREATE TEMP VIEW v_cobertura_0036 {cuerpo_de_vista(texto, 'v_cobertura')}")
    conn.commit()


@pytest.mark.parametrize("periodo", PERIODOS, ids=str)
def test_las_filas_de_0036_byte_a_byte(con_un_contrato_sin_anuncio, periodo):
    conn = con_un_contrato_sin_anuncio
    _crear_la_de_0036(conn)
    antes = Counter(con_la_poblacion_de_0043(
        leer_con_periodo(conn, CONSULTA_TEXTO.format("v_cobertura_0036"), PERIODOS[periodo])))
    despues = Counter(leer_con_periodo(conn, CONSULTA_TEXTO.format("v_cobertura"), PERIODOS[periodo]))
    assert antes, "la siembra no da ninguna fila"
    assert despues == antes, (
        f"sobran {dict(despues - antes)}, faltan {dict(antes - despues)}")


@pytest.mark.parametrize("ajuste,valor", [("periodo_desde", "2025-02-01"),
                                          ("periodo_hasta", "2025-02-01")])
def test_con_un_solo_ajuste_las_filas_de_0036(con_un_contrato_sin_anuncio, ajuste, valor):
    conn = con_un_contrato_sin_anuncio
    _crear_la_de_0036(conn)

    def filas(vista: str) -> Counter:
        try:
            conn.execute(sql.SQL("SET LOCAL {} = {}").format(
                sql.Identifier("boe", ajuste), sql.Literal(valor)))
            return Counter(conn.execute(CONSULTA_TEXTO.format(vista)).fetchall())
        finally:
            conn.rollback()

    antes = Counter(con_la_poblacion_de_0043(filas("v_cobertura_0036").elements()))
    despues = filas("v_cobertura")
    assert antes and despues == antes, (
        f"sobran {dict(despues - antes)}, faltan {dict(antes - despues)}")


def test_el_indice_de_lo_retirado_sigue_su_distinct_on(conexion_migrada):
    (definicion,) = conexion_migrada.execute(
        "SELECT pg_get_indexdef('concesion_por_codigo_idx'::regclass)").fetchone()
    assert definicion.endswith(
        "ON public.concesion USING btree (cod_concesion, valid_from DESC, version_id DESC)"
        " INCLUDE (valid_to, ayuda_equivalente, fecha_concesion)"), definicion


def _lee_concesion(conn, consulta: str) -> bool:
    """Si ejecutar `consulta` llega a leer `concesion` (algún nodo con filas)."""
    try:
        conn.execute("SET LOCAL jit = off")
        (plan,) = conn.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) {consulta}").fetchone()
    finally:
        conn.rollback()

    def nodos(nodo):
        yield nodo
        for hijo in nodo.get("Plans", []):
            yield from nodos(hijo)

    return any(n.get("Relation Name") == "concesion" and n.get("Actual Loops", 0) > 0
               for n in nodos(plan[0]["Plan"]))


class TestUnFiltroNoPagaLoQueNoLee:
    def test_los_contratos_no_leen_concesion(self, sembrada):
        assert not _lee_concesion(
            sembrada, "SELECT * FROM v_cobertura WHERE ventana IS NULL AND libro = 'contratos'")

    def test_una_figura_sin_concesion_no_la_lee(self, sembrada):
        assert not _lee_concesion(
            sembrada, "SELECT * FROM v_cobertura"
                      " WHERE libro = 'concesiones' AND figura = 'dias en dead_letter'")

    def test_una_figura_de_vigentes_si_la_lee(self, sembrada):
        # La otra cara: la comprobación no pasa por no mirar nada.
        assert _lee_concesion(
            sembrada, "SELECT * FROM v_cobertura"
                      " WHERE libro = 'concesiones' AND figura = 'no atribuidos'")
