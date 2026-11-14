# Sync strategy

## Trailing re-sweep, not a forward watermark

> *How it runs (2026-10-15, `PROGRESS.md` §52): `cola rebarrer bdns <hoy-N> <ayer>` re-arms the
> window's done days and `cola procesar bdns` re-probes each one, re-paging only a day whose
> count moved; `proyeccion <hoy-N> <ayer>` then carries what moved into L1, and `entidades`,
> `convocantes` and `rutas` into the dimensions (`procesar` writes L0 only). N is the owner's decision; the lags below are why it is long. A periodic full
> re-sweep for in-place corrections (the known gap below) is not built.*
>
> *2026-11-11, unit T1a: the window ends yesterday. `encolar`, `rebarrer` and `reabrir` refuse a
> range whose end is today or later in Madrid (`2026-11-11-unidad-t1-endurecimiento-design.md`
> §2.3), because a day queued before it ends is probed half-published.*

The API filters on `fechaConcesion` (award date), but records appear far later. Sampling 2,000 January-2026 grants:

```
published   8-30 d after award   31.8%
published  31-90 d after award   51.8%
published  91-180 d after award  12.5%
published    >180 d after award   4.0%
lag: withdrawn 2026-09-12, see 08-measurements.md - the figures are unreproducible
```

**A forward watermark on award date would miss a great deal.** For award months old
enough not to be truncated the median lag is around 112 days, and a 2025 day sampled
on 2026-09-12 reached 416 days (**re-measured 2026-09-13, another 2025 day reaches 562**;
see below), so records keep arriving behind any watermark for well over a year. This
paragraph used to make a stronger claim, that *nothing* is
published inside 21 days, and it is false: 527 records awarded 2026-09-03 carried lags of
0 to 8 days. The conclusion holds; the absolute bound does not, and every maximum quoted
here so far has been beaten by the next measurement.

## Per-day count ledger

```
for each award-day D in the active window:
    probe pageSize=1 -> totalElements           # one cheap request per day
    if count != stored count for D:
        re-page D fully, upsert by content hash
        record the new count
```

One probe per day detects late arrivals and deletions. Full re-paging happens only where something changed. The pipeline provably does nothing on quiet days and notices the moment it shouldn't.

**Known gap:** an in-place correction leaving the count unchanged is invisible to the probe. BDNS exposes no modification timestamp, so mitigate with per-record content hashing plus a periodic full re-sweep.

**This paragraph said "at the 2025-only seed the daily job will find almost nothing —
2025 closed beyond the maximum observed lag". Measured false, 2026-09-13**; see "The
2025-only seed is not settled" below. Run the daily job at the 2025 seed because it will
find real changes, not merely to prove the machinery.

### The 2025-only seed is not settled

Measured 2026-09-13 on `fechaAlta` over five 2025 days swept end to end (population:
their surviving organisations, 13,770 of them):

| 2025 day | organisations | max lag (days) | registered 2026-08 / 2026-09 |
|---|---|---|---|
| 2025-08-15 | 61 | 249 | 0 / 0 |
| 2025-01-01 | 1,585 | **562** | 0 / 0 (1 in 2026-07) |
| 2025-07-15 | 2,021 | 423 | 1 / 1 |
| 2025-06-30 | 5,186 | 424 | 38 / 0 |
| 2025-12-02 | 4,917 | 279 | **142 / 18** |

An award dated 2025-01-01 was registered **562 days later**, on 2026-07-17. Of
2025-12-02's 4,917 organisations, **160 (3.25%) entered BDNS in the preceding six
weeks**, nine months after the award date.

**And 2025 also shrinks.** Against the month totals `08-measurements.md` recorded on
2026-09-11/12, the same twelve months measured on 2026-09-13 are ten up and two down,
for a **net loss of 3,956 records over one or two days** (19,692,438 → 19,688,482);
December alone lost 4,105 and October 105. Caveat: the two columns are readings from
different sessions, so this is strong evidence and not proof. The twelve 2026-09-13
months do sum exactly to the 2026-09-13 year total, so that column is at least
internally consistent.

Two consequences the backfill cannot skip. **A day seen is not a day settled**, at any
age, and the count ledger exists for exactly that. And **the sweep has no final
photograph**: any figure it publishes ("L1 for 2025 holds N rows") carries a cut-off
date or it is wrong the week after.

