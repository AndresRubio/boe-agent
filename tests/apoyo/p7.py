"""Los predicados que sólo `v_cobertura` puede definir, en un solo sitio.

**De dónde sale.** Diseño de la unidad P7
(`docs/superpowers/specs/2026-09-23-unidad-p7-metricas-design.md`), §2.1
punto 3: *ninguna vista de métrica define una cifra de cobertura*. Las cuotas
de lo que falta tienen UNA definición, `v_cobertura`; una copia dentro de una
métrica se comporta igual que la original hasta el día exacto en que divergen.
`importe` desnudo no es cobertura, pero es la columna de dinero que ninguna
vista agrega (DP7-2: el dinero es `ayuda_equivalente` en concesiones e
`importe_adjudicacion` en contratos), y va en la misma lista.

**Quién la usa.** Un solo fichero, `tests/db/test_definiciones_vigentes.py`
(`TestNingunaMetricaDefineCobertura`), sobre lo que PostgreSQL devuelve con
`pg_get_viewdef`. Hasta la decisión B (2026-10-14) la afirmaba también un
escenario BDD de P7, gemelo exacto de aquél, y se borró. Antes vivía en
`tests/db/test_metricas_texto.py`, que cuatro ficheros más importaban, y el paso
de la tanda BDD llevaba su propia copia con cuatro de los ocho patrones.

Expresiones regulares para `re.search(..., flags=re.IGNORECASE)`, por nombre.
Sin dependencias fuera de la librería estándar.
"""

#: Los predicados que pertenecen a `v_cobertura`, más las dos formas de
#: nombrar una cuota que no debe existir en una métrica, e `importe` desnudo.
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
