# Unit S7 — The `organo` payer dimension and `dominio_politica`. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give BOE's buyer a row. The buyer reaches L1 for the first time (it is in no
column of `contrato` today), one `organo` row per published `nif_organo`, every observed
`(nombre, nuts, departamento)` retained beside it, and a `dominio_politica` derived from a
mapping **published as data** whose unmapped case is an explicit, counted value and never a
null. Recomputed from the current rows of `contrato` by upsert, never versioned, never
`DELETE`d, never touching the network.

**Architecture:** `convocante`'s shape, one ledger over, minus the normaliser — BOE
publishes a payer NIF, so there is no key to derive and no new `dominio/` key module. What
S5 did not need and this does: a parser change, because `contrato` carries no buyer at all
(design §1.7). `parseo/anuncios.py` extracts the buyer; `0013_organos.sql` adds five
nullable buyer columns to `contrato` by `ALTER TABLE`, creates `organo` and `organo_grafia`,
and closes S5's open finding F6 on `convocante_grafia`; `db/contratos.py` persists the
buyer; `dominio/dominio_politica.py` reads `datos/dominio_politica.csv`; `db/organos.py`
projects; `comandos/organos.py` is the **eleventh** entry point. **`0012` is never edited**,
and `contrato` gains columns but no foreign key in either direction.

**Tech Stack:** Python 3.12, `uv` only (never pip). `psycopg[binary]`. `pytest`,
`pytest-bdd`, `testcontainers` (`postgres:16-alpine`). Stdlib only in `dominio/` — `csv`
and `importlib.resources` are stdlib. **No new dependency** — `AGENTS.md` requires asking
before adding one.

Spec: [`2026-09-22-unidad-s7-organo-design.md`](../specs/2026-09-22-unidad-s7-organo-design.md).
Read it first; this plan implements it and does not restate its reasoning. The design's §5
is the done-when table, and every mutation step below points at a row of it.

## Global Constraints

- **Domain names are Spanish, never translated** (`organo`, `grafia`, `nif_organo`,
  `dominio_politica`, `departamento`). English only for lineage columns. **All comments and
  docstrings in Spanish**, matching every file you touch.
- **The comment-style guide is binding.** Module docstring ≤ 15 lines *unless the sibling
  you are mirroring is longer, in which case match the sibling and say so in the commit* —
  `db/convocantes.py` is 19 and S5 recorded the contradiction rather than resolving it at
  random. Order: *what it is · layer and what it does not do · `Invariantes:` · `Spec:`*.
  Function docstrings contract-first, with a `Por qué:` block of ≤ 4 lines **at the end**.
  `Transacción: del llamante.` / `Transacción: commitea por dentro.` / `No sale a la red.`
  are literal lines. `#:` blocks ≤ 4 lines. **No history, no test names in a docstring, at
  most one spec reference per docstring.**
- **Nothing is pushed.** Commit locally only, by explicit path, author
  `-c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com`.
- **No new runtime dependency.** `httpx` and `psycopg[binary]` are the whole list.
- **No network.** This unit issues zero HTTP requests. There is no `red` test in it, and no
  task may re-capture a fixture.
- **Every test is mutation-tested before it is committed:** break the production behaviour
  it pins, run it, confirm red, restore. **Mutate the sentence the operator reads**, not
  only the number in it (`pruebas.md`). **A mutation that does not bite is not a step that
  passed** — S5 shipped three that did not (PROGRESS §20); if one here does not bite,
  strengthen the assertion and record it inline in this file.
- **Assert that the wrong value is absent, not only that the right one is present.** That
  is the specific weakness that let three of S5's mutations survive.
- **A migration, once applied, is frozen.** **Never edit `0001`–`0012`**, including `0012`,
  including for finding F6 — F6 is closed *by* `0013` (design §4.5). Add `0013` only.
- **Gherkin steps are one line each.** pytest-bdd reads one step per line and treats a
  continuation as a new, unmatched step.
- `BOE_AGENT_DSN` defaults silently to port 5432 while the dev database listens on
  **5433**. **Do not run any command of this unit against the dev database**: `0009`–`0012`
  are unapplied there and any command applies all of them plus `0013`, freezing five
  checksums at once. Every test uses a throwaway testcontainer.
- Test commands: `uv run pytest -q` (offline), `uv run pytest -m db -q` (needs Docker).

---

## File Structure

| File | Responsibility |
|---|---|
| `migraciones/0013_organos.sql` (create) | Five nullable buyer columns on `contrato`; `organo` and `organo_grafia`; the control-character CHECK `0012` never gave `convocante_grafia`. Never edits `0001`–`0012`. |
| `src/boe_agent/parseo/anuncios.py` (modify) | Extract `1. Poder adjudicador` and `<departamento>`. `PARSER_VERSION` → `anuncios_l1/3`. Still pure. |
| `src/boe_agent/db/contratos.py` (modify) | Persist the five buyer columns. |
| `src/boe_agent/datos/dominio_politica.csv` (create) | The buyer → policy-area mapping, published as data. |
| `src/boe_agent/dominio/dominio_politica.py` (create) | Load it; `DOMINIO_SIN_MAPEAR`. Stdlib only. |
| `src/boe_agent/db/organos.py` (create) | `proyectar_organos`: the `GROUP BY` over current `contrato`, the upsert, the guards, the quotas. |
| `src/boe_agent/comandos/organos.py` (create) | `python -m boe_agent.comandos.organos`. The **eleventh** entry point. |
| `tests/apoyo/test_puntos_de_entrada.py` (modify) | `NUMEROS` gains `"eleven": 11`. It stops at `ten` today. |
| `AGENTS.md` (modify) | `**Ten entry points**` → `**Eleven entry points**`, the new command in the list and in Commands. |
| `docs/superpowers/specs/arquitectura.md` (modify) | *"ten of them"* → eleven, plus the new name. |
| `docs/superpowers/specs/storage/01-model.md` (modify) | The `organo` sketch, `dominio_politica`'s type and where it lives. |
| `docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md` (modify) | §S7 gains its **Done when**, which it does not have today. |
| `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md` (modify) | §P1 loses the half S7 delivered, keeps the half it did not. |
| `docs/superpowers/specs/estado-actual.md` (modify) | Unit 8's row says `anuncio`/`lote`; those tables do not exist. |
| `tests/parseo/test_anuncios.py` (modify) | The buyer's extraction; the closed-set test that pins `Contrato._fields`. |
| `tests/db/test_contratos_esquema.py` (modify) | The new columns and their CHECKs; the closed-set test that pins `contrato`'s columns. |
| `tests/db/test_contratos.py` (modify) | The buyer round-trips; the unchanged path still writes nothing. |
| `tests/db/test_convocantes_esquema.py` (modify) | F6's CHECK fires by name. |
| `tests/dominio/test_dominio_politica.py` (create) | The loader. Pure, no marks. |
| `tests/db/test_organos_esquema.py` (create) | Every CHECK fires, by name. `@pytest.mark.db`. |
| `tests/db/test_organos.py` (create) | Projection behaviour, guards, idempotence, quotas. `@pytest.mark.db`. |
| `tests/comandos/test_organos.py` (create) | Conductor, transaction order, the printed sentence. `@pytest.mark.db`. |
| `tests/bdd/features/unidades/unidad-s7-*.feature` (create) | The acceptance gates C1/C2, C4, C6. |
| `tests/bdd/test_organos.py` (create) | Step definitions for the above. |

