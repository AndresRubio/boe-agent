# Storage layers

| Layer | Contents | Mutability |
|---|---|---|
| **L0 redacted** | Surviving records per `(source, endpoint, window, page, fetched_at)`, re-serialised canonically and content-hashed. Organisations only ([05](05-scope-rules.md)) — the individual filter runs *before* this layer, so these are **not** the exact response bytes and the layer is **not** unparsed. | Immutable, append-only |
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

**L0 sizing said "L0 compresses to roughly 1-2 GB". Treat it as unfounded, not as
measured.** It was computed over all 19.7M records, but the individual filter runs
*before* L0, so what L0 holds is the surviving organisations — on the measurement below,
around 0.9M records at ~714 B each before compression. Nobody has measured the compressed
size of this store; the figure is not replaced here because there is nothing measured to
replace it with.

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
([04](04-sync.md)). Measuring it properly is still clause 3 of unit 6's done-when.
