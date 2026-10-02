# Unit S9f — Tidy-up — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give `dinero retirado` a deterministic "last version", and close the deferred review minors listed in design §1. No figure moves.

**Architecture:**
- Migration `0031` redefines `v_cobertura` with `0030`'s body. The only change is `version_id DESC` added as a tie-break in the two `ORDER BY`s that feed `dinero retirado`.
- The other items are test-only, except for one source change: `buscar` uses `db/lectura.py::exigir_funciones`.
- Design: `docs/superpowers/specs/2026-10-02-unidad-s9f-limpieza-design.md`. **Read it in full before starting.**

**Tech Stack:** Python 3.12+, psycopg, PostgreSQL (tests in a container), pytest.

## Global Constraints

- **Migrations:** `0001`–`0030` are applied and frozen; never edit them. S9f adds exactly one migration, `migraciones/0031_desempate_dinero_retirado.sql`, and it never DELETEs.
- **The view change:** in `0031`'s `v_cobertura`, the two `dinero retirado` rows change only their inner `ORDER BY`:
  - `ORDER BY cod_concesion, valid_from DESC, version_id DESC`
  - `ORDER BY documento_id, coalesce(lote, '-'), clave_adjudicatario(nif_adjudicatario, adjudicatario_raw), valid_from DESC, version_id DESC`

  Every other character of the view body is `0030`'s. Mark each changed row with a trailing comment `-- \`0031\` (S9f): desempate`, in the style of `0029`/`0030`'s row comments.
- **`buscar`'s message:** `buscar` must print `no se puede buscar: faltan funciones en la base: <función> (migración NNNN), …` and exit 2.
- **Raw-text guard:** `tests/guardas/test_importe_no_se_agrega.py` scans raw text, comments included. No `sum(`/`avg(`/`min(`/`max(` may be followed by a bare `importe`.
- **No live data:** no network, no live request, nothing against the dev database on 5433 (tests use their own container).
- **Style:** code, comments and messages in Spanish, matching the surrounding files. Docstrings carry a "Por qué". Every figure a test asserts is derived, never copied from a run.
- **Running tests:**
  - Use `PYTHONDONTWRITEBYTECODE=1 uv run pytest -q -p no:cacheprovider …`, in the foreground, with a Bash timeout of 600000. Never poll a background run.
  - `tests/db` takes about 600 s. Run it as `tests/db --ignore=tests/db/test_vistas.py` plus `tests/db/test_vistas.py`, then `--ignore=tests/db`.
  - After restoring a mutation, `touch` the file. BSD `sed -i` can silently no-op, so recheck any mutation that stays green.
- **Commits:**
  - Commit by explicit path with `git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit …`.
  - End the message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  - Never `git stash`.

---

### Task 1: `0031` — `dinero retirado` breaks ties by `version_id`

**Files:**
- `migraciones/0031_desempate_dinero_retirado.sql` (new, with a Spanish header in the style of `0030`);
- `tests/db/test_desempate_dinero_retirado_texto.py` (new, modelled on `tests/db/test_cuarentena_parcial_texto.py`);
- the "later definers" lists that `0031` trips. Find them with `grep -rn "0030_cuarentena_parcial.sql" tests`. They include `tests/db/test_varios_adjudicatarios_texto.py` and `tests/db/test_cuarentena_parcial_texto.py`.
  - Extend each list with `0031`.
  - Add one comment where each list is pinned: *"lista a propósito: cada migración que redefine la vista la añade aquí y trae su propia prueba fila a fila (diseño S9f, 7b)"*.
- `tests/db/test_vistas.py` (new class).
- Any test that pins the latest migration or the migration count.

- [ ] **Step 1: Failing tests.**
  - **Text test:** `FILAS_CAMBIADAS` holds the two `dinero retirado` rows; there are no added rows.
  - **Behaviour test, for each ledger (`contrato`, `concesion`):**
    - Build one key with two **closed** versions that share `valid_from`, one of them zero-length (`valid_to = valid_from`), with different amounts and no current version.
    - Build them through the real tables. A direct `INSERT` with explicit `valid_from`/`valid_to` is acceptable here, because no repo function writes a zero-length version; say so in a comment.
    - Assert the `dinero retirado` numerator equals the amount of the version with the higher `version_id`.
    - Then do the same with the two amounts inserted in the opposite order, so the expected figure follows insertion order and not amount.
