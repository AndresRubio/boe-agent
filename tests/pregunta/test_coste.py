"""La puerta de coste (unidad G1 §2.1): el `Total Cost` de la raíz del plan contra el máximo."""

import pytest

from boe_agent.pregunta import coste

PLAN = [{"Plan": {"Node Type": "Aggregate", "Total Cost": 124961094.55, "Plan Rows": 1,
                  "Plans": [{"Node Type": "Nested Loop", "Total Cost": 100.0}]}}]


def test_una_consulta_barata_pasa_y_devuelve_su_coste():
    assert coste.revisar([{"Plan": {"Total Cost": 145514.06}}], coste_maximo=10_000_000) == 145514.06


def test_una_consulta_cara_lanza_con_las_dos_cifras():
    with pytest.raises(coste.DemasiadoCara) as info:
        coste.revisar(PLAN, coste_maximo=10_000_000)
    assert info.value.coste == 124961094.55 and info.value.coste_maximo == 10_000_000
    assert "124961095" in str(info.value) and "10000000" in str(info.value)


def test_el_maximo_cero_apaga_la_puerta():
    assert coste.revisar(PLAN, coste_maximo=0) == 124961094.55


def test_un_plan_sin_coste_no_pasa_por_las_buenas():
    # Un `EXPLAIN` que no trae `Total Cost` no es un plan de PostgreSQL: se rechaza, no se calla.
    with pytest.raises(coste.PlanIlegible):
        coste.revisar([{"Plan": {"Node Type": "Result"}}], coste_maximo=10_000_000)
