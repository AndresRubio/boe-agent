# Unit S8b — "`descartes de L0` counts each page once" Design, 2026-09-23

A correction to S8's `v_cobertura` (`0014`, carried verbatim through `0016`, `0017`, `0020`,
`0021` and `0022`). The two `libro = 'concesiones', figura = 'descartes de L0'` rows (the
whole population and one per ventana) sum `registros_descartados` and
`registros + registros_descartados` over **every row** of `l0_paginas`. `l0_paginas` is
append-only and stores a page again every time it is fetched again, so a re-fetched page is
counted once per fetch. This unit makes both rows read the **current cut** of each ventana,
which is the rule `db/paginas_redactadas._recorte_vigente` already applies in Python. The
fix is a new migration, **`0023`**. `0022` already exists and is frozen on 5433, and it is
also the latest body of `v_cobertura`, not `0021`.

**Zero live requests were spent on this document.** Everything measured is read-only SQL on
5433 (`BEGIN READ ONLY`, 2026-09-23) or code read by line.

Spec lineage: S8 design (`2026-09-22-unidad-s8-vistas-design.md`) §1.1, §3 (property 3, C7)
and §4.1. `ingestion/05-scope-rules.md` defines "de los N registros de este día, M eran
personas físicas". F1 design §7 is where this defect was first written down ("the fix is a
separate unit and a `0022`"; `0022` was taken by D6-3 the same day).

## 1. The defect, measured (5433, read-only, 2026-09-23)

| figure | query | value |
|---|---|---:|
| rows in `l0_paginas` | `count(*)` | **321** |
| distinct pages | `count(DISTINCT (fuente, endpoint, ventana, page_size, pagina))` | **270** |
| ventanas / cuts | distinct `ventana` / distinct `(ventana, page_size)` | **34 / 34**: no ventana has two page sizes today |
| `(fuente, endpoint)` pairs | `GROUP BY 1, 2` | **1**: `bdns` / `concesiones/busqueda`, 321 rows |
| pages stored twice | pages with `count(*) = 2` | **51**; no page is stored three times |
| `v_cobertura` total row today | `ventana IS NULL` | **2,880,491 / 2,931,013** |
| sum of the 34 per-ventana rows today | `ventana IS NOT NULL` | **2,880,491 / 2,931,013**, so C7 holds |
| latest fetch of each page, current cut (the fix) | §3's subquery | **2,428,117 / 2,469,875** |
| sum of latest `total_elements` per ventana | `DISTINCT ON (ventana) … ORDER BY fetched_at DESC, id DESC` | **2,469,875**, equal to the fixed denominator |
| ventanas whose fixed sum ≠ their latest `total_elements` | per ventana | **0 of 34**, so every ventana reconciles as `cobertura()` demands |
| January only, fixed | `ventana LIKE '2025-01%'` | **2,427,384 / 2,468,562** |

**The 51 are 50 + 1, not 51 re-fetched on 2026-09-23.**

| ventana | rows | pages | fetches | view today (num / den) | fixed |
|---|---:|---:|---|---:|---:|
| 2025-01-06 | 2 | 1 | 2026-09-14, 2026-09-23 | 8 / 206 | 4 / 107 |
| 2025-01-20 | 6 | 3 | 2026-09-14, 2026-09-23 | 45,846 / 49,525 | 22,923 / 24,763 |
| 2025-01-22 | 2 | 1 | 2026-09-14, 2026-09-23 | 3,738 / 4,997 | 1,869 / 2,498 |
| 2025-01-23 | 44 | 22 | 2026-09-14, 2026-09-23 | 425,806 / 430,831 | 212,903 / 215,416 |
| 2025-01-28 | 44 | 22 | 2026-09-14, 2026-09-23 | 418,763 / 423,599 | 209,381 / 211,799 |
| 2025-01-31 | 2 | 1 | 2026-09-14, 2026-09-23 | 9,742 / 11,725 | 4,871 / 5,862 |
| 2026-09-04 | 2 | 1 | both 2026-09-12, 19 s apart | 844 / 1,400 | 422 / 700 |

Fifty pages over six January ventanas were re-fetched on 2026-09-23. The fifty-first is page
0 of the unit-2 fixture day 2026-09-04, stored twice on 2026-09-12 at 09:09:18 and 09:09:37
**with the same `content_hash`**. The ledger shows `ingerida`, `sin_cambios`, `repaginada`,
`sin_cambios` inside 25 s, all at `total_elements = 700`. That is a development-era sequence,
and it shows that a second row does not require the content to have changed.