**Task independence.** Tasks **1, 2 and 4** touch disjoint files and can run in any order or
in parallel. Task 3 needs 1 and 2. Task 5 needs 3 and 4. Tasks 6, 7 and 8 are strictly
sequential after 5.

---

## Task 1: Migration `0013`, and the finding `0012` left open

**Files:**
- Create: `migraciones/0013_organos.sql`
- Test: `tests/db/test_organos_esquema.py` (create),
  `tests/db/test_contratos_esquema.py` (modify),
  `tests/db/test_convocantes_esquema.py` (modify)

**Interfaces:**
- Consumes: nothing from Python.
- Produces: five nullable columns on `contrato`; tables `organo`, `organo_grafia`; one new
  CHECK on `convocante_grafia`.

- [ ] **Step 1: Write the migration**

Header first, in Spanish, in the house shape: what the tables are, which spec line they
implement, **which population every figure was measured on and on what date**, and what the
file deliberately does not do. A migration freezes on first apply, so a loose figure in it
can never be corrected. Take the figures from design §1 — 47 announcements over the two
published fixture days, 30 `contrato` rows, 26 / 18 distinct `nif_organo`, 15 / 12 distinct
departamentos, 3 of 26 NIFs under two names, 1 of 26 under two NUTS, 0 of 26 under two
departamentos, 0 of 26 masked, 0 of 26 failing `CIF` — and say for each which of the two
populations it belongs to. Never present a population-A figure as a population-B one.

The header must also carry, because each is a decision that stops being one on first apply:

- **(a) Why the buyer columns are `ALTER TABLE` on `contrato` and not an edit to `0010`.**
  `0010` is applied nowhere and is therefore still editable; it is not edited anyway.
  Design DS7-1.
- **(b) Why `nif_organo` is nullable** — 29 of 29 formalizaciones carry a buyer and 4 of 47
  announcements prove the block is optional in the template; a formalización without one is
  stored and counted, never quarantined, and `0010`'s
  `contrato_cuarentena_invariante_conocido` is a closed set this file does not reopen.
- **(c) Why `nif_organo` gets no format CHECK** although 26 of 26 match `dominio.nif.CIF` —
  the awardee column next to it deliberately admits masks, and a format CHECK frozen on the
  strength of two days is the same bet `0010`'s header refused. What it gets is
  `nif_organo <> ''` and a published count of non-matching rows.
- **(d) Why `organo` carries neither `nombre` nor `nuts`.** Design DS7-2, with the three
  NIFs named.
- **(e) Why `dominio_politica` is `integer NOT NULL` with `0` meaning unmapped**, and why
  there is no upper-bound CHECK (DS5-4's lesson: the command publishes the distinct-value
  count instead) and no FK to `finalidades` (several versions per id).
- **(f) The F6 fix, and why it is in this file.** `0012` gave `convocante` a
  `convocante_niveles_sin_control` CHECK and gave `convocante_grafia`'s four raw columns
  none, so a `\x1F` inside a raw level would be absorbed by `clave_grafia`'s encoding and
  two different raw triples could produce one key — in the table whose only job is to retain
  what the source published. `0012` cannot be corrected; `0013` adds
  `convocante_grafia_sin_control`.

Then the DDL. Shape, with every constraint **named**:

```sql
ALTER TABLE contrato
  ADD COLUMN nif_organo          text,
  ADD COLUMN organo_raw          text,
  ADD COLUMN nuts_organo         text,   -- del ÓRGANO; `lote.nuts` sería otro hecho
  ADD COLUMN departamento_codigo text,
  ADD COLUMN departamento_raw    text;

ALTER TABLE contrato
  ADD CONSTRAINT contrato_nif_organo_no_vacio
    CHECK (nif_organo IS NULL OR nif_organo <> ''),
  …una por cada una de las cinco…

CREATE TABLE organo (
  nif_organo          text PRIMARY KEY,
  departamento_codigo text,
  dominio_politica    integer NOT NULL,
  contratos_vigentes  integer NOT NULL,
  importe_adjudicacion_vigente numeric NOT NULL,
  grafias             integer NOT NULL,
  CONSTRAINT organo_nif_no_vacio CHECK (nif_organo <> ''),
  CONSTRAINT organo_sin_control CHECK (nif_organo !~ '[\x00-\x1f]'),
  CONSTRAINT organo_dominio_no_negativo CHECK (dominio_politica >= 0),
  CONSTRAINT organo_contratos_no_negativos CHECK (contratos_vigentes >= 0),
  CONSTRAINT organo_grafias_positivas CHECK (grafias >= 1),
  CONSTRAINT organo_importe_finito
    CHECK (importe_adjudicacion_vigente >= 0
       AND importe_adjudicacion_vigente <> 'NaN'
       AND importe_adjudicacion_vigente < 'Infinity')
);

CREATE TABLE organo_grafia (
  nif_organo              text NOT NULL REFERENCES organo(nif_organo),
  organo_raw              text NOT NULL,
  nuts_raw                text,
  departamento_codigo_raw text,
  departamento_raw        text,
  clave_grafia            text GENERATED ALWAYS AS (
                            organo_raw || E'\x1F' ||
                            coalesce(nuts_raw, E'\x1E') || E'\x1F' ||
                            coalesce(departamento_codigo_raw, E'\x1E') || E'\x1F' ||
                            coalesce(departamento_raw, E'\x1E')
                          ) STORED,
  veces                   integer NOT NULL,
  CONSTRAINT organo_grafia_grano PRIMARY KEY (nif_organo, clave_grafia),
  CONSTRAINT organo_grafia_sin_control
    CHECK (coalesce(organo_raw,'') || coalesce(nuts_raw,'')
        || coalesce(departamento_codigo_raw,'') || coalesce(departamento_raw,'')
           !~ '[\x00-\x1f]'),
  …no-vacío por columna, veces >= 0…
);

-- Lo que `0012` no le dio a esta tabla y no se le puede dar allí.
ALTER TABLE convocante_grafia
  ADD CONSTRAINT convocante_grafia_sin_control
    CHECK (coalesce(nivel1_raw,'') || coalesce(nivel2_raw,'')
        || coalesce(nivel3_raw,'') !~ '[\x00-\x1f]');

CREATE INDEX organo_por_dominio ON organo (dominio_politica);
```