**A day that shrinks is a case nobody has decided.** *(Decided 2026-11-14, unit B6: the note below.)* L0 is append-only, so records the
source has withdrawn stay in our tables; whether that is a withdrawal to represent, a
correction to ignore, or a contradiction to escalate is an open owner decision
(`PROGRESS.md` §14b, D6-3). At 365 days, with December
losing 4,105 in two days, it will happen.

> *It happened on 2026-09-23, on January 2025 re-swept through the queue (`PROGRESS.md`
> §29): 6 of 31 days moved, 3 of them shrinking by one record, and the projection wrote
> two tombstones. Asked by `nifCif` (3 requests, owner-ordered), **one record had been
> re-dated** (`SB89121518`, `fechaConcesion` 2025-01-31 → 2026-09-08, `fechaAlta`
> 2026-09-18, €204,717 → €140,036.82) and **one annulled** (`SB130547713`, absent under its
> NIF). So "a day that shrinks" is at least two things: a correction that moved the record
> to a day the window will reach (the tombstone is right for the old day and the code comes
> back `reabierta`), and a withdrawal. The store's behaviour needs no change for either;
> how to publish them was settled the same day by `migraciones/0022_retiradas.sql`: two
> `v_cobertura` companions per libro, `registros retirados` and `dinero retirado`, over
> everything ever seen, without claiming to tell the two apart.*
>
> *2026-11-14, unit B6 ([design](../2026-11-14-unidad-b6-dia-menguante-design.md)): a shrinking
> day closes again. A day that loses a whole page reconciles, because the current cut ends
> where the newest observation's declared total ends (§2.1). A shrink that would bury more than
> a fifth of what L1 holds, or leave an empty batch, waits for a second complete observation
> at least 12 h after the walk: the next daily run for a day within 120 days, the weekly deep
> re-sweep (up to a week) for an older one. It is then applied, all or nothing, if its
> tombstones are no more than the records the source dropped since L1 was last projected
> (§2.2). A shrink mixed with additions, and a day that drops to `totalElements: 0`, wait for
> a person, who accepts them with `proyeccion --aceptar-merma` (§2.3). A re-dated grant is held
> by the newer of its two L0 copies (§2.4).*

## Pagination

Daily volume is extremely bursty: sampled award-days ranged from **1 to 2,199,126**
records. *(This line read "1 to 2,147,632" until 2026-09-13. The top of the range is
**2025-11-03, 2,199,126**, not 2025-12-01's 2,147,632; the 2,147,632 was never wrong,
it just was not the maximum. Population of the new top: all 365 days of 2025, bounded
via the twelve month totals; see below.)*

**The largest day of 2025 is 2025-11-03, not 2025-12-01.** Measured 2026-09-13:

| day | records | pages @ 10000 | pages @ 200 |
|---|---|---|---|
| **2025-11-03** | **2,199,126** | **220** | 10,996 |
| 2025-12-01 | 2,147,632 | 215 | 10,739 |
| 2025-12-19 | 1,507,295 | 151 | 7,537 |

The claim is stronger than "no larger day found": a day can only exceed 2,147,632 if its
month does, only three of the twelve months of 2025 do (Jan 2,468,555 · Nov 3,203,426 ·
Dec 6,073,310), and all three were swept day by day: **92 days, zero failures, each
month's days summing exactly to its month total**. The other nine months are excluded by
upper bound without spending a request. A sweep whose days do not sum to its month
skipped a day in silence, and that check makes this claim falsifiable.

Deep offsets degrade badly. On 2025-12-01 (`2,147,632` records), measured 2026-09-11:

| pageSize | pages | page 0 | mid | last |
|---|---|---|---|---|
| 1,000 | 2,148 | 1.3s | 34.5s | 31.4s |
| 10,000 | 215 | 3.9s | 33.5s | 27.9s |

**Use `pageSize=10000`.** The "~15 hours to ~1.5" this line used to claim was of the
right shape and the wrong size in both terms: re-measured 2026-09-13 the whole of
2025-12-01 at `pageSize=10000` is **~40 minutes of network** (215 pages, page 0 3.27 s,
last 13.83 s), and 2025-11-03 **~41 minutes** (220 pages, 2.95 s / 14.35 s). The
absolute seconds move between sessions; the ratio does not.

