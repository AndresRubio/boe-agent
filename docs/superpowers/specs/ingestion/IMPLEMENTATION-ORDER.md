# Implementation order

Each unit is independently testable and leaves the system working. Build in this sequence — every unit depends only on those above it.

---

### 1. Taxonomy dimensions
Fetch the 8 BDNS taxonomy endpoints into dimension tables.
**Why first:** ~300 rows, no dependencies, bare-array response shape exercises the parser branch, and `finalidades` is needed by everything analytical.
**Done when:** all 8 loaded; `regiones` tree flattened; `finalidad=999` differential test in CI passes.
Spec: [02](02-api-bdns.md)

### 2. Fetch + L0 for a single BDNS day
One day, `pageSize=10000`. Organisation filter applied at the boundary, survivors re-serialised
canonically and content-hashed into L0 ([07](07-layers.md) — L0 is a redaction layer, not raw bytes).
**Why here:** proves fetch, shape validation, WAF detection and the ingest-boundary filter on a day small enough to inspect by hand.
**Done when** (rewritten 2026-09-12 — the previous criteria could not fail; fixture day **2026-09-03**):
1. summed `content` lengths across all pages equal `totalElements` (3 pages of 200/200/127 at `pageSize=200`);
2. the store holds **275** records for the day and **no stored record has a `beneficiario` beginning `*`**;
3. the discard count is **252**, per page and summing — a recorded 0 must fail;
4. an injected `<html` body is rejected;
5. a second run of the same day issues zero INSERTs;
6. the canonical serialiser is deterministic — same input, byte-identical output.
Spec: [02](02-api-bdns.md) · [05](05-scope-rules.md) · [07](07-layers.md)

### 3. Count ledger and day sweep
Per-day count probe, change detection, full re-page on mismatch.
**Done when:** re-running finds zero changes; a deliberately corrupted stored count triggers exactly one re-page.
Spec: [04](04-sync.md)

### 4. BDNS parse to L1
Normalise to payment events, versioned, quarantine on invariant failure.
**Done when:** quarantined records reprocess from L0 with no network calls; version history records a simulated correction.
Spec: [06](06-validation.md) · [07](07-layers.md)

### 5. Entity dimension
NIF extraction, unidentified bucket, UTE flag, raw name retention.
**Done when:** `Q2866001G` resolves to one entity across all 42 name variants; unattributed share is computable.
Spec: [05](05-scope-rules.md)

### 6. 2025 BDNS backfill
Run units 2-5 across all of 2025. Mega-days are the load test.
**Done when:** per-entity totals reconcile against `grandesbeneficiarios`; 2025-12-01 completes; L1 volume measured and recorded.
Spec: [04](04-sync.md) · [07](07-layers.md)

### 7. BOE discovery and fetch
Summary -> 5A identifiers -> per-announcement XML into L0. Sunday 404 handled as expected absence.
**Done when:** a sampled day yields the expected announcement count; Sundays produce no error.
Spec: [03](03-api-boe.md)

### 8. BOE parse to L1
Label-anchored extraction with numeric-root inheritance. Both templates.
**Done when:** 100% of sampled formalizaciones yield >=1 awardee; awardee count equals value count; an unseen heading quarantines rather than drops. Regression fixture: `BOE-B-2026-29418` (template B, €4.9M) must parse.
Spec: [03](03-api-boe.md) · [06](06-validation.md)

### 9. 2025 BOE backfill
~12,200 announcements, N+1.
**Done when:** quarantine rate below threshold and every quarantined record explained.

### 10. Reconciliation and coverage reporting
`grandesbeneficiarios` comparison, per-day discard counts, quarantine and unattributed shares surfaced as queryable numbers.
**Done when:** every published figure can state its own coverage.
Spec: [06](06-validation.md)

---

**Then** step 2 (storage schema) and beyond — not covered by this spec set.

Units 1-6 deliver a complete, reconciled grants ledger with no BOE dependency. If contracts slip, the grants half still stands alone.
