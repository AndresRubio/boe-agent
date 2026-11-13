# Orchestration

**Decision 21: a Postgres work queue plus cron. No Temporal, no DBOS.**

> *2026-11-11 (the owner; design [`2026-11-11-tuberia-programada-design.md`](../2026-11-11-tuberia-programada-design.md)):
> the queue stays, and cron becomes launchd on the Mac and a systemd timer on the AWS demo. Both
> start one pipeline command that runs the whole runbook unattended (units T1–T3). DBOS was
> weighed again and stays out: its schedules need a resident process, and no step of the
> pipeline waits for a person, which was the strongest reason to take it.*

> *Note 2026-11-13 (unit T2b): cron was never installed. The `es.boe-agent.tuberia` launchd job
> (09:00 each day, `despliegue/mac/`) runs the pipeline command `comandos.tuberia` in a container,
> and that replaces the cron line this decision names. The AWS demo's systemd timer is a later unit.*

## Why no framework

The count ledger ([04-sync.md](04-sync.md)) already provides what durable execution sells. Each `(fuente, dia)` unit is:

- idempotent: re-running upserts by content hash
- checkpointed: the stored count is the completion marker
- independently retryable: a failed day blocks nothing
- order-independent: ~365 units at concurrency 2-4

The data's requirements produced these properties; no tool was chosen to get them.

### What actually runs

| Job | Shape |
|---|---|
| 2025 backfill | one-off: ~2,000 BDNS page requests + ~12,450 BOE, across ~365 day-units |
| Daily sync | ~365 count probes over the trailing window; at the 2025-only seed, finds nothing |
| Post-processing | mapping recompute + metric refresh |

The **day is the transaction boundary**. Crash mid-day and the count is not recorded, so the next run redoes it.

The one exception is mega-days: 2025-12-01 is 215 pages and ~1.5 hours, so a crash at page 200 is expensive. Persisting `ultima_pagina` solves that without a framework.

> *Note 2026-09-23 (unit O1 design): both sentences above are superseded by what was built
> before this unit. A crash mid-day leaves the committed pages **in `l0_paginas`** (the day
> is the ledger's boundary, not L0's), and resumption is derived from those pages by
> `db/paginas_redactadas.py::reanudacion_almacenada` with a control page, **without an
> `ultima_pagina` column**: a separate column would be a second assertion about the same
> fact. The queue built by O1 (`cola_de_trabajo`, `0021`) therefore has no such column
> (design DO1-3). The mega-day is 2025-11-03 (220 pages, ~41 min at `pageSize=10000`), not
> 2025-12-01; see `04-sync.md` §Pagination.*

### The standard this project holds itself to

Every other decision here rejected machinery the data does not justify: no Kafka, no vector store, no embeddings, no PDF parser. A Temporal server plus workers for a daily job that mostly does nothing would be the one place the project contradicts its own standard.

**If durable-execution infrastructure is later wanted for its own sake, DBOS is the better fit.** It is a library on the Postgres already running, so workflow state and data commit together, with no separate server or worker fleet. The seam below makes that a wrapper, not a rewrite.

## The queue

```
work_item
  fuente          text        bdns_concesiones | bdns_convocatorias | boe
  dia             date
  estado          text        pendiente | en_curso | hecho | fallido | dead_letter
  ultima_pagina   int         resume point within a day
  intentos        int
  ultimo_error    text
  disponible_en   timestamptz backoff
  actualizado_en  timestamptz
  PRIMARY KEY (fuente, dia)
```

Claim with `SELECT … FOR UPDATE SKIP LOCKED`. Exponential backoff via `disponible_en`. After N attempts the item goes to `dead_letter`, where it is surfaced and never silently dropped.

> *Built 2026-09-23 as `cola_de_trabajo (fuente, ventana)`, with `ventana` ISO text like
> every ledger, `fuente ∈ {bdns, boe}` (no `bdns_convocatorias` ingest exists), a `reclamada_en`
> for the lease that a committed claim needs, and the dead-letter count served as a
> `v_cobertura` companion per libro. Design:
> [`2026-09-23-unidad-o1-cola-design.md`](../2026-09-23-unidad-o1-cola-design.md).*

> *2026-10-15 (`PROGRESS.md` §52): a `hecho` day is never claimed again unless re-armed, so the
> BDNS daily sync is `cola rebarrer bdns <hoy-N> <hoy>`, `cola procesar bdns`, then `proyeccion <hoy-N> <hoy>` and the recomputes (`entidades`, `convocantes`, `rutas`): `procesar`
> fills L0 only, and without the projection nothing it finds reaches a figure. BOE has no
> daily re-sweep: a published summary does not change. The earlier recipe with `cola encolar`
> swept only the days never queued.*

## The seam

One interface, so the runner is swappable:

```
claim(fuente, n)        -> [work_item]
complete(item, count)   -> records the count, advances the ledger
fail(item, error)       -> increments intentos, sets disponible_en, or dead-letters
```

Everything above this line is pipeline logic and knows nothing about scheduling.

## Environment

uv-managed Python 3.12, Docker for Postgres, testcontainers for tests. Cron drives the daily run.
