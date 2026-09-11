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

Indexing `entidad_nombre` matters: Cruz Roja appears under **42 spellings** including `CREU ROJA`, `CRUZ VERMELLA` and `MUNGIALDEKO GURUTZE GORRIA`. A search for any variant must find the entity, even though the variants are never used as a key.

The `spanish` configuration gives real stemming, which matters for a corpus this formulaic.

## What does the actual work

Structured filters, not text:

```
entidad (nif) · tipo_entidad · forma_juridica
convocante / organo · nivel1 (ESTATAL|AUTONOMICA|LOCAL)
finalidad · dominio_politica · cpv
instrumento · ruta_concesion
rango de importe · rango de fechas (concesion y alta)
```

"How much did Cruz Roja receive in 2025" is `nifCif` + date range, not a search query.

## Mojibake

The source ships corrupted text — `CRUZ ROJA ESPAÃ‘OLA`, `ESPAÐOLA`, `ESPA&XD1OLA`. Store raw, and index a normalised form alongside so a correctly-spelled query still matches a corrupted record. Never repair the raw value in place: it is evidence of what the source published.

## Legal-basis reference table

The ~10 BOE-A dispositions reachable via `urlBR` are stored as a small reference table. They are the legal basis a citation should point at — not a search corpus.

## If the corpus later grows

Adding 2018-2024 BOE contracts or PLACSP would multiply prose, at which point the vector question is worth reopening. The decision is scoped to v1's measured corpus, not asserted in general.