- [ ] **Step 2: Write the failing schema tests**

`tests/db/test_organos_esquema.py`, in the shape of the existing
`tests/db/test_convocantes_esquema.py`: raw `conn.execute` inserts, each asserting the
**named** constraint rejects, never just "something failed". The `conn` fixture applies
`0001`..`0013`.

Cover, one test each: the generated `clave_grafia` rejects an `INSERT` that names it; two
grafías of one NIF differing only in `nuts_raw IS NULL` vs `nuts_raw = 'ES300'` both insert
and are two rows, and a repeat of either violates `organo_grafia_grano`; `dominio_politica
= -1` is rejected by name; `'NaN'` is rejected by `organo_importe_finito`; `grafias = 0` is
rejected; a grafía whose `nif_organo` does not exist is rejected by the FK; a raw column
containing `\x1f` is rejected by `organo_grafia_sin_control`.

In `tests/db/test_contratos_esquema.py`: extend the existing closed-set test that reads
`contrato`'s columns from `information_schema` so it expects the five new ones **and no
others** — it must go red both when a buyer column is missing and when a sixth appears.
Add one test per new `_no_vacio` CHECK, by name.

In `tests/db/test_convocantes_esquema.py`: one test that a `convocante_grafia` row with
`\x1f` in `nivel1_raw` is rejected by `convocante_grafia_sin_control`.

- [ ] **Step 3: Run and confirm failure**

Run: `uv run pytest tests/db/test_organos_esquema.py tests/db/test_contratos_esquema.py tests/db/test_convocantes_esquema.py -q -m db`
Expected before Step 1's file exists: FAIL — `relation "organo" does not exist`. If the
order forces the migration to be written first, the confirmation of failure is done by
mutation in Step 5 instead, and **say so in the commit**.

- [ ] **Step 4: Confirm the migration is well-formed and additive**

- `uv run pytest tests/db/test_migraciones.py -q -m db` — the checksum runner accepts the
  new file and still rejects an edit to an applied one.
- `git diff --stat migraciones/` must show **only** `0013_organos.sql` added. If it shows
  `0012_convocantes.sql`, stop: that is the one thing this task must not do.
- `grep -n 'REFERENCES contrato\|REFERENCES concesion' migraciones/0013_organos.sql` must
  print nothing — no FK from or to a ledger.
- `uv run pytest -q -m db` whole-suite: the `ALTER TABLE contrato` must not break any of
  unit 8's existing tests.

- [ ] **Step 5: Mutation-test the schema** (design §5, C4, C8, C11)

For each: break it, confirm red, restore.
1. Drop `organo_grafia_sin_control` → its test must fail.
2. Drop `convocante_grafia_sin_control` → the F6 test must fail. **This one is the point of
   folding F6 in**: it must be seen failing, or the finding is closed on a claim.
3. Weaken `organo_importe_finito` to `CHECK (importe_adjudicacion_vigente >= 0)` alone →
   the `'NaN'` test must fail. Measured on Postgres 16, `'NaN'::numeric >= 0` is `true`, so
   this bites. Also run the `x = x` form and see it bite, because `NaN = NaN` is `true` in
   `numeric` and that is the wrong guard someone writes.
4. Add `nombre text` to `organo` → the `information_schema` closed-set test for `organo`
   must fail.
5. Replace `coalesce(nuts_raw, E'\x1E')` with `coalesce(nuts_raw, '')` in `clave_grafia`
   → the null-vs-`'ES300'` pair test must fail. **If it does not bite, check first whether
   a `_no_vacio` CHECK makes the colliding pair unreachable** — that is exactly what
   happened to S5's equivalent mutation (PROGRESS §20, item 2). If so, record it inline
   here rather than weakening the schema to make a mutation work.

   **Ran 2026-09-22, executing Task 1: it does not bite, for exactly the reason above.**
   `TestOrganoGrafiaClaveGenerada::test_dos_grafias_de_un_nif_que_solo_difieren_en_nuts_raw_null_vs_valor`
   still passes 2/2 after the mutation, because the only way `coalesce(nuts_raw, '')` could
   collide with a real `nuts_raw` value is a row where `nuts_raw = ''`, and
   `organo_grafia_nuts_raw_no_vacio` makes that row unreachable — confirmed by inserting
   `nuts_raw=''` directly and watching it die on that CHECK, not on `organo_grafia_grano`.
   The mutation is inert on this schema, same as S5's; not strengthened, because the guard
   that neutralises it (`_no_vacio`) is itself asserted by a separate, already-mutated test
   in this task (`TestOrganoGrafiaColumnasNoVacias::test_nuts_raw_vacio_se_rechaza`).
6. Try editing `0012_convocantes.sql` and running `tests/db/test_migraciones.py -m db` →
   `MigracionAlterada`. Restore immediately. This is C11's second half and it is why F6
   could not be fixed at source.

- [ ] **Step 6: Commit** — `migraciones/0013_organos.sql`, `tests/db/test_organos_esquema.py`,
  `tests/db/test_contratos_esquema.py`, `tests/db/test_convocantes_esquema.py`, by explicit path.

---

## Task 2: The parser learns who is buying

**Files:**
- Modify: `src/boe_agent/parseo/anuncios.py`
- Test: `tests/parseo/test_anuncios.py`

**Interfaces:**
- Consumes: nothing new. `_bloque` and `_PAR` already exist and already anchor on the
  label rather than the numeric root; reuse them, do not write a second reader.
- Produces: `Contrato` gains `nif_organo`, `organo_raw`, `nuts_organo`,
  `departamento_codigo`, `departamento_raw`, all `str | None`. `PARSER_VERSION` becomes
  `"anuncios_l1/3"`.
- Stays pure: opens nothing, no network, no database.

