# Storage layers

| Layer | Contents | Mutability |
|---|---|---|
| **L0 redacted, BDNS only** (`l0_paginas`) | Surviving records per `(source, endpoint, window, page, fetched_at)`, re-serialised canonically and content-hashed. Organisations only ([05](05-scope-rules.md)): the individual filter runs *before* this layer, so these are **not** the exact response bytes and the layer is **not** unparsed. | Immutable, append-only |
| **L0 verbatim, BOE only** (`l0_documentos`) | One whole announcement or summary per `(source, endpoint, window, documento_id, fetched_at)`, stored as the exact bytes received and hashed over them. **No filter runs at the edge**: all awardees are kept ([05](05-scope-rules.md)), natural persons included, so this layer *is* unparsed and replaying `source_url` returns exactly what is stored. It is a sibling table, not a `fuente` value in the one above: a page is a slice of a declared universe and carries `page_size`/`total_elements`; a document is a whole thing with its own identifier and carries neither. | Immutable, append-only |
| **L1 normalised** | Parsed -> validated -> versioned records. Failures go to quarantine. | Versioned |
| **L2 serving** | Two ledgers, entity + payer + taxonomy dimensions, rollups | Derived, rebuildable |

A parser fix replays **L0 -> L1 with no network traffic**, which is what earns the raw layer its keep.

L0 is internal: never served, never indexed, never reaches a model.

## Versioning

**Append-only versions, current-state view on top.** Every observed version is retained with `valid_from` / `valid_to`.

BDNS states its data is *"de naturaleza dinámica ... sometidos a correcciones"* and exposes **no modification timestamp**. Content hashing is the only way to detect a correction, and when one is detected, the previous version needs somewhere to go.

> *"This figure was changed after publication"* is unavailable to anyone querying the API live, because BDNS only ever shows the present. Accumulated history becomes an asset the source itself cannot provide.

The count-ledger probe detects added and removed records; only per-record hashes catch an in-place edit.

## The page store (`db/paginas_redactadas.py`)

The contract of BDNS's L0 store, case by case, with the reason for each rule. The module's docstrings give what each function returns and raises, and point here.

### What `guardar_pagina` returns

`guardar_pagina` stores one page and commits. It returns one of five states:

| State | When | What it writes |
|---|---|---|
| `nueva` | there was no earlier observation of this page | one observation |
| `sin_cambios` | the page's last observation has the same content, the same discard count and the same declared total, and no other observation of the window declared a different total after it | nothing, not even `fetched_at` |
| `modificada` | the content changed | one observation; the earlier one stays as it is |
| `recontada` | the content is identical and the number of discarded natural persons is not | one observation |
| `redeclarada` | content and discards are identical, and either the `total_elements` the source declares for the whole window changed, or the window declared another total after this page's last observation and now declares the same one again | one observation |

When more than one thing changed, the strongest statement wins (content, then discards, then declared total): calling a page `redeclarada` when its content also changed would hide the correction.

The comparison covers content, discards and declared total, where the hash covers only the first. `registros_descartados` is the coverage figure published per day. `total_elements` describes the window and not this page: a page that does not move would let it go stale although the day did move, and `cobertura`, which requires every page to declare the same total, would never reconcile again. The cost: re-paging a day that grew writes one observation per page, up to 220 on the largest day of 2025 (2025-11-03, [`hechos-medidos.md`](../hechos-medidos.md)), and then converges to `sin_cambios`.

The second case of `redeclarada` is the day that shrinks and grows back ([B6 design, §2.1](../2026-11-14-unidad-b6-dia-menguante-design.md)). A page left beyond the end while the day was small keeps its old observation, which already declared the recovered total. Compared only with itself it would come out `sin_cambios`, and its `fetched_at`, older than the total change, would make `_recorte_vigente` refuse for good however often the day was re-paged. So a walk that changes the total re-observes every page it reaches, which is what `_recorte_vigente` assumes. The query that reads the page's last observation also brings the instant of that change (`_ULTIMO_CAMBIO_DE_TOTAL`).

The function commits once per page, and rolls back on the `sin_cambios` path and on any exception. A failure in the middle of a day leaves a partial day that the next run completes, in place of one transaction held open across the 220 requests of that day.

`l0_paginas` is append-only and has no `valid_to`: BDNS only shows the present, so the appended rows are the only record that the data changed.

### The current cut

`_recorte_vigente` answers which rows of `l0_paginas` count for a window right now. It takes four steps, and none is optional:

