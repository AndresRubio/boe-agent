# Unit S9b — Awards published at 0,00 euros — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Store BOE awards published at 0,00 euros as published, name them beside every contracts figure, and stop one rejected lot from dropping the rest of its window.

**Architecture:** Migration `0028` relaxes the amount CHECK to `>= 0` under a new name, widens the closed quarantine-reason set by one, and appends one `contratos` companion row to `v_cobertura`. `proyeccion_boe.proyectar_ventana` catches `ContratoIncoherente` per announcement and quarantines it instead of failing the window. Design: `docs/superpowers/specs/2026-09-30-unidad-s9b-importe-cero-design.md`.

**Tech Stack:** Python 3.12+, psycopg, PostgreSQL (tests in a container), pytest.

## Global Constraints

- Migrations `0001`–`0027` are applied and frozen: **never edit them**. Every change goes in `migraciones/0028_importe_cero.sql`.
- New CHECK name `contrato_importe_no_negativo`: `importe_adjudicacion >= 0 AND importe_adjudicacion <> 'NaN' AND importe_adjudicacion < 'Infinity'`. `contrato_importe_positivo` no longer exists after `0028`.
- `contrato_cuarentena_invariante_conocido` becomes `invariante IN ('xml_ilegible', 'sin_adjudicatarios', 'sin_importe', 'contrato_incoherente')`, same name.
- `v_cobertura` in `0028` = `0027`'s body character for character (comments may differ), then one row: `SELECT 'contratos', 'lote adjudicado en 0,00 euros', NULL, count(*) FILTER (WHERE importe_adjudicacion = 0)::numeric, count(*)::numeric, 'lotes vigentes (filas vigentes de contrato)' FROM v_adjudicacion`. No `;` inside any literal. No other view re-created.
- `tests/guardas/test_importe_no_se_agrega.py` scans raw text, comments included: no `sum(`/`avg(`/`min(`/`max(` followed by a bare `importe`.
- No parser change. No network. No live request. Nothing against the dev database on 5433 (tests use their own container).
- Code, comments and messages in Spanish, matching the surrounding files; docstrings carry a "Por qué".
- Run tests with `PYTHONDONTWRITEBYTECODE=1 uv run pytest -q -p no:cacheprovider …`, Bash timeout 600000, foreground. After restoring a mutation, `touch` the file. macOS BSD `sed -i` can silently no-op: a mutation run that stays green must be re-checked.
- Commits: author `AndresRubio <2109109+AndresRubio@users.noreply.github.com>` (`git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit …`), trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Commit by explicit path.

---

### Task 1: Migration `0028` and the tests that pin the schema

**Files:**
- Create: `migraciones/0028_importe_cero.sql`, `tests/db/test_importe_cero_texto.py`, `tests/db/test_importe_cero_esquema.py`
- Modify: `src/boe_agent/db/contratos.py` (`_CHECKS_DE_LA_FUENTE` and its comment), `tests/db/test_contratos_esquema.py`, `tests/db/test_contratos.py`

**Interfaces:**
- Produces: constraint `contrato_importe_no_negativo`; invariant value `'contrato_incoherente'`; `v_cobertura` row `('contratos', 'lote adjudicado en 0,00 euros')`.

- [ ] **Step 1: Failing tests.**
  - `test_importe_cero_texto.py`, modelled on `tests/db/test_ruta_convocatoria_texto.py`: the previous definer of `v_cobertura` found by search (not by name); `cuerpo_de_vista(0028)` starts with the previous body (comments stripped, `tests/apoyo/migracion_texto.py`); the added part has exactly one `UNION ALL` and one `SELECT 'contratos', 'lote adjudicado en 0,00 euros'`; `0028` re-creates no view other than `v_cobertura`; it drops `contrato_importe_positivo` and adds `contrato_importe_no_negativo` with `>= 0`, `'NaN'` and `'Infinity'`.
  - `test_importe_cero_esquema.py` (container DB with all migrations): a `contrato` row at `0` is accepted; `-1`, `'NaN'`, `'Infinity'` each fail naming `contrato_importe_no_negativo`; a `contrato_cuarentena` row with `invariante = 'contrato_incoherente'` is accepted and `'otra_cosa'` fails naming `contrato_cuarentena_invariante_conocido`; `v_cobertura` returns the new row with numerator = count of vigente lots at 0 and denominator = count of vigente lots, over a fixture with one lot at 0 and two above.
  - Update `test_contratos_esquema.py`: the `"0"` case leaves the rejected list (it is accepted now, covered above); `"-1"` expects `contrato_importe_no_negativo`; `test_ni_nan_ni_infinito_entran` expects the new name. `test_ninguna_queda_sin_clasificar` must pass with the renamed entry in `_CHECKS_DE_LA_FUENTE`.
  - Update `test_contratos.py`: `test_un_importe_de_cero_es_ContratoIncoherente` becomes `test_un_importe_negativo_es_ContratoIncoherente` (use `-1`; a `Contrato` can be built directly with a negative `Decimal`); `test_y_la_conexion_sigue_usable_despues` triggers with `-1`; add `test_un_importe_de_cero_se_guarda` (returns the "nuevo" outcome and the row reads back `Decimal('0.00')`).
