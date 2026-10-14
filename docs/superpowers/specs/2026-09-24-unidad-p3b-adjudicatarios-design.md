# Unit P3b — "The awardee is found by name" Design, 2026-09-24

A fifth search corpus: the BOE awardees. `buscar_adjudicatarios(text)` in migration `0024`
searches `contrato.adjudicatario_raw` through the index `0018` already built and no function
used; `python -m boe_agent.comandos.buscar` prints it as a fifth corpus; and
`python -m boe_agent.comandos.ficha <texto>` resolves a name across **both** ledgers, so a
company that only wins contracts is found by name and gets its dossier. No new entry point:
the counts stay at seventeen entry points and eight read-only modes.

**One migration, one function, no index, no stored row.** `0024` joins `0023` as written and
unapplied on 5433; the next writing command there — the owner's call — applies and freezes
both. Until then **`buscar` and name lookup in `ficha` exit 2 on 5433**, naming `0024`. That
regression was accepted in the design session (approach A) for the same reason P3 accepted it
with `0018`: search lives in SQL functions, one per corpus, so a later dashboard or chat
surface calls the same function the terminal does.

**Zero live requests were spent on this document.** Everything measured is read-only SQL on
5433 (2026-09-24) or code read by line.

Spec lineage: P3 (`2026-09-23-unidad-p3-busqueda-design.md` §2.3, whose four functions left
`contrato_busqueda_idx` "preparado para quien la pida"); F1
(`2026-09-23-unidad-f1-ficha-design.md` §3, "A name search over BOE awardees", and DF1-5,
DF1-7); `AGENTS.md` (organisations only with two bounded exceptions, never unmask, never
re-identify). Chosen with the owner in a brainstorming session on 2026-09-24: this unit
first; masked or NIF-less hits shown without a dossier; approach A, a SQL function in `0024`;
masked hits listed one contract per row, never aggregated.

## 1. What exists, measured (read-only, 5433, 2026-09-24)

### 1.1 The index without a function

`0018` created `contrato_busqueda_idx ON contrato USING gin (to_tsvector('spanish',
normalizar_busqueda(adjudicatario_raw))) WHERE valid_to IS NULL` and, in its header §(f),
said the index has no function in v1. `0018` is frozen on 5433; its comment cannot be
corrected in place, so `0024`'s header says that the function now exists.

### 1.2 The awardee has no dimension

There is no awardee table. A BOE awardee exists only as `contrato.adjudicatario_raw` (NOT
NULL, non-empty) and `contrato.nif_adjudicatario` (nullable; may be masked, `0010`'s
header). The only identity is the NIF string, and F1 already matches contracts by
`upper(nif_adjudicatario)` (DF1-4) because the BOE parser does not uppercase.

### 1.3 The population

- 5433: **7** current `contrato` rows, 7 with a NIF, **1 masked** (`****0891*`, published
  beside the name `Soluciones Logisticas y Mantenimientos`), 7 distinct NIFs, **0** of them
  also an `entidad.nif`.
