# Storage layers

| Layer | Contents | Mutability |
|---|---|---|
| **L0 redacted — BDNS only** (`l0_paginas`) | Surviving records per `(source, endpoint, window, page, fetched_at)`, re-serialised canonically and content-hashed. Organisations only ([05](05-scope-rules.md)) — the individual filter runs *before* this layer, so these are **not** the exact response bytes and the layer is **not** unparsed. | Immutable, append-only |
| **L0 verbatim — BOE only** (`l0_documentos`) | One whole announcement or summary per `(source, endpoint, window, documento_id, fetched_at)`, stored as the exact bytes received and hashed over them. **No filter runs at the edge**: all awardees are kept ([05](05-scope-rules.md)), natural persons included, so this layer *is* unparsed and replaying `source_url` returns exactly what is stored. A sibling table, not a `fuente` value in the one above — a page is a slice of a declared universe and carries `page_size`/`total_elements`; a document is a whole thing with its own identifier and carries neither. | Immutable, append-only |
| **L1 normalised** | Parsed -> validated -> versioned records. Failures diverted to quarantine. | Versioned |
| **L2 serving** | Two ledgers, entity + payer + taxonomy dimensions, rollups | Derived, rebuildable |

A parser fix replays **L0 -> L1 with no network traffic**. That is what earns the raw layer its keep.

L0 is internal: never served, never indexed, never reaches a model.

## Versioning

**Append-only versions, current-state view on top.** Every observed version retained with `valid_from` / `valid_to`.

BDNS states its data is *"de naturaleza dinámica ... sometidos a correcciones"* and exposes **no modification timestamp**. Content hashing is the only way to detect a correction — and when one is detected, the previous version needs somewhere to go.

> *"This figure was changed after publication"* is unavailable to anyone querying the API live, because BDNS only ever shows the present. Accumulated history becomes an asset the source itself cannot provide.

The count-ledger probe detects added and removed records; only per-record hashes catch an in-place edit.

## Sizing — 2025 seed

| | Records | Requests @ pageSize 10000 |
|---|---|---|
| BDNS `concesiones` 2025 | 19,688,482 (2026-09-13; 19,692,438 on 2026-09-11) | 2,024 – 2,297 data pages **+ 365 count probes** |
| BDNS `convocatorias` 2025 | 70,210 | ~8 |
| BDNS taxonomies | ~300 | 8 |
| BOE 5A 2025 | ~12,200 | ~12,450 (N+1) |

Backfill is dominated by mega-days; expect hours, not minutes, with modest concurrency.

**The cost of the 2025 `concesiones` sweep, measured rather than guessed** (2026-09-13;
arithmetic over the exact year and month totals, the exact counts of 92 days, the
per-request cost by offset in [04](04-sync.md), and five days paginated end to end — no
extra requests spent on the estimate itself):

| | |
|---|---|
| total requests | **2,389 – 2,662** |
| wall clock, network only | **~3.3 h** |
| wall clock, 1 s pause between requests | **~3.9 – 4.0 h** |
| downloaded | **≈ 14.06 GB** (19,688,482 × 714 B/record, measured at `pageSize=10000`) |

The page bound is firm and needs no day estimates: at least `total/10000` pages, at most
one partial page more per day. **Three days of 365 are 48% of the clock** — 2025-11-03
44.3 min, 2025-12-01 43.0, 2025-12-19 27.4 — which is what decides retry granularity: a
failure on page 200 of 2025-11-03 costs 44 minutes if the day is redone whole.

**L0 sizing said "L0 compresses to roughly 1-2 GB". It was unfounded, and it is now
measured — on Postgres, for the two largest days of the year** (unit 6 task 6,
2026-09-14). Figures below are `l0_paginas` only; `l0_documentos` is unmeasured. It had
been computed over all 19.7M records, but the individual filter runs
*before* `l0_paginas`, so what that table holds is only the surviving organisations:

| window, swept end to end | pages | records received | rows in L0 | `contenido` on disk | JSON text |
|---|---|---|---|---|---|
| 2025-11-03 | 220 | 2,199,126 | **4,596** | **407 kB** | 3,744,648 chars |
| 2025-12-01 | 215 | 2,147,632 | **4,291** | **434 kB** | 3,526,740 chars |
| 2025-06-30 | 6 | 57,519 | 5,186 | 420 kB | 4,282,793 chars |
| 2025-01-01 | 1 | 4,076 | 1,585 | 111 kB | 1,207,766 chars |