- [ ] **Step 2:** Run the new and updated files; they fail.
- [ ] **Step 3: Implement** `0028`: header explaining the owner's decision (2026-09-30), the measurement (1,648 contracts parsed from January and February 2025, 42 at 0,00 in 19 announcements, 25 in *acuerdo marco* announcements, the rest concessions and zero-cost services), that `0010`'s comment "un contrato adjudicado en cero no es un dato" is superseded, and why the name changes. Then `ALTER TABLE contrato DROP CONSTRAINT contrato_importe_positivo, ADD CONSTRAINT contrato_importe_no_negativo CHECK (…)`; the same drop/add for `contrato_cuarentena_invariante_conocido`; then `CREATE OR REPLACE VIEW v_cobertura …` as the Global Constraints say. In `db/contratos.py` rename the entry in `_CHECKS_DE_LA_FUENTE` and fix the comment that calls a zero amount a BOE anomaly.
- [ ] **Step 4:** Tests pass; also run `tests/db/test_contratos*.py tests/db/test_vistas*.py tests/db/test_*_texto.py tests/guardas tests/db/test_metricas*.py`.
- [ ] **Step 5: Mutations** (each red, then restore and `touch`): `>= 0` → `> 0` in `0028`; drop `'contrato_incoherente'` from the new invariant set; change the companion's `= 0` to `> 0`.
- [ ] **Step 6: Commit** `S9b, tarea 1: 0028 admite el importe 0,00 publicado y lo nombra en v_cobertura`.

### Task 2: `proyeccion_boe` quarantines a rejected announcement and goes on

**Files:**
- Modify: `src/boe_agent/comandos/proyeccion_boe.py`
- Test: the existing projection tests (find them with `grep -rln proyectar_ventana tests`), plus new cases there

**Interfaces:**
- Consumes: `'contrato_incoherente'` (Task 1); `db_contratos.ContratoIncoherente`, `db_contratos.poner_en_cuarentena`, `anuncios.ContratoEnCuarentena(documento_id, invariante, detalle, parcial)`.

- [ ] **Step 1: Failing tests** (container DB, all migrations):
  - A synthetic formalization whose one lot says "Valor de la oferta seleccionada: 0,00 euros" projects to one `contrato` row at `0.00`, 0 quarantined, no fallo (build the text from an existing fixture in `tests/fixtures/boe/anuncios/` by replacing the amount).
  - A window with three announcements where `guardar_contrato` raises `ContratoIncoherente` for lot `2` of the second one (monkeypatch a wrapper that raises for that lot and delegates otherwise): lots 1 and 3 of the second announcement and all lots of the first and third are written; exactly one `contrato_cuarentena` row for the second announcement with `invariante = 'contrato_incoherente'` and `detalle` containing `lote 2` and the constraint name; `Resultado.cuarentenados == 1`; the range summary has `fallos == 0` for that window.
  - Running the same window twice leaves one pending quarantine row (idempotence through `poner_en_cuarentena`), and the announcement is not counted in `resueltas`.
  - `ContratoIncoherente` is no longer in `_FALLOS_DE_VENTANA`.
- [ ] **Step 2:** Fail. **Step 3: Implement** in `proyectar_ventana`: collect rejected lots per announcement while writing the others; if any, call `poner_en_cuarentena` once with `ContratoEnCuarentena(documento_id, 'contrato_incoherente', '; '.join(f'lote {lote}: {constraint}'), None)`, count it in `cuarentenados` (and `reabiertas` as the parser path does), skip the resolve step for it. Remove `ContratoIncoherente` from `_FALLOS_DE_VENTANA` and update that comment and the module docstring ("lo que adjudica y no se entiende va a cuarentena" now also covers a lot the database rejects). `ContratoIncoherente`'s message already carries `documento_id lote N: constraint`; take the constraint from `exc.__cause__.diag.constraint_name` or add attributes to the exception, whichever is cleaner, and say why.
- [ ] **Step 4:** Tests pass; run every projection test file and `tests/db/test_contratos*.py`.
- [ ] **Step 5: Mutations:** re-add `ContratoIncoherente` to `_FALLOS_DE_VENTANA` and re-raise; `break` instead of continuing the announcement's lots; mark the announcement resolved anyway. Each red; restore; `touch`.
- [ ] **Step 6: Commit** `S9b, tarea 2: un lote que la base rechaza pone su anuncio en cuarentena y la ventana sigue`.

### Task 3: Re-projection and documents (controller)

- [ ] After merge: `proyeccion_boe 2025-01-01 2025-02-28` on 5433 (applies `0028`), then `organos`, `cobertura`, `metricas`; record the figures.
- [ ] `PROGRESS.md` §40 (BOE January and February 2025 in production, and S9b), header state line, suite count; dated notes in `docs/superpowers/specs/ingestion/IMPLEMENTATION-ORDER.md` §9 and `estado-actual.md`; the design's status line.
- [ ] Full suite, two foreground runs (`tests/db`, then the rest).
