# Unit P3 — Full-text search over names and descriptions. Design, 2026-09-23

Decision 19: no vector layer in v1. What v1 has instead is PostgreSQL full-text search
with the `spanish` configuration over short text, **the raw value stored untouched and a
normalised form indexed beside it** so that a correctly spelled query finds a record the
source shipped corrupted. The unit's whole difficulty is that Cruz Roja exists under 133
spellings in four languages plus five families of mojibake, and none of them may ever
become a key.

**Zero live requests were spent on this document.** Figures come from
`tests/fixtures/concesiones_nif_Q2866001G.json` (1,925 verbatim records of the 5,867 in
BDNS's history, captured 2026-09-13), from read-only `SELECT`s on the dev database (January
2025), and from `ingestion/08-measurements.md`. Nothing was written.

Spec: [`postproceso/02-busqueda.md`](postproceso/02-busqueda.md);
[`postproceso/IMPLEMENTATION-ORDER.md`](postproceso/IMPLEMENTATION-ORDER.md) §P3;
[`postproceso/00-decisions.md`](postproceso/00-decisions.md) decision 19.

---

## 1. The population, measured 2026-09-23

### 1.1 One entity, 133 spellings — the fixture

| in `concesiones_nif_Q2866001G.json` (1,925 records) | records |
|---|---:|
| distinct `beneficiario` strings | **133** |
| containing `CREU ROJA` (Catalan) | 404 |
| containing `CRUZ VERMELLA` (Galician) | 25 |
| containing `GURUTZE` (Basque) | 15 |
| `ESPA¿OLA` (`U+00BF`) | 81 |
| `ESPAÃ¿OLA` (`U+00C3 U+00BF`) | 49 |
| `ESPAÐOLA` (`U+00D0`) | 43 |
| `ESPAÃ‘OLA … COMITÃ‰` (`U+00C3 U+2018` / `U+2030`) | 9 |
| `ESPAÃ?OLA` (`U+00C3` + `?`) | 4 |
| `ESPA&XD1OLA` (mutilated `&#XD1;`) — **found by Task 1, 2026-09-23**; the specs had withdrawn it as "not found" | 14 |

Every string starts with the NIF token (`Q2866001G CRUZ ROJA …`), which is how BDNS
publishes `beneficiario` and how `entidad_nombre.nombre_raw` stores it.

### 1.2 What the `spanish` configuration does with them, unaided

| text | `to_tsvector('spanish', …)` |
|---|---|
| `CRUZ ROJA ESPAÑOLA` | `'cruz' 'español' 'roj'` |
| `CREU ROJA` | `'creu' 'roj'` |
| `ESPA¿OLA` | `'espa' 'ola'` — **two wrong tokens** |
| `ESPAÃ‘OLA` | `'espaã' 'ola'` — **two wrong tokens** |

Stemming works (`ESPAÑOLA` ↔ `española`, `VERMELLA` ↔ `vermella`), so the language
configuration is right. Mojibake defeats it: a corrupted `Ñ` splits the word. The
normalised form exists to close exactly that gap, and nothing else.

### 1.3 What the corpus is, on January 2025

| text column | rows | notes |
|---|---:|---|
| `entidad_nombre.nombre_raw` | 28,006 | 109 rows carry `¿`, `Ã` or `Ð`; 13 MB table |
| `entidad.nombre_preferido` | 27,374 | |
| `concesion.convocatoria` (current) | 41,170 rows, **1,120 distinct**, median length 145, max 255 | 38 MB table, versioned |
| `concesion.descripcion_cooficial` (current, non-null) | 6,046 rows, 235 distinct | |
| `convocante_grafia` (`nivel1_raw`/`nivel2_raw`/`nivel3_raw`) | 421 | |
| `organo_grafia.organo_raw` | 7 | |
| `contrato.adjudicatario_raw` (current) | 7 | |

**`02-busqueda.md` lists `lote.descripcion` and `anuncio.organo_raw`; neither table exists**
(decision 16 collapsed the pair into `contrato`, which carries no description column at
all — `storage/00-decisions.md` §"Decision 16, reaffirmed"). What BOE contributes to the
search corpus is the buyer's name (`organo_grafia.organo_raw`) and the awardee's
(`contrato.adjudicatario_raw`). Recorded here so the spec's list stops reading as a plan.

### 1.4 Extensions: available, not installed, not needed