- The BOE fixture (measured 2026-09-17, `0010`'s header): 30 contracts, **4 masked (13.3%)**.

So on real data a name search over awardees answers mostly single hits, and the merge in
§2.3 is proven on seeded rows until the BOE backfill (§6).

### 1.4 What exists to reuse

`normalizar_busqueda` and the query form `to_tsvector(...) @@ plainto_tsquery('spanish',
normalizar_busqueda($1))` (`0018`); `db/lectura.leer`, `leer_varias` and
`CONSULTA_FUNCIONES_AUSENTES`; `db/ficha.resolver` and its three results; the EXPLAIN
index-use test pattern in `tests/db/test_busqueda.py`.

## 2. What P3b builds

### 2.1 `migraciones/0024_buscar_adjudicatarios.sql` — the function

```sql
CREATE FUNCTION buscar_adjudicatarios(texto text)
RETURNS TABLE (
  clave                text,     -- 'nif:' || upper(nif_adjudicatario); NULL without a full NIF
  nif                  text,     -- nif_adjudicatario as published, masks included
  nombre               text,     -- see below
  grafias_coincidentes bigint,
  adjudicaciones       bigint,
  con_ficha            boolean,  -- clave IS NOT NULL
  documento_id         text,     -- NULL for a NIF grouping
  lote                 text      -- NULL for a NIF grouping, or when the source declared none
)
LANGUAGE sql STABLE
```

Only current rows (`valid_to IS NULL`), matched by the **identical** expression the index
was built on, so the planner can use `contrato_busqueda_idx`.

Two kinds of row:

- **A full NIF** (`nif_adjudicatario IS NOT NULL AND nif_adjudicatario NOT LIKE '%*%'`): one
  row per `upper(nif_adjudicatario)`. `clave = 'nif:' || upper(...)`, `nif` the
  uppercased NIF, `grafias_coincidentes` the distinct matching `adjudicatario_raw`,
  `adjudicaciones` the matching current rows, `con_ficha = true`, `documento_id` and `lote`
  NULL. `nombre` is the grouping's most frequent **matching** spelling, ties to
  `min(adjudicatario_raw COLLATE "C")` — a display choice, stored nowhere.
- **A masked or missing NIF**: **one row per matching `contrato` row**, never aggregated.
  `clave` NULL, `nif` as published (or NULL), `nombre = adjudicatario_raw`,
  `grafias_coincidentes = 1`, `adjudicaciones = 1`, `con_ficha = false`, `documento_id` and
  `lote` from the row. Grouping these by name and mask would join contracts from different
  announcements under one presumed natural person and count them — a per-person profile,
  which DF1-5 and "never re-identify" refuse. A masked NIF is **never** compared with,
  joined to or merged into any full NIF or `entidad`.

Order, deterministic and without ranking (P3 §(h)): `adjudicaciones DESC, con_ficha DESC,
clave, nombre COLLATE "C", nif, documento_id, lote`.

An empty or stop-word-only query returns zero rows (P3 §(g)). **No money**: the function
returns no `importe`; search leads to a dossier, it does not total anything.

### 2.2 `comandos/buscar.py` — the fifth corpus

- Summary line: `"<texto>": N entidades · N convocantes · N órganos · N convocatorias · N
  adjudicatarios`. The new corpus goes **last**, so the four existing counts keep their
  position. N is the function's true row count (NIF groupings plus masked or NIF-less
  contract rows); at most `MAXIMO_FILAS` (20) are printed under the heading, as for the
  other corpora — the summary line keeps the true count, and there is no `… y N más` line.
- Rows:
  ```
  adjudicatarios
    nif:B84840685  TPF GETINSA EUROESTUDIOS, S.L  (1/1)
    —  Soluciones Logisticas y Mantenimientos  ****0891*  BOE-B-2025-1234  sin ficha: NIF enmascarado
    —  <nombre>  BOE-B-2025-1235 lote 2  sin ficha: sin NIF
  ```
  `(grafías/adjudicaciones)` mirrors entidades' `(grafías/veces)`; `lote N` prints only when
  the source declared one.
- `TABLAS_EXIGIDAS` adds `contrato`; `FUNCIONES_EXIGIDAS` adds `buscar_adjudicatarios(text)`.
  A schema without `0024` exits 2 naming the function and `migración 0024`.
- Unchanged: no percentage, no money, exit 0 otherwise, no migration applied, nothing
  written. The module docstring and its invariants say five corpora.

### 2.3 `db/ficha.resolver` — a name across both ledgers

For a `Nif` nothing changes: `Unica` with no query. For a `Texto`:

1. Both functions run in **one snapshot** (`leer_varias`): `buscar_entidades` and
   `buscar_adjudicatarios`. `FUNCIONES_EXIGIDAS` names both; `TABLAS_EXIGIDAS` already
   contains `contrato`.
2. Hits are **merged by `clave`**: every `buscar_entidades` row (`nif:X` or `idp:N`) and every
   `buscar_adjudicatarios` row with `con_ficha`. The same `nif:X` from both functions is
   **one** candidate carrying both ledgers' counts, kept apart.
3. One key → `Unica`; two or more → `Candidatas`; none → `Ninguna`. It never chooses among
   several (F1-C4).
4. Candidate order: grants `veces_coincidentes DESC`, then contracts `adjudicaciones DESC`,
   then `clave` — lexicographic; **the two ledgers' counts are never added** to rank.
5. Masked or NIF-less hits are never candidates but are **counted**: `Unica`, `Candidatas`
   and `Ninguna` all carry `sin_ficha: int`, the number of `con_ficha = false` rows.

`Candidatas.filas` becomes one tuple per key: `(clave, nombre, grafias_concesiones,
veces_concesiones, grafias_contratos, adjudicaciones)`, the absent ledger's pair `None`.
`nombre` is the entity's `nombre_preferido` when the key has a grant hit, else the contract
grouping's `nombre`.

### 2.4 `comandos/ficha.py` — what the user sees

