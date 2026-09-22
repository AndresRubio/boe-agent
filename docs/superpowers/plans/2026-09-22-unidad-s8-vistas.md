# Unit S8 — The serving views. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the numbers servable and auditable in the same gesture. Three plain views in
one migration: `v_concesion_rollup`, the grants surface anyone may aggregate, **without
`importe`**; `v_adjudicacion`, the contracts surface, dropping no award and folding no
unknown; and `v_cobertura`, a tall table of companions where every figure carries its
numerator, its denominator and the name of its population, and **no figure carries a
percentage**. No metric is computed here — that is P7.

**Architecture:** DDL only. `migraciones/0014_vistas.sql` creates three views and nothing
else; no table, no column, no index, no row. There is no new module in `db/`, because a view
is not a projection and nothing recomputes it. The one optional piece of Python is a
**read-only reporter** (`comandos/cobertura.py`, Task 4) that prints `v_cobertura` in the
house line format — owner decision **O-S8-2**, recommended yes, droppable whole. **`0001`–
`0013` are never edited.** **`0014` cannot be written before `0013` exists** (design DS8-7):
`v_adjudicacion` reads `contrato.nif_organo` and `organo`, and a view is validated at
creation.

**Tech Stack:** Python 3.12, `uv` only (never pip). `psycopg[binary]`. `pytest`,
`pytest-bdd`, `testcontainers` (`postgres:16-alpine`). **No new dependency** — `AGENTS.md`
requires asking before adding one. Task 1 and Task 2 add no Python at all.

Spec: [`2026-09-22-unidad-s8-vistas-design.md`](../specs/2026-09-22-unidad-s8-vistas-design.md).
Read it first; this plan implements it and does not restate its reasoning. The design's §7 is
the done-when table, and every mutation step below points at a row of it. The design's §3
holds the SQL; take the view bodies from there, not from memory.

## Global Constraints

- **S7 must have landed.** Before Step 1 of Task 1: `ls migraciones/0013_organos.sql` and
  `uv run pytest tests/db/test_organos.py -q -m db` green. If `0013` is not committed, **stop
  and say so** — this unit has nothing to build on and a view written against a guessed
  column name fails at `CREATE VIEW`, which is the right failure at the wrong time.
- **Domain names are Spanish, never translated** (`cobertura`, `libro`, `figura`, `ventana`,
  `numerador`, `denominador`, `poblacion`, `adjudicatario_sin_clave`). English only for
  lineage columns, which these views do not carry. **All comments and docstrings in
  Spanish**, matching every file you touch.
- **The comment-style guide is binding.** Module docstring ≤ 15 lines *unless the sibling you
  are mirroring is longer, in which case match the sibling and say so in the commit*. Order:
  *what it is · layer and what it does not do · `Invariantes:` · `Spec:`*. Function
  docstrings contract-first, with a `Por qué:` block of ≤ 4 lines **at the end**.
  `Transacción: del llamante.` / `No sale a la red.` are literal lines. `#:` blocks ≤ 4
  lines. **No history, no test names in a docstring, at most one spec reference per
  docstring.**
- **Nothing is pushed.** Commit locally only, by explicit path, author
  `-c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com`.
- **No network.** This unit issues zero HTTP requests. There is no `red` test in it, and no
  task may re-capture a fixture.
- **Every test is mutation-tested before it is committed:** break the production behaviour it
  pins, run it, confirm red, restore. **Mutate the sentence the operator reads**, not only
  the number in it (`pruebas.md`). **A mutation that does not bite is not a step that
  passed** — S5 shipped three that did not (`PROGRESS.md` §20); if one here does not bite,
  strengthen the assertion and record it inline in this file.
- **Assert that the wrong value is absent, not only that the right one is present.** That is
  the specific weakness that let three of S5's mutations survive.
- **A migration, once applied, is frozen — and a view's body freezes with it.** Never edit
  `0001`–`0013`. Add `0014` only. A correction after first apply is a `0015`.
- **No percentage anywhere in `0014`.** Not in a column, not in a comment's worked example
  presented as output. The pair is the contract.
- **Gherkin steps are one line each.** pytest-bdd reads one step per line and treats a
  continuation as a new, unmatched step.
- `BOE_AGENT_DSN` defaults silently to port 5432 while the dev database listens on **5433**.
  **Do not run any command of this unit against the dev database**: `0009`–`0014` are
  unapplied there and any command that applies migrations freezes six checksums at once.
  Every test uses a throwaway testcontainer.
