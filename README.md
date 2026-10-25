# boe-agent

It audits what Spanish public money is spent on: who receives grants, which
companies win contracts, and for how much.

It reads two official sources, both open and unauthenticated:

| Source | What it provides | Coverage |
|---|---|---|
| BDNS / SNPSAP (`infosubvenciones.es`) | Grants and aid | State, regional and local entities |
| BOE, section 5A | Public-sector procurement | 99.5% state-level |

Their coverage is nearly opposite, so they are stored separately and **never
summed together**.

## What works today

Both ledgers are built end to end: grant awards from BDNS and contract awards from BOE
section 5A are fetched, kept whole in L0, projected into versioned L1 tables, rolled up into
entity, payer and buyer dimensions, and served through full-text search, metric views, a
per-recipient dossier and a coverage view in which every figure carries its denominator.
A local web demo (search, dossier, metrics and a text-to-SQL chat) reads a copy of the
database.

The development database holds part of 2025 from both sources; the rest is loaded month by
month, because each load is a deliberate run against a public service. Which months, and the
exact state, is in [`docs/superpowers/specs/estado-actual.md`](docs/superpowers/specs/estado-actual.md)
(*Now*); what waits on decisions is in
[`docs/superpowers/specs/pendientes.md`](docs/superpowers/specs/pendientes.md).

*From 2026-09-12 to 2026-10-15 this section was titled "What already works" and read: "Phase 1
is built: the HTTP client, the migration runner, the BDNS source module, and the eight taxonomy
dimensions." That was true for phase 1 and fell short of the truth from unit 2 onwards.*

```bash
uv sync --extra dev
uv run python -m boe_agent.comandos.taxonomias
```

Against an empty database this applies the migrations and loads the eight
taxonomies from the live API:

```
finalidades: {'nuevos': 21, 'modificados': 0, 'sin_cambios': 0, 'tombstones': 0}
instrumentos: {'nuevos': 6, ...}      actividades: {'nuevos': 22, ...}
regiones: {'nuevos': 153, ...}        beneficiarios: {'nuevos': 5, ...}
objetivos: {'nuevos': 186, ...}       reglamentos: {'nuevos': 9, ...}
sectores: {'nuevos': 24, ...}
```

Running it again changes nothing: everything comes back as `sin_cambios`.

*From 2026-09-17 to 2026-10-15 this section ended with the paragraph below, which was true
on 2026-09-17 and false within the week (the first BOE day was loaded on 5433 on 2026-09-22,
`PROGRESS.md` §23). It is kept as it read, with its own note:*

> **Built, both sources:** grant awards from BDNS (units 1–6, with January 2025
> loaded into the persistent database) and contract announcements from BOE (units 7–8,
> 2026-09-16/17 — a publication day's documents into `l0_documentos`, its awards into
> `contrato`). **Not yet loaded:** the BOE half runs end to end against a test
> container only; migrations `0009` and `0010` have never been applied to the
> persistent database. **Not yet run at range:** the other eleven months of BDNS, and
> any BOE range beyond a single day. The build order is in
> [`docs/superpowers/specs/ingestion/IMPLEMENTATION-ORDER.md`](docs/superpowers/specs/ingestion/IMPLEMENTATION-ORDER.md).
>
> *This paragraph said "not yet ingested: concesiones or anuncios de contratación"
> until 2026-09-17 — both halves false, the first since unit 2. Its replacement then
> read as if BOE rows were in the persistent database, which they are not; the
> "not yet loaded" sentence was added the same day. A project's front door is the
> sentence nobody owns and everybody reads.*

## Why it is built this way

The point of the project is that its figures are **auditable**. A system that
states how much it leaves out is credible; one that fails silently is
worthless, and from the outside you cannot tell which one you have.

The BDNS API has **six known ways of not
giving a clean answer, and most arrive as HTTP 200**: the WAF responds with a
latin-1 HTML page, query parameters it does not recognise are **dropped without
warning** and it returns the full unfiltered table, an impossible date rolls
forward to a valid one, and an expensive query answers with valid JSON saying the
database is down. The full list is in [`AGENTS.md`](AGENTS.md). Trusting the
status code produces numbers that look authoritative and are wrong.

