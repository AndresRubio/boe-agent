# A6: publication delay per granting body, and the companions `retrasos` lacked. Design, 2026-10-19

`pendientes.md` §2, A6: *"Publication delay per body against the legal (LGS) deadline is not
built; `retrasos` prints no companions."* The spec text is `postproceso/01-derivadas.md`
§`retraso_publicacion` and `postproceso/04-metricas.md` §Timing. P2 built the delay itself
(`0017`, [design](2026-09-23-unidad-p2-retraso-design.md)): one row per award month, with its
truncation horizon in the row.

**The legal benchmark is not built.** No file in this repository states the statutory number of
days or the article that sets it: `04-metricas.md` says so in its note of 2026-09-23 ("no spec in
this repository cites the statutory number of days"), the P2 design says it in §1.3, and a search
for `38/2003`, `887/2006`, `130/2019`, "plazo legal" and "statutory deadline" over `docs/`, `src/`,
`migraciones/`, `tests/` and `datos/` finds no citation. The owner chose on 2026-10-19 to build the
rest now and leave the benchmark open (option "b"). It stays in `pendientes.md` as A6b, waiting
for the owner to give the number of days, the date it runs from and its legal source. Nothing in
this unit compares a delay with a deadline, prints "on time" or "late", or ranks bodies by delay.

What this unit builds: the delay distribution per granting body (`convocante`) and award month,
with the month's truncation mark in each row; `retrasos` and `/retrasos` print it, followed by the
grants companions from `v_cobertura`. One migration, `0038`; no parser change, no re-projection,
no live request.

## 1. Measured

Read-only `SELECT`s on 5433 (`0001`–`0037` applied), 2026-10-19, run by Claude at the owner's
word ("do it yourself") inside `SET default_transaction_read_only = on`.

- `v_retraso_publicacion`: 2025-01, 41,178 grants, min 0 · p50 54 · p90 151 · max 624 days,
  horizon 592 days, 31/31 windows swept, not censored. 2025-02, 50,058 grants, min 0 · p50 34 ·
  p90 292 · max 590, horizon 577, 28/28, not censored.
- Every current grant has a body: `sin convocante en la dimension` is 0/91,236, and no
  `clave_grafia` maps to two bodies (0), so a grant joins at most one `convocante_id`.
- Bodies with grants: 422 in January, 612 in February (1,034 month-body rows). By `nivel1`,
  over all bodies with current grants: local 494, autonómica 213, estado 34, otros 22.
- Group sizes (bodies per month, and the grants they hold):

  | grants per body | 2025-01 bodies | grants | 2025-02 bodies | grants |
  |---|---:|---:|---:|---:|
  | 1 | 119 | 119 | 159 | 159 |
  | 2–9 | 174 | 764 | 251 | 1,089 |
  | 10–99 | 89 | 2,793 | 152 | 5,151 |
  | 100–999 | 35 | 12,773 | 41 | 11,345 |
  | 1,000+ | 5 | 24,729 | 9 | 32,314 |

  Most bodies are small, and most grants sit in a handful of bodies. A per-body quantile over one
  or two grants is a fact about those grants, not about the body's habit. The count goes beside
  every row for that reason.
- The largest bodies differ a lot. January: red.es 8,896 grants, p50 5 · p90 12 days; the civil
  aviation directorate 6,755, p50 58; the agricultural insurance agency (ENESA) 5,507, p50 142;
  the Balearic agrarian guarantee fund (FOGAIBA) 983, p50 407. February: red.es 11,332, p50 3 ·
  p90 81; ENESA 9,075, p50 129; Diputación de Barcelona 3,315, p50 2; FOGAIBA 1,479, p50 377.
  Among bodies with 10 or more grants, the median of their p50s is 56 days in January (129 bodies,
  4 with p50 0) and 34 in February (202 bodies, 9 with p50 0).
- Cost: the per-body aggregate over 91,236 rows runs in 152 ms on 5433.
- **A join trap, found while measuring.** `concesion.id` is the BDNS id, unique only among
  current rows (`concesion_id_actual_idx ... WHERE valid_to IS NULL`); the primary key is
  `version_id`. Joining `v_concesion_rollup` to `concesion` on `id` alone counted 41,211
  January rows where there are 41,178: 33 closed versions came along. The join must also say
  `c.valid_to IS NULL`.

## 2. Decisions

### DA6-1 A new view, `v_retraso_convocante`; nothing existing changes (irreversible once `0038` is applied)

One row per (award month, `convocante_id`) over current grants with a body:

| column | meaning |
|---|---|
| `mes` | `to_char(fecha_concesion, 'YYYY-MM')` |
| `convocante_id` | the payer dimension's key (`0012`) |
| `concesiones` | current grants of the body in the month |
| `retraso_min`, `retraso_p50`, `retraso_p90`, `retraso_max` | as in `v_retraso_publicacion`: `min`, `percentile_disc(0.5)`, `percentile_disc(0.9)`, `max` of `concesion.retraso_publicacion` |
| `horizonte_dias` | the month's horizon from `v_ventanas_barridas`, `NULL` when the month has no swept window |
| `p90_censurado` | `retraso_p90 >= horizonte_dias`, `NULL` with the horizon |

The body comes from `v_concesion_rollup` (one definition of the grant-to-body join), the delay
from `concesion.retraso_publicacion` (one definition of the delay), joined on
`c.id = r.id AND c.valid_to IS NULL` (§1's trap). Grants without a body are left out; the existing
companion `sin convocante en la dimension` counts them (0 today).

The view is not in `pregunta/esquema.VISTAS`, so the chat never sees it and the prompt
fingerprint `27f0f04ff1fd` stays, as A5 did with its three views (DA5-1). The pages role reads it
(`RELACIONES_PAGINAS`, the generated block of `roles_demo.sql`).

`v_retraso_publicacion` is untouched: its rows, and the bytes of the month lines `retrasos`
prints, stay the same.

### DA6-2 The horizon of a body is its month's (reversible)

Windows are per day, not per body, so a tighter bound would be the minimum over the days on which
that body has grants. The month's minimum is never larger, so it never calls a truncated quantile
whole; it can mark a p90 censored that a per-day bound would not. That is the safe side, and it
keeps one horizon per month on the page. `pendientes.md` B14 already notes that the month horizon
over-censors; this view inherits it.

### DA6-3 The report: month lines, then a section per month, then the companions (reversible)

`retrasos` and `/retrasos` print, in this order:

1. The month lines, byte for byte as today.
2. Per award month, a section:

   ```
   ## retraso por convocante, 2025-01: 422 convocantes con 41178/41178 concesiones del mes; horizonte 592 días [31/31 ventanas barridas]
      convocante_id · convocante · concesiones · retraso_min · retraso_p50 · retraso_p90 · retraso_max · p90_censurado
      133 · estado › ministerio para la transformación digital y de la función pública › entidad pública empresarial red.es · 8896 · 3 · 5 · 12 · 578 · no
      … (19 more rows)
      … y 402 filas más
      concesiones en las 20 filas: 33921/41178 = 82.377%  [concesiones del mes con convocante]
   ```

   *(Note 2026-10-19, after Task 2: the lines above are the real output over 5433, with `0038`
   created inside a transaction that was rolled back; only the 19 middle rows are elided here.)*

   The header pairs the month's grants with a body against all its grants (`n/N`), so the
   population of the table is named and its size stated. The rows are ordered by `concesiones`
   descending, then `convocante_id`: the largest bodies first, which ranks by size and never by
   delay. At most `MAXIMO_FILAS` (20, as `metricas`) rows per month; when rows are cut, a footer
   says how many, and one line pairs the grants shown with the grants of the month that have a body.
   `p90_censurado` prints `sí`, `no`, or `-` when the month has no swept window. A month whose
   grants have no body prints its header and `(sin filas)`.
3. `compañeras [concesiones]:` with every `v_cobertura` row of the grants book without `ventana`,
   in `metricas`' form (`metricas.lineas_companeras`, a sibling command's pure helper). They are
   of everything loaded: `retrasos` takes no period.

All three readings run in one `REPEATABLE READ, READ ONLY` transaction (`lectura.leer_varias`), so
the sections, their month lines and the companions describe the same data.

The delay lines still carry no percentage. The two `n/d = %` forms that do appear are a share of
grants shown and the coverage companions, each with its pair and its population.

### DA6-4 No period, no benchmark, no ranking by delay

`retrasos` keeps no period argument: its grain is already the award month. The benchmark is A6b.
Ordering by p50 or p90 would read as a league table of late bodies, and with most bodies holding
one to nine grants (§1) the top of it would be noise. If the owner wants it later, it is a
reporter change.

## 3. Irreversible

`0038` is frozen the first time a writing command applies it on 5433. It is written here and
**not applied**: applying it is the owner's, recorded in `pendientes.md` as O-8. It adds one view
and changes nothing else. Until it is applied, `retrasos` exits 2 on 5433 and `/retrasos` answers
503 on the demo copy (5434), each naming `v_retraso_convocante (migración 0038)`; the demo copy
also needs `roles_demo.sh` re-run, since its generated block now grants on the view.

*(Note 2026-10-19: applied on 5433 and on 5434 the same day, at the owner's word (O-8,
`PROGRESS.md` §68), and frozen in `CONGELADAS`.)*

## 4. What the tests fix

- The view on a seeded database, numbers computed by hand from the seed: two bodies in one month
  with `percentile_disc` quantiles (`{1, 10}` gives p50 1, never 5.5); a grant without a body
  absent from the view; a closed version of a current grant not counted (§1's trap); the horizon
  and the censored mark equal to the month's, `NULL` with no swept window; per month, the bodies'
  grants plus the grants without a body equal `v_retraso_publicacion.concesiones`.
- The chat's schema text is identical with and without `0038`.
- The report: month lines unchanged and first; one section per month with its header, columns,
  rows in order, the cut at 20 with its footer and its shown-share line; `sí`/`no`/`-`; the
  companions block last; no percentage on any month line or table row.
- `retrasos` without `0038` exits 2 naming the view and its migration.
- The web page renders the sections as tables and the companions as measures (`web/forma.py`).
- Each new test seen red under one mutation, restored byte-identical.
