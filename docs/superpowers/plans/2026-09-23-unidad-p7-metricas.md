# Unit P7 — Metric views. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** seven `v_metrica_*` views (`0019`), each with `libro` first; the structural
enforcement (schema test, text test, reporter that prints companions after every metric
and the priorities caveat before composition); `comandos.metricas`, fifteenth entry point.

Spec: [`2026-09-23-unidad-p7-metricas-design.md`](../specs/2026-09-23-unidad-p7-metricas-design.md). §3 is the done-when table.

## Global Constraints
As P3's plan: Spanish names/docstrings in the house order; **never edit `0001`–`0018`**;
never run anything against 5433 (read-only `SELECT`s allowed); mutation-test everything and
restore byte-identical; commit by explicit path as `AndresRubio` with the exact trailer
`Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`; nothing pushed by a task; no
new dependency; **no percentage stored in any view**.

## File Structure
| File | Responsibility |
|---|---|
| `migraciones/0019_metricas.sql` (create) | The seven views. No coverage predicate. |
| `src/boe_agent/comandos/metricas.py` (create) | Reporter through `db/lectura.leer`; `AVISO_PRIORIDADES` constant; `no computable:` lines for finalidad, procedure mix, deserted lots, award route. |
| `tests/db/test_metricas.py` (create) | C1–C3 behaviour. |
| `tests/db/test_metricas_esquema.py` (create) | C4 enumeration; every view plain, not insertable, no percentage-named column (`%`, `porcentaje`, `cuota`, `share`). |
| `tests/db/test_metricas_texto.py` (create) | C6 text over `0019`. |
| `tests/comandos/test_metricas.py` (create) | C5. |
| `tests/db/test_vistas_esquema.py` (modify if it pins the view list) | |
| `tests/apoyo/test_puntos_de_entrada.py`, `AGENTS.md`, `docs/superpowers/specs/arquitectura.md` (modify) | fifteen. |
| BDD (create) | `unidad-p7-ninguna-metrica-sin-sus-companeras.feature` + `tests/bdd/test_metricas.py`. |
| Docs (modify) | `postproceso/04-metricas.md`, `postproceso/IMPLEMENTATION-ORDER.md` §P7, `estado-actual.md`, `AGENTS.md` state line, `PROGRESS.md` §27 above §26. |

**Task order.** 1 → 2 strictly; 3 and 4 after 2 in parallel, neither commits.

## Task 1: `0019` and the three test files over it
- [ ] Tests first: `test_metricas_texto.py` (the file has no `nif_beneficiario IS NULL`, `resuelta_en`, `registros_descartados`, `ayuda_supera_importe`, `importe` bare as a grants money column — allow `importe_adjudicacion`; every `CREATE VIEW v_metrica_` has `libro` as first selected column); `test_metricas_esquema.py` (C4 enumeration via `information_schema`; `libro` values ⊆ distinct `v_cobertura.libro`; plain views; `INSERT` fails; no column named like a percentage); `test_metricas.py` (C1: seed via `tests/db/test_vistas.py`'s helpers one convocante with recipients {60, 30, 10} incl. two `idp:` recipients with different `id_persona` → `beneficiarios`, `euros_top1`, `euros_top3`, `hhi` exact; C2 a pair across two months → `meses_distintos = 2`, one month → 1; C3 composition axes: `ayuda_equivalente` not `importe` (seed a PRÉSTAMO row with `importe ≠ ayuda_equivalente`), `tipo_entidad` axis excludes a grant without an `entidad` row, `nivel1` includes it; `v_metrica_fin_de_mes` on a seeded month with grants on days 1, 29, 30, 31 → `euros_ultimo_dia` = day 31, `euros_ultimos_3_dias` = 29+30+31; `v_metrica_concentracion_organo` with one masked awardee → excluded from `adjudicatarios`, its euros in `euros_sin_clave`; `v_metrica_solapamiento` on a NIF seeded in both ledgers → one row, two money columns, and a NIF in one ledger only → absent; tombstones excluded everywhere).
- [ ] Write `0019` (Spanish header: S8's line, the `libro` contract, why pairs not percentages, why `ayuda_equivalente`, the recipient key, HHI ×10,000 on euros, what is absent and why, January 2025 figures from design §1).
- [ ] Run the three files + `tests/db/test_migraciones.py` + `tests/db/test_vistas_esquema.py`. Mutations per design C1–C4, C6. Commit.

## Task 2: `comandos.metricas`, fifteenth entry point
- [ ] Tests first (`tests/comandos/test_metricas.py`, shape of `test_buscar.py`): for each view a header line `## <view name> [<libro>]`, rows, then `compañeras [<libro>]:` with `v_cobertura` rows (`ventana IS NULL`) in the `numerador/denominador = % [poblacion]` form via `db.entidades.Cuota`; shares printed from pairs as `top1: euros_top1/euros = %`; `AVISO_PRIORIDADES` printed **before** `v_metrica_composicion`'s rows; four `no computable:` lines (finalidad, mezcla de procedimientos, lotes desiertos, ruta de concesión) with their reason; exit 2 on a base through `0018` only; `aplicar` monkeypatched to raise; no network imports.
- [ ] Implement; C7 observed; `NUMEROS["fifteen"] = 15`; AGENTS.md **Fifteen entry points**, list, Commands line `uv run python -m boe_agent.comandos.metricas  # print the v_metrica_* views, each followed by its companions, read-only`, exceptions sentence gains `metricas`; arquitectura.md.
- [ ] Mutations per C5, C7. Commit.

## Task 3: Gherkin — do not commit
Feature `unidad-p7-ninguna-metrica-sin-sus-companeras.feature`: (1) a seeded convocante's concentration row is exact and its no-NIF recipients are counted by idPersona; (2) the printed report has a `compañeras [concesiones]:` block after every grants metric and the caveat before composition (own reading of the captured output); (3) `0019` and the views define no coverage figure (own `SELECT` of `pg_get_viewdef` for each `v_metrica_%` asserting none of the coverage predicates). Mutation-test each.

## Task 4: Docs — do not commit
`04-metricas.md` (dated built block: which metrics exist as views, which are absent and why; the caveat is now a constant the reporter prints), `IMPLEMENTATION-ORDER.md` §P7 built with done-when status (the enforcement is structural: prefix + `libro` + reporter + text test), `estado-actual.md` (Built row; `0017`–`0019` unapplied; read-only modes six), `AGENTS.md` state line, `PROGRESS.md` §27 with placeholders for Task 3 mutations and the suite count.

## What this plan does not do
Apply anything on 5433. Push. Materialise. Publish a percentage from a view. Compute anything gated on P4/P5.
