# Search layer

**No vector index in v1** ([decision 19](00-decisions.md)).

## What exists

```
Postgres full-text search, 'spanish' configuration, over:
  concesion.descripcion / convocatoria.descripcion   (116 chars median)
  entidad.nombre_preferido  +  entidad_nombre.nombre_raw
  convocante.nivel3
  lote.descripcion
  anuncio.organo_raw
```

Indexing `entidad_nombre` matters: Cruz Roja (`Q2866001G`) appears under **133 distinct spellings** across its full history (5,867 records, 2022-01-01 -> 2026-09-10, one `idPersona`, measured 2026-09-13 via `nifCif=Q2866001G` — see `../ingestion/08-measurements.md`), including `CREU ROJA`, `CRUZ VERMELLA` and `MUNGIALDEKO GURUTZE GORRIA`. A search for any variant must find the entity, even though the variants are never used as a key.

**This document said "42 spellings" with no window until 2026-09-13.** That figure is a 2026-YTD snapshot — correct as such, and still exactly 42 today against 375 records — **not a property of the entity**: 100 spellings in 2025, 133 across the corpus. Always carry the window. `../ingestion/IMPLEMENTATION-ORDER.md` and `../storage/03-entidades.md` exist in their current form to stop 42 being read as a property; this file was missed by both earlier sweeps, which were scoped to `ingestion/` and `storage/`.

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
`LOCAL` and `OTROS` — four, not three, and the first is not `ESTATAL`.** Measured read-only
on the dev database over the 41,170 current January 2025 `concesion` rows, where all four
occur: `ESTADO` 24,032 rows, `AUTONOMICA` 11,243, `LOCAL` 5,644, `OTROS` 251. A filter built
from this sketch would have offered a value the column never holds and silently hidden the
`OTROS` bucket. `migraciones/0012_convocantes.sql` deliberately puts **no CHECK** on the
column — a fifth value must be publishable, not an abort against a frozen file — so nothing
in the schema would have caught the sketch either; the command publishes the distinct count
instead.

Two corrections to that sketch, 2026-09-13:

- **it read `entidad (nif)`**. `entidad` is no longer keyed by NIF: decision O2 (`../ingestion/00-decisions.md`, decision 2 as amended) gives the no-NIF bucket one entity per `idPersona`, and `migraciones/0008_entidades.sql` keys the table on a generated `clave` (`'nif:' || nif` / `'idp:' || id_persona`), with `nif` and `id_persona` both nullable columns beside it. Filtering by NIF is still possible — on the `nif` column, not on the key.
- **`tipo_entidad` is not populated.** Unit 5 deliberately did not create it (`PLAN.md`, decision D2): there is no data directory for the curated list and no code path that would fill it, and the curation premise for `V` is refuted with its denominator in `../storage/03-entidades.md`. It stays in this sketch as an intended filter, not an available one. `forma_juridica` — the published NIF prefix, restricted to the seventeen letters of Orden EHA/451/2008 — is the one that exists today.

"How much did Cruz Roja receive in 2025" is `nifCif` + date range, not a search query.

## Mojibake

The source ships corrupted text, in **five** measured families — `ESPA¿OLA` (81 records, `U+00BF`), `ESPAÃ¿OLA` (49, `U+00C3 U+00BF`), `ESPAÐOLA` (43, `U+00D0`), `ESPAÃ‘OLA COMITÃ‰...` (9) and `ESPAÃ?OLA` (4), measured 2026-09-13 over the 5,867 records of `nifCif=Q2866001G`. Store raw, and index a normalised form alongside so a correctly-spelled query still matches a corrupted record. Never repair the raw value in place: it is evidence of what the source published.

**This document listed `ESPA&XD1OLA` here as observed text until 2026-09-13.** The 5,867-record re-measurement **did not find it** — that is not a claim that it does not exist, only that it is not in those records. It is withdrawn from the examples and recorded here rather than deleted. `../ingestion/05-scope-rules.md`, `../ingestion/08-measurements.md` and `../storage/03-entidades.md` carry the same annotation.

> *Corrected 2026-09-23 (unit P3): `ESPA&XD1OLA` **is** in the records. `tests/fixtures/concesiones_nif_Q2866001G.json` — 1,925 of those 5,867, captured the same 2026-09-13 — contains it **14 times** as one spelling (`Q2866001G CRUZ ROJA ESPA&XD1OLA`), a mutilated HTML entity `&#XD1;`. The 2026-09-13 re-measurement missed it, most likely because it searched for the five UTF-8/latin-1 shapes and not for an entity. Mojibake is therefore **six** families, and `normalizar_busqueda` in `migraciones/0018_busqueda.sql` handles all six.*

## Legal-basis reference table

The ~10 BOE-A dispositions reachable via `urlBR` are stored as a small reference table. They are the legal basis a citation should point at — not a search corpus.

## If the corpus later grows

Adding 2018-2024 BOE contracts or PLACSP would multiply prose, at which point the vector question is worth reopening. The decision is scoped to v1's measured corpus, not asserted in general.