- [ ] **Step 1: Write the failing tests**

`tests/parseo/test_anuncios.py`, beside the tests already there. Every value below is in
the fixtures; take it from the file, never from this plan, and say in a comment which file.

```python
class TestElCompradorSaleDelAnuncio:
    def test_el_nif_del_organo_sale_del_bloque_1_2(self):
        # BOE-B-2025-8957: `1.2) Número de identificación fiscal: S2804008G.`
        ...
    def test_el_nombre_y_el_nuts_salen_del_mismo_bloque(self):
        # `1.1) Nombre` y `1.8) Código NUTS` -- ES300 en ese anuncio.
        ...
    def test_el_departamento_sale_de_los_metadatos_no_del_texto(self):
        # `<departamento codigo="1820">`. Es el único sitio donde está.
        ...
    def test_un_anuncio_sin_bloque_de_poder_adjudicador_no_es_una_cuarentena(self):
        # 4 de los 47 anuncios no lo traen, y ninguno de los 4 es una
        # formalización. Un comprador ausente es un `None`, no un error.
        ...
    def test_el_punto_final_no_entra_en_el_nif(self):
        # La fuente escribe `S2804008G.`; `0009` y `0013` no admiten el punto.
        ...

class TestLaVersionDelParserSeMueveCuandoLoQueProduceCambia:
    def test_la_version_no_es_la_anterior(self):
        assert PARSER_VERSION != "anuncios_l1/2"
```

Extend the **existing** closed-set test that pins `Contrato._fields` (it is in this file,
named for decision 16 and for the bid fields) so the expected tuple holds the five new
names **and nothing else**. Do not delete it and do not relax it into a superset check:
its whole value is that it is a closed set, and `00-decisions.md` §16 records what a
blacklist let through.

- [ ] **Step 2: Run them and confirm they fail**

Run: `uv run pytest tests/parseo/test_anuncios.py -q`
Expected: FAIL — `AttributeError: 'Contrato' object has no attribute 'nif_organo'` and the
closed-set test red on a tuple mismatch.

- [ ] **Step 3: Implement**

A module-level `#:` block of ≤ 4 lines for the new label constants
(`1. Poder adjudicador`, and the `Nombre` / `Código NUTS` / fiscal-identifier labels),
beside the two that already exist. One private helper that returns the buyer as a tuple,
with a `Por qué:` of ≤ 4 lines saying it anchors on the label because the root numbers vary
between templates — the same sentence the module docstring already makes for the awardee
block.

Three things it must do, each measured:

- **Strip the trailing `.`** the source writes on every `<dd>` (`S2804008G.`), exactly as
  the awardee path already does with `.rstrip(".")`.
- **Return `None`, not `""`,** for a level the source did not publish. Absence is not a
  value; `0013`'s `_no_vacio` CHECKs will reject the empty string.
- **Not strip the trailing space** inside a name. One of the 29 observed names ends in one,
  and `05-scope-rules.md`'s retention rule is what the source published. `organo_raw` is
  raw.

`PARSER_VERSION = "anuncios_l1/3"`, with its existing `#:` comment left intact — it already
says the version moves when the same bytes stop producing the same `fila_hash`, and that is
exactly what adding five fields to the hashed tuple does.

- [ ] **Step 4: Run and confirm pass**

Run: `uv run pytest tests/parseo/ -q`
Then confirm purity by hand: `grep -n 'open(\|httpx\|psycopg\|Path' src/boe_agent/parseo/anuncios.py`
must print nothing new.

- [ ] **Step 5: Mutation-test** (design §5, C10)

1. Anchor `_bloque` on the root `1` instead of the label `Poder adjudicador` → the
   departamento test still passes, the buyer tests must fail on at least one fixture.
   **Medido 2026-09-22: falso sobre esta fixtura.** La raíz es `1` en los 43 anuncios que
   traen el bloque, y los 4 que no lo traen no tienen ningún `<dt>1.`, así que un lector
   anclado en el número acierta en los 47. La mutación se hizo morder añadiendo
   `test_la_etiqueta_manda_aunque_la_raiz_cambie`, que renumera el bloque a `7.` sobre
   `BOE-B-2025-8960`.
2. Return `""` instead of `None` for an absent buyer → the no-block test must fail.
3. Drop the `.rstrip(".")` → the punctuation test must fail.
4. Leave `PARSER_VERSION` at `anuncios_l1/2` → the version test must fail. **This one is
   the point of the task**: without it a re-parse producing different rows is
   indistinguishable from a re-observation, and `fila_hash` stops meaning anything.
5. Add a sixth field to `Contrato` → the closed-set test must fail.

- [ ] **Step 6: Commit** — `src/boe_agent/parseo/anuncios.py`, `tests/parseo/test_anuncios.py`.

---

## Task 3: The store persists the buyer

**Files:**
- Modify: `src/boe_agent/db/contratos.py`
- Test: `tests/db/test_contratos.py`

**Needs:** Tasks 1 and 2.

**Interfaces:**
- Consumes: `boe_agent.parseo.anuncios.Contrato`'s five new fields; `0013`'s five new columns.
- Produces: no new public name. `guardar_contrato`'s signature does not change — the buyer
  travels on the `Contrato`, where the parser put it.

- [ ] **Step 1: Write the failing tests**

`tests/db/test_contratos.py`, `@pytest.mark.db`, beside the tests already there:

```python
class TestElCompradorLlegaAL1:
    def test_las_cinco_columnas_guardan_lo_que_el_parser_saco(self, conn): ...
    def test_un_contrato_sin_comprador_se_guarda_igual(self, conn):
        # `nif_organo` es nullable: nada se descarta en silencio.
        ...
    def test_el_camino_sin_cambios_sigue_sin_escribir_nada(self, conn):
        # La disciplina de `0010`: mismo `fila_hash`, cero escrituras, y
        # `ingested_at` no se mueve.
        ...
    def test_un_comprador_distinto_sobre_el_mismo_grano_abre_version_nueva(self, conn):
        # El comprador entra en `fila_hash`, así que cambiarlo es un cambio.
        ...
```

- [ ] **Step 2: Run and confirm failure**

Run: `uv run pytest tests/db/test_contratos.py -q -m db`
Expected: FAIL — the new columns are `NULL` after a save.

- [ ] **Step 3: Implement**

Add the five columns to `guardar_contrato`'s `INSERT` column list and parameter tuple. It
is a mechanical change and it has exactly one trap: **`_vigente` compares `fila_hash` and
must not be widened**. The hash already covers the new fields because `parsear` builds it
from the whole `campos` tuple, so the unchanged path keeps issuing zero writes and a
changed buyer opens a new version — both without a second definition of "changed".

