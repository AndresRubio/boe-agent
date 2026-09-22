# Unit P2 — `retraso_publicacion`. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `concesion.retraso_publicacion` as a generated stored column; `v_retraso_publicacion`
per award month with its truncation mark in the row; two `v_cobertura` companions; the
read-only reporter `python -m boe_agent.comandos.retrasos` (thirteenth entry point).
`es_ute` and `nombre_preferido` already exist (unit 5) and are not touched.

Spec: [`2026-09-23-unidad-p2-retraso-design.md`](../specs/2026-09-23-unidad-p2-retraso-design.md).
Read it first; §5 is the done-when table.

## Global Constraints
Identical to P1's plan (`2026-09-22-unidad-p1-tipo-entidad.md`): Spanish names and
docstrings in the house order; **never edit `0001`–`0016`** (all frozen on 5433); **never run
a command against 5433**; mutation-test every test and restore byte-identical; commit by
explicit path with author `-c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com`,
Spanish narrative subject, body ending with the exact line
`Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`; nothing pushed by a task.

## File Structure
| File | Responsibility |
|---|---|
| `migraciones/0017_retraso_publicacion.sql` (create) | The generated column + partial index; `CREATE VIEW v_retraso_publicacion`; `CREATE OR REPLACE VIEW v_cobertura` = `0016`'s body + two branches. |
| `src/boe_agent/comandos/retrasos.py` (create) | Read-only reporter, the shape of `cobertura.py`. |
| `tests/db/test_concesiones_versionadas_esquema.py` (modify) | The column: generated, NOT NULL, arithmetic, closed NOT NULL set updated. |
| `tests/db/test_vistas.py` (modify) | `v_retraso_publicacion` behaviour (C2, C3, C4); the two new companions; closed set. |
| `tests/db/test_vistas_esquema.py` (modify, if it pins the view list) | |
| `tests/comandos/test_retrasos.py` (create) | The printed line, read-only, exit codes. |
| `tests/apoyo/test_puntos_de_entrada.py` (modify) | `NUMEROS` gains `"thirteen": 13`. |
| `AGENTS.md`, `docs/superpowers/specs/arquitectura.md` (modify) | Thirteen entry points, the new command in both lists. |
| `tests/bdd/features/unidades/unidad-p2-la-truncacion-va-en-la-fila.feature`, `tests/bdd/test_retrasos.py` (create) | C1, C3, C6. |
| Docs (modify) | `postproceso/01-derivadas.md`, `postproceso/IMPLEMENTATION-ORDER.md` §P2, `postproceso/04-metricas.md` §Timing, `estado-actual.md`, `AGENTS.md` state line, `PROGRESS.md` §25. |

**Task order.** 1 → 2 strictly. 3 and 4 after 2, in parallel, **neither commits**.

## Task 1: Migration `0017` and its views
- [ ] Failing tests first. Schema (`test_concesiones_versionadas_esquema.py`): after seeding a row through the file's helper, `retraso_publicacion == fecha_alta - fecha_concesion`; naming the column in an INSERT raises `psycopg.errors.GeneratedAlways`; the NOT NULL closed set gains it; a row with `fecha_alta < fecha_concesion` is **accepted** and reads negative. Views (`test_vistas.py`): seed months by direct INSERT into `concesion` and `l0_paginas` (the file has helpers; `l0_paginas.ventana` must be ISO `YYYY-MM-DD` since `0015` and needs `page_size`, `total_elements`, `registros + registros_descartados > 0`): C2 with lags `{1, 10}` → `retraso_p50 == 1`; C3 with two windows of one month fetched on different dates → `horizonte_dias` is the smaller; `p90_censurado` true when p90 ≥ horizon; C4 a month with grants but no `l0_paginas` window → `horizonte_dias IS NULL AND p90_censurado IS NULL`; tombstones excluded; the two `v_cobertura` rows with exact pairs and populations (`retraso negativo` 1/n after seeding one negative row; `ventanas del mes barridas` `2/31` for a January with two windows, `ventana = '2025-01'`); the closed set of `test_concesiones_trae_todas_sus_companeras` grows by `retraso negativo` **only** (that test filters `ventana IS NULL`; assert the month row separately).
- [ ] Write `0017` with a Spanish header (why generated, why no sign CHECK, why `percentile_disc`, the horizon formula, January 2025 figures from design §1, why `0016` is copied verbatim). `fetched_at::date` for the horizon; `ventana::date` (ISO guaranteed by `0015`); `dias_del_mes` via `date_trunc` arithmetic; `p90_censurado` = `retraso_p90 >= horizonte_dias` (NULL propagates).
- [ ] `comandos/cobertura.py`: nothing to add (no new base table). If `tests/db/test_vistas_esquema.py` pins the set of views, add `v_retraso_publicacion`.
- [ ] Run the four test files + `tests/db/test_migraciones.py`. Mutations per design C1–C5. `git diff --stat migraciones/` shows only `0017`.
- [ ] Commit.

## Task 2: The reporter, the thirteenth entry point
- [ ] Failing tests (`tests/comandos/test_retrasos.py`, the shape of `test_cobertura.py`): the printed line for a seeded month matches design §3.4 exactly (min/p50/p90/max, `horizonte N días`, `[n/d ventanas barridas]`); `· p90 CENSURADO` appears iff the mark is true; `horizonte sin ventanas barridas` when NULL; no `%` anywhere; `_main` applies no migration (a base migrated to `0016` only → exit 2 with the missing view named, nothing created); exit 0 on a full base.
- [ ] Observe `tests/apoyo/test_puntos_de_entrada.py` fail once `comandos/retrasos.py` exists (C7), then `NUMEROS["thirteen"] = 13`, `AGENTS.md` **Thirteen entry points** + `comandos.retrasos` (13) + the Commands block line `uv run python -m boe_agent.comandos.retrasos  # print v_retraso_publicacion per award month, read-only`, and `arquitectura.md` *twelve* → thirteen. Also the AGENTS.md sentence "except `--completitud`, `conciliacion` and `cobertura`" gains `retrasos`.
- [ ] Mutations per design C6, C7. Commit.

## Task 3: Gherkin — do not commit
Feature `unidad-p2-la-truncacion-va-en-la-fila.feature`, step file `tests/bdd/test_retrasos.py`, self-contained seeding, every `Then` its own `SELECT` (scenario 3 reads the printed report, which is its object): (1) every current row's `retraso_publicacion` equals the difference and the column refuses an INSERT; (2) a month with two windows fetched on different dates serves the smaller horizon and a `p90_censurado` that is true when the seeded p90 reaches it; (3) the printed line carries the horizon and `[n/d ventanas barridas]` and no `%`. Mutation-test each.

## Task 4: Docs — do not commit
`01-derivadas.md` (row + a P2 paragraph: built, generated column, the horizon, what unit 5 already had), `IMPLEMENTATION-ORDER.md` §P2 **built 2026-09-23** with done-when status, `04-metricas.md` §Timing dated note (the view exists; the benchmark and per-body slicing remain P7's), `estado-actual.md` (Built row; `0017` written, unapplied on 5433), `AGENTS.md` state line, `PROGRESS.md` §25 above §24 in the house form with placeholders `_(conductor fills in)_` for the Task 3 mutations and the suite count. Keep stale text as dated quotes.

## What this plan does not do
Apply `0017` on 5433. Push. Slice by convocante. State a statutory deadline.
