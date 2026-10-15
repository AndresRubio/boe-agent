# boe-agent

Audits what Spanish public money is spent on: who receives grants, which
companies win contracts, and for how much.

Two official sources, open and unauthenticated:

| Source | What it provides | Coverage |
|---|---|---|
| **BDNS / SNPSAP** (`infosubvenciones.es`) | Grants and aid | State, regional and local entities |
| **BOE, section 5A** | Public-sector procurement | 99.5% state-level |

Their coverage is nearly opposite, so they are stored separately and **never
summed together**.

## What works today

Both ledgers are built end to end: grant awards from BDNS and contract awards from BOE
section 5A are fetched, kept whole in L0, projected into versioned L1 tables, rolled up into
entity, payer and buyer dimensions, and served through full-text search, metric views, a
per-recipient dossier and a coverage view in which every figure carries its denominator.
A local web demo (search, dossier, metrics and a text-to-SQL chat) reads a copy of the
database.

**Loaded** in the development database: January and February 2025, both sources (91,236
current grants, 1,648 contracts). **Not loaded:** the rest of 2025 — loading a year is a
deliberate run against a public service. The exact state, and what waits on decisions, is
in [`AGENTS.md`](AGENTS.md) (*Current state*) and
[`docs/superpowers/specs/pendientes.md`](docs/superpowers/specs/pendientes.md).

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

*Rewritten 2026-10-15. From 2026-09-17 to then this section said that only January 2025 was
loaded, that the BOE half ran against a test container only and that migrations `0009` and
`0010` had never been applied to the persistent database — true on 2026-09-17, false within
the week. It said "not yet ingested: concesiones or anuncios de contratación" until
2026-09-17.*

## Why it is built this way

The value proposition is that the figures are **auditable**. A system that
states how much it leaves out is credible; one that fails silently is
worthless, and from the outside you cannot tell which one you have.

That is not an abstract stance. The BDNS API has **six known ways of not
giving a clean answer, and most arrive as HTTP 200**: the WAF responds with a
latin-1 HTML page, query parameters it does not recognise are **dropped without
warning** and it returns the full unfiltered table, an impossible date rolls
forward to a valid one, and an expensive query answers with valid JSON saying the
database is down. The full list is in [`AGENTS.md`](AGENTS.md). Trusting the
status code produces numbers that look authoritative and are wrong.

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

Python 3.12 and [uv](https://docs.astral.sh/uv/). Postgres for the data — the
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

L0 is two sibling stores, one per source — `paginas_redactadas` for BDNS,
`documentos_integros` for BOE — and `concesiones_versionadas` is L1. They are
siblings rather than one table because the grains differ: a page is a slice of a
declared universe, a document is a whole thing with its own identifier. The
storage rules differ with them, and that is the same rule applied to two
different sources — *mirror the source's own disclosure decision*. BDNS masks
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
coverage — how many records were left in quarantine, how much money remains
unattributed — not buried in a methodology footnote.

## Licence

Code (everything outside `docs/`): [MIT](LICENSE).
Documents (everything under `docs/`): [CC BY 4.0](docs/LICENSE).

See [NOTICE](NOTICE) — it governs the split.