- Test commands: `uv run pytest -q` (offline), `uv run pytest -m db -q` (needs Docker).

---

## File Structure

| File | Responsibility |
|---|---|
| `migraciones/0014_vistas.sql` (create) | The three views. Nothing else. Never edits `0001`–`0013`. |
| `tests/db/test_vistas_esquema.py` (create) | Closed-set column lists; no `importe`; plain not materialised; `ventana` is `text`. `@pytest.mark.db`. |
| `tests/db/test_vistas.py` (create) | Behaviour: row counts, no fan-out, the three states of `dominio_politica`, the denominators, the two grains, the absent soft-flag row. `@pytest.mark.db`. |
| `src/boe_agent/comandos/cobertura.py` (create, **Task 4 only**) | Read-only reporter. The **twelfth** entry point. No `argparse`, no options, applies no migration. |
| `tests/comandos/test_cobertura.py` (create, Task 4 only) | The printed sentence, the read-only discipline. `@pytest.mark.db`. |
| `tests/apoyo/test_puntos_de_entrada.py` (modify, Task 4 only) | `NUMEROS` gains `"twelve": 12`. |
| `AGENTS.md` (modify, Task 4 only) | `**Eleven entry points**` → `**Twelve**`, the new command in the list and in Commands. |
| `docs/superpowers/specs/arquitectura.md` (modify, Task 4 only) | The entry-point count and the new name. |
| `tests/bdd/features/unidades/unidad-s8-*.feature` (create) | The acceptance gates C1, C3/C4, C8. |
| `tests/bdd/test_vistas.py` (create) | Step definitions for the above, one module for the group. |
| `docs/superpowers/specs/storage/01-model.md` (modify) | §"Serving views": it names `lote` and a filter this unit refuses. |
| `docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md` (modify) | §S8's **Done when** made falsifiable; the P7 line drawn. |
| `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md` (modify) | §P7 keeps the metrics, loses the companions S8 shipped. |
| `docs/superpowers/specs/estado-actual.md` (modify) | S8's row; the frozen-migrations caveat to `0009`–`0014`. |
| `PROGRESS.md` (modify) | §21, in the shape of §20. |

**Sibling files to read before writing, all of which exist:**
`tests/db/test_convocantes_esquema.py` (the shape of a schema test that names its
constraint), `tests/db/test_convocantes.py` (behaviour tests against a testcontainer),
`tests/comandos/test_conciliacion.py` (the only read-only command with tests today),
`tests/bdd/test_convocantes.py` and
`tests/bdd/features/unidades/unidad-s5-*.feature` (the Gherkin shape),
`tests/guardas/test_importe_no_se_agrega.py` (already scans `migraciones/*.sql`; do not
duplicate it).

**Task independence.** **Task 1 is the only prerequisite.** Task 2 needs 1. Tasks **3 and 4
are independent of each other** and both need 2 (Task 4 needs only 1 to run, but its printed
figures are what Task 2 pins, so run it after). Task 5 needs whichever of 3 and 4 were done.
**Task 4 is the owner's call and may be skipped entirely**; nothing in Tasks 1–3 or 5
references it except one row of Task 5's `PROGRESS.md` entry.

---

## Task 1: Migration `0014`, and the closed sets that hold it

**Files:**
- Create: `migraciones/0014_vistas.sql`
- Test: `tests/db/test_vistas_esquema.py` (create)

**Needs:** S7's `0013`, committed.

**Interfaces:**
- Consumes: `concesion`, `cuarentena`, `l0_paginas`, `convocante_grafia` (`0007`, `0004/0005`,
  `0012`); `contrato`, `contrato_cuarentena`, `observaciones_boe` (`0010`, `0011`);
  `organo`, and `contrato`'s buyer columns (`0013`).
- Produces: views `v_concesion_rollup`, `v_adjudicacion`, `v_cobertura`. No Python name.

- [ ] **Step 1: Write the migration**

Header first, in Spanish, in the house shape: what the views are, which spec line they
implement, **which population every figure was measured on and on what date**, and what the
file deliberately does not do. A migration freezes on first apply and **a view's body freezes
with it**, so a loose figure or a sloppy predicate here can never be corrected in place.

Take every figure from design §1 and §4 and say for each which population it belongs to —
population A is the read-only development database (41,170 current `concesion` rows, January
2025, migrations `0001`–`0008`, 2026-09-22) and population B is the 47 announcement fixtures
(30 `contrato` rows, 4 of them with a masked NIF). **Never present an A figure as a B one.**