*From 2026-09-12 to 2026-10-15 this paragraph counted three, though `AGENTS.md` had listed six
since 2026-09-16. It read:*

> That is not an abstract stance. The BDNS API has **three distinct failure
> modes that all return HTTP 200**: the WAF responds with a latin-1 HTML page,
> query parameters it does not recognise are **dropped without warning** and it
> returns the full unfiltered table, and error bodies come back in latin-1
> where success bodies come in UTF-8. Trusting the status code produces numbers
> that look authoritative and are wrong.

Hence the rules that govern the code:

- **Content shape is validated before status.** A body starting with `<html`
  is a block, whatever the status says.
- **Nothing is a filter until a differential test proves it.** A made-up value
  must return 0, and a valid one strictly fewer than the unfiltered baseline.
- **A failed count is never summed as zero.** It is an error that aborts the
  aggregate.
- **A suspiciously empty result is an error, not data.**

The store is **append-only**: BDNS warns that its data is *"sometidos a
correcciones"* (subject to corrections) and exposes no modification
timestamp, so the content hash is the only way to detect a correction.
Nothing is ever deleted; what disappears is marked with a tombstone. This
builds up a history the source itself cannot provide, because the API only
shows the present.

## Requirements

Python 3.12 and [uv](https://docs.astral.sh/uv/). Postgres for the data; the
tests spin up their own with testcontainers, so Docker is needed to run them.

```bash
uv run pytest        # offline suite
uv run pytest -m red # tests against the live API, run only on explicit request
uv run ruff check    # lint
uv run mypy          # type check (src/ and tests/)
```

`BOE_AGENT_DSN` selects the target database.

## Structure

Every module lives in the package of its layer; there are no loose files
under `src/boe_agent/`.

```
src/boe_agent/
  dominio/          one definition per concept (NIF, masking, calendar, …) — stdlib only, the leaves
  red/              http — fetch and validate, knows no source
  fuentes/          source-specific knowledge: URLs, endpoints, response shapes (bdns · boe)
  parseo/           pure parsers: a record in, objects out
  db/               the stores, dimensions and readers (L0, L1, entities, payers, buyers,
                    the work queue, the dossier)
  datos/            published mapping tables and labelled sets (CSV)
  pregunta/         the demo's text-to-SQL chat
  web/              the demo's web app
  comandos/         the `python -m` entry points, one per unit
migraciones/        numbered SQL, applied in filename order, checksummed
despliegue/         the demo's local copy of the database (docker compose)
tests/              mirrors the packages above; fixtures captured from the real API
docs/superpowers/   specs (the source of truth), plans and records
```

*From 2026-09-16 (unit 7) to 2026-10-15 this tree had no `datos/`, `pregunta/`, `web/` or
`despliegue/`, and `db/` listed by name the eight modules it had then.*

L0 is two sibling stores, one per source (`paginas_redactadas` for BDNS,
`documentos_integros` for BOE), and `concesiones_versionadas` is L1. They are
siblings rather than one table because the grains differ: a page is a slice of a
declared universe, and a document is a whole thing with its own identifier. The
storage rules differ with them, though both come from one rule applied to two
different sources: *mirror the source's own disclosure decision*. BDNS masks
individuals' names, so they are filtered out before `l0_paginas` and what is
stored is our re-serialisation of the survivors. BOE publishes contract awardees
in full under a statutory duty, so nothing is filtered and `l0_documentos` holds
the exact bytes received. The tables keep their own names (`l0_paginas`,
`l0_documentos`, `concesion`), because a migration is never edited.

To work on the code, start with [AGENTS.md](AGENTS.md): it covers the
conventions, invariants, and what not to re-derive.

## Data and attribution

The data comes from the Base de Datos Nacional de Subvenciones (IGAE,
Ministerio de Hacienda) and the Boletín Oficial del Estado. It is reused
under their respective terms; BDNS includes an `advertencia` in every
response with those terms, and the client checks that it is present.

Figures derived from this project must be published alongside their
coverage (how many records were left in quarantine, how much money remains
unattributed), not buried in a methodology footnote.

## Licence

Code (everything outside `docs/`): [MIT](LICENSE).
Documents (everything under `docs/`): [CC BY 4.0](docs/LICENSE).

[NOTICE](NOTICE) governs the split.
