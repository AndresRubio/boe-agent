# Unit S9c — Several winners in one lot — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep every winner of a lot as its own current contract, count a shared lot's money once, and close winners a re-read announcement no longer lists.

**Architecture:** The parser reads each winner's own amount. Migration `0029` defines the winner key once (`clave_adjudicatario`), widens `contrato_vigente_unico` to it, appends lot columns to `v_adjudicacion`, and re-creates the contract money views and `v_cobertura` on the money partition of design §2.2. `db/contratos.py` and `proyeccion_boe` move to the new grain, guard duplicate keys and close absent winners per lot. `organos`, `ficha` and `metricas` read the new columns. Design: `docs/superpowers/specs/2026-10-01-unidad-s9c-varios-adjudicatarios-design.md` — **read §2 in full before starting any task.**

**Tech Stack:** Python 3.12+, psycopg, PostgreSQL (tests in a container), pytest.

## Global Constraints

- Migrations `0001`–`0028` are applied and frozen: **never edit them**. Every schema change goes in `migraciones/0029_varios_adjudicatarios.sql`. Migrations never contain `DELETE`.
- Winner key, verbatim: `clave_adjudicatario(nif text, nombre text)` returns `nombre` when `nif IS NULL OR nif LIKE '%*%'`, else `upper(nif)`; `IMMUTABLE`; used by every place that needs the key (index, Python SQL, views, ordering). Ordering by it uses `COLLATE "C"`.
- Money partition, verbatim from design §2.2: total = `sum(importe_lote) FILTER (WHERE representa_al_lote)`; sin clave = total's filter `AND lote_sin_clave`; compartidos = total's filter `AND adjudicatarios_del_lote > 1 AND NOT lote_sin_clave`; own with key = `sum(importe_propio) FILTER (WHERE NOT adjudicatario_sin_clave)`. Identity own + sin clave + compartidos = total. "Shared" is written `adjudicatarios_del_lote > 1`.
- `CREATE OR REPLACE VIEW` may only append columns: existing columns keep name, order and type.
- `tests/guardas/test_importe_no_se_agrega.py` scans raw text, comments included: no `sum(`/`avg(`/`min(`/`max(` followed by a bare `importe`.
- Every ratio printed as a pair; no bare percentage.
- No network, no live request, nothing against the dev database on 5433 (tests use their own container).
- Code, comments and messages in Spanish, matching the surrounding files; docstrings carry a "Por qué".
- Tests: `PYTHONDONTWRITEBYTECODE=1 uv run pytest -q -p no:cacheprovider …`, Bash timeout 600000, foreground; never poll a background run with `until tail | grep`. After restoring a mutation, `touch` the file; BSD `sed -i` can silently no-op, so a mutation that stays green must be re-checked.
- Commits by explicit path: `git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit …`, message ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

---

### Task 1: The parser reads each winner's own amount

**Files:** `src/boe_agent/parseo/anuncios.py`; tests in `tests/parseo/test_anuncios.py`; new fixtures `tests/fixtures/boe/anuncios/BOE-B-2025-2696.xml` and `BOE-B-2025-1075.xml`.

**Fixtures:** the controller supplies both files, copied byte-for-byte from L0, at `.superpowers/sdd/2026-10-01-unidad-s9c-varios-adjudicatarios/fixtures/`. Copy them into the fixtures directory unchanged.

- [ ] **Step 1: Failing tests.** 2696 parses to 35 contracts; lot 1 has 7 winners each at `Decimal('91200000.00')`. 1075 lot 1 has two winners with `26174725.00` and `26255000.00` matched to the right names (read the fixture to see which contract is whose). A synthetic announcement with per-contract values where one winner's contract has no value → `ContratoEnCuarentena` with invariant `sin_importe`. A lot with only a lot-level value gives it to every winner. **Keys unchanged:** for every existing fixture, the `(documento_id, lote, adjudicatario_raw, nif_adjudicatario)` tuples equal those produced before this task (compute them with the old code first and pin them in the test).
- [ ] **Step 2:** Run; fail. **Step 3: Implement** design §2.2 "Parser": match a winner's group and a value's group on the segments between root and field (`L.C`); lot-level value fallback; `sin_importe` on a missing per-contract value; unmatched values into `parcial`. Bump `PARSER_VERSION`. Do not change how `lote`, name or NIF are extracted.
- [ ] **Step 4:** All `tests/parseo` and `tests/bdd` pass. **Step 5: Mutations:** match by order instead of segments; drop the lot-level fallback; drop the `sin_importe` branch. Each red; restore; `touch`.
- [ ] **Step 6: Commit** `S9c, tarea 1: el parser lee el importe de cada contrato, no el del lote`.

### Task 2: The new grain in `contrato`, the duplicate guard, and closing the absent

**Files:** `migraciones/0029_varios_adjudicatarios.sql` (create; this task writes only the function and the index), `src/boe_agent/db/contratos.py`, `src/boe_agent/comandos/proyeccion_boe.py`; tests in `tests/db/test_contratos.py`, `tests/db/test_contratos_esquema.py`, `tests/comandos/test_proyeccion_boe.py`, a new `tests/db/test_varios_adjudicatarios_esquema.py`.

