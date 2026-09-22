"""Atadura de texto de `v_ventanas_barridas` (`0017`, revisión de P2): la
fuente y el endpoint que la vista cuenta como barrido son los que el barrido
escribe de verdad.

Se lee el `.sql` y no se afirma con comportamiento por el motivo de
`tests/apoyo/migracion_texto.py`: la vista lleva una **copia** de
`fuentes.bdns.ENDPOINT_CONCESIONES` y de `db.paginas_redactadas.FUENTE_BDNS`
como literales, y dos copias se comportan igual hasta el día en que una
cambia. Si el endpoint del barrido se renombrase, un test de comportamiento
que siembre con la constante seguiría verde mientras la vista dejaría de
contar ni una ventana real. Sin base de datos: no lleva `db`.
"""

import re

from boe_agent.db.paginas_redactadas import FUENTE_BDNS
from boe_agent.fuentes.bdns import ENDPOINT_CONCESIONES
from tests.apoyo.migracion_texto import cuerpo_de_vista, ultima_que_define_vista


def _cuerpo() -> str:
    camino = ultima_que_define_vista("v_ventanas_barridas")
    return cuerpo_de_vista(camino.read_text(encoding="utf-8"), "v_ventanas_barridas")


def _literales_de(columna: str) -> list[str]:
    return re.findall(rf"\b{columna}\s*=\s*'([^']*)'", _cuerpo())


def test_el_endpoint_de_la_vista_es_el_del_barrido():
    assert _literales_de("endpoint") == [ENDPOINT_CONCESIONES], (
        "`v_ventanas_barridas` tiene que filtrar exactamente un endpoint, el "
        "que `comandos/barrido.py` escribe (`fuentes.bdns.ENDPOINT_CONCESIONES`): "
        "sin filtro cuenta como barrido una página de `grandesbeneficiarios`, "
        "y con otro literal no cuenta ninguna ventana real"
    )


def test_la_fuente_de_la_vista_es_la_de_bdns():
    assert _literales_de("fuente") == [FUENTE_BDNS]