Whole `l0_paginas` table for all four days — 442 pages, 15,658 surviving records —
**1,736 kB including indexes**. `jsonb` plus TOAST compression puts the stored form at
roughly **a tenth of the JSON text**, and the JSON text is itself ~0.2% of what was
downloaded, because 99.8% of a mega-day is discarded at the edge.

**What this does not license:** it is four days, two of them the year's largest, and the
year's L0 total depends on the 361 days not swept. The measured statement is per-window,
not annual.

### Post-filter L1 volume — the 3-4M estimate is refuted

`08-measurements.md` estimates **3-4M L1 rows** for 2025. Measured 2026-09-13, the order
is **~0.86 – 1.0M**: three to four times smaller.

**The disagreement is not about sampling, it is about a premise.** That estimate reasons
"~7.3M records survive the transport exclusion; *roughly half* the remainder are
individuals in other categories". Measured outside the mega-days and outside
`finalidad=15`, it is not half: **2025-07-15 is 92.3% masked individuals, 2025-06-30
90.1%, 2025-01-01 61.1%** — around 90%, not 50%. Follow the spec's own path with the
measured share and 7.3M × ~10% ≈ 730k, which lands where the measurements below land.

Population measured: **328,266 records of 2025 received** — five days paginated end to end
(70 · 4,076 · 26,144 · 57,519 · 200,457) plus four pages of 10,000 from the two mega-days.

| | |
|---|---|
| records received | **328,266** (1.67% of the year) |
| **organisations — what reaches L1** | **14,394 = 4.38%** |
| masked individuals discarded | 313,872 = 95.62% |

| extrapolation | L1 rows for 2025 |
|---|---|
| by organisation share (4.38% × 19.69M) | **≈ 863,000** |
| by organisations per day (mean 2,754 × 365) | **≈ 1,005,000** |
| what `08-measurements.md` said | 3-4M |

**This is an estimate and its sample is stated:** five days chosen by size plus two pages
of each mega-day, not a random sample, direction of bias unknown. The two routes disagree
(863k vs 1,005k) precisely because the organisation share swings hard by day. What is
claimed is the order — **~0.9M, not 3-4M** — and it will move anyway, because 2025 moves
([04](04-sync.md)).

#### Measured end to end, 2026-09-14 — and the share route is refuted at the top

Unit 6 task 6 swept the two mega-days **whole**, so their organisation share no longer
comes from two pages each:

| window | records received | **rows in L0** | **current rows in `concesion`** | `cuarentena` | share reaching L1 |
|---|---|---|---|---|---|
| 2025-11-03 | 2,199,126 | 4,596 | **4,446** | 150 | **0.2022%** |
| 2025-12-01 | 2,147,632 | 4,291 | **4,291** | 0 | **0.1998%** |
| 2025-06-30 | 57,519 | 5,186 | **5,186** | 0 | 9.016% |
| 2025-01-01 | 4,076 | 1,585 | **1,585** | 0 | 38.88% |
| **four days** | **4,408,353** | **15,658** | **15,508** | **150** | **0.3518%** |

Populations, as rule 5 requires: the denominator of every share above is
*records the source declares for that day* (`totalElements` of `concesiones/busqueda`),
**not** records stored; `rows in L0` is *organisations surviving the scope filter*;
`current rows in concesion` is `WHERE valid_to IS NULL` for that `fecha_concesion`.
`paginas_redactadas.cobertura` balanced all four windows: `registros + descartados == totalElements`.

**The 4.38% organisation share is an artefact of sampling mega-days by page, and the
mega-day measurement refutes it where it matters most.** The two mega-days are 4.35M of
the year's 19.69M records — **22.1%** — and applying 4.38% to them predicts ~190,000 L1
rows. Measured: **8,737**. That single correction takes the share route from ~863,000 to
roughly **~680,000**, and the same bias applies, undiminished, to the other large days
that dominate the year (2025-12-19 at 1.51M records, 2025-12-18 at 860k).

**So: ~0.9M should be read as an upper bound, not a centre.** The direction of the error
is now known — the share route runs long on exactly the days that carry the volume — but
the year's L1 count is still **not measured**, because 361 of 365 days have never been
swept (`barrido --completitud 2025-01-01 2025-12-31` says so, and exits non-zero).

One regularity worth recording, offered as an observation and not a model: **the absolute
number of organisations per day barely moves once a day is large.** 57,519 records yield
5,186; 200,457 yield 4,917; 2,147,632 yield 4,291; 2,199,126 yield 4,596. It is the share
that collapses, not the count. If that holds across the year it puts L1 well below 0.9M —
but seven days chosen by size do not establish it, and saying so is the point.
