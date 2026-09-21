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
| 7 | a BOE day's announcements into L0 | `fuentes/boe.py`, `db/documentos_integros.py`, `comandos/recogida_boe.py`, migration `0009`; `l0_documentos` |
| 8 | BOE parse to L1 | `parseo/anuncios.py`, `db/contratos.py`, `comandos/proyeccion_boe.py`, migration `0010`; `anuncio`/`lote` |
| 9 | the BOE range sweep | `comandos/barrido_boe.py`, migration `0011`; `observaciones_boe` |
| S5 | the payer dimension | `dominio/convocante.py`, `db/convocantes.py`, `comandos/convocantes.py`, migration `0012`; `convocante`/`convocante_grafia` |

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

**No year has been backfilled.** The 2025 run is the owner's to launch, costed at
**~2,400-2,700 requests, ~4 h and ~14 GB** against a public service.

**Contracts are no longer untouched, and contracts are now parsed.** Unit 7
(2026-09-16) added `migraciones/0009_l0_documentos.sql`, `fuentes/boe.py`,
`db/documentos_integros.py` and the seventh entry point,
`comandos.recogida_boe` — a day's 5A summary and its announcements stored whole
and verbatim in `l0_documentos`. Unit 8 (2026-09-17) added
`migraciones/0010_l1_contratos.sql`, `parseo/anuncios.py`, `db/contratos.py` and
the eighth entry point, `comandos.proyeccion_boe` — L0 in, one `contrato` row per
awardee and lot out, no network. Unit 9 (2026-09-17/22) added
`migraciones/0011_observaciones_boe.sql` and the ninth entry point,
`comandos.barrido_boe`, so the range sweep now exists — *this paragraph said
"**no range has been swept** (unit 9)" until 2026-09-22; the command is built and
tested, and **no range has been swept against a persistent database**, which is
the narrower claim that is still true.* Unit S5 (2026-09-22) added
`migraciones/0012_convocantes.sql`, `dominio/convocante.py`, `db/convocantes.py`
and the tenth entry point, `comandos.convocantes` — the BDNS payer dimension,
derived from current `concesion` by upsert, no network (`PROGRESS.md` §20).

**`0009`, `0010`, `0011` and `0012` have never been applied to a persistent
database** — which is the reason `0010` could still be edited in place on
2026-09-17 when `ofertas_recibidas` came out of it (storage decision 16), and the
reason `0012` is still editable today. After the first real run, never again.

> *This paragraph, and the one above it, said `0007` and `0008` had never been
> applied either, and carried that from 2026-09-13 until 2026-09-22. **It stopped
> being true on 2026-09-14**, when unit 6 loaded January 2025: queried read-only on
> 2026-09-22, the dev database on 5433 holds `migracion` rows for `0001` through
> `0008`, `0007_l1_concesiones` and `0008_entidades` both stamped 2026-09-14
> 21:32 UTC, and 41,170 current `concesion` rows. `PROGRESS.md` §16 recorded the
> load; this page, which `AGENTS.md` sends every reader to first, went on saying
> the opposite for eight days. The caveat was right about the wrong migrations —
> which is worse than being stale, because it reads as current.*

Everything units 7 and 8
know about BOE they learned from **four cached days** (2025-01-01, 2025-03-12,
2025-06-11, 2025-08-15); neither `recogida_boe` nor `proyeccion_boe` has been run
end to end against a live database.

*This paragraph said "no contract has been parsed … nothing is parsed to L1" and
named the `0009` caveat alone, for the whole of 2026-09-17. AGENTS.md sends every
reader here first, so it is the one page where a stale "what exists" costs the
most — and the justification for editing `0010` rested on a fact this page did
not carry.*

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
