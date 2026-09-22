# Unit P2 — `retraso_publicacion`, and the two derivations unit 5 already built. Design, 2026-09-23

The second post-processing unit. `postproceso/IMPLEMENTATION-ORDER.md` §P2 names three
arithmetic derivations: `retraso_publicacion`, `es_ute`, `nombre_preferido`. **Two of the
three exist since unit 5** (`0008`: `entidad.es_ute` is a generated column, `nombre_preferido`
is written by `proyectar_entidades` with a deterministic tie-break, both tested), so P2 is
one column, one view, one read-only reporter — and the discipline the order demands for a
**statutory compliance metric**: *per award month, with its truncation clearly marked*, and
never a min/max/bucket share stated as a population fact.

**Zero live requests were spent on this document.** Every figure is a read-only `SELECT`
over the dev database on 5433 (January 2025: 41,170 current `concesion` rows, 34 BDNS
windows in `l0_paginas` fetched between 2026-09-12 and 2026-09-14) or a prior measurement
cited with its date. Nothing was written.

Spec lineage: [`postproceso/01-derivadas.md`](postproceso/01-derivadas.md) §`retraso_publicacion`,
[`postproceso/04-metricas.md`](postproceso/04-metricas.md) §Timing,
[`ingestion/08-measurements.md`](ingestion/08-measurements.md) §"Publication lag" (the
withdrawn figures and the truncation table), [`ingestion/04-sync.md`](ingestion/04-sync.md)
§"The 2025-only seed is not settled".

---

## 1. The population, measured 2026-09-23 on January 2025

### 1.1 The value itself

`fecha_alta − fecha_concesion` in days, over the 41,170 current rows (both dates `date`,
both `NOT NULL` since `0007`):

| statistic | days |
|---|---:|
| min | 0 |
| median | 54 |
| p90 | 151 |
| max | **616** (award 2025-01-03, registered 2026-09-11) |
| negative values | **0 of 41,170** |

| bucket | rows | share |
|---|---:|---:|
| same day | 256 | 0.62% |
| 1–30 days | 15,910 | 38.64% |
| 31–90 days | 12,994 | 31.56% |
| > 90 days | 12,010 | 29.17% |

Per award day the maximum ranges from **66** (2025-01-26) to **616** (2025-01-03); 26 of
the 31 days exceed 400. The 562 that `08-measurements.md` recorded for 2025-01-01 on
2026-09-13 reads 562 here too.

**None of these is a population fact and this document does not promote one.** They are
what one month looks like when observed 19–20 months later; `08-measurements.md` withdrew
the earlier "min 21 · max 221" for exactly the reason §1.2 formalises.

### 1.2 Truncation, and the number that marks it

A lag can only be observed if the record had been registered by the time its window was
fetched. For an award on day *d* whose window was last fetched on date *o*, every lag
≤ *o − d* is observable and every lag above it is not. Per award month the guaranteed
bound is the **smallest** such value over the month's swept windows:

```
horizonte_dias(mes) = min over swept windows w of the month of (max fetched_at(w)::date − w)
```

January 2025: all 31 windows were last fetched on **2026-09-14**, so the horizon is
2026-09-14 − 2025-01-31 = **591 days**. The month's p90 (151) sits far below it and is a
real quantile; the max (616) exceeds it and is one early-month award, not a bound on
January's tail. A month whose horizon is 42 days (the 2026-07 row of `08-measurements.md`)
has a median of 33 that is **not** a median of anything but of what had been registered by
then, and the view must say so in the row rather than in a footnote.

Two more facts the view needs: whether the month was swept whole (**31 of 31** windows
here; a partial month is a different population), and that **0 of 41,170** rows have
`fecha_alta` after their window's last fetch (the sanity check that `fecha_alta` is what the
source registered, not what this project observed).

### 1.3 What already exists and is not rebuilt

- `entidad.es_ute` — `0008`, generated `left(nif, 1) = 'U'`, pinned in
  `tests/db/test_entidades_esquema.py`. Not touched.
- `entidad.nombre_preferido` — written by `proyectar_entidades`, most frequent grafía with
  a deterministic tie-break, `tests/db/test_entidades.py::TestNombrePreferido`. Not touched.
- Per-convocante slicing and the LGS benchmark — **P7's**, and no spec in this repository
  cites the statutory number of days, so this unit does not either.

---

## 2. Derived and recomputable — one column on a versioned table, and why that is safe

`retraso_publicacion` is pure arithmetic over two columns of its own row, so it is a
**generated stored column** on `concesion`, like `entidad.forma_juridica`: no code path can
write it wrong, no re-run can drift from it. Adding it by `ALTER TABLE` to a versioned table
is safe because it enters **neither hash**: `content_hash` and `fila_hash` are computed in
Python from the parsed fields (`db/concesiones_versionadas.py`), the `INSERT` names its
columns explicitly and a generated column cannot be named, and PostgreSQL computes the
value for every existing row at `ALTER` time. Tombstoned versions get it too, which is
correct: their two dates are theirs.

