# Unit A8 — plan, 2026-10-16

Design: [`../specs/2026-10-16-unidad-a8-periodo-design.md`](../specs/2026-10-16-unidad-a8-periodo-design.md).
Branch `a8-periodo`, worktree `.claude/worktrees/a8-periodo`, from `main` `4efe6d6`.

Rules for every task (`AGENTS.md`, `pruebas.md`): failing test first; each new test seen red
under one mutation of the code it guards, then the code restored byte-identical (`touch` the
file after restoring; run pytest with `PYTHONDONTWRITEBYTECODE=1`); a mutation that makes a
migration fail to apply proves nothing. Commit by explicit path, author
`AndresRubio <2109109+AndresRubio@users.noreply.github.com>`, trailer
`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never connect to 5433 or any live
API. Run tests with `uv run pytest` from the worktree, foreground, Bash timeout 600000.

## Task 1 — freeze `0032`; migration `0033_periodo.sql`; its `db` tests

1. `tests/db/test_migraciones_congeladas.py`: add the `0032` line (its `_checksum`; 5433's
   `migracion` table holds 32 rows since 2026-10-16) and update the docstring's count/date;
   delete `tests/db/test_cuarentena_por_registro_y_reflejo_texto.py`; update `pruebas.md`'s two
   mentions (the list of surviving `*_texto.py` files and "`0001`–`0031`").
2. `migraciones/0033_periodo.sql`: `v_periodo`, `v_anuncio_publicado`, and the nine
   `v_metrica_*` re-created from their last definitions (`0019`, `0027`, `0029`; find each with
   `tests/apoyo/migracion_texto.ultima_que_define_vista`) plus only the period predicate, per
   design DA8-2/DA8-3. Header comment in the house style (what, why, the design §).
3. Tests, in `tests/db/test_periodo.py` (new) — design §3's list, seeded with the existing
   helpers of `tests/db/test_metricas.py`. The "same rows as before" test compares each view
   with no setting against the same view with a period covering every seeded date AND against
   a fixture whose expected rows are computed by the existing behaviour tests (those must stay
   green untouched).
4. `tests/db/test_definiciones_vigentes.py` must pass unedited. If one of its rules does not
   fit (e.g. "every UNION branch starts with libro"), stop and report rather than editing it.
5. `despliegue/roles_demo.sql` / `pregunta/esquema.py`: if a test shows the pages or chat role
   cannot read a metric view because of the helper views, fix the grants there (generated
   block + test) — do not add the helpers to the chat's relations.

## Task 2 — `metricas [AAAA-MM [AAAA-MM]]`

`comandos/metricas.py`: argument parsing (exit 2 with the usage on a malformed month,
`desde > hasta`, or more than two arguments); `leer_metricas(conn, periodo=None)` via
`lectura.leer_varias` in one transaction, issuing the two `SET LOCAL` first (values from
`datetime.date`, never from raw text); the period block (DA8-4) built from `v_cobertura`'s
`ventanas del mes barridas` and `completitud del sumario` rows in range, reusing
`comandos/ficha.py`'s formatting rather than copying it; the companions' header under a
period. Keep `lineas_informe`'s existing callers working (web, tests). Tests in
`tests/comandos/test_metricas.py` (and a new class if clearer).

## Task 3 — the web

`/metricas?desde=&hasta=` (DA8-6), 400 on malformed; `base.html` loses `· ene–feb 2025`;
`web/forma.py` renders the period block and the new companions' header. Tests in
`tests/web/`.

## Task 4 — documents (controller)

`pendientes.md` (O-1 and O-4 done; A8 done for the metrics with A8b/A8c left; B8 half done;
O-7: apply `0033` on 5433), `estado-actual.md`, `postproceso/04-metricas.md` note,
`arquitectura.md` if the entry point's usage line is listed, `AGENTS.md` current-state block,
`PROGRESS.md` §55 above §54.