**S8's own measured figure was already inflated.** The 2026-09-22 value
**2,428,540 / 2,470,568** included that 2026-09-04 duplicate: 422 / 700 too many. The right
figure then was 2,428,118 / 2,469,868. The six January days since moved by net +7 records
(99 → 107, +1, −1, +1, −1, −1), which reproduces today's 2,469,875. S8's January-only
2,427,385 / 2,468,555 was correct, because January had no duplicate before 2026-09-23. The
error existed from `0014`'s first apply. It was small enough (0.03 %) to read as noise, and it
stopped being small the day the queue re-swept.

### 1.1 Who re-fetched the 50 pages on 2026-09-23

The work queue's first real run (O1, `cola procesar bdns`). **What** ran and **when** is in
the ledger, which agrees to the millisecond (below). **Who** ordered it is not in any table: "on
the owner's order" comes only from the text of `PROGRESS.md` §29 (commit `0a5dfbf`).

- `cola_de_trabajo`: 31 rows `bdns`, all `hecho`, `intentos` 0, `actualizado_en` from
  11:00:17 to 11:05:11 UTC. (`intentos` counts failures before the claim; `cola procesar`
  prints it plus one, which is why §29 quotes `hecho (intentos 1)`: `comandos/cola.py`.)
- `conteos_dia` on 2026-09-23: **25 `sin_cambios` + 6 `repaginada`**, 11:00:17 to 11:05:11
  UTC. The six `repaginada` rows are exactly the six ventanas above, each `observado_en` a
  few ms before its `cola_de_trabajo.actualizado_en`.
- `total_elements` moved on each: 99 → 107, 24,762 → 24,763, 2,499 → 2,498,
  215,415 → 215,416, 211,800 → 211,799, 5,863 → 5,862.

A `repaginada` day stores **all** its pages again, not only the one that changed. On
2025-01-23 and 2025-01-28, 21 of 22 re-stored pages carry the same `content_hash` as their
predecessor. That is the sweep's design (a new cut is written whole), and it is why any reader
of `l0_paginas` has to take one observation per page. §29 recorded that "each re-paged day now
holds exactly twice its pages". It did not record that `v_cobertura` then counted them twice.

## 2. Question 1: per receipt or per distinct page?

**Per distinct page, latest fetch, within the ventana's current cut.** The population
"registros recibidos de BDNS" means *records the source holds for the day, as last received*,
not *record deliveries*. Five reasons:

1. **The house already has one definition, and it dedups.** `paginas_redactadas.cobertura()`
   is "de los N registros de este día, M eran personas físicas" (`05-scope-rules.md`), and
   its docstring says the rule lives in one place so that two copies cannot diverge.
   `_recorte_vigente` takes the page size of the latest observation, then `DISTINCT ON
   (pagina) … ORDER BY pagina, fetched_at DESC, id DESC`, and says in its own words that
   "L0 es append-only y sumarlas todas cuenta de más". The view is a second copy of the
   same figure, and it diverged.
2. **The per-ventana row names its grain as "el mismo grano del libro diario".** The daily
   book (`conteos_dia`) holds the source's `total_elements` per observation. A day for which
   the source declares 215,416 cannot have received 430,831 records in any sense a reader of
   that row would take.
3. **A per-receipt denominator is a function of how often we look.** A daily cron re-sweep
   (`PROGRESS.md` §29 proposes one) would multiply it by the number of passes. A figure that
   grows with our own activity is not a property of the source.
4. **The rate hides the error.** Per receipt it reads 98.276 %, fixed it reads 98.309 %. Both
   look plausible, which is S8's C6 warning: the pair has to be checked against an
   independent query, not by eye. The absolute pair is off by **461,138** records, which is
   what a reader who takes the pair gets.
5. **The fixed denominator equals the sum of the latest `total_elements`** (2,469,875), which
   is the source's own count and was reached by a different query. The per-receipt one
   (2,931,013) equals nothing the source ever said.

