"""`Cuota`, el cociente que publica `db/`: sobre una población vacía `porcentaje` es
`None`, no `0.0`, y eso es lo que el operador lee como «sin denominador».

Sin base de datos y sin la marca `db`, que lleva todo `test_entidades.py`."""

from boe_agent.dominio.cuota import Cuota


def test_una_poblacion_vacia_da_none_y_no_cero():
    assert Cuota(0, 0, "ninguna población").porcentaje is None
    assert Cuota(1, 2, "media").porcentaje == 50.0