- [ ] **Step 1: Failing tests.**
  - Schema: two winners in one lot coexist as current rows; the same NIF in different case or a different name for one NIF collides; two different masked NIFs with different names coexist; `clave_adjudicatario` returns the name for NULL and masked NIFs and `upper(nif)` otherwise.
  - `guardar_contrato`: two winners of one lot → 2 × `nuevo`, then a re-run → 2 × `sin_cambios` with zero writes.
  - `proyectar_ventana` with the 2696 fixture (Task 1): 35 current rows, re-run writes nothing. Duplicate parsed keys in one announcement → one `sin_adjudicatarios` quarantine row naming the key, nothing written. Absent winner in a re-read lot → closed, reported in `retirados`; a winner replaced by a new key in the same lot → `sustituidos`; a lot that disappears → all its rows closed; a lot with a rejected row (S9b path) → untouched while other lots of the same announcement are still closed correctly; parser-quarantine path → closes nothing; a clean re-run issues no `UPDATE`.
  - `Resultado` and the range summary carry `retirados` and `sustituidos`.
- [ ] **Step 2:** Fail. **Step 3: Implement** design §2.1 exactly. In `0029`: header (the owner's decisions DS9c-1/-3/-4/-5, the measurements of design §1, that `0010`'s comment on the grain is superseded), `CREATE FUNCTION clave_adjudicatario … IMMUTABLE`, `DROP INDEX contrato_vigente_unico`, `CREATE UNIQUE INDEX contrato_vigente_unico ON contrato (documento_id, coalesce(lote,'-'), clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)) WHERE valid_to IS NULL`. Leave a clearly marked place at the end of the file for Task 3's views.
- [ ] **Step 4:** Tests pass; run `tests/db/test_contratos*.py tests/comandos/test_proyeccion_boe.py tests/bdd tests/guardas`. **Step 5: Mutations:** key without `upper`; masked NIF treated as NIF; `cerrar_ausentes` touching a lot with a rejected row; always issuing the `UPDATE`. Each red; restore; `touch`.
- [ ] **Step 6: Commit** `S9c, tarea 2: un contrato vigente por anuncio, lote y adjudicatario`.

### Task 3: Money once per lot in the views

**Files:** `migraciones/0029_varios_adjudicatarios.sql` (append), a new `tests/db/test_varios_adjudicatarios_texto.py`, new cases in `tests/db/test_vistas.py` and `tests/db/test_metricas.py`; reword `tests/db/test_procedimiento_texto.py` (:97, :125), `tests/db/test_metricas_nif_adjudicatario_texto.py` (:42), `tests/db/test_importe_cero_texto.py` (companion population).

- [ ] **Step 1: Failing tests.** On fixtures covering every case (single winner with key, single keyless, shared with keys, shared all keyless, 0,00 lot, lot-less): the five appended `v_adjudicacion` columns; the money identity own + sin clave + compartidos = total in `v_metrica_concentracion_organo` per organ and overall; `v_metrica_procedimiento.lotes` counts lots including lot-less ones; `v_metrica_solapamiento.euros_compartidos` lists each shared lot once; every `v_cobertura` row change of design §2.2, including "withdrawing one winner from a live lot retires no money" and a lot with all keys closed counting once at its largest last-version amount. Text test: each re-created body equals its previous definer's with exactly the listed changes; `v_adjudicacion`'s first `LIKE` is still the mask predicate; `tests/db/test_metricas_texto.py`'s rules hold on the new metric bodies.
- [ ] **Step 2:** Fail. **Step 3: Implement** design §2.2 "`v_adjudicacion`", "The partition", "Where it applies" (views only) and "`v_cobertura`". Reword the pinned text tests the way P5b did ("la define, y las posteriores sólo la extienden hasta `0029`, que …").
- [ ] **Step 4:** Tests pass; run `tests/db/test_vistas*.py tests/db/test_metricas*.py tests/db/test_*_texto.py tests/guardas tests/dominio/test_mascara.py`. **Step 5: Mutations:** sum `importe_lote` without `representa_al_lote`; shared written as `importe_propio IS NULL`; `dinero retirado` at the key grain; drop `lote_sin_clave` from the sin-clave filter. Each red; restore; `touch`.
- [ ] **Step 6: Commit** `S9c, tarea 3: el dinero de un lote compartido cuenta una vez`.

### Task 4: `organos`, `ficha` and `metricas` read the new columns

**Files:** `src/boe_agent/db/organos.py`, `src/boe_agent/db/ficha.py`, `src/boe_agent/comandos/ficha.py`, `src/boe_agent/comandos/metricas.py`, their tests.

- [ ] **Step 1: Failing tests.** `organos` sums the total from `v_adjudicacion` and counts winner rows; `ficha` of a NIF with one own lot and one shared lot prints `n` = 2 rows, own euros = the own lot only, and a "compartidos" block with the shared lot's document, lot, winners and `importe_lote`; own-euro orderings put `NULL` last; `metricas` prints `euros_compartidos` for both views.
- [ ] **Step 2:** Fail. **Step 3: Implement** design §2.2 for these readers; relabel the ficha euro column so it names own money.
- [ ] **Step 4:** Tests pass; run `tests/db/test_organos*.py tests/db/test_ficha.py tests/comandos tests/bdd`. **Step 5: Mutations:** ficha sums `importe_adjudicacion`; organos sums per row; metricas omits `euros_compartidos`. Each red; restore; `touch`.
- [ ] **Step 6: Commit** `S9c, tarea 4: organos, ficha y metricas leen el dinero por lote`.

### Task 5: Cleanup, re-projection and documents (controller)

- [ ] Full suite, two foreground runs.
- [ ] Final whole-branch review; fixes; merge.
- [ ] On 5433: the design §2.3 delete (abort unless 213), `proyeccion_boe 2025-01-01 2025-02-28`, `organos`, `cobertura`, `metricas`; check the expectations of §2.3.2.
- [ ] `PROGRESS.md` §40 (BOE January–February 2025, S9b, S9c), header, suite count; dated notes in `ingestion/IMPLEMENTATION-ORDER.md` §9 and `estado-actual.md`; design status lines.