Per receipt would be a legitimate figure with a different name (e.g. "registros servidos por
BDNS, contando cada recogida"), and it would measure our requests, not the population.
Nobody asked for it. It is not served here.

### 2.1 C7 was blind to this, and stays true

C7 (the per-ventana rows sum to the whole row) held before the fix, because both branches
double-count the same way, and it holds after it. It checks that the two grains agree with
each other, not that either is right. The new criterion S8b-C4 checks each per-ventana row
against `paginas_redactadas.cobertura()`, which is where the rule is defined.

### 2.2 Other readers of `l0_paginas`, checked

| reader | how it reads | affected? |
|---|---|---|
| `v_cobertura` / `descartes de L0` (both rows) | `sum` over all rows | **yes — this unit** |
| `v_ventanas_barridas` (`0017`) and `v_cobertura` / `ventanas del mes barridas` | `max(fetched_at)` per ventana, `count(*)` of ventanas | no: a max and a count of ventanas, not a sum over pages |
| every other `v_cobertura` branch | `concesion`, `cuarentena`, `contrato`, `organo`, `observaciones_boe`, `cola_de_trabajo`, `entidad` | no: none reads `l0_paginas` |
| `v_metrica_*` (`0019`), `v_concesion_rollup`, `v_adjudicacion` | L1 only | no |
| `comandos/conciliacion.py` | `TABLA_L0` only in `TABLAS_EXIGIDAS`, an existence check | no: it reads no row of L0 |
| `paginas_redactadas.cobertura` / `leer_ventana` / `reanudacion_almacenada` | `DISTINCT ON (pagina)` on the current cut | no: this is the rule the view adopts |
| `v_cobertura` / `completitud del sumario` (BOE) | `DISTINCT ON (ventana) … observado_en DESC` over `observaciones_boe` | no: already takes the latest observation |

## 3. The fix: `migraciones/0023_descartes_vigentes.sql`

One statement, `CREATE OR REPLACE VIEW v_cobertura`, with the same signature. The body is
**`0022`'s body character for character**, except the two `FROM` clauses of the
`descartes de L0` branches. In each of them, `l0_paginas` becomes the same subquery:

```sql
  FROM (SELECT DISTINCT ON (p.fuente, p.endpoint, p.ventana, p.pagina)
               p.ventana, p.registros, p.registros_descartados
          FROM l0_paginas p
          JOIN (SELECT DISTINCT ON (fuente, endpoint, ventana)
                       fuente, endpoint, ventana, page_size
                  FROM l0_paginas
                 ORDER BY fuente, endpoint, ventana, fetched_at DESC, id DESC) AS r
               USING (fuente, endpoint, ventana, page_size)
         ORDER BY p.fuente, p.endpoint, p.ventana, p.pagina, p.fetched_at DESC, p.id DESC) AS l0
```

The `SELECT` lists, the `coalesce`s, the population strings, the `GROUP BY ventana` and the
comment `-- el mismo grano del libro diario` do not move. With the table empty, the total row
still reads 0/0 and there are no per-ventana rows.

Why this exact shape:

- **`r` is `_recorte_vigente` step 1**: the `page_size` of the latest observation of each
  `(fuente, endpoint, ventana)`. The same ventana fetched at two page sizes is two partitions
  of one population, not two versions of it. Summing both would be the same error one level
  up. It does not happen today (34 ventanas, 34 cuts), and nothing prevents it.
- **The outer `DISTINCT ON` is step 2**: the latest observation of each page of that cut,
  with the same tie-break (`fetched_at DESC, id DESC`) as the Python.
- **`fuente` and `endpoint` are in both keys**, as they are in the Python, where they are
  arguments. Without them, a page of another endpoint with the same `(ventana, pagina)` would
  be **dropped** by the dedup. The fix would then invent a loss that the current view does
  not have.
- **Step 3 (reconcile against `total_elements`, raise if not) has no SQL equivalent.** A view
  cannot refuse. See O-S8b-2.
- **Two textual copies, not a helper view.** A new `v_*` view would fall under C13 (every
  serving view maps to a `libro`) and under `test_mascara`'s scan, which is surface this fix
  does not need. The two copies are held identical by a text test (S8b-C6).

## 4. Criteria, each with the mutation that must turn it red

| # | Criterion | Mutation |
|---|---|---|
| **S8b-C1** | A page stored twice counts once. The total row and its ventana row read the page's figures once. | Remove the outer `DISTINCT ON` from the **total** branch only: red. Separately from the **per-ventana** branch only: red. |
| **S8b-C2** | The copy that counts is the **latest**. The two fetches carry different figures, and the later ones are served. | `fetched_at DESC` → `fetched_at ASC` in the outer `ORDER BY`: red. |
| **S8b-C3** | Only the current cut counts. A ventana fetched at `page_size` 100 (pages 0, 1) and then at 200 (page 0) is served from the 200 cut alone. | Drop the `JOIN … AS r`: red. |
| **S8b-C4** | **One definition.** For every seeded ventana (one with a re-fetched page, one re-cut at another page size, one plain), the per-ventana row equals `(descartados, recibidos)` of `paginas_redactadas.cobertura(conn, ventana=…)`. | Remove either `DISTINCT ON`: red. |
| **S8b-C5** | The dedup does not cross endpoints. Two pages with the same `(ventana, page_size, pagina)` under two `endpoint`s both count. | Remove `p.endpoint` from the outer `DISTINCT ON` (and `endpoint` from `r`'s), **and from the matching leading `ORDER BY` columns**; otherwise Postgres rejects the view ("DISTINCT ON expressions must match initial ORDER BY expressions"), every test goes red, and the mutation proves nothing: red. |
| **S8b-C6** | **Text.** `0023` holds only `CREATE OR REPLACE VIEW v_cobertura` (no `DELETE`/`UPDATE`/`TRUNCATE`/`DROP`/`ALTER`/`CREATE TABLE`). It is the latest migration defining `v_cobertura`. Its two `FROM (…) AS l0` subqueries are character-identical. Putting `l0_paginas` back in place of each gives **`0022`'s body exactly**. | Change a population string of any other branch: red. Change one of the two subquery copies: red. |
| **S8b-C7** *(added in the confession pass)* | Two cuts of one ventana with the **same** `fetched_at` (legal: they differ in `page_size`): the later `id` is the current cut, in the view and in `cobertura()` alike. | `id DESC` → `id ASC` inside `r`: red. |
| **O-S8b-2, pinned as it is today** | A cut that does not reach its `total_elements`: `cobertura()` raises `CoberturaIrreconciliable`, and the view serves the sum of what is stored. A characterization test: it goes red when the owner's decision changes that behaviour, which is its purpose. | — |
| **C7 (kept)** | With re-fetched pages seeded, the per-ventana rows still sum to the total row. | Mutate one branch only (S8b-C1's mutation): red. |

The existing `test_retiradas_texto.test_0022_es_la_ultima_que_define_v_cobertura` becomes
`test_0022_define_v_cobertura`, the precedent `0022` itself set for `0021`'s guard.

## 5. Decisions

### Irreversible on apply

- **DS8b-1.** The population of `descartes de L0` is the latest observation of each page of
  each ventana's current cut, as in `_recorte_vigente`. It freezes when `0023` is applied on
  5433. A later change would be a `0024`.

### Reversible

- The `poblacion` strings are unchanged. The text now matches what is counted, so no rename
  is needed.
- Two inline copies vs a helper view: §3.

### Owner decisions: recommendations, not choices this design takes

- **O-S8b-1. Apply `0023` on 5433.** Frozen on apply, like every migration. After it, the two
  rows read **2,428,117 / 2,469,875** (in the state measured here).
- **O-S8b-2. A ventana the Python would refuse.** `cobertura()` raises
  `CoberturaIrreconciliable` when a cut's pages do not sum to `total_elements`. The view has
  no way to refuse, so it sums what the cut holds. **0 of 34** ventanas are in that state
  today. Options: (a) leave it, the current state; (b) a companion row
  `ventanas de L0 irreconciliables`. (b) is a separate unit if ever wanted.
- **O-S8b-3. Restrict the row to `concesiones/busqueda`**, as `v_ventanas_barridas` does
  (`0017` (d))? `l0_paginas` may hold other BDNS endpoints. Today it holds none (321 of 321
  rows are `concesiones/busqueda`), and the existing tests seed `endpoint = 'concesiones'`.
  Not taken here: it changes the population on a different axis from this defect.

## 6. What this design cannot prove

- That no ventana will ever be served irreconcilable (O-S8b-2).
- That the six January days' L1 matches L0. `proyeccion` was run after the queue pass
  (`1152ffa`), and that is D6-3's subject, not this figure's.

## 7. Provenance

Every figure in §1 comes from a read-only psycopg connection to
`postgresql://boe:boe@localhost:5433/boe` on 2026-09-23 (`default_transaction_read_only =
on`, `BEGIN READ ONLY`). §3's subquery was run there as a plain `SELECT` and returned
2,428,117 / 2,469,875, with 34 ventanas summing to the same. Code references are to
`464011f`.