- [ ] **Step 4: Run and confirm pass**

Run: `uv run pytest tests/db/ tests/comandos/test_proyeccion_boe.py -q -m db`
Expected: PASS. Unit 8's projection tests must be green without edits; if they are not, the
`fila_hash` change has reached a test that asserts a literal hash, and that literal is the
thing to fix, not the parser.

- [ ] **Step 5: Mutation-test** (design §5, C10)

1. Drop `nif_organo` from the `INSERT` → the round-trip test must fail.
2. Swap `nuts_organo` and `departamento_codigo` in the parameter tuple → the round-trip
   test must fail. **If it does not, the test is asserting presence rather than value** —
   strengthen it, per the global constraint.
3. Make `guardar_contrato` write a new version on every call → the zero-writes test must fail.

- [ ] **Step 6: Commit** — `src/boe_agent/db/contratos.py`, `tests/db/test_contratos.py`.

---

## Task 4: The mapping, published as data

**Files:**
- Create: `src/boe_agent/datos/dominio_politica.csv`
- Create: `src/boe_agent/dominio/dominio_politica.py`
- Test: `tests/dominio/test_dominio_politica.py`

**Independent of Tasks 1–3.**

**Interfaces:**
- Consumes: stdlib `csv` and `importlib.resources` only. `dominio/` may not acquire a
  dependency; reading its own packaged data file adds none.
- Produces: `cargar_dominios() -> dict[str, int]`, `dominio_de(codigo: str | None) -> int`,
  and `DOMINIO_SIN_MAPEAR = 0`.

- [ ] **Step 1: Write the CSV**

```csv
departamento_codigo,departamento_nombre,finalidad,nota
4335,Ministerio de Sanidad,9,"04-taxonomias.md: un contrato de Sanidad es gasto sanitario, compre lo que compre"
```

**One row, and it is not a placeholder.** `04-taxonomias.md` writes that mapping out in
prose, and `9` is `SANIDAD`'s id in `tests/fixtures/finalidades.json`. **Do not add rows
from memory of Spanish ministries.** Design DS7-5: the ~22 buyers are named in no spec in
this repository, and an unaudited mapping that looks authoritative is worse than a mapping
that is visibly empty, because the file's only justification is that it is auditable.
`departamento_nombre` and `nota` are documentation columns; the loader must never match on
them.

- [ ] **Step 2: Write the failing tests**

`tests/dominio/test_dominio_politica.py`, pure, no marks:

```python
class TestElMapaEsUnDato:
    def test_se_carga_del_csv_empaquetado(self): ...
    def test_la_clave_es_el_codigo_y_no_el_nombre(self):
        # Decisión 2 prohíbe emparejar por nombre. El nombre es documentación.
        ...
    def test_cada_finalidad_del_csv_es_una_finalidad_de_verdad(self):
        # El codominio son los 21 ids de `tests/fixtures/finalidades.json`.
        ...

class TestElDesconocidoEsExplicito:
    def test_un_codigo_sin_fila_da_el_centinela_y_no_none(self):
        assert dominio_de("0000") == DOMINIO_SIN_MAPEAR
    def test_un_codigo_ausente_da_el_centinela_y_no_revienta(self):
        # P1: «an explicit unknown, not a null that disappears».
        assert dominio_de(None) == DOMINIO_SIN_MAPEAR
    def test_el_centinela_no_es_ninguna_finalidad(self):
        # Los ids de `finalidades` son 1..21, medido. El 0 no colisiona.
        assert DOMINIO_SIN_MAPEAR == 0

class TestElFicheroMalFormadoSeQueja:
    def test_una_finalidad_no_entera_es_un_error_no_un_cero(self): ...
    def test_un_codigo_repetido_es_un_error_y_no_gana_el_ultimo(self): ...
```

- [ ] **Step 3: Implement**

`src/boe_agent/dominio/dominio_politica.py`. Module docstring ≤ 15 lines in the house order.
`cargar_dominios` reads the packaged CSV with `importlib.resources.files`, keys on
`departamento_codigo`, ignores `departamento_nombre` and `nota`, and **raises on a repeated
code** rather than letting the last row win — a mapping that silently overwrites itself is
a mapping nobody reviewed. `dominio_de` returns `DOMINIO_SIN_MAPEAR` for `None` and for any
code with no row, and **never raises `KeyError`**: `03-entidades.md` §Mapping states that
rule for the sibling mapping *"with teeth"*, and it applies here for the same reason.

- [ ] **Step 4: Run, and verify the packaging claim rather than trusting it**

Run: `uv run pytest tests/dominio/ -q`
Then verify the CSV actually ships, because the design asserts it from `pyproject.toml`
without having built anything:

```bash
uv build --wheel && python -c "import zipfile,glob; print([n for n in zipfile.ZipFile(glob.glob('dist/*.whl')[0]).namelist() if 'dominio_politica' in n])"
```

It must list `boe_agent/datos/dominio_politica.csv`. If it does not, the fix is a
`[tool.hatch.build]` include — **ask before changing `pyproject.toml`** and record the
answer here. Delete `dist/` afterwards; it is not committed.

- [ ] **Step 5: Mutation-test** (design §5, C6, C7)

1. Make the loader key on `departamento_nombre` → the name-is-documentation test must fail.
   Confirm by also renaming the CSV's name column value to nonsense and seeing the mapping
   still work in the unmutated version.
2. Put `finalidad = 99` in the CSV → the codomain test must fail. Restore.
3. Make `dominio_de` return `None` for a missing code → both sentinel tests must fail.
4. Make `dominio_de` raise `KeyError` for a missing code → the absent-code test must fail.
5. Let a repeated code silently take the last row → the repeated-code test must fail.

- [ ] **Step 6: Commit** — `src/boe_agent/datos/dominio_politica.csv`,
  `src/boe_agent/dominio/dominio_politica.py`, `tests/dominio/test_dominio_politica.py`.

---

## Task 5: The projection

**Files:**
- Create: `src/boe_agent/db/organos.py`
- Test: `tests/db/test_organos.py`

**Needs:** Tasks 3 and 4.

**Interfaces:**
- Consumes: `boe_agent.dominio.dominio_politica.{dominio_de, DOMINIO_SIN_MAPEAR}`,
  `boe_agent.dominio.convocante.{SEPARADOR, AUSENTE}` (design R2 — imported, never
  re-declared), `boe_agent.dominio.nif.CIF`, `boe_agent.dominio.errores.ErrorIngesta`,
  `psycopg`.