No CHECK on the sign. A negative would mean the source registered a grant before awarding
it — a fact to **count**, not to refuse at the schema, so `v_cobertura` gains the row
`concesiones / retraso negativo` over `concesiones vigentes` (§3.3).

---

## 3. What P2 builds

### 3.1 The column — migration `0017`

```sql
ALTER TABLE concesion
  ADD COLUMN retraso_publicacion integer NOT NULL
    GENERATED ALWAYS AS (fecha_alta - fecha_concesion) STORED;
CREATE INDEX concesion_por_retraso ON concesion (retraso_publicacion) WHERE valid_to IS NULL;
```

### 3.2 The view — `v_retraso_publicacion`, one row per award month

| column | meaning |
|---|---|
| `mes` | `to_char(fecha_concesion, 'YYYY-MM')` of current rows |
| `concesiones` | current rows in the month |
| `retraso_min`, `retraso_p50`, `retraso_p90`, `retraso_max` | `min`, `percentile_disc(0.5)`, `percentile_disc(0.9)`, `max` — `percentile_disc`, so every published quantile is an observed value |
| `ventanas_barridas` | distinct BDNS windows of the month present in `l0_paginas` |
| `dias_del_mes` | calendar days of the month |
| `horizonte_dias` | §1.2, over the swept windows; `NULL` when none is swept |
| `p90_censurado` | `retraso_p90 >= horizonte_dias` — the mark, in the row |

Only current rows (`valid_to IS NULL`). No percentage, no share, no "on time" flag: the
view serves the distribution and its bound; the benchmark is P7's.

### 3.3 The coverage companions — in `0017`'s `CREATE OR REPLACE VIEW v_cobertura`

| libro | figura | ventana | numerador / denominador | poblacion |
|---|---|---|---|---|
| concesiones | retraso negativo | NULL | rows with `retraso_publicacion < 0` / current rows | `concesiones vigentes` |
| concesiones | ventanas del mes barridas | the month `YYYY-MM` | `ventanas_barridas` / `dias_del_mes` | `dias del mes de concesion` |

The second is the month-grain companion of the view: a distribution over a month with 3 of
31 days swept is served with `3/31` beside it, the same way `descartes de L0` carries its
window. `v_cobertura`'s body is `0016`'s copied verbatim plus these two branches.

### 3.4 The reporter — `python -m boe_agent.comandos.retrasos`, the thirteenth entry point

Read-only, the shape of `comandos/cobertura.py`: `exigir_tablas` over `concesion`,
`l0_paginas`, `v_retraso_publicacion`; one `SELECT` ordered by month; one printed line per
month:

```
2025-01: 41170 concesiones, retraso min 0 · p50 54 · p90 151 · max 616 días; horizonte 591 días [31/31 ventanas barridas]
```

followed by ` · p90 CENSURADO` when the mark is set, and `; horizonte sin ventanas barridas`
when `horizonte_dias` is `NULL`. No percentage. Exit 0 always, 2 when the schema is
incomplete. Never applies a migration.

> *Note 2026-09-23, after Task 2 (`a62fcb5`): the reporter as built does not append
> `; horizonte sin ventanas barridas` after the line. When `horizonte_dias` is `NULL`, the
> words `horizonte sin ventanas barridas` **replace** the `horizonte N días` part, and the
> `[0/N ventanas barridas]` bracket stays: `…max 12 días; horizonte sin ventanas barridas
> [0/31 ventanas barridas]`. The paragraph above is kept as it was designed.*

### 3.5 Review changes — note 2026-09-23, after the P2 code review (`0017` still unapplied)

*§3.1–§3.4 above are kept as they were designed. `0017` was edited in place, which is legal
only because it has not been applied on 5433. What changed, and why:*

- **Timezone.** The last fetch day of a window is `(max(fetched_at) AT TIME ZONE 'UTC')::date`,
  not a bare `::date`: the bare cast reads the session `TimeZone`, so a window fetched at
  23:30 UTC gave a horizon one day longer under `Europe/Madrid`. The horizon is a property of
  the data, not of the session.
- **Endpoint.** Windows count only for `fuente = 'bdns' AND endpoint = 'concesiones/busqueda'`
  (the literal mirrors `fuentes.bdns.ENDPOINT_CONCESIONES`; a text test ties the two copies).
  A `grandesbeneficiarios/busqueda` page with a `ventana` in the month is not a sweep of it.
- **Future window.** A window whose last fetch is before its own day is not a sweep and is
  excluded (`HAVING … >= ventana::date`), so `horizonte_dias` is never negative.
