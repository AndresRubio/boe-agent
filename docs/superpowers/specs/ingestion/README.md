# Ingestion spec set

Covers **step 1 (sources and format)** and **step 3 (how data is ingested)**. Agreed 11 September 2026.
Storage schema (step 2) and everything downstream are out of scope here.

**Building? Start with [IMPLEMENTATION-ORDER.md](IMPLEMENTATION-ORDER.md).** The numbered files below are reference.

| File | Contents |
|---|---|
| [IMPLEMENTATION-ORDER.md](IMPLEMENTATION-ORDER.md) | Ten ordered units, each testable and each leaving the system working |
| [00-decisions.md](00-decisions.md) | The ten agreed decisions |
| [01-sources.md](01-sources.md) | Which sources, historical depth, what was deferred and why |
| [02-api-bdns.md](02-api-bdns.md) | BDNS request contract: verified parameters, response shapes, and the rules of the walks in `fuentes/bdns.py` |
| [03-api-boe.md](03-api-boe.md) | BOE request contract: XML templates, parsing rule |
| [04-sync.md](04-sync.md) | Trailing re-sweep, count ledger, pagination |
| [05-scope-rules.md](05-scope-rules.md) | Entity keying, individual/organisation filtering |
| [06-validation.md](06-validation.md) | Invariants, quarantine, the three HTTP-200 failure modes |
| [07-layers.md](07-layers.md) | L0/L1/L2 contract, versioning, and the rules of BDNS's page store and of the two projections |
| [08-measurements.md](08-measurements.md) | Evidence. Original set verified live 2026-09-11; later entries carry their own date, and moved figures keep both readings. |
| [09-orquestacion.md](09-orquestacion.md) | Work queue and scheduling, why no Temporal or DBOS, and the rules of the queue, the two sweeps and BOE's ledger |

Every number in this set was measured against the live sources. Estimates are marked as such.

**A measured number is an instant, not a constant.** The 2025 corpus moved by −3,956
records net in one or two days around 2026-09-13, nine months after the year closed, and
a 2025-01-01 award was registered 562 days late. Where a figure has moved, both readings
are kept with their dates and the older one is annotated, never deleted. The
repository's record of its own wrong figures is how it avoids reusing them.

## The three things most likely to bite

1. **BDNS silently drops unrecognised parameters**: a typo'd filter returns the whole table with HTTP 200 instead of an error.
2. **BOE field numbers are not a schema**: two templates coexist; a number-anchored parser silently dropped 11.4% of announcements and a €4.9M contract.
3. **A forward watermark on award date misses a great deal**: median lag is around 112 days for untruncated award months and reached 416 in a sampled 2025 day. (The older claim that *nothing* publishes within 21 days is false; see `08-measurements.md`.)
