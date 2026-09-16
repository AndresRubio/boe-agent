# Current state

What is built, what is not, and the two exceptions to the storage rules. Carved
out of `AGENTS.md` when that file was cut to under 100 lines; the substance is
unchanged. The build sequence and done-when criteria live in each area's
`IMPLEMENTATION-ORDER.md`.

## Built

Phase 1: HTTP client, migration runner, BDNS source module, and the eight
taxonomy dimension tables. Then units 2, 3, 4 and 5 of the ingestion order:

| Unit | What it added | Where |
|---|---|---|
| 2 | fetch + L0 for a single BDNS day | `db/paginas_redactadas.py`, `l0_paginas` |
| 3 | count ledger and day sweep | `db/conteos.py`, `conteos_dia`; `barrido.py` |
| 4 | BDNS parse to L1 | `parseo/concesiones.py`, `db/concesiones_versionadas.py`, `proyeccion.py`; `concesion`/`cuarentena` |
| 5 | the entity dimension | `dominio/nif.py`, `db/entidades.py`, migration `0008`; `entidad`/`entidad_nombre` |

Grant records now reach disk, as organisations only apart from the bounded
exception in `AGENTS.md` under Conventions. A swept day's coverage is either
current or explicitly flagged unreconciled. A versioned `concesion` row exists
per grant with an append-only history — anything the parser or the store could
not normalise sits in `cuarentena`, reprocessable from L0 alone with no network
call. Every current `concesion` rolls up into one `entidad` per NIF (or per
`idPersona` where the source published no NIF) carrying every observed grafía of
its name.

## In progress — unit 6, the 2025 backfill

Added so far: range completeness (`barrido.py --completitud`, which answers
*which days of a range were never attempted* rather than counting the
invocation) and `conciliacion.py`, which compares per-entity totals against
`grandesbeneficiarios` summing `ayuda_equivalente` and publishes its coverage
with a denominator.

**No year has been backfilled.** `migraciones/0007` and `0008` have never been
applied to a persistent database — only to throwaway testcontainers. The 2025
run is the owner's to launch, costed at **~2,400-2,700 requests, ~4 h and ~14 GB**
against a public service.

**Contracts are no longer untouched, and no contract has been parsed.** Unit 7
(2026-09-16) added `migraciones/0009_l0_documentos.sql`, `fuentes/boe.py`,
`db/documentos_integros.py` and the seventh entry point,
`comandos.recogida_boe` — a day's 5A summary and its announcements stored whole
and verbatim in `l0_documentos`. That is fetch and store only: **nothing is
parsed to L1** (unit 8) and **no range has been swept** (unit 9). `0009` has
**never been applied to a persistent database** — the same caveat `0007` and
`0008` carry above. Everything unit 7 knows about BOE it learned from **four
cached days** (2025-01-01, 2025-03-12, 2025-06-11, 2025-08-15); `recogida_boe`
has not been run end to end against a live database.

## `entidad` is derived, not versioned

`entidad` and `entidad_nombre` are the one place that is **derived and
recomputable rather than versioned**: a `GROUP BY` over current `concesion`
(`PLAN.md` decision D1, `migraciones/0008_entidades.sql`). Their history is
already held in full by `concesion`, which *is* versioned; versioning them again
would store it twice, with two copies free to diverge.

Recomputable does not mean disposable. Nothing is deleted, the recompute is an
upsert and never `TRUNCATE`/`DELETE`, and a grafía that stops appearing is
retained with `veces = 0`. The projection **never touches the network and never
re-extracts a NIF** — it aggregates current `concesion` and reads
`entidad`/`entidad_nombre` back so it can upsert and retain spellings rather than
rewrite them.

> *This last property read "the projection reads `concesion` alone" in `AGENTS.md`
> until 2026-09-13; that was false as written — `entidades.py` reads both
> dimension tables — while what it meant to say, and what is true, is the
> no-network, no-re-extraction property.*

## Read-only modes and migrations

Every command applies pending migrations before doing its work **except the two
read-only modes**, `--completitud` and `conciliacion`, which apply none.

> *`AGENTS.md` said `--completitud` was "the only read-only mode" until unit 6's
> task 5 added the second one.*

Read-only is about the **database**. `conciliacion` still paginates the
aggregate, so it costs the public service ~15 requests, paced — unlike
`--completitud`, which costs it nothing. **A command's "no network" is not a
claim that it changes nothing.**

Why the exemption: applying a migration freezes its checksum (whole file,
comments included) forever, so it is the least reversible thing this project
does. A mode whose whole point is to answer a question must not do it in
passing. Instead each read-only mode *checks* that what it reads is present and
refuses with a non-zero exit if it is not — see `migraciones.exigir_tablas`:

- `--completitud` requires `conteos_dia` and `l0_paginas`.
- `conciliacion` requires `concesion`, `cuarentena` and `l0_paginas`
  (`TABLAS_EXIGIDAS`).

> *That said "with `concesion`" until 2026-09-14. It became three tables when the
> reconciliation learnt to separate what BDNS did not publish from what **we**
> withheld, and the euros of the second come from a join against L0. Corrected
> because the fix's own author flagged it and declined to touch a file that was
> not theirs — which is how a figure survives a sweep.*