1. The cut is the `page_size` and the `total_elements` of the newest observation, and observations of another `page_size` are ignored. A window may have been fetched with more than one `pageSize`, and those are different partitions of the same data, never versions of each other. The declared total also fixes where the day ends: a page whose first record would fall at `pagina * page_size >= total_elements` is outside the cut.
2. The last observation of each page of that cut, with `DISTINCT ON`. L0 is append-only, and summing every observation would count too much.
3. Reconcile against `total_elements`, and raise `CoberturaIrreconciliable` in place of publishing a sum that does not reconcile. The cut's total is the newest observation's by construction, and every page of the cut has to declare the same one. Before anything else, that newest observation has to fit inside its own end (`pagina * page_size < total_elements`): a page beyond what it declares itself is a contradiction of the source, and it is refused even if the cut, ignoring it, reconciled by coincidence.
4. No page of the cut is older than the window's last total change (`_ULTIMO_CAMBIO_DE_TOTAL`, any `page_size`). A walk that changes the total re-observes every page it reaches (`guardar_pagina`), so a page older than that change was not reached by the walk that set the current total, even when it declares the same total. This is what a day leaves when it shrinks, loses a page, grows back and is cut off after page 0: page 1, from before the shrink, would reconcile with records that are no longer the day's ([B6 design, §2.1](../2026-11-14-unidad-b6-dia-menguante-design.md)). Re-paging cures it.

The cut ends where the day ends because a day that shrinks by a whole page leaves its old observation declaring the earlier total, and without this limit two totals would sit side by side for good. The old observation is neither marked nor deleted, since L0 is history: the cut does not read it ([B6 design, §2.1](../2026-11-14-unidad-b6-dia-menguante-design.md)). A walk interrupted inside the new range still fails to reconcile, as it should.

The rule lives in one function because two copies could diverge, and the one that diverged would be the one that returns the content. What to do with `None` (the window has no observation) is left to each caller: "not ingested" and "has no records" are different answers.

### When coverage is refused

`CoberturaIrreconciliable` means the coverage of a window cannot be declared, so no number is declared. Five situations cause it:

1. The window has no observation. "I have not ingested it" and "it has no records" are different things, and a confident 0 confuses them.
2. The pages of the current cut declare different `total_elements`: observations of two states of the source sit side by side.
3. The sum of the pages falls short of the declared `total_elements`, or exceeds it. This is what a half-walked day leaves.
4. The newest observation lies beyond the end it declares itself (`pagina * page_size >= total_elements`): the source contradicts itself, and it is refused even if the cut, ignoring it, reconciled.
5. A page of the cut is older than the window's last total change: the walk that set the current total did not reach it. This is the day that shrinks and grows back with its walk cut short. The old page, beyond the end while the day was small, declares the recovered total again and would reconcile with records from before the shrink ([B6 design, §2.1](../2026-11-14-unidad-b6-dia-menguante-design.md)).

Re-paging cures it in the three cases of a day that changes size:

- If the day grows, `guardar_pagina` also compares the declared total.
- If it shrinks by a whole page, its old observation lies beyond the end the newest one declares, and the cut does not read it.
- If it shrinks and grows back, the complete walk re-observes every page it reaches, the one that comes back identical too, and the cut reads them all.

L0 deletes and expires nothing, and it does not need to. Every published figure has to be able to declare its own coverage, so when what is stored does not reconcile with the universe the source declared, the right answer is to refuse and never to return the sum of whatever is there.

### Resuming an interrupted day

`reanudacion_almacenada` says whether a half-walked day can be continued and from which page. It returns `None` when any of five conditions fails, and `None` means "walk the whole day": it is never an error.

0. At least two pages are stored. With one, the control page is page 0: no request would be saved, and one more would be spent when it did not match.
1. Only the `page_size` about to be requested counts. Page 3 at 200 and page 3 at 10000 are different cuts, never versions of each other.
2. The prefix is contiguous from page 0. That is what an interrupted walk leaves, because `guardar_pagina` commits in order. A gap means something else happened, and skipping it is not the answer.
3. Every page declares the same `total_elements`. A lagging page is only cured when someone requests it again, and resuming means not requesting it: without this condition `cobertura` would see two totals for good.
4. What is stored falls short of the declared total, which is the mark of an interrupted day. A window that already sums to its total is not half-walked.

The function does not look at the window's last total change, and it does not need to ([B6 design, §2.1](../2026-11-14-unidad-b6-dia-menguante-design.md)). The control page is requested again and `guardar_pagina` re-observes it if it fell behind that change, and the pages before it cannot be older, because a walk writes them in order. If something did leave them behind, `_recorte_vigente` refuses and the next sweep walks the whole day.

No new schema is needed for this: "which pages of this window do I hold" is a query, and a separate column would be a second statement about the same fact. The function does not reuse `_recorte_vigente`, because that one raises as soon as the sum does not reconcile, which is exactly the situation here.

## Sizing — 2025 seed

| | Records | Requests @ pageSize 10000 |
|---|---|---|
| BDNS `concesiones` 2025 | 19,688,482 (2026-09-13; 19,692,438 on 2026-09-11) | 2,024 – 2,297 data pages **+ 365 count probes** |
| BDNS `convocatorias` 2025 | 70,210 | ~8 |
| BDNS taxonomies | ~300 | 8 |
| BOE 5A 2025 | ~12,200 | ~12,450 (N+1) |

Backfill is dominated by mega-days; expect hours, not minutes, with modest concurrency.