The header must also carry, because each stops being a decision on first apply:

- **(a) Why the views live in the migration stream at all**, and the price: a correction is
  a `0015`, and because `CREATE OR REPLACE VIEW` may only append columns in PostgreSQL,
  removing or reordering one needs `DROP VIEW` + `CREATE VIEW` there. Design DS8-1.
- **(b) Why `v_concesion_rollup` has no `importe`**, with the 16.7× figure and the rule from
  `02-importes.md`, and why the column rule is *every domain column except `importe`, plus
  `convocante_id`* rather than a curated list. DS8-6.
- **(c) Why the payer join is `LEFT` and uses `IS NOT DISTINCT FROM`** — an inner join makes
  the money vanish until a dimension is projected, and `=` silently nulls the 12 January
  payers whose `nivel3` is NULL (251 rows). Cite S5's correction; do not re-argue it.
- **(d) Why `v_adjudicacion` has no `nif_adjudicatario IS NOT NULL` filter.** DS8-2, with
  the measured 0 of 30 nulls and 4 of 30 masked: the filter drops awards and this corpus
  cannot see it do so.
- **(e) Why `dominio_politica` is not coalesced** — NULL, `0` and `> 0` are three different
  answers and S7 built the `0` on purpose. DS8-3.
- **(f) Why `v_cobertura` publishes no percentage**, quoting the rule `Cuota.porcentaje` in
  `db/entidades.py` already enforces: a quota over an empty population is not 0 %. DS8-4.
- **(g) Why `v_cobertura` is tall with a nullable `ventana`**, and that the two grains must
  never be summed together. DS8-5.
- **(h) Why `ventana` is never cast to `date`:** `l0_paginas.ventana` carries **no** ISO-date
  CHECK — its four sibling ledgers do — so a range value is legal there today.
- **(i) Which figures are deliberately absent**, in one list: no soft-flag row for contracts
  (one amount column), no discard row for BOE (no edge filter, by design), no `finalidad`
  (the column does not exist on `concesion`), no reconciliation (it needs the network), and
  none of the quotas whose single definition already lives in `db/convocantes.py`,
  `db/organos.py`, `db/entidades.py` or `comandos/conciliacion.py`. Design §4.2 and §4.3.

Then the DDL, exactly as design §3 writes it. Three `CREATE VIEW` statements and nothing
else — **no `CREATE INDEX`, no `ALTER`, no `INSERT`.**

- [ ] **Step 2: Write the failing schema tests**

`tests/db/test_vistas_esquema.py`, `@pytest.mark.db`, in the shape of
`tests/db/test_convocantes_esquema.py`. The `conn` fixture applies `0001`..`0014`.

Cover, one test each:

- the column set of `v_concesion_rollup` read from `information_schema.columns` is **exactly**
  design §3.1's list — a closed set that must go red both when a column is missing and when
  one appears;
- `'importe'` is **not** in that set, asserted separately so the failure message names the
  rule and not a tuple diff;
