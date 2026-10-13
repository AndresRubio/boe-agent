"""Ataduras de texto entre el SQL de la ruta (`0027`, unidad P5b, diseño
`docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`) y el Python
vivo que espeja: el SQL no puede importar Python, así que lleva literales, y
esto los ata. Se ponen rojas cuando se mueve el lado de Python.

- **la CHECK de `clase` son exactamente las cuatro de `CLASES`**;
- **la versión servida por `v_ruta_convocatoria` es el único literal de
  versión de su cuerpo, y es `clasificador_ruta.VERSION`** (cabecera de
  `0027`, §(c));
- **`v_metrica_ruta` nombra sólo las clases de `CLASES` y las reglas R5 y R6
  del clasificador**.

Cada una lee la ÚLTIMA definición de su objeto (`ultima_que_define`,
`ultima_que_define_vista`), no `0027`: la migración que la redefina pasa por
aquí. Lo demás que este fichero ataba sobre `0027` lo cubre desde 2026-10-13
su huella (`tests/db/test_migraciones_congeladas.py`), y las guardas de P7 de
las dos vistas viven sobre su última definición en
`tests/db/test_definiciones_vigentes.py`.

Se lee el `.sql` sin comentarios (`tests/apoyo/migracion_texto.py`). Sin
base de datos: no lleva `db`.
"""

from __future__ import annotations

import re

from boe_agent.dominio.clasificador_ruta import _REGLAS, VERSION
from boe_agent.dominio.ruta_concesion import CLASES
from tests.apoyo.migracion_texto import (
    cuerpo_de_vista,
    literales_de_constraint,
    ultima_que_define,
    ultima_que_define_vista,
)

CHECK_CLASE = "ruta_convocatoria_clase_es_una_de_las_cuatro"


def _crudo(camino) -> str:
    return camino.read_text(encoding="utf-8")


class TestLaTabla:
    def test_la_check_de_clase_son_las_cuatro_de_clases(self):
        camino = ultima_que_define(CHECK_CLASE)
        assert sorted(literales_de_constraint(_crudo(camino), CHECK_CLASE)) == sorted(CLASES)


class TestLaVersionServida:
    def test_el_literal_es_la_version_del_codigo(self):
        camino = ultima_que_define_vista("v_ruta_convocatoria")
        cuerpo = cuerpo_de_vista(_crudo(camino), "v_ruta_convocatoria")
        assert re.findall(r"\bversion\s*=\s*'([^']*)'", cuerpo) == [VERSION], (
            "la versión que sirve `v_ruta_convocatoria` no es `clasificador_ruta.VERSION`:"
            " una versión nueva necesita la migración que re-crea esta vista (DP5b-2)"
        )


class TestLaHorquillaEnTexto:
    def _cuerpo(self) -> str:
        camino = ultima_que_define_vista("v_metrica_ruta")
        return cuerpo_de_vista(_crudo(camino), "v_metrica_ruta")

    def test_las_clases_son_las_de_clases(self):
        assert set(re.findall(r"\bclase\s*=\s*'([^']*)'", self._cuerpo())) == CLASES

    def test_las_reglas_nombradas_existen_en_el_clasificador(self):
        reglas = set(re.findall(r"\bregla\s*=\s*'([^']*)'", self._cuerpo()))
        assert reglas == {"R5", "R6"}
        assert reglas <= {nombre for nombre, _, _ in _REGLAS}