**The cost of the 2025 `concesiones` sweep, measured** (2026-09-13; arithmetic over the
exact year and month totals, the exact counts of 92 days, the per-request cost by offset in
[04](04-sync.md), and five days paginated end to end, with no extra requests spent on the
estimate itself):

| | |
|---|---|
| total requests | **2,389 – 2,662** |
| wall clock, network only | **~3.3 h** |
| wall clock, 1 s pause between requests | **~3.9 – 4.0 h** |
| downloaded | **≈ 14.06 GB** (19,688,482 × 714 B/record, measured at `pageSize=10000`) |

The page bound is firm and needs no day estimates: at least `total/10000` pages, at most
one partial page more per day. **Three days of 365 are 48% of the clock** (2025-11-03
44.3 min, 2025-12-01 43.0, 2025-12-19 27.4), and that decides retry granularity: a
failure on page 200 of 2025-11-03 costs 44 minutes if the day is redone whole.

**L0 sizing said "L0 compresses to roughly 1-2 GB". It was unfounded, and it is now
measured on Postgres for the two largest days of the year** (unit 6 task 6,
2026-09-14). Figures below are `l0_paginas` only; `l0_documentos` is unmeasured. It had
been computed over all 19.7M records, but the individual filter runs
*before* `l0_paginas`, so what that table holds is only the surviving organisations:

| window, swept end to end | pages | records received | rows in L0 | `contenido` on disk | JSON text |
|---|---|---|---|---|---|
| 2025-11-03 | 220 | 2,199,126 | **4,596** | **407 kB** | 3,744,648 chars |
| 2025-12-01 | 215 | 2,147,632 | **4,291** | **434 kB** | 3,526,740 chars |
| 2025-06-30 | 6 | 57,519 | 5,186 | 420 kB | 4,282,793 chars |
| 2025-01-01 | 1 | 4,076 | 1,585 | 111 kB | 1,207,766 chars |

The whole `l0_paginas` table for all four days (442 pages, 15,658 surviving records) is
**1,736 kB including indexes**. `jsonb` plus TOAST compression puts the stored form at
roughly **a tenth of the JSON text**, and the JSON text is itself ~0.2% of what was
downloaded, because 99.8% of a mega-day is discarded at the edge.

**What this does not license:** it is four days, two of them the year's largest, and the
year's L0 total depends on the 361 days not swept. The measured statement is per-window,
not annual.

### Post-filter L1 volume — the 3-4M estimate is refuted

`08-measurements.md` estimates **3-4M L1 rows** for 2025. Measured 2026-09-13, the order
is **~0.86 – 1.0M**: three to four times smaller.

**The disagreement is about a premise, not about sampling.** That estimate reasons
"~7.3M records survive the transport exclusion; *roughly half* the remainder are
individuals in other categories". Measured outside the mega-days and outside
`finalidad=15`, it is not half: **2025-07-15 is 92.3% masked individuals, 2025-06-30
90.1%, 2025-01-01 61.1%**, around 90% and not 50%. Follow the spec's own path with the
measured share and 7.3M × ~10% ≈ 730k, which lands where the measurements below land.

Population measured: **328,266 records of 2025 received**, from five days paginated end to
end (70 · 4,076 · 26,144 · 57,519 · 200,457) plus four pages of 10,000 from the two mega-days.

| | |
|---|---|
| records received | **328,266** (1.67% of the year) |
| **organisations, what reaches L1** | **14,394 = 4.38%** |
| masked individuals discarded | 313,872 = 95.62% |

| extrapolation | L1 rows for 2025 |
|---|---|
| by organisation share (4.38% × 19.69M) | **≈ 863,000** |
| by organisations per day (mean 2,754 × 365) | **≈ 1,005,000** |
| what `08-measurements.md` said | 3-4M |

**This is an estimate and its sample is stated:** five days chosen by size plus two pages
of each mega-day, not a random sample, direction of bias unknown. The two routes disagree
(863k vs 1,005k) precisely because the organisation share swings hard by day. What is
claimed is the order, **~0.9M, not 3-4M**, and it will move anyway, because 2025 moves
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
the year's 19.69M records (**22.1%**), and applying 4.38% to them predicts ~190,000 L1
rows. Measured: **8,737**. That single correction takes the share route from ~863,000 to
roughly **~680,000**, and the same bias applies, undiminished, to the other large days
that dominate the year (2025-12-19 at 1.51M records, 2025-12-18 at 860k).

**So: ~0.9M should be read as an upper bound, not a centre.** The direction of the error
is now known (the share route runs long on exactly the days that carry the volume), but
the year's L1 count is still **not measured**, because 361 of 365 days have never been
swept (`barrido --completitud 2025-01-01 2025-12-31` says so, and exits non-zero).

One regularity worth recording, offered as an observation and not a model: **the absolute
number of organisations per day barely moves once a day is large.** 57,519 records yield
5,186; 200,457 yield 4,917; 2,147,632 yield 4,291; 2,199,126 yield 4,596. It is the share
that collapses, not the count. If that holds across the year it puts L1 well below 0.9M,
but seven days chosen by size do not establish it.
