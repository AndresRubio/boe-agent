"""Ataduras de texto de `migraciones/0019_metricas.sql` (unidad P7,
criterios P7-C4 y P7-C6 del diseño `2026-09-23-unidad-p7-metricas-design.md`).

Dos promesas que el comportamiento solo no vigila bien:

- **ninguna vista de métrica define una cifra de cobertura** (§2.1 punto 3).
  Las cuotas de lo que falta tienen UNA definición, en `v_cobertura`; una
  copia dentro de una métrica se comporta igual que la original hasta el
  día exacto en que divergen. Se buscan los predicados que son de
  `v_cobertura`: el nulo de `nif_beneficiario`, `resuelta_en`,
  `registros_descartados`, la bandera blanda -- y `importe` desnudo, que no
  es cobertura pero es la columna de dinero que ninguna vista agrega
  (DP7-2; `importe_adjudicacion` sí está permitido);
- **toda `CREATE VIEW v_metrica_` lleva `libro` como primera columna**
  seleccionada, y en todas las ramas de un `UNION ALL`.

Se lee el `.sql` sin comentarios (`tests/apoyo/migracion_texto.py`): la
cabecera de `0019` nombra esos predicados al razonar por qué no están.
Sin base de datos: no lleva `db`.
"""

import re

from tests.apoyo.migracion_texto import RAIZ, sin_comentarios

MIGRACION = RAIZ / "migraciones" / "0019_metricas.sql"

#: Diseño §2, en el orden de la tabla.
VISTAS = (
    "v_metrica_concentracion_convocante",
    "v_metrica_dependencia_beneficiario",
    "v_metrica_pares_repetidos",
    "v_metrica_composicion",
    "v_metrica_fin_de_mes",
    "v_metrica_concentracion_organo",
    "v_metrica_solapamiento",
)

#: Los predicados que pertenecen a `v_cobertura` (diseño §2.1 punto 3),
#: más las dos formas de nombrar una cuota que no debe existir aquí.
PROHIBIDOS = {
    "nulo de nif_beneficiario": r"\bnif_beneficiario\s+IS\s+NULL\b",
    "resuelta_en": r"\bresuelta_en\b",
    "registros_descartados": r"\bregistros_descartados\b",
    "ayuda_supera_importe": r"\bayuda_supera_importe\b",
    "importe desnudo": r"\bimporte\b",
    "no atribuidos": r"no[\s_]+atribuid",
    "porcentaje": r"porcentaje|\bpct\b",
    "v_cobertura": r"\bv_cobertura\b",
}


def _sql() -> str:
    return sin_comentarios(MIGRACION.read_text(encoding="utf-8"))


def _cuerpos() -> dict[str, str]:
    """Cada `CREATE VIEW v_metrica_*`, por nombre, hasta su `;`."""
    return {
        m.group(1): m.group(2)
        for m in re.finditer(
            r"CREATE\s+VIEW\s+(v_metrica_\w+)\s+AS\s+([^;]*);",
            _sql(),
            flags=re.IGNORECASE,
        )
    }


class TestLasSieteVistas:
    def test_la_migracion_existe(self):
        assert MIGRACION.is_file()

    def test_define_exactamente_las_siete(self):
        assert sorted(_cuerpos()) == sorted(VISTAS)

    def test_solo_define_vistas(self):
        # Ni tabla, ni función, ni escritura: `0019` sólo publica lecturas.
        assert not re.search(
            r"\b(CREATE\s+(TABLE|FUNCTION|MATERIALIZED)|INSERT|UPDATE|DELETE|ALTER)\b",
            _sql(),
            flags=re.IGNORECASE,
        )


class TestLibroEsLaPrimeraColumna:
    def test_cada_vista_empieza_por_libro(self):
        for vista, cuerpo in _cuerpos().items():
            assert re.match(
                r"\s*SELECT\s+'(concesiones|contratos)'(::text)?\s+AS\s+libro\s*,",
                cuerpo,
                flags=re.IGNORECASE,
            ), f"{vista} no selecciona `libro` como primera columna"

    def test_cada_rama_de_un_union_empieza_por_libro(self):
        for vista, cuerpo in _cuerpos().items():
            for rama in re.split(r"\bUNION\s+ALL\b", cuerpo, flags=re.IGNORECASE)[1:]:
                assert re.match(
                    r"\s*SELECT\s+'(concesiones|contratos)'(::text)?\s*(AS\s+libro\s*)?,",
                    rama,
                    flags=re.IGNORECASE,
                ), f"una rama de {vista} no empieza por su libro"


class TestNingunaMetricaDefineCobertura:
    def test_ningun_predicado_de_cobertura(self):
        sql = _sql()
        for nombre, patron in PROHIBIDOS.items():
            encontrado = re.search(patron, sql, flags=re.IGNORECASE)
            assert encontrado is None, (
                f"`0019` contiene {nombre!r} ({encontrado.group(0)!r}): esa "
                f"cifra es de `v_cobertura`, no de una métrica"
            )

    def test_ningun_filter_sobre_un_nulo(self):
        # La forma general de una cuota de lo que falta.
        assert not re.search(
            r"FILTER\s*\(\s*WHERE[^)]*\bIS\s+NULL\b", _sql(), flags=re.IGNORECASE
        )

    def test_el_dinero_de_concesiones_es_ayuda_equivalente(self):
        assert "ayuda_equivalente" in _sql()
        assert "importe_adjudicacion" in _sql()