- Produces: `proyectar_organos(conn) -> ResultadoOrganos`; `Cuota`; exceptions
  `DimensionVacia`, `DimensionMenguada`, `OrganoIncoherente`; `UMBRAL_MERMA_ORGANOS`.
- Does **not** produce: anything that opens a connection, prints, or talks to the network.

- [ ] **Step 1: Write the failing tests**

`tests/db/test_organos.py`, `@pytest.mark.db`, mirroring the existing
`tests/db/test_convocantes.py`. The population for every test is built by inserting rows
into `contrato` directly (the projection's only input), and each test states in a comment
where its values come from — the fixture corpus, never this plan.

```python
class TestTodoContratoConOrganoTieneFila:
    def test_cobertura_del_cien_por_cien_por_construccion(self, conn):
        # C1. El denominador sale de su propia consulta, nunca de la suma
        # del numerador: si comparten fuente, una fila que el agregado
        # pierda desaparece de las dos cifras a la vez.
        ...
    def test_las_dos_cuotas_de_cobertura_son_dos(self, conn):
        # C2. La fixtura lleva una fila SIN `nif_organo` a propósito: sin
        # ella las dos cuotas coinciden y el test no distingue nada.
        ...

class TestLaClaveEsElNifQuePublicaLaFuente:
    def test_dos_nombres_bajo_un_nif_son_un_organo_con_dos_grafias(self, conn):
        # Q2801660H: `ADIF - Presidencia` y `ADIF -Consejo de Administración`.
        ...
    def test_dos_nif_distintos_no_se_funden_por_parecerse_el_nombre(self, conn): ...
    def test_el_nombre_y_el_nuts_no_son_columnas_de_organo(self, conn):
        # C4. Q2826000H trae dos nombres Y dos NUTS (ES300, ES511).
        ...

class TestElDepartamentoSeRechazaNoSeArbitra:
    def test_dos_departamentos_bajo_un_nif_levantan_y_no_escriben_nada(self, conn):
        # C5. Medido 0 de 26 y 0 de 18: sintético a propósito, y el umbral
        # es cualquier desacuerdo porque no hay distribución que calibrar.
        ...

class TestElDominioDesconocidoSeCuenta:
    def test_un_departamento_sin_fila_en_el_csv_da_el_centinela(self, conn): ...
    def test_la_cuota_de_mapeados_sale_sobre_organos_y_no_sobre_contratos(self, conn): ...

class TestNuncaBorra:
    def test_un_organo_que_deja_de_aparecer_conserva_fila_y_grafias(self, conn): ...

class TestLasGuardas:
    def test_una_dimension_menguada_no_se_escribe(self, conn): ...
    def test_una_dimension_vacia_sobre_contratos_vigentes_levanta(self, conn): ...
    def test_dos_pasadas_seguidas_no_mueven_ninguna_fila(self, conn): ...
```

- [ ] **Step 2: Run and confirm failure**

Run: `uv run pytest tests/db/test_organos.py -q -m db`
Expected: FAIL — `ModuleNotFoundError: No module named 'boe_agent.db.organos'`.

- [ ] **Step 3: Implement**

Mirror `src/boe_agent/db/convocantes.py` closely enough that a reader of one can read the
other, and **take its six review findings rather than re-deriving them** (design §2): the
`pg_advisory_xact_lock` with a fixed literal key and never `hash()`; the shrink guard
counting `min(before, after)` survivors per buyer; `DimensionVacia` distinguishing "nothing
to destroy" from "would destroy something"; money accumulated in `Decimal`; the coverage
denominator from its own `SELECT`; and the `ON CONFLICT DO UPDATE` naming its columns.

What is **not** copied, and the module must not grow it back:

- **No normaliser and no generated `clave` on `organo`.** The key is `nif_organo` as
  published. `_plegar`'s grouping key is that string.
- **`nombre` and `nuts` are never compared for equality across buyers**, only retained per
  grafía. The only field under the refuse-don't-arbitrate rule is `departamento_codigo`.

The quotas to publish, each with its own denominator and population name — the populations
travel inside the `Cuota`, as they do in `db/convocantes.py`:

| line | numerator / denominator | population |
|---|---|---|
| buyer coverage | current `contrato` rows with a buyer that resolves / current `contrato` rows with a buyer | `contratos vigentes con órgano` |
| rows carrying a buyer | current `contrato` rows with a non-null `nif_organo` / all current `contrato` rows | `contratos vigentes` |
| buyer NIFs matching `CIF` | buyers whose NIF matches / buyers | `órganos vigentes` |
| mapped to a policy domain | buyers with `dominio_politica <> 0` / buyers | `órganos vigentes` |
| more than one grafía | buyers with `grafias > 1` / buyers | `órganos vigentes` |
| retained at zero | buyers with `contratos_vigentes = 0` / buyers | `órganos vigentes` |
| distinct `dominio_politica` values | distinct values / buyers | `órganos vigentes` |

The last line is what replaces an upper-bound CHECK on `dominio_politica` (design DS7-4),
exactly as `niveles1_distintos` replaces a CHECK on `nivel1` in `db/convocantes.py`.

- [ ] **Step 4: Run and confirm pass**

Run: `uv run pytest tests/db/ -q -m db`
Expected: PASS, and every pre-existing `db` test still green.

- [ ] **Step 5: Mutation-test** (design §5, C1, C2, C3, C4, C5, C6, C8)

For each: break it, confirm red, restore.
1. Add `AND nif_organo <> '<one of the fixture's NIFs>'` to the aggregate's `WHERE` → the
   coverage test must fail.
2. Make the coverage denominator the sum of the aggregate's `veces` → the test asserting it
   equals an independent `count(*)` must fail. **The quota itself will read 100% under this
   mutation**, which is why that assertion, and not the quota, is the test.
3. Merge the two coverage quotas into one → the second-quota test must fail.
4. Key `organo` on `organo_raw` → the two-names-one-buyer test must fail.
5. Keep only the first-seen grafía per NIF → the retention test must fail and `grafias`
   must read 1 where the corpus shows 2.
6. Replace `OrganoIncoherente` with `max(codigos)` → the conflict test must fail **and** its
   sibling asserting zero rows written must fail. Assert on the database, not the exception.
7. Substitute `None` for `DOMINIO_SIN_MAPEAR` → the NOT NULL insert must fail loudly.
8. Replace the retain-at-zero branch with `DELETE` → `TestNuncaBorra` must fail.
9. Set `UMBRAL_MERMA_ORGANOS = 0.0` → the shrink test must fail.
10. Turn the upsert into a plain `INSERT` → the two-passes test must fail.

- [ ] **Step 6: Commit** — `src/boe_agent/db/organos.py`, `tests/db/test_organos.py`.

---

## Task 6: The eleventh entry point, and the three places that say there are ten

**Files:**
- Create: `src/boe_agent/comandos/organos.py`
- Modify: `tests/apoyo/test_puntos_de_entrada.py`, `AGENTS.md`,
  `docs/superpowers/specs/arquitectura.md`
- Test: `tests/comandos/test_organos.py`

**Needs:** Task 5.

**Interfaces:**
- Consumes: `db.conexion.conectar`, `db.migraciones.aplicar` + `DIRECTORIO_POR_DEFECTO`,
  `db.organos.proyectar_organos`.
- Produces: `python -m boe_agent.comandos.organos`. A script, not a CLI: no `argparse`, no
  options, no date range — the projection is of the whole current table.
- **Nothing imports this module.**

- [ ] **Step 1: Observe the entry-point guard failing, twice, before editing anything**

Write `src/boe_agent/comandos/organos.py` **first**, then run:

Run: `uv run pytest tests/apoyo/test_puntos_de_entrada.py -q`

Expected: FAIL. **Two distinct failures, in this order, and both must be seen** — this is
where S5's plan and S7's diverge and getting it wrong makes the whole edit untested:

1. With `AGENTS.md` still saying `Ten`: the count mismatch, ten against eleven names.
2. After `AGENTS.md` says `Eleven` but before the test file is touched: `NUMEROS` in
   `tests/apoyo/test_puntos_de_entrada.py` is `{"five" … "ten": 10}` and **has no
   `"eleven"`**. S5 could say "no test change is needed"; that is not true here.

Then add `"eleven": 11` to `NUMEROS`. Design §5 C9.

- [ ] **Step 2: Write the failing conductor tests**

`tests/comandos/test_organos.py`, `@pytest.mark.db`, in the shape of the existing
`tests/comandos/test_convocantes.py`:

```python
class TestElOrdenDeLasTransacciones:
    def test_aplica_migraciones_antes_de_proyectar(self, ...): ...
    def test_una_proyeccion_fallida_deja_el_esquema_puesto_y_la_dimension_intacta(self, ...): ...
    def test_confirma_la_proyeccion_tras_escribirla(self, ...): ...
    def test_cierra_siempre_la_conexion(self, ...): ...

class TestLaFraseQueLeeElOperador:
    def test_cada_cifra_sale_con_su_denominador(self, capsys, ...): ...
    def test_cada_cuota_nombra_su_poblacion(self, capsys, ...): ...
    def test_las_dos_coberturas_salen_en_dos_lineas(self, capsys, ...): ...
    def test_publica_cuantos_dominios_distintos_ha_visto(self, capsys, ...): ...
```

**Every assertion must check the wrong value is absent, not only that the right one is
present.** Three of S5's Task 4 mutations survived that exact weakness (PROGRESS §20).

- [ ] **Step 3: Implement**

Mirror `src/boe_agent/comandos/convocantes.py`: an `_informar(resultado)` that prints the
tally and then each `Cuota` as `numerador/denominador = porcentaje%  [poblacion]`, and a
`_main()` that opens the connection, `aplicar`s, projects, commits, prints, and closes in a
`finally`. `_main`'s docstring carries the literal
`Transacción: **dos**, no una. `migraciones.aplicar` commitea por dentro; la de la proyección es de este script`
and a `Por qué:` of ≤ 4 lines explaining the order.

- [ ] **Step 4: Update the three places that claim ten**

- `tests/apoyo/test_puntos_de_entrada.py`: `NUMEROS` gains `"eleven": 11` (Step 1).
- `AGENTS.md`: `**Ten entry points**` → `**Eleven entry points**`, plus
  `comandos.organos` (11) in the list, plus a Commands line
  `uv run python -m boe_agent.comandos.organos   # recompute the BOE buyer dimension`
  beside `comandos.convocantes`.
- `docs/superpowers/specs/arquitectura.md`: *"ten of them"* → eleven, with the new name in
  its numbered list.

**All three in this commit.** A count living in three documents and moving in two is this
repository's recorded failure mode, twice over.

- [ ] **Step 5: Run and confirm pass**

Run: `uv run pytest tests/apoyo/test_puntos_de_entrada.py tests/comandos/ -q -m db`
Then: `grep -rn 'if __name__ == "__main__"' src/ | wc -l` → **11**, and read the eleven
names to confirm they are the eleven `AGENTS.md` lists. Keep the `== "__main__"`: the
looser grep matches `comandos/__init__.py`'s own docstring.

- [ ] **Step 6: Mutation-test** (design §5, C2, C6, C9)

1. Revert `AGENTS.md` to `Ten` → the entry-point test must fail. Restore.
2. Remove `"eleven"` from `NUMEROS` → the same test must fail, with a different error.
   Restore.
3. Delete the denominator from the buyer-coverage line, leaving the percentage → its test
   must fail.
4. Swap `[órganos vigentes]` for `[contratos vigentes]` on the mapped-share line → the
   population test must fail. 1/12 and 1/30 are different claims.
5. Delete the distinct-`dominio_politica` line entirely → its test must fail. A deleted
   report survives every numeric mutation, which is `pruebas.md`'s point.
6. Move `conn.commit()` above `proyectar_organos` → `test_una_proyeccion_fallida…` and
   `test_confirma_la_proyeccion_tras_escribirla` must fail.

- [ ] **Step 7: Commit** — `src/boe_agent/comandos/organos.py`,
  `tests/comandos/test_organos.py`, `tests/apoyo/test_puntos_de_entrada.py`, `AGENTS.md`,
  `docs/superpowers/specs/arquitectura.md`, by explicit path.

---

## Task 7: The acceptance gates as Gherkin

**Files:**
- Create: `tests/bdd/features/unidades/unidad-s7-todo-contrato-dice-quien-paga.feature`
- Create: `tests/bdd/features/unidades/unidad-s7-un-nif-es-un-organo-con-sus-grafias.feature`
- Create: `tests/bdd/features/unidades/unidad-s7-el-dominio-desconocido-se-cuenta.feature`
- Create: `tests/bdd/test_organos.py` (step definitions, one module for the group)

**Needs:** Task 6.

**Interfaces:** consumes everything from Tasks 1–6. No new production code.

- [ ] **Step 1: Write the features**

English keywords, Spanish domain nouns verbatim, per `pruebas.md`. **Tag the scenarios, not
the features**, with `@db`. **One line per step** — pytest-bdd reads one step per line and
treats a continuation as a new, unmatched step, which is the error S5's plan shipped.

```gherkin
Feature: todo contrato dice quién paga
  @db
  Scenario: la cobertura del comprador sale con sus dos denominadores
    Given the current 'contrato' rows carry 3 distinct 'nif_organo' and one row with none
    When the 'organo' dimension is recomputed
    Then every current 'contrato' row with a 'nif_organo' has a row in 'organo'
    And the command reports buyer coverage and rows-with-a-buyer as two separate quotas
```

The other two features, one scenario each: a NIF published under two names is one `organo`
with two grafías and neither name on the parent row; a departamento with no CSV row yields
`dominio_politica = 0` and the mapped share is printed over `órganos vigentes`.

- [ ] **Step 2: Write the step definitions**, Spanish comments and docstrings, one module
  for the group.

- [ ] **Step 3: Run and confirm they pass**

Run: `uv run pytest tests/bdd/ -q -m db`

- [ ] **Step 4: Mutation-test every scenario**

Per `pruebas.md`, no exceptions: a scenario never observed failing is a promise, not a test.
Reuse Task 5's mutations 3, 5 and 7 — one per feature — and confirm **each named scenario**
goes red, not merely that the run does.

- [ ] **Step 5: Commit** — the three feature files and the step module, by explicit path.

---

## Task 8: Amend what this unit settles, and what it found stale

**Files:** `docs/superpowers/specs/storage/01-model.md`,
`docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md`,
`docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md`,
`docs/superpowers/specs/estado-actual.md`, `PROGRESS.md`.

**Needs:** Task 7.

**Interfaces:** none — this task produces corrections, not code.

- [ ] **Step 1: Correct `01-model.md`.** Three separate errors, amended in the style that
  file already uses for the `-> entidad` and `convocante` amendments — say what it said
  before and why it changed, never silently overwrite.
  - Its `organo` sketch carries `nombre` and `nuts`; what is built carries neither, because
    3 of 26 NIFs publish two names and 1 publishes two NUTS. Name the three.
  - Its `anuncio` and `lote` blocks describe tables that **do not exist**; what exists is
    `contrato`, and the buyer columns are on it. Say that decision 16's reaffirmation
    collapsed them and that the buyer went missing with the bid fields until S7.
  - `dominio_politica` is drawn as `text` on `anuncio`; what is built is an `integer`
    `finalidad` id on `organo`, `0` for unmapped, deliberately **not** denormalised onto the
    contract row. Give the reason: a mapping edit must be a re-run, not a re-version.

- [ ] **Step 2: Give `IMPLEMENTATION-ORDER.md` §S7 a Done when.** It has none today. Write
  it from design §5. **Each clause must name something that can fail**, and the section must
  say plainly that **the mapping ships nearly empty by decision**, with its measured
  populations and dates, so a later reader does not read `1/12` as a bug.

- [ ] **Step 3: Narrow `postproceso/IMPLEMENTATION-ORDER.md` §P1.** It currently owns both
  mappings. S7 delivered the buyer → `dominio_politica` **mechanism**, the explicit unknown
  and its quota; P1 keeps `tipo_entidad`, the curated `Q` list, and the `V` decision D-1 —
  and inherits **filling** the buyer mapping's rows unless the owner does it first (design
  DS7-5). Amend its **Done when** so the clause *"an unmapped buyer yields an explicit
  unknown, not a null that disappears"* points at S7's test rather than claiming P1 will
  build it.

