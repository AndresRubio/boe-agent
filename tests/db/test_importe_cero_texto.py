"""Ataduras de texto de `migraciones/0028_importe_cero.sql` (unidad S9b,
diseño `docs/superpowers/specs/2026-09-30-unidad-s9b-importe-cero-design.md`,
§2.1).

- **`0028` son tres sentencias y nada más**: dos `ALTER TABLE` y el
  `CREATE OR REPLACE VIEW v_cobertura`. Ninguna otra vista se re-crea
  (`v_adjudicacion` siguió siendo de `0026` y las dos métricas de `0025`,
  de `0025`, hasta `0029`), y nada se escribe ni se borra;
- **`contrato_importe_positivo` se retira y `contrato_importe_no_negativo`
  la sustituye**, con `>= 0` y las dos cláusulas de `NaN` e `Infinity` que
  `0010` explica. El nombre cambia porque una guarda llamada "positivo"
  que admite el cero es el defecto característico del proyecto;
- **el conjunto de invariantes de `contrato_cuarentena` gana
  `contrato_incoherente` y sigue cerrado**;
- **el cuerpo de `v_cobertura` en `0028` empieza por el de la migración
  anterior que la definía, fuera de comentarios carácter a carácter, y lo
  añadido es la fila `lote adjudicado en 0,00 euros` y nada más**; la
  migración anterior se busca, no se nombra. Lo que se ata es el texto de
  `0028`: la compañera nació con la población de 'lote sin procedimiento',
  "lotes vigentes (filas vigentes de contrato)", y `0029` (S9c) cambió las
  dos a contar lotes, "lotes vigentes"
  (`tests/db/test_varios_adjudicatarios_texto.py`).

Se lee el `.sql` sin comentarios (`tests/apoyo/migracion_texto.py`). Sin
base de datos: no lleva `db`.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.apoyo.migracion_texto import (
    RAIZ,
    cuerpo_de_vista,
    sin_comentarios,
    ultima_que_define,
)

MIGRACION = RAIZ / "migraciones" / "0028_importe_cero.sql"
CHECK_IMPORTE = "contrato_importe_no_negativo"
CHECK_IMPORTE_RETIRADA = "contrato_importe_positivo"
CHECK_INVARIANTE = "contrato_cuarentena_invariante_conocido"

_MARCA_COBERTURA = re.compile(r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+v_cobertura\b", re.IGNORECASE)


def _crudo(camino: Path) -> str:
    return camino.read_text(encoding="utf-8")


def _sql() -> str:
    return sin_comentarios(_crudo(MIGRACION))


def _anterior_que_define_v_cobertura() -> Path:
    """La migración de mayor número ANTERIOR a `0028` que define
    `v_cobertura`. Se busca y no se nombra, como en
    `test_ruta_convocatoria_texto.py`: lo que se ata es "empieza por el
    cuerpo vigente", no "empieza por el de `0027`"."""
    previas = [
        p for p in sorted((RAIZ / "migraciones").glob("*.sql"))
        if p.name < MIGRACION.name and _MARCA_COBERTURA.search(sin_comentarios(_crudo(p)))
    ]
    assert previas, "ninguna migración anterior a 0028 define v_cobertura"
    return previas[-1]


def _check_anadida(nombre: str) -> str:
    """El texto de `ADD CONSTRAINT <nombre>` hasta el `;` que cierra su
    sentencia, sin comentarios.

    Por qué no `cuerpo_de_constraint`: aquí la misma restricción se nombra
    DOS veces en la misma sentencia (`DROP CONSTRAINT x, ADD CONSTRAINT x`),
    y aquélla recorta desde la primera aparición, la del `DROP`, que no
    lleva cuerpo. Cortar en el `;` es seguro: ningún literal de `0028`
    lleva uno."""
    marca = re.search(rf"\bADD\s+CONSTRAINT\s+{re.escape(nombre)}\b", _sql())
    assert marca is not None, f"`0028` no añade {nombre!r}"
    resto = _sql()[marca.end():]
    fin = resto.find(";")
    assert fin != -1, f"la sentencia que añade {nombre!r} no se cierra"
    return resto[:fin]