### The cost is set by the offset, not by the page size

Measured on 2025-11-03, 2026-09-13:

| `pageSize` | `page` | offset | seconds |
|---|---|---|---|
| 200 | 0 | 0 | **0.31** |
| 10,000 | 0 | 0 | 2.95 |
| 200 | 500 | 100,000 | 2.23 |
| 200 | 2,000 | 400,000 | **11.59** |
| 10,000 | 100 | 1,000,000 | 11.11 |
| 200 | 10,000 | 2,000,000 | 12.55 |
| 10,000 | 219 | 2,190,000 | 14.35 |

**Past roughly 400,000 of offset a request costs 11-14 s whether it returns 200 rows or
10,000**, the signature of a scanning `OFFSET`. So the mega-day is ~41 minutes at
`pageSize=10000` and **~35 hours at `pageSize=200`**: two orders of magnitude, not a
tuning preference. Any future reason to lower the page size (memory, retry
granularity) has to pay that. It also means a budget built from "pages × the cost of
page 0" is short by about 4x.

**Partitioning by `finalidad` does not help.** It is pathologically skewed: on 2025-12-01, `finalidad=15` alone holds `2,013,406` of `2,147,632` (94%). Slice counts sum exactly to the day total, so the filter is sound; it just doesn't balance.

## Both dates

Store `fechaConcesion` and `fechaAlta` on every row.

Time-series views by award date must render recent incomplete months in a visually distinct band labelled "still being published", never silently omit them. Completeness is estimated from settled months of the same year. A "recently published" feed buckets by `fechaAlta`, the only honest answer to "what's new".

**This said "dormant at the 2025-only seed — 2025 is settled; nothing to annotate until
2026 is added". 2025 is not settled** (measured 2026-09-13, see above: a 562-day lag, and
2025-12-02 taking 3.25% of its organisations in the preceding six weeks). The truncation
band is less urgent for 2025 than for an open month, because the bulk of the year has
long since arrived, but "settled" is the wrong word for it and the annotation is not
dormant.

## Query scoping

**Fetching data is day-scoped. Counting need not be.** This section said "day-scoped
only"; measured 2026-09-13 with the project's own client, that generalises from a
**filtered** count to every wide range:

| count | result |
|---|---|
| each of the 12 months of 2025, unfiltered | **all 12 answer**, 0.08 – 1.51 s |
| **2025 entire, unfiltered** | **answers: 19,688,482**, in 2.52 s (re-probed by the coordinator at 5.68 s and 6.55 s) |
| **2025 entire, `finalidad=15`** | **fails**, 60.2 s per attempt (ReadTimeout at 181.7 s across three retries) |

So `08-measurements.md`'s "`finalidad=15` over the full 2025 year failed five attempts at
a 300-second timeout" stands exactly as written, and must not be read as "no wide range
answers". What is unanswerable is the **filtered** year-scope aggregate.

**Fetching *rows* over a wide range is still unmeasured and still forbidden**: the sweep
is 365 day-paginations, and none of the above is a pagination. What changes is that the
year total and the month totals are **one cheap request each**, so the backfill has a
measured baseline to reconcile against instead of an estimate. That baseline is what
"a broken sweep returns zero and the zero reads as clean" needs in order to be
impossible rather than merely deprecated.

Day-scoped counts stay answerable.

Count probes need generous timeouts and retry, and a failed probe is an explicit error state that aborts the run for that day, never a zero.

## Request discipline

Real `User-Agent`, self-imposed concurrency 2-4, exponential backoff. No rate limit is documented, which is not permission.

**The "concurrency 2-4" here is a design intention, not a measured safe rate, and the
cost model in [07-layers.md](07-layers.md) does not assume it.** What has been measured
(2026-09-13) is ~390 requests **sequential, with a 1.0 s pause, zero concurrency**: no
429, no WAF block, no exhausted retry. That predicts nothing about ~2,500 requests over
four hours, and still less about doing them 2-4 at a time. The absence of a block in a
small sample is not evidence of permission in a large one.

**The discipline applies to exploration as much as to the code being written.** Unit
5 paginated an aggregate endpoint end to end while exploring (**149 consecutive requests
with no pause**), and said so. Exploration is the moment of greatest risk, because the
`pausa` parameter that would enforce the rule does not exist yet. Pause by hand, from the
first request.
