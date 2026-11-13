"""Lo que la ficha lee de `0039` (A2b y A3b): qué compró cada anuncio que
ganó, por código CPV, la marca PYME de cada adjudicación y las dos compañeras
de `v_cobertura_paginas` (diseño
`docs/superpowers/specs/2026-10-19-unidad-a2b-a3b-paginas-design.md` DAb-4).

La siembra es la de `tests/db/test_cpv_pyme_paginas.py`; las cifras salen a
mano de su docstring.
"""

from decimal import Decimal

import pytest

from boe_agent.comandos import ficha as comando
from boe_agent.db.ficha import leer_ficha
# `conn` y `sembrada` son fixtures: importarlas las registra en este módulo.
from tests.db.test_cpv_pyme_paginas import (  # noqa: F401 -- `conn` y `sembrada` son fixtures
    A,
    B,
    C,
    L507,
    UNO,
    conn,
    sembrada,
)
from tests.db.test_vistas import _sembrar_contratos

pytestmark = pytest.mark.db

ETIQUETA_45 = "Trabajos de construcción"
ETIQUETA_507 = "Servicios de reparación y mantenimiento de equipos de edificios"


def _contratos(conn, nif: str):
    return leer_ficha(conn, f"nif:{nif}", tablas=comando.TABLAS_EXIGIDAS).contratos


def test_lo_que_compro_y_la_marca_de_a(sembrada):
    # A: 9301 y 9307 en 45000000, 9303/2 en 50700000, 9304/1 en 71000000 con
    # la etiqueta de su primera línea. Marcadas todas salvo 9303/2. La lista va
    # como `por anuncio`: 400, 100 y 33 propios, y al final el lote compartido.
    k = _contratos(sembrada, A)
    assert k.por_cpv == (
        ("45000000", ETIQUETA_45, 2, 2),
        ("50700000", ETIQUETA_507, 1, 1),
        ("71000000", "Servicios de ingeniería", 1, 1),
    )
    assert (k.con_marca_pyme, k.n) == (3, 4)
    assert k.marca_por_adjudicacion == (
        ("BOE-B-2025-9303", "2", None),
        ("BOE-B-2025-9301", None, True),
        ("BOE-B-2025-9307", None, True),
        ("BOE-B-2025-9304", "1", True),
    )


def test_b_por_cpv_y_sin_marca(sembrada):
    # B: 9302 en 45000000 y 71000000 (la etiqueta larga), 9304/1 en 71000000
    # (la corta): las dos etiquetas del código, unidas. Ninguna marcada.
    k = _contratos(sembrada, B)
    assert k.por_cpv == (
        ("71000000",
         "Servicios de arquitectura, construcción, ingeniería e inspección"
         " | Servicios de ingeniería", 2, 2),
        ("45000000", ETIQUETA_45, 1, 1),
    )
    assert (k.con_marca_pyme, k.n) == (0, 2)


def test_dos_lotes_de_un_anuncio_son_un_anuncio(sembrada):
    # Fuera del plan: ningún adjudicatario de la siembra gana dos lotes de un
    # anuncio, así que `anuncios` y `lotes` no se distinguían. Con 9303/3
    # para C, su 50700000 son dos lotes de un solo anuncio.
    _sembrar_contratos(sembrada, [{
        "documento_id": "BOE-B-2025-9303", "lote": "3", "nif_adjudicatario": C,
        "adjudicatario_raw": "CE, S.L.", "importe_adjudicacion": Decimal("700.00"),
        "nif_organo": UNO, "cpv_codigos": ["50700000"], "cpv_raw": L507, "es_pyme": True,
        "fila_hash": f"{93_100:064x}",
    }])
    sembrada.commit()
    assert _contratos(sembrada, C).por_cpv == (
        ("50700000", ETIQUETA_507, 1, 2),
        ("45000000", ETIQUETA_45, 1, 1),
    )


def test_las_companeras_de_las_paginas(sembrada):
    f = leer_ficha(sembrada, f"nif:{A}", tablas=comando.TABLAS_EXIGIDAS)
    # Las de toda la base, no las de A: 4 sin marca de 11 filas, 1 de 8 lotes.
    assert f.companeras_paginas == (
        ("contratos", "adjudicatario sin marca PYME", None, Decimal("4"), Decimal("11"),
         "contratos vigentes"),
        ("contratos", "lote sin CPV legible", None, Decimal("1"), Decimal("8"),
         "lotes vigentes"),
    )
