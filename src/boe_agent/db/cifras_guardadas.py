"""Los nombres de las vistas materializadas de `0048`, que guardan las cifras de
las páginas sin periodo.

Invariantes:
- `VISTAS_GUARDADAS` repite `comandos.metricas.VISTAS`, porque `db/` no importa
  `comandos/`. `tests/db/test_cifras_guardadas.py` las compara.

Spec: `docs/superpowers/specs/2026-12-27-cifras-guardadas-design.md`.
"""

from __future__ import annotations

PREFIJO = "mv_"


def guardada(vista: str) -> str:
    """Devuelve el nombre de la vista materializada que guarda las filas de `vista`.

    Lanza `ValueError` si `vista` no empieza por `v_`.

    Transacción: ninguna, no toca la base."""
    if not vista.startswith("v_"):
        raise ValueError(f"{vista!r} no es una vista: su nombre no empieza por v_")
    return PREFIJO + vista.removeprefix("v_")


#: Lo que `/metricas` y `/cobertura` leen sin periodo.
VISTAS_GUARDADAS: tuple[str, ...] = (
    "v_cobertura",
    "v_cobertura_paginas",
    "v_metrica_concentracion_convocante",
    "v_metrica_dependencia_beneficiario",
    "v_metrica_pares_repetidos",
    "v_metrica_composicion",
    "v_metrica_fin_de_mes",
    "v_metrica_concentracion_organo",
    "v_metrica_concentracion_organo_top3",
    "v_metrica_dependencia_adjudicatario",
    "v_metrica_pares_organo_adjudicatario",
    "v_metrica_solapamiento",
    "v_metrica_procedimiento",
    "v_metrica_cpv",
    "v_metrica_pyme",
    "v_metrica_ruta",
)

RELACIONES_GUARDADAS: tuple[str, ...] = tuple(guardada(v) for v in VISTAS_GUARDADAS)