- **The window aggregate is its own view.** `v_ventanas_barridas (mes, ventanas_barridas,
  dias_del_mes, horizonte_dias)` reads only `l0_paginas`, one row per month with at least one
  swept window. `v_retraso_publicacion` `LEFT JOIN`s it (a month with grants and no window
  still reads `0` / `NULL`). `v_cobertura`'s `ventanas del mes barridas` row reads
  `v_ventanas_barridas`, so asking for coverage computes no percentile, and **a swept month
  with zero grants now appears with its pair**. The price: a month with grants and no swept
  window no longer has a coverage row (its `0`/`NULL` stays in `v_retraso_publicacion`); on
  the real path grants only enter L1 from their own day's window. `ventana::date` in the new
  view relies on `l0_paginas_ventana_es_fecha_iso` (`0015`), now watched by name.
- **No index.** `concesion_por_retraso` is dropped from §3.1: the view aggregates every current
  row by month and nothing filters on a lag range, so it served no query. It is gone from
  `INDICES_QUE_NO_RESTRINGEN` and from the pinned index list.
- **One shared reader.** `comandos/cobertura.py` and `comandos/retrasos.py` share
  `db.lectura.leer(conn, *, tablas, consulta)`: `exigir_tablas`, execute, fetch, `rollback()`
  always, the connection left open. Both `TABLAS_EXIGIDAS` gain `v_ventanas_barridas`.

---

## 4. The guards, and what each refuses

- **The column cannot be written**: `INSERT` naming `retraso_publicacion` raises
  `GeneratedAlways`; a row's value equals `fecha_alta − fecha_concesion` by construction.
- **The view refuses nothing and hides nothing**: a negative lag appears in `retraso_min`
  and in the coverage row; a month with no swept window has `horizonte_dias NULL` and
  `p90_censurado NULL`, never `false`.
- **The reporter never applies migrations** and never prints a rate.

---

## 5. Done when — falsifiable, each with its mutation

| # | Criterion | Mutation that must turn it red |
|---|---|---|
| **P2-C1** | For every current row, `retraso_publicacion = fecha_alta − fecha_concesion` (the order's done-when), and the column cannot be inserted. | Change the expression to `fecha_concesion − fecha_alta` → the sign test red. Make it a plain `integer` column → the `GeneratedAlways` test red. |
| **P2-C2** | The view serves one row per award month with `percentile_disc` quantiles that are observed values. | Switch to `percentile_cont` → a seeded month with lags `{1, 2, 10}` gives p50 = 2 either way, so seed `{1, 10}`: `percentile_disc` says 1, `percentile_cont` 5.5 → red. |
| **P2-C3** | The truncation mark is in the row: a month whose windows were fetched `h` days after month end has `horizonte_dias = h_min`, and `p90_censurado` is true when the p90 reaches it. | Drop the `min` (take `max` over windows) → a seeded month with two windows fetched on different dates red. Delete the column → red. |
| **P2-C4** | A month with no swept window serves `NULL` horizon and `NULL` mark, not `false`. | `coalesce(..., false)` → red. |
| **P2-C5** | `v_cobertura` serves `retraso negativo` and `ventanas del mes barridas`, and `test_concesiones_trae_todas_sus_companeras`'s closed set grows by exactly those two. | Remove either branch → red. |
| **P2-C6** | The printed line carries min/p50/p90/max, the horizon and `[n/d ventanas barridas]`, marks `CENSURADO`, and never a `%`. | Delete the horizon → red; print a percentage → red. |
| **P2-C7** | `AGENTS.md` says **thirteen** entry points and the guard agrees. | With `comandos/retrasos.py` written and before either edit the guard must be observed failing. |
| **P2-C8** | `0001`–`0016` byte-identical; `0017` is the only new migration file. | Editing `0016` to add the rows → `MigracionAlterada`. |

## 6. Decisions

### Irreversible — take these before `0017` is first applied
- **DP2-1** generated stored `integer NOT NULL`, days, no sign CHECK.
- **DP2-2** the view's grain is the award month and its quantiles are `percentile_disc`.
- **DP2-3** two `v_cobertura` rows, one of them month-grained.

### Reversible
- **DP2-4** the thirteenth entry point rather than a flag on `cobertura` (the output is a
  table, not a list of pairs).
- **DP2-5** the mark is on p90. A p50 mark is one more column.

## 7. What this design cannot prove
- That `fecha_alta` is the registration date and not a later modification date. The API
  documents it as *alta*; nothing here can check it.
- Anything about months this database does not hold. January 2025 is one month observed
  late; the interesting rows (young months, partial sweeps) exist only in tests.

## 8. Provenance
`SELECT`s on `postgresql://boe:boe@localhost:5433/boe`, 2026-09-23, `valid_to IS NULL`.
