# Search layer

**No vector index in v1** ([decision 19](00-decisions.md)).

## What exists

**Built 2026-09-23 (unit P3)**: [design](../2026-09-23-unidad-p3-busqueda-design.md),
`PROGRESS.md` §26; `migraciones/0018_busqueda.sql` and `src/boe_agent/comandos/buscar.py`.
`0018` is **written and unapplied on 5433** *(applied and frozen there on 2026-09-23)*. It is Postgres full-text search, `spanish`
configuration, over this corpus (row counts read-only on the dev database, January 2025,
design §1.3):

| text column | rows | notes |
|---|---:|---|
| `entidad_nombre.nombre_raw` | 28,006 | 109 rows carry `¿`, `Ã` or `Ð` |
| `entidad.nombre_preferido` | 27,374 | |
| `concesion.convocatoria` (current) | 41,170 rows, 1,120 distinct | median length 145, max 255; versioned |
| `concesion.descripcion_cooficial` (current, non-null) | 6,046 rows, 235 distinct | indexed together with `convocatoria` |
| `convocante_grafia` (`nivel1_raw`/`nivel2_raw`/`nivel3_raw`) | 421 | the three raw levels, joined |
| `organo_grafia.organo_raw` | 7 | BOE: the buyer's name |
| `contrato.adjudicatario_raw` (current) | 7 | BOE: the awardee's name; versioned |

- The normaliser, `normalizar_busqueda(text)`, is one SQL function, `IMMUTABLE STRICT`,
  applied to **both** the indexed expression and the query, so the two sides cannot drift.
  In order: the **six** mojibake families, longest first (`&XD1`, `Ã‘`, `Ã¿`, `Ã?` → `Ñ`;
  `Ã‰` → `É`; then the single characters `¿` → `Ñ`, `Ð` → `Ñ`; `Ã¿` contains `¿`, so the
  order matters); `upper()`; `translate('ÁÉÍÓÚÜ' → 'AEIOUU')`. **`Ñ` is kept** (it is a
  letter; stripping it would merge `AÑO` with `ANO`). **Only those six accented letters are
  stripped**: Catalan `È` and `Ò` (and any other accent outside `ÁÉÍÓÚÜ`) are not, so
  `VALÈNCIA` and `VALENCIA` do not meet. It is a search heuristic, not a repair: a literal
  `¿` in a description indexes as `Ñ`.
- Six expression GIN indexes, `gin (to_tsvector('spanish', normalizar_busqueda(…)))`, one
  per row of the table above except that `convocatoria` and `descripcion_cooficial` share
  one: `entidad_nombre_busqueda_idx`, `entidad_busqueda_idx`,
  `convocante_grafia_busqueda_idx`, `organo_grafia_busqueda_idx`, `concesion_busqueda_idx`
  and `contrato_busqueda_idx`. The last two are **partial** (`WHERE valid_to IS NULL`):
  current rows are the only population a search serves. **No stored `tsvector` column**:
  `concesion` is versioned (~19.7M rows per backfilled year), a stored column would be
  written for every tombstoned version too and `COLUMNAS_VERSION` would gain a column nobody
  reads; an expression index occupies no space in the row and changes no `INSERT`.
  `contrato_busqueda_idx` has **no function reading it** in v1.
- Four functions, all `STABLE`, all on `plainto_tsquery('spanish',
  normalizar_busqueda($1))`. An empty or stop-word-only query (`''`, `'de la'`) is an empty
  `tsquery` and returns zero rows, never an error and never everything. There is no ranking;
  the orders exist so two identical calls agree:

  | function | one row per | order |
  |---|---|---|
  | `buscar_entidades(texto)` | `entidad` (`clave, nif, nombre_preferido, grafias_coincidentes, veces_coincidentes`), matched through `entidad_nombre` **or** `nombre_preferido`; two indexed lookups are joined instead of one `OR`, so both GIN indexes are used | `veces_coincidentes DESC, clave` |
  | `buscar_convocantes(texto)` | `convocante` (`id, nivel1, nivel2, nivel3, grafias_coincidentes`) | `grafias_coincidentes DESC, id` |
  | `buscar_organos(texto)` | `organo` (`nif_organo, grafias_coincidentes`) | `grafias_coincidentes DESC, nif_organo` |
  | `buscar_convocatorias(texto)` | distinct current `(id_convocatoria, convocatoria)` (`… , concesiones`) | `concesiones DESC, id_convocatoria, convocatoria` |

