"""Ataduras de texto de `migraciones/0027_ruta_convocatoria.sql` (unidad P5b,
diseño `docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`,
criterios P5b-C1, C3 y C5).

- **la CHECK de `clase` son exactamente las cuatro de `CLASES`**: el SQL no
  puede importar Python, así que la CHECK lleva literales y esto los ata;
- **`0027` no borra ni reescribe nada**;
- **la versión servida por `v_ruta_convocatoria` es el único literal de
  versión de su cuerpo, y es `clasificador_ruta.VERSION`** (cabecera de
  `0027`, §(c));
- **`v_metrica_ruta` empieza por `libro`, nombra sólo las clases de `CLASES`
  y las reglas R5 y R6 del clasificador, y ninguna de las dos vistas define
  cobertura**;
- **el cuerpo de `v_cobertura` en `0027` empieza por el de la migración
  anterior que la definía, fuera de comentarios carácter a carácter, y lo
  añadido son las dos compañeras de la ruta y nada más** (cabecera de
  `0027`, §(e)); la migración anterior se busca, no se nombra.

Se lee el `.sql` sin comentarios (`tests/apoyo/migracion_texto.py`). Sin
base de datos: no lleva `db`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from boe_agent.dominio.clasificador_ruta import _REGLAS, VERSION
from boe_agent.dominio.ruta_concesion import CLASES
from tests.apoyo.migracion_texto import (
    RAIZ,
    cuerpo_de_vista,
    literales_de_constraint,
    sin_comentarios,
    ultima_que_define,
    ultima_que_define_vista,
)
from tests.db.test_metricas_texto import PROHIBIDOS

MIGRACION = RAIZ / "migraciones" / "0027_ruta_convocatoria.sql"
CHECK_CLASE = "ruta_convocatoria_clase_es_una_de_las_cuatro"

_MARCA_COBERTURA = re.compile(r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+v_cobertura\b", re.IGNORECASE)


def _crudo(camino) -> str:
    return camino.read_text(encoding="utf-8")


def _anterior_que_define_v_cobertura() -> Path:
    """La migración de mayor número ANTERIOR a `0027` que define `v_cobertura`.
    Se busca y no se nombra: P5b se construye después de S6b (`0026`), y
    nada aquí supone si `0026` re-creó la vista o no."""
    previas = [
        p for p in sorted((RAIZ / "migraciones").glob("*.sql"))
        if p.name < MIGRACION.name and _MARCA_COBERTURA.search(sin_comentarios(_crudo(p)))
    ]
    assert previas, "ninguna migración anterior a 0027 define v_cobertura"
    return previas[-1]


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


class TestLasSentencias:
    def test_una_tabla_y_tres_vistas_en_este_orden(self):
        sentencias = [
            " ".join(s.split())
            for s in sin_comentarios(_crudo(MIGRACION)).split(";")
            if s.strip()
        ]
        assert [s.split(" (")[0].split(" AS")[0] for s in sentencias] == [
            "CREATE TABLE ruta_convocatoria",
            "CREATE VIEW v_ruta_convocatoria",
            "CREATE VIEW v_metrica_ruta",
            "CREATE OR REPLACE VIEW v_cobertura",
        ]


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
        return cuerpo_de_vista(_crudo(MIGRACION), "v_metrica_ruta")

    def test_empieza_por_libro(self):
        assert re.match(
            r"\s*AS\s+SELECT\s+'concesiones'::text\s+AS\s+libro\s*,", self._cuerpo(),
            flags=re.IGNORECASE,
        )

    def test_las_clases_son_las_de_clases(self):
        assert set(re.findall(r"\bclase\s*=\s*'([^']*)'", self._cuerpo())) == CLASES

    def test_las_reglas_nombradas_existen_en_el_clasificador(self):
        reglas = set(re.findall(r"\bregla\s*=\s*'([^']*)'", self._cuerpo()))
        assert reglas == {"R5", "R6"}
        assert reglas <= {nombre for nombre, _, _ in _REGLAS}

    @pytest.mark.parametrize("vista", ["v_ruta_convocatoria", "v_metrica_ruta"])
    def test_ninguna_de_las_dos_define_cobertura(self, vista):
        cuerpo = cuerpo_de_vista(_crudo(MIGRACION), vista)
        for nombre, patron in PROHIBIDOS.items():
            encontrado = re.search(patron, cuerpo, flags=re.IGNORECASE)
            assert encontrado is None, f"{vista} contiene {nombre!r}: es de `v_cobertura`"
        assert not re.search(
            r"FILTER\s*\(\s*WHERE[^)]*\bIS\s+NULL\b", cuerpo, flags=re.IGNORECASE
        )


class TestLasDosCompaneras:
    def test_el_cuerpo_anterior_es_el_principio_y_se_anaden_dos_filas(self):
        anterior = cuerpo_de_vista(_crudo(_anterior_que_define_v_cobertura()), "v_cobertura").rstrip()
        nueva = cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")
        assert nueva.startswith(anterior), (
            "el cuerpo de `v_cobertura` en `0027` no empieza por el de la migración"
            " anterior que la definía: una fila anterior cambió"
        )
        anadido = nueva[len(anterior):]
        assert re.findall(r"SELECT\s+'(concesiones|contratos)',\s*'([^']*)'", anadido) == [
            ("concesiones", "convocatoria sin ruta clasificada"),
            ("concesiones", "dinero de convocatoria sin ruta"),
        ]
        assert anadido.count("UNION ALL") == 2
        # «Ninguna suma de `importe`» (cabecera de `0027`, §(e)): la palabra no
        # aparece en lo añadido, en ninguna forma.
        assert not re.search(r"\bimporte\b", anadido)
