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
| BDNS `concesiones` 2025 | 19,692,438 | ~2,000 |
| BDNS `convocatorias` 2025 | 70,210 | ~8 |
| BDNS taxonomies | ~300 | 8 |
| BOE 5A 2025 | ~12,200 | ~12,450 (N+1) |

Backfill is dominated by mega-days; expect hours, not minutes, with modest concurrency. L0 compresses to roughly 1-2 GB.

**Post-filter L1 volume is an open estimate** — organisation share was 48.7% on an ordinary day but near 0% on mega-days. Measure during backfill.