- the column set of `v_adjudicacion` is exactly §3.2's, including `adjudicatario_sin_clave`;
- `v_cobertura`'s columns are exactly `libro, figura, ventana, numerador, denominador,
  poblacion` — **and no `porcentaje`**;
- `v_cobertura.ventana` has `data_type = 'text'`, and `numerador`/`denominador` are `numeric`;
- all three appear in `information_schema.views` and **none** in `pg_matviews`;
- an `INSERT` into any of the three fails (they are not updatable), so nobody mistakes a
  serving view for a table.

- [ ] **Step 3: Run and confirm failure**

Run: `uv run pytest tests/db/test_vistas_esquema.py -q -m db`
Expected before Step 1's file exists: FAIL — `relation "v_concesion_rollup" does not exist`.
If the order forces the migration to be written first, the confirmation of failure is done by
mutation in Step 5 instead, and **say so in the commit**.

- [ ] **Step 4: Confirm the migration is well-formed and additive**

- `uv run pytest tests/db/test_migraciones.py -q -m db` — the runner accepts the new file and
  still rejects an edit to an applied one.
- `git diff --stat migraciones/` must show **only** `0014_vistas.sql` added. If it shows
  `0013_organos.sql`, stop: that is the one thing this task must not do.
- `grep -nE 'CREATE (TABLE|INDEX)|ALTER |INSERT |MATERIALIZED' migraciones/0014_vistas.sql`
  must print nothing.
- `grep -n '::date' migraciones/0014_vistas.sql` must print nothing (design C10).
- `uv run pytest tests/guardas/ -q` — the `importe` guard already scans `migraciones/*.sql`,
  so it now scans this file too. It must be green **and** you must confirm by hand that it
  does scan it: add `sum(importe)` to a comment in `0014`, watch that guard go red, remove it.
  A guard that silently skips the new file is the defect it exists to prevent.
- `uv run pytest -q -m db` whole-suite: `0014` must break nothing.

- [ ] **Step 5: Mutation-test the schema** (design §7: C1, C5, C10, C11, C12)

For each: break it, confirm red, restore.
1. Add `c.importe` to the rollup → both C1 tests red.
2. Add it as `c.importe AS importe_bruto` → the closed-set test must **still** be red. If it
   is not, the test is searching for a word instead of comparing a set; fix the test.
3. Add a `porcentaje` column to `v_cobertura` → its closed-set test red.
4. Write `ventana::date` in the grouped discard branch → Task 2's range-ventana test is where
   this bites; here, confirm at least that the view still creates, and carry the mutation
   forward to Task 2 Step 5 rather than declaring it tested.
5. Turn any view into `CREATE MATERIALIZED VIEW` → the `pg_matviews` test red. Expect the
   migration itself to fail too; **note which failed first in the commit**.
6. Edit `0013_organos.sql` and run `tests/db/test_migraciones.py -m db` → `MigracionAlterada`.
   Restore immediately.

- [ ] **Step 6: Commit** — `migraciones/0014_vistas.sql`,
  `tests/db/test_vistas_esquema.py`, by explicit path.

---

## Task 2: What the views do to rows

**Files:**
- Test: `tests/db/test_vistas.py` (create)

**Needs:** Task 1.

**Interfaces:** no production code. This task adds tests only, and the only way it changes
`0014` is if a test proves the SQL wrong — in which case `0014` is **amended before it is
ever applied to a persistent database**, and the commit says so.

- [ ] **Step 1: Write the failing tests**

`tests/db/test_vistas.py`, `@pytest.mark.db`, mirroring `tests/db/test_convocantes.py`. Every
population is built by inserting rows directly into `concesion`, `contrato`, `cuarentena`,
`l0_paginas`, `organo` and `observaciones_boe`, and **each test states in a comment where its
values come from** — the fixture corpus or the dev-database measurement, never this plan.

```python
class TestElRollupNoPierdeNiMultiplicaFilas:
    def test_una_fila_vigente_es_una_fila_de_la_vista(self, conn): ...
    def test_una_lapida_no_sale(self, conn): ...
    def test_sin_dimension_proyectada_el_dinero_sigue_entero(self, conn):
        # C2. Con `convocante_grafia` vacía la vista tiene que seguir
        # trayendo las N filas y `convocante_id` NULL, no cero filas.
        ...
    def test_el_nivel3_nulo_encuentra_su_convocante(self, conn):
        # C2. 251 de 41.170 filas de enero tienen `nivel3` NULL.
        ...

class TestElRollupNoLlevaImporte:
    def test_la_columna_no_esta_y_seleccionarla_revienta(self, conn): ...

class TestLaVistaDeAdjudicacionNoDescartaAdjudicaciones:
    def test_un_nif_nulo_sale_y_va_marcado(self, conn):
        # C3. Sintético a propósito: 0 de 30 filas de la fixtura lo traen.
        ...
    def test_un_nif_enmascarado_sale_y_va_marcado(self, conn):
        # C3. 4 de 30 en la fixtura; `****6603*`.
        ...
    def test_un_nif_bueno_no_va_marcado(self, conn): ...

class TestElDominioTieneTresEstados:
    def test_sin_fila_en_organo_es_nulo(self, conn): ...
    def test_sin_mapear_es_cero_y_no_nulo(self, conn): ...
    def test_el_nulo_y_el_cero_no_son_la_misma_fila(self, conn): ...

class TestCadaCifraTraeSuDenominador:
    def test_ningun_denominador_sale_de_la_suma_del_numerador(self, conn):
        # C6. El test corre su propia consulta independiente por cada fila.
        ...
    def test_la_cuarentena_se_divide_entre_lo_intentado(self, conn):
        # C9. 1 cuarentenada y 9 guardadas dan 1/10, nunca 1/9.
        ...
    def test_ninguna_fila_trae_porcentaje(self, conn): ...
    def test_una_poblacion_vacia_da_denominador_cero_y_no_una_fila_menos(self, conn): ...

class TestLosDosGranos:
    def test_las_ventanas_suman_la_fila_sin_ventana(self, conn): ...
    def test_una_ventana_que_no_es_una_fecha_se_sirve_igual(self, conn):
        # C10. '2025-01-01/2025-01-31' es legal en `l0_paginas`: esa
        # columna no tiene el CHECK de fecha ISO que sí tienen sus cuatro
        # hermanas.
        ...
    def test_la_completitud_del_sumario_toma_la_ultima_observacion(self, conn): ...

class TestLasCompaneras:
    def test_concesiones_trae_sus_cuatro(self, conn): ...
    def test_contratos_no_trae_bandera_blanda(self, conn):
        # C8. No hay segunda columna de importe que comparar; un 0/30
        # afirmaría que la comprobación se hizo.
        ...
    def test_cada_vista_de_servicio_tiene_libro_en_cobertura(self, conn):
        # C13. Se enumera `information_schema.views`.
        ...
```

- [ ] **Step 2: Run and confirm failure**

Run: `uv run pytest tests/db/test_vistas.py -q -m db`
Expected: FAIL. Write the tests before reading `0014` again, so that a test that passes
immediately is a suspect and not a success — and check each one you expected to fail did.

- [ ] **Step 3: Fix what the tests prove wrong, in `0014`, and nowhere else**

If a test is red because the SQL is wrong, amend `0014` — it has been applied to no
persistent database, so it is still editable, and this is the last task at which that is
true. If a test is red because the test is wrong, fix the test and **say which in the
commit**. Do not add a fourth view, a column or an index to make a test pass.

- [ ] **Step 4: Run and confirm pass**

Run: `uv run pytest tests/db/ -q -m db`
Expected: PASS, and every pre-existing `db` test still green.

- [ ] **Step 5: Mutation-test** (design §7: C2, C3, C4, C6, C7, C8, C9, C10, C13)

For each: break it in `0014`, confirm red, restore.
1. `LEFT JOIN` → `INNER JOIN` in the rollup → the no-dimension test must fail with 0 rows.
2. Join on `nivel1` alone → the row-count test must fail **upwards**. Both directions matter:
   one mutation loses rows and the other invents them.
3. `IS NOT DISTINCT FROM` → `=` → the null-`nivel3` test must fail.
4. Add `AND nif_adjudicatario IS NOT NULL` to `v_adjudicacion` → the null-NIF test must fail.
5. Drop the `LIKE '%*%'` half of `adjudicatario_sin_clave` → the masked test must fail
   **and** `contratos / adjudicatario sin clave` must move. If only one bites, the other
   assertion is checking presence rather than value; strengthen it.
6. `coalesce(o.dominio_politica, 0)` → the NULL test and the not-the-same-row test must both
   fail.
7. Make the `no atribuidos` denominator `(SELECT count(*) FROM entidad)` → C6's test must
   fail. **The percentage still looks plausible under this mutation**, which is the point.
8. Make the quarantine denominator `count(*) FROM concesion` alone → C9's test must fail.
9. Add `WHERE ventana >= '2025-01-02'` to the grouped discard branch → the sum test must fail.
10. Write `ventana::date` → the range-ventana test must fail with
    `invalid input syntax for type date`. This is Task 1 Step 5's carried-forward mutation.
11. Add a `('contratos','bandera blanda', NULL, 0, count(*), 'contratos vigentes')` branch →
    the absence test must fail.
12. Delete the `contratos / cuarentena` branch → its presence test must fail.
13. Add a fourth view `v_prueba AS SELECT 1 AS x` → C13's test must fail. Restore; it is not
    committed.

- [ ] **Step 6: Commit** — `tests/db/test_vistas.py`, plus `migraciones/0014_vistas.sql`
  **only if Step 3 amended it**, by explicit path.

---

## Task 3: The acceptance gates as Gherkin

**Files:**
- Create: `tests/bdd/features/unidades/unidad-s8-el-rollup-no-sirve-importe.feature`
- Create: `tests/bdd/features/unidades/unidad-s8-ninguna-adjudicacion-se-cae.feature`
- Create: `tests/bdd/features/unidades/unidad-s8-ninguna-cifra-sin-su-companera.feature`
- Create: `tests/bdd/test_vistas.py` (step definitions, one module for the group)

**Needs:** Task 2. **Independent of Task 4.**

**Interfaces:** consumes `0014`. No new production code.

- [ ] **Step 1: Write the features**

English keywords, Spanish domain nouns verbatim, per `pruebas.md`. **Tag the scenarios, not
the features**, with `@db`. **One line per step** — pytest-bdd reads one step per line and
treats a continuation as a new, unmatched step, which is the error S5's plan shipped.

```gherkin
Feature: el rollup no sirve importe
  @db
  Scenario: la columna facial no llega a la superficie que se agrega
    Given a current 'concesion' row whose 'importe' and 'ayuda_equivalente' differ
    When 'v_concesion_rollup' is read
    Then the row carries 'ayuda_equivalente' and the view has no 'importe' column
```

The other two, one scenario each: a current `contrato` row with a masked `nif_adjudicatario`
appears in `v_adjudicacion` flagged `adjudicatario_sin_clave`, and is not dropped; and
`v_cobertura` answers, for the `libro` of each serving view, a quarantine, an unattributed
and a discard row, each with a denominator of its own and **no percentage**.

- [ ] **Step 2: Write the step definitions**, Spanish comments and docstrings, one module for
  the group, in the shape of `tests/bdd/test_convocantes.py`.

- [ ] **Step 3: Run and confirm they pass**

Run: `uv run pytest tests/bdd/ -q -m db`

- [ ] **Step 4: Mutation-test every scenario**

Per `pruebas.md`, no exceptions: a scenario never observed failing is a promise, not a test.
Reuse Task 1 mutation 1 and Task 2 mutations 4 and 12 — one per feature — and confirm **each
named scenario** goes red, not merely that the run does.

- [ ] **Step 5: Commit** — the three feature files and the step module, by explicit path.

---

## Task 4: The read-only reporter — **only if the owner says yes** (O-S8-2)

**Files:**
- Create: `src/boe_agent/comandos/cobertura.py`, `tests/comandos/test_cobertura.py`
- Modify: `tests/apoyo/test_puntos_de_entrada.py`, `AGENTS.md`,
  `docs/superpowers/specs/arquitectura.md`

**Needs:** Task 1. **Independent of Task 3.** **Skippable whole** — if the owner declines,
skip to Task 5 and record the decision there.

**The case, and it is measured:** the views need no command to exist, because the migration
runner every command already calls applies them. But **there is no `psql` on this machine**
(`command not found`, 2026-09-22), so a view nobody can read is a figure nobody can state,
and the house format for a published figure — `numerador/denominador [poblacion]` — lives in
Python and nowhere else.

**Interfaces:**
- Consumes: `db.conexion.conectar`, `db.migraciones.{EsquemaIncompleto, exigir_tablas}`.
- Produces: `python -m boe_agent.comandos.cobertura`. A script, not a CLI: no `argparse`, no
  options, no window.
- **Applies no migration and writes nothing** — the third read-only mode of the project,
  after `barrido --completitud` and `comandos/conciliacion.py`. Applying a migration freezes
  its checksum forever, comments included; that gesture stays the owner's.
- **Nothing imports this module.**

- [ ] **Step 1: Observe the entry-point guard failing, twice, before editing anything**

Write `src/boe_agent/comandos/cobertura.py` **first**, then run:

Run: `uv run pytest tests/apoyo/test_puntos_de_entrada.py -q`

Expected: FAIL, twice, in this order, and **both must be seen**:
1. With `AGENTS.md` still saying `Eleven`: the count mismatch, eleven against twelve names.
2. After `AGENTS.md` says `Twelve` but before the test file is touched: `NUMEROS` has no
   `"twelve"`.

Then add `"twelve": 12` to `NUMEROS`. If S7 has not yet moved the count to eleven, **stop and
say so** — two units moving the same count in one tree is how it ends up moving in one
document and not the others, twice on this repository's record.

- [ ] **Step 2: Write the failing tests**

`tests/comandos/test_cobertura.py`, `@pytest.mark.db`, in the shape of
`tests/comandos/test_conciliacion.py`:

```python
class TestSoloLee:
    def test_no_aplica_migraciones(self, ...): ...
    def test_con_el_esquema_a_medias_dice_que_falta_y_sale_distinto_de_cero(self, ...): ...
    def test_no_escribe_ni_una_fila(self, ...): ...

class TestLaFraseQueLeeElOperador:
    def test_cada_cifra_sale_con_su_denominador(self, capsys, ...): ...
    def test_cada_cifra_nombra_su_poblacion(self, capsys, ...): ...
    def test_ninguna_linea_trae_un_porcentaje_sin_su_par(self, capsys, ...): ...
    def test_una_poblacion_vacia_dice_sin_denominador_y_no_cero_por_ciento(self, capsys, ...): ...
    def test_las_lineas_por_ventana_van_rotuladas_con_su_ventana(self, capsys, ...): ...
    def test_sale_con_cero_aunque_la_cobertura_sea_mala(self, ...):
        # Un 7,148 % de no atribuidos es una cifra publicada, no un fallo.
        ...
```

**Every assertion must check the wrong value is absent, not only that the right one is
present.** Three of S5's Task 4 mutations survived that exact weakness.

- [ ] **Step 3: Implement**

Mirror `comandos/conciliacion.py`'s read-only `_main`: `conectar`, `exigir_tablas` on the
tables the views need, `SELECT * FROM v_cobertura ORDER BY libro, figura, ventana NULLS
FIRST`, print, `conn.rollback()`, close in a `finally`. Reuse `db.entidades.Cuota` and its
`porcentaje` rather than formatting a ratio by hand — that is where "a quota over an empty
population is not 0 %" is already decided, and a second formatter is a second definition.
`_main`'s docstring carries the literal `No sale a la red.` and a `Por qué:` of ≤ 4 lines
saying why it never applies migrations. **Exit 0 always.**

- [ ] **Step 4: Update the three places that claim eleven**

`tests/apoyo/test_puntos_de_entrada.py` (Step 1), `AGENTS.md` (count, list, and a Commands
line beside `comandos.organos`), `docs/superpowers/specs/arquitectura.md`. **All three in
this commit.** A count living in three documents and moving in two is this repository's
recorded failure mode, three times over now.

- [ ] **Step 5: Run and confirm pass**

Run: `uv run pytest tests/apoyo/test_puntos_de_entrada.py tests/comandos/ -q -m db`
Then: `grep -rn 'if __name__ == "__main__"' src/ | wc -l` → **12**, and read the twelve names
to confirm they are the twelve `AGENTS.md` lists. Keep the `== "__main__"`: the looser grep
matches `comandos/__init__.py`'s own docstring.

- [ ] **Step 6: Mutation-test**

1. Revert `AGENTS.md` to `Eleven` → the entry-point test must fail. Restore.
2. Remove `"twelve"` from `NUMEROS` → the same test fails differently. Restore.
3. Delete the denominator from a printed line, leaving the percentage → its test must fail.
4. Swap a `poblacion` for another line's → the population test must fail. `4/30` and `4/26`
   are different claims.
5. Make `_main` call `migraciones.aplicar` → the read-only test must fail. **This is the
   point of the task**: a reporter that applies migrations freezes six checksums on the one
   database that keeps data, silently, the first time someone runs it to look at a number.
6. Make `_main` exit non-zero when a quota is below 100 % → the exit-code test must fail.
7. Print `0 %` for an empty population instead of `sin denominador` → its test must fail.

- [ ] **Step 7: Commit** — `src/boe_agent/comandos/cobertura.py`,
  `tests/comandos/test_cobertura.py`, `tests/apoyo/test_puntos_de_entrada.py`, `AGENTS.md`,
  `docs/superpowers/specs/arquitectura.md`, by explicit path.

---

## Task 5: Amend what this unit settles, and what it found stale

**Files:** `docs/superpowers/specs/storage/01-model.md`,
`docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md`,
`docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md`,
`docs/superpowers/specs/estado-actual.md`, `PROGRESS.md`.

**Needs:** Task 3, and Task 4 if it was done.

**Interfaces:** none — this task produces corrections, not code.

- [ ] **Step 1: Correct `01-model.md` §"Serving views".** Three errors, amended in the style
  that file already uses for the `-> entidad` and `convocante` amendments — say what it said
  before and why it changed, never silently overwrite.
  - It says `v_adjudicacion` is *"lots where `nif_adjudicatario IS NOT NULL`"*. There is no
    `lote` table; there is `contrato`, where a row **is** an award and a null or masked NIF
    means only that the key is missing. Give the measurement: 0 of 30 nulls, 4 of 30 masked.
  - It says `v_cobertura` is *"quarantine rate, unattributed share, discard counts, soft-flag
    rates"* — four rates. What is built publishes pairs and **never a rate**, and the
    soft-flag companion **does not exist for contracts**. Say why both.
  - Its `concesion` sketch still carries `finalidad`, a column that does not exist. That is
    not S8's to fix in the model's grants block, but S8 is the unit that found the serving
    consequence: **"money by `finalidad`" is not computable from what is stored.** Record it
    where the sketch is, dated.

- [ ] **Step 2: Rewrite `IMPLEMENTATION-ORDER.md` §S8's Done when.** Today it is *"every
  published figure can state its own quarantine rate, unattributed share, discard count and
  soft-flag rate"* — a sentence no test can fail, because "every published figure" names no
  population. Replace it with design §7's clauses, **each naming something that can fail**,
  and say plainly which companions **do not exist and why** (contracts have no soft flag; BOE
  has no discard count), so a later reader does not read an absent row as a bug. Add the
  dependency line: **S8 requires S7**, since `0014` reads `organo`.

- [ ] **Step 3: Narrow `postproceso/IMPLEMENTATION-ORDER.md` §P7.** It currently owns both
  the metrics and their companions. S8 delivered the companions and the two populations; P7
  keeps every metric and the enforcement that no metric renders without joining
  `v_cobertura`. Amend its **Done when** so it points at `v_cobertura` rather than implying
  P7 will define coverage figures of its own — a second definition of "unattributed share" is
  the defect S8 exists to prevent.

- [ ] **Step 4: Correct `estado-actual.md`.** Add S8's row to the Built table. Amend the
  frozen-migrations caveat from `0009`–`0013` to `0009`–`0014`. If Task 4 was done, the entry
  points move to twelve there too.

- [ ] **Step 5: Record the unit in `PROGRESS.md` §21**, as §20 records S5: the commit table,
  what it delivers, **the figures with their populations and denominators**, what the plan
  and design said that executing them contradicted, and — the line the section exists to
  carry — that `0014` is applied to no persistent database, so the unit closes **on a
  demonstration, not on a run**. **Do not copy this plan's or the design's figures as if they
  were a run's.** State the two owner decisions and how they were answered (O-S8-1: no date
  on `v_adjudicacion`; O-S8-2: reporter or not), and that the first read of `v_cobertura` on
  real data is the owner's.

- [ ] **Step 6: Confirm nothing else claims what this unit changed.**

```bash
grep -rn 'v_concesion_rollup\|v_adjudicacion\|v_cobertura' docs/ src/ migraciones/ tests/
grep -rn 'eleven entry\|Eleven entry\|eleven of them' AGENTS.md docs/ src/
grep -rn 'lote\b' docs/superpowers/specs/storage/01-model.md
grep -rn 'finalidad' docs/superpowers/specs/storage/01-model.md
```
Every hit is either already amended by Steps 1–4, or is a new one to amend here.

- [ ] **Step 7: Commit** — the five documents, by explicit path.

---

## What this plan does not do

Named so that a later reader does not take the silence for an oversight.

- **It computes no metric.** No concentration, no HHI, no procedure mix, no timing, no
  deserted-lot rate. Those are P7, and the line is design §2.
- **It restates no figure that already has an owner in Python.** The payer and buyer
  coverages, the `forma_juridica` and UTE quotas, the reconciliation and its retained
  quarantine euros stay where they are defined. Design §4.3.
- **It adds no column, no table and no index.** If a view wants a column that does not exist,
  the answer is that it cannot be computed from what is stored — design §4.2 lists them —
  never an `ALTER TABLE` smuggled into a serving unit.
- **It does not materialise anything.** Design §5 measures why: 24.8 ms for the rollup's
  projection over 41,170 rows, 10.2 ms for the aggregates, 0.3 ms for the per-ventana group.
- **It does not give `v_adjudicacion` a date.** `contrato` has none and S7 adds none. O-S8-1
  recommends adding `fecha_publicacion` in the next unit that touches the parser, not here.
- **It does not edit `0001`–`0013`**, including `0010`, whose §"Serving views" sibling in
  `01-model.md` it contradicts. The contradiction is amended in the document, not in the
  frozen file.
- **It applies `0014` to no persistent database.** Every test uses a throwaway container; the
  first real apply is the owner's, and it freezes `0009`–`0014` together.
- **It issues zero HTTP requests and has no `red` test.**