- The reporter, `python -m boe_agent.comandos.buscar <texto>`, is the fourteenth entry
  point and the fifth read-only mode (it applies no migration). It prints one summary line,
  `"<texto>": N entidades · N convocantes · N órganos · N convocatorias`, with each corpus's
  true count, then up to 20 rows per corpus, and no percentage. It exits 2 with no argument,
  or on a base missing a table or one of the four functions (a base through `0017` has every
  table and no function, so it checks `to_regprocedure` too).
- Extensions are available, but neither installed nor needed. `unaccent`, `pg_trgm` and
  `fuzzystrmatch` are available on the dev server and not installed (measured 2026-09-23).
  `CREATE EXTENSION` needs privileges this project should not assume, and `unaccent()` is
  `STABLE`, which an expression index cannot use; everything above is `replace`, `upper` and
  `translate`, all `IMMUTABLE`.

**`lote.descripcion` and `anuncio.organo_raw` never existed.** Decision 16 collapsed the pair
into `contrato` (`../storage/00-decisions.md`, "Decision 16, reaffirmed"), which carries no
description column at all. What BOE contributes to the search corpus instead is the buyer's
name, `organo_grafia.organo_raw`, and the awardee's, `contrato.adjudicatario_raw`. The
sketch this section carried until 2026-09-23 is kept as it stood:

> ```
> Postgres full-text search, 'spanish' configuration, over:
>   concesion.descripcion / convocatoria.descripcion   (116 chars median)
>   entidad.nombre_preferido  +  entidad_nombre.nombre_raw
>   convocante.nivel3
>   lote.descripcion
>   anuncio.organo_raw
> ```

Indexing `entidad_nombre` matters: Cruz Roja (`Q2866001G`) appears under 133 distinct spellings across its full history (5,867 records, 2022-01-01 -> 2026-09-10, one `idPersona`, measured 2026-09-13 via `nifCif=Q2866001G`; see `../ingestion/08-measurements.md`), including `CREU ROJA`, `CRUZ VERMELLA` and `MUNGIALDEKO GURUTZE GORRIA`. A search for any variant must find the entity, even though the variants are never used as a key.

**This document said "42 spellings" with no window until 2026-09-13.** That figure is a 2026-YTD snapshot, correct as such and still exactly 42 today against 375 records, and **not a property of the entity**: 100 spellings in 2025, 133 across the corpus. Always carry the window. `../ingestion/IMPLEMENTATION-ORDER.md` and `../storage/03-entidades.md` exist in their current form to stop 42 being read as a property; this file was missed by both earlier sweeps, which were scoped to `ingestion/` and `storage/`.

The `spanish` configuration gives real stemming, which matters for a corpus this formulaic.

## What does the actual work

Structured filters, not text:

```
entidad (clave) · tipo_entidad · forma_juridica
convocante / organo · nivel1 (ESTATAL|AUTONOMICA|LOCAL)
finalidad · dominio_politica · cpv
instrumento · ruta_concesion
rango de importe · rango de fechas (concesion y alta)
```

A third correction, 2026-09-22 (unit S5): **`nivel1`'s values are `ESTADO`, `AUTONOMICA`,
`LOCAL` and `OTROS`: four, not three, and the first is not `ESTATAL`.** Measured read-only
on the dev database over the 41,170 current January 2025 `concesion` rows, where all four
occur: `ESTADO` 24,032 rows, `AUTONOMICA` 11,243, `LOCAL` 5,644, `OTROS` 251. A filter built
from this sketch would have offered a value the column never holds and silently hidden the
`OTROS` bucket. `migraciones/0012_convocantes.sql` deliberately puts **no CHECK** on the
column, since a fifth value must be publishable and not an abort against a frozen file. So
nothing in the schema would have caught the sketch either; the command publishes the distinct
count instead.

Two corrections to that sketch, 2026-09-13:

