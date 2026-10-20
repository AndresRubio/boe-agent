# A8b plan: a period for `v_cobertura` (`0036`), `cobertura [AAAA-MM [AAAA-MM]]`, split companions

Design: [`../specs/2026-10-17-unidad-a8b-cobertura-periodo-design.md`](../specs/2026-10-17-unidad-a8b-cobertura-periodo-design.md).
Branch `a8b-cobertura-periodo`, cut from `main` `6b49579`. Tests first; each new test seen red
under one valid mutation and the file restored byte-identical (`shasum` before and after, `touch`
after restoring, `PYTHONDONTWRITEBYTECODE=1`). Commit by explicit path.

## Task 1. `0036_cobertura_periodo.sql` and its database tests

1. Failing tests for design §4's database bullets: no setting gives `0032`'s rows plus exactly
   the new row; a covering period gives the same numbers with the suffix on exactly the
   periodised rows; an empty period; the per-month split and sum; `convocatoria sin ruta
   clasificada` across two months; the quarantine record with two open rows; the withdrawn
   grant whose award day moved; the shared lot kept whole; the contract without an announcement
   in L0; queue and observation days; the `''` case after a `SET LOCAL` transaction ends.
2. `MARCA_DEL_PERIODO` (in `comandos/cobertura.py`) and its text test against `v_periodo.marca`.
3. `migraciones/0036_cobertura_periodo.sql`: `v_periodo` gains `marca` (appended), then
   `v_cobertura` re-created from `0032`'s body with only the period predicate (DA8b-4's forms)
   and DA8b-5's row. A header in the style of `0033`, stating DA8b-1 to DA8b-5 and why.
4. The guards: `test_definiciones_vigentes.py`, `test_cobertura_texto.py`,
   `test_ventanas_barridas_texto.py`, `test_vistas*.py`, `test_periodo.py`, the chat's schema
   text and `cobertura_de` (unchanged), `test_roles_demo.py`.

## Task 2. Reporters and pages

1. Move `Periodo`, `leer_periodo`, `PeriodoNoValido` and the two setting names to
   `dominio/periodo.py`; `metricas` re-exports what `web/app.py` imports.
2. `metricas`: under a period, each book's companions split into `(del periodo)` and
   `(de todo lo cargado, no tienen fecha)` by the suffix; unfiltered output unchanged apart from
   the new row; exit 2 naming `0036` when a period is set and no row carries the suffix.
   `NOTA_COMPANERAS_CON_PERIODO` and `con_periodo` go.
3. `cobertura [AAAA-MM [AAAA-MM]]` and `/cobertura?desde=&hasta=` with its 400 page, the two
   leading lines under a period, `leer_varias`.
4. Tests in `tests/comandos`, `tests/web`, `tests/pregunta`, `tests/bdd` as they apply.

## Task 3. Controller

Clone check (design §5 on a clone of 5433 with `0034`–`0036` applied), docs (`pendientes.md` A8b
done, the new R item for `0033`'s per-row `current_setting`, C8's list four short, O-7 with
`0036`), PROGRESS §61, full suite, adversarial review, merge.
