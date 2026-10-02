# Unit S9e — A partly written announcement — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `v_cobertura` counts each BOE announcement once in the quarantine share, names the quarantined announcements that still have a current contract, and `proyeccion_boe` tells a partly written announcement apart: the day guard ignores it, the range guard keeps counting it.

**Architecture:** Migration `0030` redefines `v_cobertura` only: one row changed, one added, every other row copied from `0029`. `proyeccion_boe` gains a `parciales` counter (a subset of `cuarentenados`) plumbed through `Resultado`, the resumen, both guards and the printed lines. Design: `docs/superpowers/specs/2026-10-02-unidad-s9e-cuarentena-parcial-design.md`. **Read it in full before starting.**

**Tech Stack:** Python 3.12+, psycopg, PostgreSQL (tests in a container), pytest.

## Global Constraints

- **Frozen migrations:** `0001`–`0029` are applied and frozen; never edit them. S9e adds exactly one migration, `migraciones/0030_cuarentena_parcial.sql`, which never DELETEs.
- **Exact view texts:**
  - The changed row is `('contratos', 'cuarentena', NULL, …)`.
    - Its numerator is `count(DISTINCT documento_id)` of `contrato_cuarentena WHERE resuelta_en IS NULL`.
    - Its denominator is `count(DISTINCT documento_id)` over the `UNION` of current `contrato` (`valid_to IS NULL`) and open `contrato_cuarentena`.
    - Its population is literally `'anuncios del BOE intentados (con contrato vigente o cuarentena abierta, cada uno una vez)'`.
  - The added row is `('contratos', 'cuarentena con contrato vigente', NULL, …)`, placed right after it.
    - Its numerator is the open-quarantine announcements that also have a current contract.
    - Its denominator is the open-quarantine announcements.
    - Its population is literally `'anuncios en cuarentena abierta (con algun contrato vigente: lotes escritos en esta u otra pasada, o versiones anteriores que siguen vigentes)'`.
- **`parciales`:**
  - **Meaning:** an announcement quarantined through the rejected-lot path (`if rechazados:`) after at least one of its lots came back from `guardar_contrato` in the same pass, written or already current and unchanged (`sin cambios`). It is a subset of `cuarentenados`.
  - **Day guard:** it fires on `cuarentenados - parciales == formalizaciones`.
  - **Range guard:** it keeps comparing the full `cuarentenados`.
  - **Printed text:** the parenthesis in `_informar` becomes `({reabiertas} de ellas ya se habían dado por resueltas, {parciales} con lotes escritos)`.
- **Guard script:** `tests/guardas/test_importe_no_se_agrega.py` scans raw text, comments included. No `sum(`/`avg(`/`min(`/`max(` may be followed by a bare `importe`.
- **No live access:** no network, no live request, nothing against the dev database on 5433 (tests use their own container).
- **Spanish:** code, comments and messages are in Spanish, matching the surrounding files. Docstrings carry a "Por qué".
- **Running tests:**
  - Use `PYTHONDONTWRITEBYTECODE=1 uv run pytest -q -p no:cacheprovider …`, with Bash timeout 600000, in the foreground. Never poll a background run with `until tail | grep`.
  - After restoring a mutation, `touch` the file. BSD `sed -i` can silently no-op, so re-check any mutation that stays green.
- **Commits:**
  - Commit by explicit path with `git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit …`.
  - The message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  - Never `git stash`.

---

### Task 1: `0030` — the quarantine share counts each announcement once

**Files:**
- New `migraciones/0030_cuarentena_parcial.sql`, with a Spanish header in the style of `0029` saying what changes and why. It has one `CREATE OR REPLACE VIEW v_cobertura (libro, figura, ventana, numerador, denominador, poblacion) AS`: `0029`'s body with the one row changed and the one row added.
- New `tests/db/test_cuarentena_parcial_texto.py`, modelled on `tests/db/test_varios_adjudicatarios_texto.py`.
- `tests/db/test_varios_adjudicatarios_texto.py`: relax `test_0029_es_la_ultima_que_define_cada_una` for `v_cobertura` only, the way `tests/db/test_procedimiento_texto.py` was relaxed when `0029` came.
- `tests/db/test_vistas.py`: a new class for the behaviour.
- Any test pinning the migration count or the latest migration: find them with `grep -rn "0029" tests`.