- [ ] **Step 4: Correct `estado-actual.md`.** Its Built table credits unit 8 with
  `anuncio`/`lote`; unit 8 built `contrato`/`contrato_cuarentena`. Add S7's row. Amend the
  frozen-migrations caveat from `0009`–`0012` to `0009`–`0013`.

- [ ] **Step 5: Record the unit in `PROGRESS.md`**, as §20 records S5: the commit table,
  what it delivers, **the figures with their populations and denominators**, what the plan
  and design said that executing them contradicted, and — the line the section exists to
  carry — that `0013` is applied to no persistent database, so the unit closes **on a
  demonstration, not on a run**, and the owner launches the first recompute. **Do not copy
  this plan's or the design's figures as if they were a run's**: they are the fixture
  corpus measured on 2026-09-22 and the run is its own measurement. State that the first
  run must be preceded by a re-projection of every BOE day, because `PARSER_VERSION` moved
  and `contrato`'s buyer columns are `NULL` on any row written before Task 3.

- [ ] **Step 6: Confirm nothing else claims what this unit changed.**

```bash
grep -rn 'ten entry\|Ten entry\|ten of them' AGENTS.md docs/ src/
grep -rn 'anuncio\b' docs/superpowers/specs/storage/ | grep -v 2026-09-22
grep -rn 'dominio_politica' docs/ src/ migraciones/
grep -rn 'anuncios_l1/2' src/ tests/ docs/
```
Every hit is either already amended by Task 6 or Steps 1–4, or is a new one to amend here.

- [ ] **Step 7: Commit** — the five documents, by explicit path.

---

## What this plan does not do

Named so that a later reader does not take the silence for an oversight.

- **It does not fill the mapping.** One row, the one `04-taxonomias.md` writes out in prose.
  Design DS7-5: the ~22 buyers are named in no spec here, and writing them would mean
  writing them from memory.
- **It does not store the `Licitación` buyers.** 14 of the 16 licitaciones publish a full
  `Poder adjudicador` block and `contrato` holds formalizaciones only. `l0_documentos` keeps
  the bytes, so recovering them is a new projection and never a re-fetch.
- **It does not build a serving view.** `v_adjudicacion` and `v_cobertura` are S8.
- **It does not re-project any BOE day into a persistent database.** Tests use throwaway
  containers; the first real run and the re-projection it needs are the owner's, and Task 8
  Step 5 says so.
- **It does not edit `0010`, `0011` or `0012`**, although all three are technically still
  editable. Design DS7-1 and §4.5.
- **It does not add a CHECK closing `dominio_politica`'s value set**, nor one on
  `nif_organo`'s format. Both are published as counts instead, so a new value is reported
  rather than fatal against a frozen file.
- **It issues zero HTTP requests and has no `red` test.**
