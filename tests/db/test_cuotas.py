"""Las dos `Cuota`: la de `db/convocantes.py` y la de `db/organos.py` son
clases distintas con el mismo contrato. Sobre una población vacía,
`porcentaje` es `None`, no `0.0`, y eso es lo que el operador lee como «sin
denominador».

Sin base de datos y sin la marca `db`: cada caso vivía en su fichero de
proyección, bajo la marca `db` del fichero y pidiendo una `conn` que no usaba
(revisión de tests del 2026-10-13, §1.9). La poda borró el de convocantes
creyéndolo copia del de órganos, y no lo era: cada uno prueba su propia
clase.
"""

import pytest

from boe_agent.db import convocantes, organos


@pytest.mark.parametrize("modulo", [convocantes, organos], ids=["convocantes", "organos"])
def test_una_poblacion_vacia_da_none_y_no_cero(modulo):
    assert modulo.Cuota(0, 0, "ninguna población").porcentaje is None
    assert modulo.Cuota(1, 2, "media").porcentaje == 50.0
