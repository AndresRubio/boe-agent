# Unit S9d — One contract, several winners, no lots — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Count `BOE-B-2025-385`'s shared contract once, add the tests S9c left out, and make `ficha` and `metricas` name a missing `0029`.

**Architecture:** The parser groups lot-less entries that name the same contract under the first entry's index (`anuncios_l1/6`). `db/lectura.py` learns `clave_adjudicatario(text,text)` → `0029` and both readers check it. No migration. Design: `docs/superpowers/specs/2026-10-01-unidad-s9d-contrato-compartido-design.md` — **read it in full before starting.**

**Tech Stack:** Python 3.12+, psycopg, PostgreSQL (tests in a container), pytest.

## Global Constraints

- Migrations `0001`–`0029` are applied and frozen: **never edit them**. S9d adds no migration.
- Winner key: `clave_adjudicatario(nif, nombre)` in SQL is the only definition; Python never re-implements it.
- `tests/guardas/test_importe_no_se_agrega.py` scans raw text, comments included: no `sum(`/`avg(`/`min(`/`max(` followed by a bare `importe`.
- Every committed BOE fixture has fabricated awardee and signature names (owner decision D7-7, enforced by `tests/fixtures/test_fixtura_boe.py`); use the repo's `Sustituidor` (`tests/fixtures/sustitucion_boe.py`); match winners by NIF in tests.
- No network, no live request, nothing against the dev database on 5433 (tests use their own container).
- Code, comments and messages in Spanish, matching the surrounding files; docstrings carry a "Por qué".
- Tests: `PYTHONDONTWRITEBYTECODE=1 uv run pytest -q -p no:cacheprovider …`, Bash timeout 600000, foreground; never poll a background run with `until tail | grep`. After restoring a mutation, `touch` the file; BSD `sed -i` can silently no-op, so a mutation that stays green must be re-checked.
- Commits by explicit path: `git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit …`, message ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never `git stash`.

---

### Task 1: The parser groups a lot-less contract's winners, and the tests S9c left out

**Files:** `src/boe_agent/parseo/anuncios.py`; `tests/parseo/test_anuncios.py`; new fixture `tests/fixtures/boe/anuncios/BOE-B-2025-385.xml` (controller supplies the raw file at `.superpowers/sdd/2026-10-01-unidad-s9d-contrato-compartido/fixtures/BOE-B-2025-385.xml`; substitute names per D7-7 and register it like S9c registered 2696 and 1075); `tests/comandos/test_proyeccion_boe.py` (or a new focused module if that file is the better home); whatever whole-directory fixture tests need their counts updated (`tests/fixtures/test_fixtura_boe.py`, `tests/db/test_contratos.py::TestLaFixturaEnteraEntra`, `tests/db/test_adjudicatarios.py`, `tests/db/test_metricas.py`, `tests/db/test_vistas.py` …) — any figure they assert must be computed from stored rows or derived and explained, never copied from a run.

- [ ] **Step 1: Failing tests.**
  - 385 fixture → 2 contracts, both `lote == "1"`, each `Decimal("2017174.00")`, NIFs `B78891421` and `A81608077`.
  - The same fixture with the second entry's contract id changed (`esDONES/2024/0002`, in both blocks) → lots `"1"` and `"2"`, as today.
  - Every other fixture: keys `(documento_id, lote, adjudicatario_raw, nif_adjudicatario)` and amounts unchanged (extend S9c's pinned list with 385's two keys; nothing else moves).
  - A winner listed at lot level (`R.L.f`) in a lot whose values exist only per contract (`R.L.C.f`) → `ContratoEnCuarentena` with `sin_importe`.
  - Template B: a winners block and a values block whose roots are `5` and `6` (build it by renumbering a real fixture's two blocks) parse to the same contracts and amounts as the original.
  - `proyectar_ventana`: duplicate keys through a **name-only** pair (two entries, no NIF, same name) and through a **masked** pair (two entries, masked NIFs, same name) → one `sin_adjudicatarios` quarantine row naming the key, nothing written.
  - DB: the 385 fixture projected → one lot with `adjudicatarios_del_lote = 2`, exactly one `representa_al_lote`, `importe_lote = 2017174.00`; the `v_cobertura` money total counts it once.
- [ ] **Step 2:** Run; fail (the tests that pass on the old code by construction — the distinct-id variant, unchanged keys, template B — say so in the report).
- [ ] **Step 3: Implement** design §2.1: read the winners block's second-level headers (`R.N` with label `Contrato <id>` / `Lote <n>`); when they are `Contrato`, map each `N` to the first `N` with the same stripped id and use it as `lote`. Amount matching keeps using each entry's own segments. Bump `PARSER_VERSION` to `anuncios_l1/6` with a dated line in its comment.
- [ ] **Step 4:** All `tests/parseo`, `tests/fixtures`, `tests/bdd`, `tests/comandos/test_proyeccion_boe.py` and the DB fixture tests pass. **Step 5: Mutations:** group by amount instead of id; group across `Lote` headers too; use the last `N` instead of the first; make the duplicate guard compare `nif_adjudicatario` instead of the SQL key (a name-only pair then slips through). Each red; restore; `touch`.
- [ ] **Step 6:** Full suite as two foreground runs (`tests/db`, then the rest). **Commit** `S9d, tarea 1: los adjudicatarios de un mismo contrato sin lotes comparten lote, y las pruebas que S9c dejó fuera`.

### Task 2: `ficha` and `metricas` name a missing `0029`

**Files:** `src/boe_agent/db/lectura.py`, `src/boe_agent/db/ficha.py`, `src/boe_agent/comandos/ficha.py`, `src/boe_agent/comandos/metricas.py`; their tests.

- [ ] **Step 1: Failing tests.** On a base migrated to `0028` (copy migrations `< 0029` as the existing `test_sin_0024…` pattern did): `ficha <NIF>`, `ficha <texto>` and `metricas` exit 2 and print `clave_adjudicatario(text,text) (migración 0029)`; on a full base they behave as today.
- [ ] **Step 2:** Fail. **Step 3: Implement:** add `"clave_adjudicatario(text,text)": "0029"` to `MIGRACION_DE_FUNCION`; check it in both readers' preflight through `CONSULTA_FUNCIONES_AUSENTES` and `nombrar_ausentes`, before any `SELECT` that reads a `0029` column. `ficha` already checks its search functions; the NIF path must check too.
- [ ] **Step 4:** Tests pass; run `tests/comandos tests/db/test_ficha*.py tests/db/test_metricas*.py tests/db/test_lectura*.py tests/bdd`. **Step 5: Mutations:** leave the function out of `metricas`' check; leave it out of the `ficha` NIF path. Each red; restore; `touch`.
- [ ] **Step 6:** Full suite as two runs. **Commit** `S9d, tarea 2: ficha y metricas nombran 0029 si falta`.

### Task 3: Records, review, merge, 5433 (controller)

- [ ] `docs/superpowers/registros/`: the S9c deletion script and its outputs, a README; the 385 deletion script once written.
- [ ] Final whole-branch review; fixes; merge locally (do not push).
- [ ] On 5433: `proyeccion_boe 2025-01-01 2025-02-28` (expectation in design §2.2.1); the 1-row delete (§2.2.2); `cobertura`, `metricas` (§2.2.3).
- [ ] `PROGRESS.md` §41, header, suite count; dated note in `estado-actual.md`; design status line.
