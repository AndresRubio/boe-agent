# Versioning

**Append-only versions, current-state view on top** ([ingestion decision 4](../ingestion/00-decisions.md)).

```
valid_from    timestamptz   when this version was first observed
valid_to      timestamptz   NULL = current
content_hash  text          hash of the source record as fetched
```

Current state is `WHERE valid_to IS NULL`.

## Why

BDNS states its data is *"de naturaleza dinámica … sometidos a correcciones"* and exposes **no modification timestamp**, only `fecha_concesion` and `fecha_alta`. Content hashing is the only way to detect a correction, and when one is detected the previous version needs somewhere to go.

> *"This figure was changed after publication"* is unavailable to anyone querying the API live, because BDNS only ever shows the present. Accumulated history becomes an asset the source itself cannot provide.

## Change detection

| Change | Detected by |
|---|---|
| record added | per-day count probe |
| record removed | per-day count probe, then ID set difference on re-page |
| **field edited in place** | **content hash only**; the count is unchanged |

The count-ledger probe cannot see an in-place edit. Per-record content hashing catches it on the next full re-page, backed by a periodic re-sweep.

## Tombstones

A record that disappears from a re-paged day gets `valid_to` set. **It is never hard-deleted**: a disappearance is itself an observation worth keeping, and the store is append-only.

Distinguishing a genuine withdrawal from a correction that changed the record's ID is not possible from the source. Both appear as a tombstone plus an insert; the spec does not claim to tell them apart.

> *2026-11-14, unit B6 ([design](../2026-11-14-unidad-b6-dia-menguante-design.md) §2.2, §2.4).
> A tombstone pass that would close more than a fifth of a window's current versions
> (`VentanaMenguada`), or an empty batch over a window L1 holds (`LoteVacio`), is applied once
> the shrink is confirmed: the total L1 was last projected against (`recorte_proyectado`) is
> bigger than the cut's, and a complete ledger observation at least 12 h after the cut's newest
> page declares the cut's total. Even then it is applied, all or nothing, only if its tombstones
> are no more than the records the source dropped since that projection
> (`lapidas_consentidas`). What the rule refuses, a person can accept for one day
> (`proyeccion --aceptar-merma`, recorded in `merma_aceptada`). A grant whose
> `fechaConcesion` moved sits in the current cuts of two days; the newer L0 observation (by
> `fetched_at`) speaks for it, and the older copy counts as a fifth outcome, `desplazada`,
> which writes nothing. A hand projection over unchanged L0 therefore writes no version.*

## Grain

Versioning is **per record**, not per fetched page. Re-paging a day of 10,000 records where one changed writes one new version, not 10,000.

## Rebuilding

L1 and L2 are rebuildable from L0. A parser fix replays with no network traffic. That is what earns the raw layer its keep, and why quarantined records carry their L0 reference.