- **Candidates**, each ledger's match on its own (illustrative figures, not measured):
  ```
  "telefonica": 2 claves coinciden; la ficha necesita una.
     nif:A78053147 · TELEFÓNICA SOLUCIONES… · concesiones 2 grafías, 14 veces · contratos 1 grafías, 1 adjudicaciones
     nif:A82018474 · TELEFONICA DE ESPAÑA SAU · contratos 1 grafía, 3 adjudicaciones
  repite con el NIF: python -m boe_agent.comandos.ficha <NIF>
  ```
  Counts print in the plural whatever their value, as the rest of the house output does
  (`1 ventanas con sumario`).
- **`sin_ficha > 0`** adds one line in every outcome: `además casan N adjudicaciones del BOE
  con NIF enmascarado o ausente; sin ficha (python -m boe_agent.comandos.buscar <texto>)`.
  In a dossier it goes **directly after the header line**, so a name that also matched a
  masked awardee never reads as if it matched only one.
- **No match**: `"<texto>": ninguna entidad ni adjudicatario coincide`, exit 1.
  `NOTA_SIN_COINCIDENCIAS` ("un adjudicatario del BOE se encuentra por NIF") is removed: it
  stops being true.
- **Exit codes unchanged**: 0 dossier; 1 no match, ambiguous, or a key with rows in neither
  ledger; 2 no argument, masked input, or incomplete schema.
- A contract-only company resolved by name prints the dossier F1 already prints for its NIF
  (F1-C7): no `entidad` row in the header, a `grafías del BOE` line, 0 grants.

## 3. What P3b does not build

- **An awardee dimension** (an `adjudicatario` table, a preferred name, a `tipo_entidad` for
  awardees). The NIF string stays the only identity.
- **Fuzzy matching.** `pg_trgm` stays uninstalled (P3 §1.4, an owner decision).
- **Money in search.** Totals live in the dossier.
- **Anything for masked awardees beyond listing their published rows.** No dossier, no count
  per person, no join.
- **A change to grant search, to F1's attribution, or to a dossier opened by NIF.**

## 4. The guards

