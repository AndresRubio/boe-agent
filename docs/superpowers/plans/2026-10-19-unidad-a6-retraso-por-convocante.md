# A6 plan: delay per granting body, and `retrasos`' companions (2026-10-19)

Design: [`2026-10-19-unidad-a6-retraso-por-convocante-design.md`](../specs/2026-10-19-unidad-a6-retraso-por-convocante-design.md).
Branch `claude/a6-plazo-legal-606346`, on `main` `a40ff6d`. Every task writes its failing test
first, sees it red for the right reason, makes it green, then mutates the code once per new test
and sees that test red (restored byte-identical, `touch`ed, `PYTHONDONTWRITEBYTECODE=1`).
Commit by explicit path, trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Task 1: `0038`, the view

- `migraciones/0038_retraso_convocante.sql`: `CREATE VIEW v_retraso_convocante` (design DA6-1).
- `db/migraciones.py` `MIGRACION_DE_RELACION`: `v_retraso_convocante` → `0038`.
- Tests in `tests/db/test_retraso_convocante.py`: per-body quantiles (`{1, 10}`), grant without a
  body absent, closed version not counted, horizon and mark equal the month's, `NULL` without a
  window, bodies + no-body = month total; the chat's schema text unchanged by `0038`.
- Mutations: `percentile_cont`; drop `AND c.valid_to IS NULL`; drop `WHERE r.convocante_id IS NOT
  NULL`; `coalesce(..., false)` on the mark; `max` for `min` is not available here (the horizon is
  read from `v_ventanas_barridas`), so instead read the horizon of a fixed month.

## Task 2: the reporter

- `comandos/retrasos.py`: `Lectura(meses, por_convocante, companeras)` read in one transaction
  with `leer_varias`; `lineas_retrasos(lectura)`: month lines, then one section per month, then
  `metricas.lineas_companeras("concesiones", …)`. `TABLAS_EXIGIDAS` gains `v_retraso_convocante`,
  `convocante`, `convocante_grafia`, `v_cobertura`.
- `web/app.py` keeps calling `lineas_retrasos(leer_retrasos(conn))`.
- `pregunta/esquema.RELACIONES_PAGINAS` and `despliegue/roles_demo.sql`'s generated block gain the
  view (regenerated, not hand-edited, where a tool exists).
- Tests in `tests/comandos/test_retrasos.py` (the three month-line tests now read the first lines),
  `tests/web/test_forma.py` and `tests/web/test_paginas.py`.
- Mutations: order by `convocante_id` only; `MAXIMO_FILAS` off by one; the footer count; `sí`/`no`
  swapped; companions dropped; the header's `n/N` with the wrong numerator.

## Task 3: docs and register

`AGENTS.md` (migrations line: `0038` written, not applied; next new is `0039`), `estado-actual.md`,
`01-derivadas.md` and `04-metricas.md` notes, `pendientes.md` (A6 done but A6b; O-8 apply `0038`),
`PROGRESS.md` §68 above §67, the full offline suite, a critical review, merge into `main`.
