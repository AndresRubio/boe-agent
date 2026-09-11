# Decisions

| # | Decision | Detail |
|---|---|---|
| 1 | **Two ledgers** — grants (BDNS) and contracts (BOE 5A) — sharing one entity dimension. Never cross-summed. | [01](01-sources.md) |
| 2 | **NIF is the sole recipient key.** No name matching. Unkeyable records preserved against a synthetic "unidentified recipient"; unattributed share published. UTEs first-class, never decomposed. | [05](05-scope-rules.md) |
| 3 | **Quarantine on invariant failure**, separate reviewable store, reprocessed from L0 without re-fetching. | [06](06-validation.md) |
| 4 | **Append-only version history**, current-state view on top. | [07](07-layers.md) |
| 5 | **Commitments, not disbursements**, labelled everywhere. | — |
| 6 | **Both dates stored**; publication truncation annotated, never hidden. Dormant while corpus is 2025-only. | [04](04-sync.md) |
| 7 | **Corpus is an expandable day-partitioned window.** Seed = 2025 only, both sources. | [01](01-sources.md) |
| 8 | **Two unjoinable payer dimensions** — BDNS has no payer NIF, BOE does. No crosswalk. | [05](05-scope-rules.md) |
| 9 | **No individuals persisted**, including in L0. | [05](05-scope-rules.md) |
| 10 | **The individual/organisation rule differs per source.** | [05](05-scope-rules.md) |
| 21 | **Postgres work queue plus cron.** No Temporal, no DBOS. | [09](09-orquestacion.md) |

## What the system is

A recipient-centric record of Spanish public money: **to whom, for what, by which body**, traceable to source.

It measures **commitments** — grants awarded, contracts formalised — **not disbursements**. Every published figure carries that label.
