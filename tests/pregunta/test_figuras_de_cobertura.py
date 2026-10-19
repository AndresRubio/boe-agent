"""Las figuras de cobertura que nombra el prompt son las de `v_cobertura` (C8, diseño C1 a
C8). Antes nada ataba la lista de la regla a la vista, y así `0032` añadió tres figuras sin
que un test fallara: ahora la migración que añada una falla aquí hasta que el prompt la
nombre."""

import pytest

from boe_agent.db.ficha import FIGURAS_DE_PERIODO
from boe_agent.pregunta.instrucciones import FIGURAS_DE_COBERTURA
from tests.db import test_cobertura_periodo

pytestmark = pytest.mark.db

#: La base sembrada de las pruebas del periodo de `v_cobertura`: los dos libros, L0, la
#: cola y el BOE, de modo que salen también las figuras que sólo vienen por ventana.
sembrada = test_cobertura_periodo.sembrada


def _por_libro(filas) -> dict[str, set[str]]:
    salida: dict[str, set[str]] = {}
    for libro, figura in filas:
        salida.setdefault(libro, set()).add(figura)
    return salida


def test_las_figuras_de_la_vista_son_las_del_prompt(sembrada):
    filas = sembrada.execute("SELECT DISTINCT libro, figura FROM v_cobertura").fetchall()
    sembrada.rollback()
    assert _por_libro(filas) == {libro: set(f) for libro, f in FIGURAS_DE_COBERTURA.items()}


def test_sin_datos_cada_figura_tiene_su_total_menos_las_de_por_ventana(conexion_migrada):
    # La plantilla migrada, vacía: cada figura da su fila sin ventana salvo las dos de
    # FIGURAS_DE_PERIODO, que sólo vienen por ventana (la excepción que dice la regla).
    filas = conexion_migrada.execute(
        "SELECT DISTINCT libro, figura FROM v_cobertura WHERE ventana IS NULL").fetchall()
    conexion_migrada.rollback()
    esperado = {libro: set(f) - set(FIGURAS_DE_PERIODO)
                for libro, f in FIGURAS_DE_COBERTURA.items()}
    assert _por_libro(filas) == esperado