class TestLasSentencias:
    def test_la_migracion_existe(self):
        assert MIGRACION.is_file()

    def test_dos_alter_y_una_vista_en_este_orden(self):
        sentencias = [" ".join(s.split()) for s in _sql().split(";") if s.strip()]
        assert [" ".join(s.split(" ")[:4]) for s in sentencias] == [
            "ALTER TABLE contrato DROP",
            "ALTER TABLE contrato_cuarentena DROP",
            "CREATE OR REPLACE VIEW",
        ]
        assert sentencias[2].startswith("CREATE OR REPLACE VIEW v_cobertura ")

    def test_ninguna_otra_vista_se_re_crea(self):
        vistas = re.findall(
            r"\bCREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(\w+)", _sql(), flags=re.IGNORECASE
        )
        assert vistas == ["v_cobertura"]

    def test_ni_escribe_ni_borra_datos(self):
        for palabra in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            assert not re.search(rf"\b{palabra}\b", _sql(), flags=re.IGNORECASE), palabra
        # `DROP` sólo como `DROP CONSTRAINT`: ni una tabla ni una vista.
        assert re.findall(r"\bDROP\s+(\w+)", _sql(), flags=re.IGNORECASE) == [
            "CONSTRAINT", "CONSTRAINT",
        ]


class TestElImporte:
    def test_retira_la_guarda_de_positivo(self):
        assert re.search(
            rf"\bALTER\s+TABLE\s+contrato\s+DROP\s+CONSTRAINT\s+{CHECK_IMPORTE_RETIRADA}\s*,",
            _sql(),
        )
        assert not re.search(rf"\bADD\s+CONSTRAINT\s+{CHECK_IMPORTE_RETIRADA}\b", _sql())

    def test_0028_es_la_ultima_que_declara_la_nueva(self):
        assert ultima_que_define(CHECK_IMPORTE) == MIGRACION

    def test_admite_el_cero_y_sigue_exigiendo_un_numero(self):
        cuerpo = " ".join(_check_anadida(CHECK_IMPORTE).split())
        assert cuerpo == (
            "CHECK (importe_adjudicacion >= 0"
            " AND importe_adjudicacion <> 'NaN'"
            " AND importe_adjudicacion < 'Infinity')"
        )


class TestElInvariante:
    def test_se_retira_y_se_vuelve_a_anadir_con_el_mismo_nombre(self):
        assert re.search(
            rf"\bALTER\s+TABLE\s+contrato_cuarentena\s+DROP\s+CONSTRAINT\s+{CHECK_INVARIANTE}\s*,"
            rf"\s*ADD\s+CONSTRAINT\s+{CHECK_INVARIANTE}\b",
            _sql(),
        )

    def test_el_conjunto_gana_contrato_incoherente_y_sigue_cerrado(self):
        cuerpo = _check_anadida(CHECK_INVARIANTE)
        assert re.match(r"\s*CHECK\s*\(\s*invariante\s+IN\s*\(", cuerpo)
        assert re.findall(r"'([^']*)'", cuerpo) == [
            "xml_ilegible", "sin_adjudicatarios", "sin_importe", "contrato_incoherente",
        ]


class TestLaCompaneraDelCero:
    def test_el_cuerpo_anterior_es_el_principio_y_se_anade_una_fila(self):
        anterior = cuerpo_de_vista(_crudo(_anterior_que_define_v_cobertura()), "v_cobertura").rstrip()
        nueva = cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")
        assert nueva.startswith(anterior), (
            "el cuerpo de `v_cobertura` en `0028` no empieza por el de la migración"
            " anterior que la definía: una fila anterior cambió"
        )
        anadido = nueva[len(anterior):]
        assert re.findall(r"SELECT\s+'(concesiones|contratos)',\s*'([^']*)'", anadido) == [
            ("contratos", "lote adjudicado en 0,00 euros"),
        ]
        assert anadido.count("UNION ALL") == 1
        assert " ".join(anadido.split()) == (
            "UNION ALL SELECT 'contratos', 'lote adjudicado en 0,00 euros', NULL,"
            " count(*) FILTER (WHERE importe_adjudicacion = 0)::numeric,"
            " count(*)::numeric,"
            " 'lotes vigentes (filas vigentes de contrato)'"
            " FROM v_adjudicacion"
        )
