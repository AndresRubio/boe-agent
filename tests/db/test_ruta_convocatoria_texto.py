"""Ataduras de texto de `migraciones/0027_ruta_convocatoria.sql` (unidad P5b,
diseño `docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`,
criterios P5b-C1, C3 y C5).

- **la CHECK de `clase` son exactamente las cuatro de `CLASES`**: el SQL no
  puede importar Python, así que la CHECK lleva literales y esto los ata;
- **`0027` no borra ni reescribe nada**.

Se lee el `.sql` sin comentarios (`tests/apoyo/migracion_texto.py`). Sin
base de datos: no lleva `db`.
"""

from __future__ import annotations

import re

from boe_agent.dominio.ruta_concesion import CLASES
from tests.apoyo.migracion_texto import (
    RAIZ,
    literales_de_constraint,
    sin_comentarios,
    ultima_que_define,
)

MIGRACION = RAIZ / "migraciones" / "0027_ruta_convocatoria.sql"
CHECK_CLASE = "ruta_convocatoria_clase_es_una_de_las_cuatro"


def _crudo(camino) -> str:
    return camino.read_text(encoding="utf-8")


class TestLaTabla:
    def test_la_migracion_existe(self):
        assert MIGRACION.is_file()

    def test_la_check_de_clase_son_las_cuatro_de_clases(self):
        camino = ultima_que_define(CHECK_CLASE)
        assert sorted(literales_de_constraint(_crudo(camino), CHECK_CLASE)) == sorted(CLASES)

    def test_ni_borra_ni_reescribe(self):
        sql = sin_comentarios(_crudo(MIGRACION))
        for palabra in ("DELETE", "UPDATE", "TRUNCATE", "DROP", "ALTER", "INSERT"):
            assert not re.search(rf"\b{palabra}\b", sql, flags=re.IGNORECASE), (
                f"`0027` contiene {palabra}: sólo crea una tabla y vistas"
            )