- **it read `entidad (nif)`**. `entidad` is no longer keyed by NIF: decision O2 (`../ingestion/00-decisions.md`, decision 2 as amended) gives the no-NIF bucket one entity per `idPersona`, and `migraciones/0008_entidades.sql` keys the table on a generated `clave` (`'nif:' || nif` / `'idp:' || id_persona`), with `nif` and `id_persona` both nullable columns beside it. Filtering by NIF is still possible, on the `nif` column instead of the key.
- **`tipo_entidad` is not populated.** Unit 5 deliberately did not create it (`PLAN.md`, decision D2): there is no data directory for the curated list and no code path that would fill it, and the curation premise for `V` is refuted with its denominator in `../storage/03-entidades.md`. It stays in this sketch as an intended filter, not an available one. `forma_juridica` (the published NIF prefix, restricted to the seventeen letters of Orden EHA/451/2008) is the one that exists today.

> *2026-09-22 (unit P1): **`tipo_entidad` is now available as a filter.** The bullet above
> stays as it stood; `migraciones/0016_tipo_entidad.sql` added `entidad.tipo_entidad`, and
> `comandos.entidades` writes it from two published CSVs (`src/boe_agent/datos/`), the
> curated `Q` list included, with `V` still mapped to `sin_clasificar` pending `PLAN.md` D-1
> (`IMPLEMENTATION-ORDER.md` §P1, `PROGRESS.md` §24). Unit P3 (2026-09-23) does not filter
> by it: search is the entry, `tipo_entidad` a filter applied to what it returns.*
>
> *2026-10-16, E13: the D-1 that `V` waits on is unit 5's `_medido.md` D-1, the open
> question with its four options; the plan's D-1 only records that the curation premise is
> refuted. Both are copied in [`../../notas-citadas/unidad-5-entidades/`](../../notas-citadas/unidad-5-entidades/).*

"How much did Cruz Roja receive in 2025" is `nifCif` + date range, not a search query.

## Mojibake

**The count is six now** (2026-09-23): the five below plus `ESPA&XD1OLA`, 14 records of the fixture (see the correction at the end of this section). `normalizar_busqueda` handles all six. The paragraph as it stood:

The source ships corrupted text, in **five** measured families: `ESPA¿OLA` (81 records, `U+00BF`), `ESPAÃ¿OLA` (49, `U+00C3 U+00BF`), `ESPAÐOLA` (43, `U+00D0`), `ESPAÃ‘OLA COMITÃ‰...` (9) and `ESPAÃ?OLA` (4), measured 2026-09-13 over the 5,867 records of `nifCif=Q2866001G`. Store raw, and index a normalised form alongside so a correctly-spelled query still matches a corrupted record. Never repair the raw value in place: it is evidence of what the source published.

**This document listed `ESPA&XD1OLA` here as observed text until 2026-09-13.** The 5,867-record re-measurement **did not find it**, which says only that it is not in those records, not that it does not exist. It is withdrawn from the examples and recorded here rather than deleted. `../ingestion/05-scope-rules.md`, `../ingestion/08-measurements.md` and `../storage/03-entidades.md` carry the same annotation.

> *Corrected 2026-09-23 (unit P3): `ESPA&XD1OLA` **is** in the records. `tests/fixtures/concesiones_nif_Q2866001G.json`, which holds 1,925 of those 5,867 captured the same 2026-09-13, contains it **14 times** as one spelling (`Q2866001G CRUZ ROJA ESPA&XD1OLA`), a mutilated HTML entity `&#XD1;`. The 2026-09-13 re-measurement missed it, most likely because it searched for the five UTF-8/latin-1 shapes and not for an entity. Mojibake is therefore **six** families, and `normalizar_busqueda` in `migraciones/0018_busqueda.sql` handles all six.*

## Legal-basis reference table

The ~10 BOE-A dispositions reachable via `urlBR` are stored as a small reference table. They are the legal basis a citation should point at, not a search corpus.

## If the corpus later grows

Adding 2018-2024 BOE contracts or PLACSP would multiply prose, at which point the vector question is worth reopening. The decision is scoped to v1's measured corpus, not asserted in general.
