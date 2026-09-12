# Sync strategy

## Trailing re-sweep, not a forward watermark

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
on 2026-09-12 reached 416 days, so records keep arriving behind any watermark for
well over a year. The stronger claim this paragraph used to make — that *nothing* is
published inside 21 days — is false: 527 records awarded 2026-09-03 carried lags of
0 to 8 days. The conclusion holds; the absolute bound does not.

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

**At the 2025-only seed the daily job will find almost nothing** — 2025 closed beyond the maximum observed lag. Run it anyway so the machinery is proven before 2026 is added.

## Pagination

Daily volume is extremely bursty — sampled award-days ranged from **1 to 2,147,632** records.

Deep offsets degrade badly. On 2025-12-01 (`2,147,632` records):

| pageSize | pages | page 0 | mid | last |
|---|---|---|---|---|
| 1,000 | 2,148 | 1.3s | 34.5s | 31.4s |
| 10,000 | 215 | 3.9s | 33.5s | 27.9s |

**Use `pageSize=10000`** — it cuts that day from ~15 hours to ~1.5.

**Partitioning by `finalidad` does not help.** It is pathologically skewed: on 2025-12-01, `finalidad=15` alone holds `2,013,406` of `2,147,632` (94%). Slice counts sum exactly to the day total, so the filter is sound — it just doesn't balance.

## Both dates

Store `fechaConcesion` and `fechaAlta` on every row.

Time-series views by award date must render recent incomplete months in a visually distinct band labelled "still being published", never silently omit them. Completeness is estimated from settled months of the same year. A "recently published" feed buckets by `fechaAlta` — the only honest answer to "what's new".

**Dormant at the 2025-only seed.** 2025 is settled; nothing to annotate until 2026 is added.

## Query scoping

**Day-scoped only.** A single filtered count over a full year can exceed a 300-second timeout and fail outright (`finalidad=15` over 2025 failed five attempts). Day-scoped counts stay answerable.

Count probes need generous timeouts and retry, and a failed probe is an explicit error state that aborts the run for that day — never a zero.

## Request discipline

Real `User-Agent`, self-imposed concurrency 2-4, exponential backoff. No rate limit is documented, which is not permission.