- **Index use**: an `EXPLAIN (FORMAT JSON)` of the function's query shows a `Bitmap Index
  Scan` on `contrato_busqueda_idx` (the P3 pattern).
- **No masked aggregation**: two masked rows with the same name and mask come back as two
  rows.
- **No cross-ledger sum**: the candidate lines and the command output are checked for the
  absence of `veces + adjudicaciones` on a seeded key in both ledgers.
- **Schema**: a base migrated to `0023` has every table and not the function; `buscar` and
  `ficha <texto>` exit 2 naming it and create nothing. `ficha <NIF>` still works there.

## 5. Done when — falsifiable, each with its mutation

| # | criterion | mutation that must turn it red |
|---|---|---|
| P3b-C1 | `b84840685` and `B84840685` on two current rows come back as one row, `clave nif:B84840685`, `adjudicaciones 2` | group by the raw `nif_adjudicatario` |
| P3b-C2 | two current rows with the same mask and the same name come back as **two** rows, each `clave NULL`, `con_ficha false`, `adjudicaciones 1`, with their own `documento_id` | group masked rows by `(nombre, nif)` |
| P3b-C3 | a superseded row (`valid_to` set) does not match | drop `valid_to IS NULL` |
| P3b-C4 | `EXPLAIN` shows `contrato_busqueda_idx` | change the expression (drop `normalizar_busqueda`) |
| P3b-C5 | `''` and `'de la'` return 0 rows | match with `ILIKE '%' || $1 || '%'` |
| P3b-C6 | `nombre` is the most frequent **matching** spelling of the NIF, a tie going to `min COLLATE "C"`; a non-matching spelling seen more often is not chosen | take it over all spellings, or `max` |
| P3b-C7 | `buscar` prints five true counts, caps the corpus at 20 while the summary keeps the true count, and prints `sin ficha: NIF enmascarado` / `sin ficha: sin NIF` on the right rows | count after the cap |
| P3b-C8 | on a base without `0024`, `buscar` and `ficha <texto>` exit 2 naming `buscar_adjudicatarios`, and `ficha <NIF>` still exits 0 | leave the function out of `FUNCIONES_EXIGIDAS` |
| P3b-C9 | **a contract-only company is found by name and its dossier prints, exit 0** | `resolver` without `buscar_adjudicatarios` |
| P3b-C10 | the same `nif:X` matched in both ledgers is `Unica`, not two candidates | no merge by `clave` |
| P3b-C11 | grant entity A and contract awardee B matching one name give `Candidatas(total=2)`, grants first; no line contains the sum of their counts | pick the first; rank by the sum |
| P3b-C12 | a masked hit alone gives exit 1 and the `sin ficha` line; a dossier with an extra masked hit prints that line directly after the header | never print the line, or print it after `AVISO` |
| P3b-C13 | *(2026-10-15: the feature was retired by Decision B, `PROGRESS.md` §51; its checks are in `tests/comandos/test_ficha.py` and `tests/db/test_ficha.py`.)* the Gherkin feature `unidad-p3b-el-adjudicatario-se-busca-por-su-nombre.feature` passes: found by name; one key across two ledgers; masked hits listed and never given a dossier | — (fails under C9's, C10's and C12's mutations) |
| P3b-C14 | over the BOE fixture's 30 contracts (`tests/fixtures/boe/anuncios/`), each is found by its own `adjudicatario_raw`: a full-NIF row under `nif:<upper NIF>`, each masked row as a row of its own carrying its `documento_id` | drop the masked branch of the `UNION ALL`, or group the masked rows (the fixture holds `****6603*` three times under one name) |

**Read-only acceptance on 5433** (after `0024` is applied, which is the owner's call): `buscar
getinsa` → `1 adjudicatarios`, row `nif:B84840685`; `ficha getinsa` → the dossier of
`nif:B84840685`, exit 0; `ficha "soluciones logisticas"` → `Candidatas`
(2 grant entities match, measured with `buscar_entidades` on 2026-09-24) plus `además casan 1
adjudicaciones…`, exit 1. **Before** it is applied: `buscar` and `ficha <texto>` exit 2 naming `0024`;
`ficha A78053147` exits 0 as today.

## 6. Decisions

### Irreversible once `0024` is applied

- **DP3b-1** The function's name, argument and returned columns. A later change to any of
  these needs a `0025` with `DROP FUNCTION` + `CREATE FUNCTION`; a body-only change (the
  query itself) does not touch the signature and can be `CREATE OR REPLACE FUNCTION` in a
  new migration instead.
- **DP3b-2** Masked and NIF-less hits are one row per contract, never aggregated.

### Reversible

- **DP3b-3** The corpus goes last in `buscar`'s summary line.
- **DP3b-4** Candidates order grants first, then contracts, then `clave`.
- **DP3b-5** The `sin ficha` line goes directly after a dossier's header.
- **DP3b-6** `nombre` for a NIF grouping is its most frequent matching spelling.

### Supersedes

- **DF1-7** (no BOE name search; the 0-match note names the limit) — superseded by this unit.
  F1's §3 first bullet and its `Ninguna` row in §2.4 get a dated amendment note.

## 7. What this design cannot prove

- **That the merge matters on real data.** 0 NIFs are in both ledgers on 5433; C10 and C11
  are proven on seeded rows until the BOE backfill.
- **That an unmasked awardee NIF is an organisation.** The BOE also publishes some sole
  traders with a full NIF; the search shows the name the BOE published, as the dossier by NIF
  already does. Measuring that share needs the backfill.
- **That spelling-level matching is enough for awardees.** 7 names on 5433 cannot say; P3's
  mojibake families were measured on grants, not on BOE text.

## 8. Provenance

Every figure in §1 is a read-only `SELECT` on 5433 on 2026-09-24, or `0010`'s measured
header; code references are to `main` at `a98f708`.

## 9. Edits made during execution (2026-09-24, before merge)

This document was changed while the unit was being built, after the design session
approved it. None of these edits changes a decision the owner took; each is listed so the
approved text can be told apart from what execution learned.

- §2.2 and P3b-C7: `buscar` never prints `… y N más`; the claim that it did was removed
  (read in `comandos/buscar.py`, 2026-09-24).
- §2.4: counts print in the plural whatever their value, as the rest of the house output does.
- §2.1: the mask test is `nif_adjudicatario NOT LIKE '%*%'`, not `position('*' …) = 0` —
  controller ruling after the first form broke `tests/dominio/test_mascara.py`'s sweep
  (commit `a9c094b`).
- P3b-C14: its mutation first read "drop `upper()`, or group masked rows", then "drop the
  masked branch". Measured on the fixture (2026-09-24): it holds no lowercase NIF, so
  `upper()` cannot be caught there, and it holds `****6603*` three times under one name, so
  grouping masked rows is caught (verified by the controller, both C2 and C14 red).
- DP3b-1: a body-only change after `0024` is applied is a `CREATE OR REPLACE FUNCTION`; only
  a signature change needs `DROP` + `CREATE` (final review).
