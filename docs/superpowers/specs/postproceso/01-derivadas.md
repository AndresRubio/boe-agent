# Derived columns

Everything here is produced from L1. Each carries the method that produced it, so it can be recomputed and compared rather than silently overwritten.

| Column | On | Produced from | Certainty |
|---|---|---|---|
| `forma_juridica` | `entidad` | NIF prefix, as published, **but only the seventeen letters Orden EHA/451/2008 arts. 2-5 assign to legal persons and entities without personality (`A B C D E F G H J N P Q R S U V W`), `NULL` otherwise; amended 2026-09-13, see below** | **objective** |
| `tipo_entidad` | `entidad` | prefix mapping plus a curated `Q` list, two published CSVs (`datos/tipo_entidad_prefijos.csv`, `datos/tipo_entidad_excepciones.csv`); the unknown is `sin_clasificar` (the analogue of `dominio_politica`'s `0`), `NOT NULL`, counted. **Built 2026-09-22 by P1** (`0016`, see below). **`Q`/`V` corrected 2026-09-13**: the curated list holds for `Q` but is refuted for `V` (420 distinct NIFs in 12 days, only 16 repeat); see [storage/00-decisions.md](../storage/00-decisions.md) decision 18 and `PLAN.md` D-1, open *(2026-10-16, E13: the open question is unit 5's `_medido.md` D-1; the plan's D-1 only records that the curation premise is refuted; both are copied in [`../../notas-citadas/unidad-5-entidades/`](../../notas-citadas/unidad-5-entidades/))*; `V` maps to `sin_clasificar` by an explicit row. *The `Q` cell read "25 distinct NIFs -> 95% of `Q`'s money, measured" until 2026-09-22, when January 2025 gave 25 NIFs -> 59.05% of `Q`'s €14,083,898.34 (496 NIFs); the 12-day figure was dominated by one €85M grant* | mapping, auditable |
| `dominio_politica` | `organo` | `<departamento codigo>` -> `finalidad` id, via a published CSV; `0` = unmapped. **Amended 2026-09-22**: this row said "on `anuncio`, from `nif_organo` -> buyer mapping"; `anuncio` never existed, and keying on the NIF was rejected by measurement (see below) | mapping, auditable |
| `retraso_publicacion` | `concesion` | `fecha_alta - fecha_concesion`. **Built 2026-09-23 by P2** as a generated stored column on `concesion` (`0017`, see below) | **arithmetic** |
| `ruta_concesion` | `convocatoria` | classifier over `descripcion` | **uncertain, see [03](03-clasificacion.md)** |
| `es_ute` | `entidad` | `left(nif, 1) = 'U'`, **not** `forma_juridica = 'U'`; the two diverge on natural-person NIFs, **amended 2026-09-13, see below** | **objective** |
| `nombre_preferido` | `entidad` | most frequent observed variant | display only |

Only `ruta_concesion` is inferred. The rest are joins, arithmetic or published mappings, because `finalidad`, CPV, `instrumento` and `forma_juridica` all arrive coded from source at 100% coverage.

## `forma_juridica` and `es_ute`, amended 2026-09-13

Unit 5's integration task amended both rows. The old wording (`forma_juridica` = "NIF
prefix, as published", `es_ute` = `forma_juridica = 'U'`) is what `migraciones/0008_entidades.sql`
and `boe_agent.dominio.nif` **stopped doing**, so leaving it here would have left a spec and a
schema diverging with nothing watching. The reasoning is in the migration, next to each
generated column; the short version:

**`forma_juridica` is `NULL` outside the seventeen letters.** "The NIF prefix, as published"
read literally put things in the column that are not a legal form of anything: a DNI gave
the **digit** `'1'`, and `K`/`L`/`M`, which RD 1065/2007 (RGAT) arts. 19-20 reserve for
natural persons and which the CIF character class `[A-HJ-NP-SUVW]` accepts in good faith,
gave a natural-person marker dressed as a legal form. Restricting it to the Orden's
seventeen letters is what makes `nif IS NOT NULL AND forma_juridica IS NULL` mean exactly
"has a NIF and it is not a legal person's", the population owner decision O1.3
requires to be **counted and published**. It is still objective: the published letter or
nothing, with no mapping. The letters are written once, in
`boe_agent.dominio.nif.LETRAS_DE_PERSONA_JURIDICA`, and a text test pins the migration's copy to it.

**`es_ute` is `left(nif, 1) = 'U'`, and it is not the same expression any more.** They agree
wherever `forma_juridica` is non-NULL, and diverge on exactly the natural-person NIFs: for
`12345678Z`, `X1234567L` or `K2866001G` the column says `false` and the old rule would say
`NULL`. `false` is deliberate and is the stronger claim: a natural person **is not** a
temporary business union, and that is knowledge, not absence of evidence. `NULL` is reserved
for `nif IS NULL`, so that `es_ute IS NULL` if and only if `nif IS NULL` and the UTE rate
keeps a recoverable denominator. The divergence is pinned to exactly that population, so it cannot
grow in silence: in `tests/db/test_entidades_esquema.py`, `TestEsUteYFormaJuridicaDivergenYSeSabeDonde`
keeps the half where both expressions agree, and `TestFormaJuridicaSoloParaPersonasJuridicas` with
`TestEntidadClaveDeDosProcedencias::test_ninguna_procedencia_fabrica_un_nif` pin the half where they
diverge (that class's own test of it went in the 2026-10-13 test review, §4, as their duplicate).

## `retraso_publicacion`

`fecha_alta - fecha_concesion`, in days. It is trivial arithmetic, and nobody else computes it.

The LGS sets legal deadlines for publishing grant awards, so sliced per granting body this is a **compliance metric with a statutory benchmark**. Population figures were withdrawn 2026-09-12 as unreproducible (see `ingestion/08-measurements.md`). Because this is a statutory compliance metric, it must be published only on a distribution measured per award month with truncation marked.

Nobody querying BDNS live can get it, because the API exposes the two dates but no aggregation.

**Built 2026-09-23 by P2** ([design](../2026-09-23-unidad-p2-retraso-design.md), `PROGRESS.md`
§25). `concesion.retraso_publicacion` is an `integer NOT NULL` column **generated and stored**
as `fecha_alta - fecha_concesion` by migration `0017`: no code path can write it, it enters
neither `content_hash` nor `fila_hash`, and there is no CHECK on its sign. The view
`v_retraso_publicacion` serves one row per award month over current rows: `min`,
`percentile_disc` p50 and p90, `max`, `ventanas_barridas`/`dias_del_mes`, and the truncation
horizon in the row, `horizonte_dias = min over swept windows w of the month of (max
fetched_at(w)::date − w)`, with `p90_censurado = retraso_p90 >= horizonte_dias` (both `NULL`
when no window of the month is swept). `v_cobertura` gains `retraso negativo` [`concesiones
vigentes`] and the month-grained `ventanas del mes barridas` [`dias del mes de concesion`];
`python -m boe_agent.comandos.retrasos` prints the view read-only. January 2025, read-only
on 5433 on 2026-09-23, over **41,170** current rows: min 0 · p50 54 · p90 151 · max 616 days;
**0 of 41,170** negative; same day 256 · 1–30 days 15,910 · 31–90 days 12,994 · > 90 days
12,010; horizon **591** days (2026-09-14 − 2025-01-31), **31/31** windows swept, p90 not
censored. That is one month observed 19–20 months late, not a population fact. `es_ute` and
`nombre_preferido` were unit 5's (`0008`) and are untouched. The LGS benchmark and the
per-body slicing remain P7's.

*Note 2026-10-19 (A6, `PROGRESS.md` §68): the per-body slicing is built.
`v_retraso_convocante` (`0038`, applied on 5433 the same day) serves one row per award month and
granting body with the same quantiles, the month's horizon and the censoring mark;
`retrasos` prints it with the grants companions ([design](../2026-10-19-unidad-a6-retraso-por-convocante-design.md)).
The LGS benchmark is not built: no file in this repository cites the statutory number of days
or its article, and the owner chose to leave it open (`pendientes.md` A6b).*

## `tipo_entidad` and `dominio_politica`

Both are mappings **published as data alongside the code**, not logic buried in a function. Both emit an explicit unknown class (`sin_clasificar`, and an unmapped buyer) that is counted and surfaced rather than silently dropped.

**`dominio_politica` was built 2026-09-22 by unit S7** and the row above records three
departures from this page's original drawing. It lives on `organo`, keyed on the buyer's
NIF, and **not on the contract row**: denormalising it there would make `contrato.fila_hash`
a function of the CSV, so editing one mapping line would re-version every contract of that
ministry, and *"a mapping change is a re-run, not a re-ingest"*, below, would stop being
true in the most expensive place available. Its left-hand side is `<departamento codigo>`
because 15 departamentos cover the same 47 announcements as 26 órgano NIFs, with 0 NIFs
under two codes; its right-hand side is `finalidad`'s integer id so the common axis needs
no translation step; and its unknown is the integer `0`, outside `finalidades`'s 1–21,
`NOT NULL`, counted by a published quota. **The file ships with one row of twelve observed
departamentos**, deliberately (`../storage/04-taxonomias.md` and §P1).

**`tipo_entidad` was built 2026-09-22 by P1**
([design](../2026-09-22-unidad-p1-tipo-entidad-design.md), `PROGRESS.md` §24). It lives on
`entidad` as a **written** column, not a generated one: a generated column sees only its own
row, and this value depends on two files (`src/boe_agent/datos/tipo_entidad_prefijos.csv`,
fourteen prefix rows citing Orden EHA/451/2008; `src/boe_agent/datos/tipo_entidad_excepciones.csv`,
twenty curated `Q` NIFs observed in January 2025). `proyectar_entidades` writes
`tipo_de(nif)` on insert and on `DO UPDATE`, so a CSV change is a re-run of `entidades`.
It is **not on `concesion`**, for the reason `dominio_politica` is not on the contract: a
versioned row whose hash depended on a CSV would re-version every grant of every school for
one edited line. Its unknown is `sin_clasificar`, one of five literals held by the CHECK
`entidad_tipo_en_el_conjunto_cerrado` in migration `0016` (`NOT NULL DEFAULT
'sin_clasificar'`). The `entidades` command prints two quotas (`sin tipo de entidad` over
the entities with a NIF, and `dinero sin tipo de entidad` over current `ayuda_equivalente`
with an `entidad` row), and `0016` re-creates `v_cobertura` with three more rows:
`beneficiario sin tipo de entidad` [`entidades con NIF`], `dinero de beneficiario sin tipo`
[`euros de ayuda_equivalente vigentes con fila en entidad`], and its companion
`beneficiario sin fila en entidad` [`concesiones vigentes con NIF`], because the money
row's join can miss. `V` is `sin_clasificar` by an explicit row, D-1 still open.

## Recomputation

All derived columns are rebuildable from L1 with no network traffic. A mapping change is a re-run, not a re-ingest; that is why the source-coded values stay untouched beside the derived ones.
