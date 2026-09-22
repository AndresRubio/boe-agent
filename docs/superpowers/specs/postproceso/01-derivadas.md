# Derived columns

Everything here is produced from L1. Each carries the method that produced it, so it can be recomputed and compared rather than silently overwritten.

| Column | On | Produced from | Certainty |
|---|---|---|---|
| `forma_juridica` | `entidad` | NIF prefix, as published, **but only the seventeen letters Orden EHA/451/2008 arts. 2-5 assign to legal persons and entities without personality (`A B C D E F G H J N P Q R S U V W`) — `NULL` otherwise; amended 2026-09-13, see below** | **objective** |
| `tipo_entidad` | `entidad` | prefix mapping; **`Q`/`V` corrected 2026-09-13** — curated list holds for `Q` (25 distinct NIFs -> 95% of `Q`'s money, measured) but is refuted for `V` (420 distinct NIFs in 12 days, only 16 repeat) — see [storage/00-decisions.md](../storage/00-decisions.md) decision 18 and `PLAN.md` D-1, open | mapping, auditable |
| `dominio_politica` | `organo` | `<departamento codigo>` -> `finalidad` id, via a published CSV; `0` = unmapped. **Amended 2026-09-22** — this row said "on `anuncio`, from `nif_organo` -> buyer mapping"; `anuncio` never existed, and keying on the NIF was rejected by measurement (see below) | mapping, auditable |
| `retraso_publicacion` | `concesion` | `fecha_alta - fecha_concesion` | **arithmetic** |
| `ruta_concesion` | `convocatoria` | classifier over `descripcion` | **uncertain — see [03](03-clasificacion.md)** |
| `es_ute` | `entidad` | `left(nif, 1) = 'U'` — **not** `forma_juridica = 'U'`; the two diverge on natural-person NIFs, **amended 2026-09-13, see below** | **objective** |
| `nombre_preferido` | `entidad` | most frequent observed variant | display only |

Only `ruta_concesion` is inferred. The rest are joins, arithmetic or published mappings — because `finalidad`, CPV, `instrumento` and `forma_juridica` all arrive coded from source at 100% coverage.

## `forma_juridica` and `es_ute`, amended 2026-09-13

Unit 5's integration task amended both rows. The old wording — `forma_juridica` = "NIF
prefix, as published", `es_ute` = `forma_juridica = 'U'` — is what `migraciones/0008_entidades.sql`
and `boe_agent.dominio.nif` **stopped doing**, so leaving it here would have been a spec and a
schema diverging with nothing watching. The reasoning is in the migration, next to each
generated column; the short version:

**`forma_juridica` is `NULL` outside the seventeen letters.** "The NIF prefix, as published"
read literally put things in the column that are not a legal form of anything: a DNI gave
the **digit** `'1'`, and `K`/`L`/`M` — which RD 1065/2007 (RGAT) arts. 19-20 reserve for
natural persons, and which the CIF character class `[A-HJ-NP-SUVW]` accepts in good faith —
gave a natural-person marker dressed as a legal form. Restricting it to the Orden's
seventeen letters is what makes `nif IS NOT NULL AND forma_juridica IS NULL` mean exactly
"has a NIF and it is not a legal person's" — which is the population owner decision O1.3
requires to be **counted and published**. Still objective: the published letter or nothing,
no mapping. The letters are written once, in
`boe_agent.dominio.nif.LETRAS_DE_PERSONA_JURIDICA`, and a text test pins the migration's copy to it.

**`es_ute` is `left(nif, 1) = 'U'`, and it is not the same expression any more.** They agree
wherever `forma_juridica` is non-NULL, and diverge on exactly the natural-person NIFs: for
`12345678Z`, `X1234567L` or `K2866001G` the column says `false` and the old rule would say
`NULL`. `false` is deliberate and is the stronger claim — a natural person **is not** a
temporary business union, and that is knowledge, not absence of evidence. `NULL` is reserved
for `nif IS NULL`, so that `es_ute IS NULL` if and only if `nif IS NULL` and the UTE rate
keeps a recoverable denominator. `tests/db/test_entidades_esquema.py::TestEsUteYFormaJuridicaDivergenYSeSabeDonde`
pins the divergence to exactly that population, so it cannot grow in silence.

## `retraso_publicacion`

`fecha_alta - fecha_concesion`, in days. Trivial arithmetic, and nobody else computes it.

The LGS sets legal deadlines for publishing grant awards, so sliced per granting body this is a **compliance metric with a statutory benchmark**. Population figures withdrawn 2026-09-12 as unreproducible — see `ingestion/08-measurements.md`. Because this is a statutory compliance metric, it must be published only on a distribution measured per award month with truncation marked.

Unavailable to anyone querying BDNS live, because the API exposes the two dates but no aggregation.

## `tipo_entidad` and `dominio_politica`

Both are mappings **published as data alongside the code**, not logic buried in a function. Both emit an explicit unknown class (`sin_clasificar`, and an unmapped buyer) that is counted and surfaced rather than silently dropped.

**`dominio_politica` was built 2026-09-22 by unit S7** and the row above records three
departures from this page's original drawing. It lives on `organo`, keyed on the buyer's
NIF, and **not on the contract row**: denormalising it there would make `contrato.fila_hash`
a function of the CSV, so editing one mapping line would re-version every contract of that
ministry — and *"a mapping change is a re-run, not a re-ingest"*, below, would stop being
true in the most expensive place available. Its left-hand side is `<departamento codigo>`
because 15 departamentos cover the same 47 announcements as 26 órgano NIFs, with 0 NIFs
under two codes; its right-hand side is `finalidad`'s integer id so the common axis needs
no translation step; and its unknown is the integer `0`, outside `finalidades`'s 1–21,
`NOT NULL`, counted by a published quota. **The file ships with one row of twelve observed
departamentos**, deliberately — `../storage/04-taxonomias.md` and §P1.

## Recomputation

All derived columns are rebuildable from L1 with no network traffic. A mapping change is a re-run, not a re-ingest — which is the point of keeping the source-coded values untouched beside the derived ones.