- [ ] **Step 1: Failing tests.**
  - **Text test:** pin `0030`'s rows against `0029`'s, row by row. Use `FILAS_CAMBIADAS = {'cuarentena': <new text>}` and `FILAS_ANADIDAS = [<companion row text>]`, inserted right after `cuarentena`. Everything else is equal.
  - **Behaviour test** (DB container, through the real tables), on these announcements:
    - A: fully quarantined. It has an open row and no contract.
    - B: partly written. It has one current contract and an open `contrato_incoherente` row.
    - C: clean. It has current contracts only.
    - D: stale. It has a current contract from an earlier pass and an open parser-quarantine row.
    - E: resolved, without a contract. It has only a resolved quarantine row.
    - F: resolved, with a contract. It has a current contract and a resolved row.

    Expected rows:
    - `cuarentena` = **3 / 5**: open A, B, D; attempted A, B, C, D, F. The 0029 formula gives 3 / 7, with B and D counted twice. **Recompute this figure from the fixture you actually build and say the derivation in a comment.** It must not be copied from a run.
    - `cuarentena con contrato vigente` = **2 / 3** (B and D).
    - With no open quarantine, `cuarentena con contrato vigente` is `0 / 0`.

    Build the rows through `db/contratos.py`'s `guardar_contrato`, `poner_en_cuarentena` and `marcar_cuarentena_resuelta` where possible, as the existing `test_vistas.py` classes do.
- [ ] **Step 2:** Run the tests and confirm they fail.
- [ ] **Step 3: Implement** `0030`.
- [ ] **Step 4:** Run `tests/db/test_vistas.py`, `tests/db/test_*_texto.py`, `tests/db/test_migraciones*.py` (or wherever the migration list is pinned), `tests/comandos/test_cobertura.py` and `tests/comandos/test_metricas.py`; all pass.
- [ ] **Step 5: Mutations.** Each must go red. Restore after each and `touch` the file.
  - Put the denominator back to the sum.
  - Drop `resuelta_en IS NULL` from the union's quarantine branch.
  - Drop `resuelta_en IS NULL` from the companion's numerator.
- [ ] **Step 6:** Run the full suite as two foreground runs: `tests/db`, then `--ignore=tests/db`. **Commit** with the message `S9e, tarea 1: 0030, la cuota de cuarentena de contratos cuenta cada anuncio una vez y nombra los que siguen con contrato vigente`.

### Task 2: `proyeccion_boe` counts `parciales`; the day guard ignores them

**Files:** `src/boe_agent/comandos/proyeccion_boe.py`; `tests/comandos/test_proyeccion_boe.py`. The existing helper `_rechazar_el_lote` there makes a lot fail in the database.

- [ ] **Step 1: Failing tests.**
  - **`proyectar_ventana`:**
    - One announcement with a rejected lot and a good lot gives `cuarentenados == 1`, `parciales == 1` and `contratos == 1`.
    - One announcement with every lot rejected gives `cuarentenados == 1` and `parciales == 0`.
    - A parser quarantine gives `parciales == 0`.
    - A repeated-key quarantine gives `parciales == 0`.
  - **Day guard** (pure function):
    - `formalizaciones=2, cuarentenados=2, parciales=1` does **not** raise.
    - `parciales=0` raises as today.
    - Its default `parciales=0` keeps every existing call valid.
  - **Range guard** (pure function):
    - Above the threshold it raises whatever `parciales` is.
    - Its message names `P de ellas con lotes escritos` when `P > 0`.
    - The value is stored on `ParadaDelRango`.
  - **Printed lines:**
    - The per-window line carries the new parenthesis.
    - The one-window stderr line names `P`.
    - The end-of-range line names `P` when `P > 0`.
    - `_RESUMEN_CERO` has `parciales`.
    - Exact-string tests that change are updated, not loosened.
- [ ] **Step 2:** Run the tests and confirm they fail.
- [ ] **Step 3: Implement** design §2.2.
  - Count lots written per announcement in the `for contrato in salida` loop. In `if rechazados:`, add to `parciales` only when that count is `> 0`.
  - Add `parciales` to `Resultado` (after `reabiertas`), to `_RESUMEN_CERO`, to the resumen sum, to both guards (keyword, default `0`), to `ParadaDelRango` and to the three printed lines.
  - Update the docstrings that describe the day guard's contract.
- [ ] **Step 4:** Run `tests/comandos/test_proyeccion_boe.py`, `tests/bdd` and `tests/comandos`; all pass.
- [ ] **Step 5: Mutations.** Each must go red. Restore after each and `touch` the file.
  - `parciales += 1` whenever `rechazados` is non-empty.
  - `parciales` counted on the parser-quarantine path.
  - The day guard back to `cuarentenados == formalizaciones`.
  - The range guard comparing `cuarentenados - parciales`.
- [ ] **Step 6:** Run the full suite as two runs. **Commit** with the message `S9e, tarea 2: proyeccion_boe cuenta los anuncios con lotes escritos y en cuarentena; la guarda de día no los cuenta como día entero`.

### Task 3: Review, merge, 5433, records (controller)

- [ ] Run the final whole-branch review, fix what it finds, and merge locally (do not push).
- [ ] On 5433:
  - Run `proyeccion_boe 2025-01-01 2025-02-28`. It applies `0030` and is expected to report all `sin cambios`.
  - Run `cobertura`. Expected: `cuarentena 0 / 1,238`, and `cuarentena con contrato vigente` printed `sin denominador`.
- [ ] Update the docs:
  - `PROGRESS.md`: add §42, update the header and the suite count, and close the §40 known-limit line;
  - `estado-actual.md`: add a dated note;
  - the design: update its status line.