- [ ] **Step 2:** Run the new tests and confirm they fail.
- [ ] **Step 3:** Implement `0031`.
- [ ] **Step 4:** Run `tests/db/test_*_texto.py`, `tests/db/test_vistas.py`, `tests/comandos/test_cobertura.py` and `tests/comandos/test_metricas.py`; all pass.
- [ ] **Step 5: Mutation.** Drop `version_id DESC` from each row in turn.
  - Report honestly whether the behaviour test goes red. Without the tie-break, Postgres may still return the same row by plan accident.
  - If it stays green, say so. Keep the text test as the guard.
  - Restore and `touch` afterwards.
- [ ] **Step 6:** Run the full suite in three parts. **Commit** with the message `S9f, tarea 1: 0031, dinero retirado desempata la última versión por version_id`.

### Task 2: The test minors and `buscar`'s message

**Files:**
- `src/boe_agent/comandos/buscar.py`;
- its tests: `grep -rn "funciones de búsqueda" tests`;
- `tests/db/test_metricas.py`;
- `tests/comandos/test_proyeccion_boe.py`;
- `tests/db/test_vistas.py`.

- [ ] **Step 1: Failing tests.**
  - **6a:** in `test_metricas.py` (around line 495), assert `sum(f[4] for f in servidas) == len(_lotes_guardados(conn))`. Keep the `< 70` line with its comment as the reason.
  - **6b:** `buscar`'s tests pin `faltan funciones en la base:` in place of `faltan las funciones de búsqueda:`. Keep the `no se puede buscar:` prefix and exit 2.
  - **6c:** add unit tests of `_ConexionQueAnota.escrituras()` (or a helper extracted from it):
    - `"WITH x AS (UPDATE contrato SET … RETURNING 1) SELECT * FROM x"` is a write;
    - `"-- nota\nUPDATE contrato SET …"` is a write;
    - `"SELECT 1 -- UPDATE"` is not;
    - `"SELECT actualizado_en FROM t"` is not (no false match inside a word).
- [ ] **Step 2:** Run them and confirm they fail.
- [ ] **Step 3: Implement.**
  - `buscar` calls `exigir_funciones(conn, tablas=TABLAS_EXIGIDAS, firmas=list(FUNCIONES_EXIGIDAS))` in place of its own check. Remove imports that are no longer used.
  - `escrituras()` strips line and block comments, then matches `\b(INSERT|UPDATE|DELETE)\b`, case-insensitive. Use the approach of `tests/db/test_entidades.py:1457-1475`.
  - **7a:** in `test_sin_cuarentena_abierta_la_companera_es_cero_entre_cero`, resolve A, B and D through `db/contratos.py::marcar_cuarentena_resuelta`, not the raw `UPDATE`.
- [ ] **Step 4:** Run `tests/comandos`, `tests/db/test_metricas.py`, `tests/db/test_vistas.py`, `tests/bdd` and `tests/guardas`; all pass.
- [ ] **Step 5: Mutations.** Each must go red. Restore after each and `touch` the file.
  - Put `escrituras()` back to `startswith`.
  - Make `buscar` print its old message.
- [ ] **Step 6:** Run the full suite in three parts. **Commit** with the message `S9f, tarea 2: buscar nombra lo que falta como ficha y metricas; las pruebas aplazadas (cifra exacta de lotes, escrituras dentro de WITH, cuarentenas resueltas por su función)`.

### Task 3: Docs, review, merge, 5433 (controller)

- [ ] Item 5: the S9e design status and `PROGRESS.md` say S9e is pushed.
- [ ] Run the final whole-branch review, fix what it finds, and merge locally. Do not push.
- [ ] On 5433:
  - run `proyeccion_boe 2025-01-01 2025-02-28`, which applies `0031`;
  - run `cobertura`, and check both `dinero retirado` rows are unchanged.
- [ ] Update `PROGRESS.md`: add §43, update the header and the suite count. Add a dated note to `estado-actual.md` and update the design status line.