`unaccent`, `pg_trgm` and `fuzzystrmatch` are available on the dev server and not
installed; `CREATE EXTENSION` needs privileges this project should not assume and
`unaccent()` is `STABLE`, which a generated column or an expression index cannot use.
Everything below is `translate` and `replace`, both `IMMUTABLE`, wrapped in one SQL
function. No extension, no new dependency.

---

## 2. What P3 builds

### 2.1 The normaliser, written once — `normalizar_busqueda(text)`

A SQL function in migration `0018`, `IMMUTABLE STRICT`, applied to **both** the indexed
text and the query text, so there is one definition and the two sides cannot drift:

1. the six mojibake families, longest first (`&XD1`, `Ã‘`, `Ã¿`, `Ã?` → `Ñ`; `Ã‰` → `É`;
   then the single characters `¿` → `Ñ`, `Ð` → `Ñ`);
2. `upper()`;
3. `translate('ÁÉÍÓÚÜ' → 'AEIOUU')` — accents removed so `Coruña`/`Coruna` and `PolÍtica`
   meet; `Ñ` is **kept** (it is a letter, and stripping it would merge `año`/`ano`).

The raw column is never changed (`02-busqueda.md`: *"evidence of what the source
published"*). The function is deliberately a search heuristic: a literal `¿` in a
description becomes `Ñ` in the index, which costs nothing (the index is not served) and is
said in the header.

### 2.2 Where the index lives — expression GIN indexes, no new columns

```
entidad_nombre    gin (to_tsvector('spanish', normalizar_busqueda(nombre_raw)))
entidad           gin (to_tsvector('spanish', normalizar_busqueda(nombre_preferido)))
convocante_grafia gin (to_tsvector('spanish', normalizar_busqueda(nivel1_raw || ' ' || coalesce(nivel2_raw,'') || ' ' || coalesce(nivel3_raw,''))))
organo_grafia     gin (…organo_raw…)
concesion         gin (…convocatoria || ' ' || coalesce(descripcion_cooficial,'')…)  WHERE valid_to IS NULL
contrato          gin (…adjudicatario_raw…)                                            WHERE valid_to IS NULL
```

Expression indexes rather than stored `tsvector` columns: `concesion` is versioned and will
hold ~19.7M rows per backfilled year; a stored column would be written for every tombstoned
version too, and `COLUMNAS_VERSION` (`db/concesiones_versionadas.py`) would gain a column
nobody reads. The partial `WHERE valid_to IS NULL` keeps the index to current rows, which
is the only population a search serves.

### 2.3 What answers a query — four SQL functions

All `STABLE`, all built on `plainto_tsquery('spanish', normalizar_busqueda($1))` (an
empty or stop-word-only query yields an empty `tsquery`, which matches nothing and returns
zero rows, never an error):

> *Amended 2026-09-24: there are five functions. P3b added `buscar_adjudicatarios` in
> `0024` over `contrato_busqueda_idx` ([design](2026-09-24-unidad-p3b-adjudicatarios-design.md)).*

| function | returns, one row per … |
|---|---|
| `buscar_entidades(texto)` | `entidad`: `clave, nif, nombre_preferido, grafias_coincidentes, veces_coincidentes` — matched through `entidad_nombre` **or** `nombre_preferido`, ordered by `veces_coincidentes DESC, clave` |
| `buscar_convocantes(texto)` | `convocante`: `id, nivel1, nivel2, nivel3, grafias_coincidentes` |
| `buscar_organos(texto)` | `organo`: `nif_organo, grafias_coincidentes` |
| `buscar_convocatorias(texto)` | distinct `(id_convocatoria, convocatoria)` of current `concesion` rows: `id_convocatoria, convocatoria, concesiones` |

No ranking beyond those orders in v1 — `02-busqueda.md`: the work is done by structured
filters, and search is the entry into them.

### 2.4 The reporter — `python -m boe_agent.comandos.buscar <texto>`, the fourteenth entry point

Read-only, through `db/lectura.leer`: prints one summary line
`"<texto>": N entidades · N convocantes · N órganos · N convocatorias` and then up to 20 rows
per corpus, entities as `clave  nombre_preferido  (grafías coincidentes/veces)`. Exit 2 on
an incomplete schema; no percentage anywhere. Requires at least one argument.

---

## 3. The guards
- **One normaliser.** A text test reads `0018` and asserts the five families of
  `08-measurements.md` appear in the function body, and a behaviour test asserts
  `normalizar_busqueda` of every mojibake spelling in the fixture equals the normalisation of
  `CRUZ ROJA ESPAÑOLA …` for the `ESPAÑOLA` token.
- **Raw untouched.** After `0018`, `nombre_raw` of the 109 mojibake rows is byte-identical
  (the migration adds indexes and functions, never an `UPDATE`).
- **Empty query is empty, not everything.** `buscar_entidades('')` and `('de la')` return
  zero rows.

## 4. Done when — falsifiable, each with its mutation

| # | Criterion | Mutation that must turn it red |
|---|---|---|
| **P3-C1** | After seeding the Cruz Roja fixture and projecting `entidades`, `buscar_entidades('CREU ROJA')`, `('CRUZ VERMELLA')` and `('CRUZ ROJA ESPAÃ‘OLA')` each return exactly one row with `nif = 'Q2866001G'` (the order's done-when). | Drop the `Ã‘` replacement → the third red. Search `nombre_preferido` only → the first two red (the preferred name is Castilian). |
| **P3-C2** | `buscar_entidades('ESPAÑOLA')` counts, in `grafias_coincidentes`, the mojibake grafías too: ≥ the 5 families' spellings present in the fixture. | Remove normalisation from the index side → red. Remove it from the query side only → `buscar_entidades('ESPA¿OLA')` stops matching the clean spellings → a second assertion red. |
| **P3-C3** | The normaliser is applied on both sides: `normalizar_busqueda` is called inside every `buscar_*` and inside every index expression (text test over `0018`). | Delete one call → red. |
| **P3-C4** | Raw values are never modified: `0018` contains no `UPDATE`/`DELETE` (text) and the 109-row count of mojibake grafías is unchanged after applying it. | Add an `UPDATE entidad_nombre SET nombre_raw = normalizar_busqueda(nombre_raw)` → both red. |
| **P3-C5** | Search uses the index: `EXPLAIN` of `buscar_entidades` on a seeded base with `enable_seqscan = off` shows a Bitmap Index Scan on the GIN index. | Drop the index → red. |
| **P3-C6** | The command prints the summary line and rows, no `%`, exit 2 on a base without `0018`, refuses no argument with exit 2. | Delete the summary → red; make `_main` apply migrations → the exit-2 test red. |
| **P3-C7** | `AGENTS.md` says **fourteen** and the guard agrees. | Guard observed failing before the edit. |
| **P3-C8** | `0001`–`0017` byte-identical. | — |

## 5. Decisions
### Irreversible once `0018` is applied
- **DP3-1** one `IMMUTABLE` SQL normaliser, five families + accents, `Ñ` kept.
- **DP3-2** expression GIN indexes, partial on versioned tables; no stored `tsvector`.
- **DP3-3** four `STABLE` search functions with the return shapes of §2.3.
### Reversible
- **DP3-4** the fourteenth entry point rather than a subcommand.
- **DP3-5** no ranking; no `pg_trgm` fuzzy matching (a later unit may add it with
  `CREATE EXTENSION` as an owner decision).

## 6. What this design cannot prove
- That five families are all the mojibake there is; a sixth appears as two wrong tokens
  and a missed match, silently. The text pin makes adding one a one-line change.
- Anything about ranking quality: there is no relevance corpus.

> *Two limits found in the conductor's review of the built code, 2026-09-23, recorded here
> rather than fixed because both are environment- or input-edge cases the tests cannot
> pin without a second database: (a) `upper()` of `ñ`/accented letters depends on the
> database's `lc_ctype` — on `C` a lowercase query `española` stays `ESPAñOLA` while the
> mojibake replacement writes `Ñ`, and the two sides stop meeting; the dev database and
> the test image are `en_US.utf8`, where `upper('ñ') = 'Ñ'` (measured). A future `0019`
> may replace `upper` with an explicit `translate` of the lowercase letters. (b) The `¿ → Ñ`
> family is applied everywhere, so a query typed as a Spanish question (`¿cruz roja?`)
> becomes `ÑCRUZ ROJA?` and matches nothing; the fix is to replace `¿` only between
> letters (`regexp_replace` with lookarounds), which the frozen `0018` cannot get once
> applied.*
>
> *Both fixed later the same day, before `0018` was applied anywhere: `translate` lists
> `áéíóúüñ` alongside the capitals, and `¿` becomes `Ñ` only when a letter precedes and
> follows it (`([A-Za-zÀ-ÿ])¿(?=[A-Za-zÀ-ÿ])`, an explicit range so it does not depend on
> `lc_ctype` either). §2.1 step 3 as written above is therefore superseded by the migration's
> own header.*

## 7. Provenance
Fixture and `SELECT`s on 5433, 2026-09-23. Families: `ingestion/08-measurements.md`.
