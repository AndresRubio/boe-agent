# boe-agent

boe-agent shows where Spanish public money goes: who receives grants, which companies win contracts, and for how much. It reads two open official sources, stores every version of what they publish, and prints each figure next to the share of data it leaves out.

| Source | What it gives | Loaded, 2025-01-01 to 2026-12-20 |
|---|---|---:|
| [BDNS](docs/sources/bdns.md), the national grants database | Grants from state, regional and local bodies | 1,684,100 current grants |
| [BOE section 5A](docs/sources/boe.md), the official gazette | Public contracts, almost all of them from state bodies | 23,820 current contracts |

The two ledgers cover different money, so no figure ever adds one to the other.

## What it does

- Fetches both sources day by day. Each scheduled run also asks BDNS for its last 180 days again, to catch late records and corrections.
- Keeps the raw answer and a normalised table, both with history. BDNS does not say when it changes a record, so a content hash is the only way to notice.
- Groups records into grant recipients, granting bodies and contracting bodies.
- Answers with coverage reports, concentration and dependency metrics, publication delays, full-text search and one-page dossiers.
- Serves all of that in a local web demo, with a chat that turns a question in English or Spanish into SQL using a local model.

## Why the figures can be checked

BDNS has [six known ways of answering wrong](docs/sources/bdns.md), most of them with HTTP status 200. A firewall page arrives as a success. An unknown parameter is ignored, and the full table comes back unfiltered. An impossible date turns into a valid one. A program that trusts the status code prints plausible figures that are false.

Four rules follow, and most of the code exists to keep them:

1. The shape of the content is checked before the status code.
2. A parameter counts as a filter only after a test proves it: a made-up value must return nothing, and a real one fewer rows than no filter.
3. A failed count stops the total. It never counts as zero.
4. A suspiciously empty answer is an error.

Nothing is deleted. A record that disappears from the source is closed with a date.

## Limits

- The chat is wrong about three or four times in ten. Of 40 new questions whose author never saw its prompt it answered 28 correctly, 23 of them at the first attempt, so every answer is labelled a draft and shows its SQL.
- The award-route classifier is scored against labels that a language model wrote and no person has checked.
- Grants to natural persons are filtered out before anything is stored, and only counted.
- The demo has no accounts and is meant to run on your own machine.

[docs/status.md](docs/status.md) has the full list, together with the decisions still open.

## Try it

You need Python 3.12, [uv](https://docs.astral.sh/uv/) and Docker. The tests start their own Postgres and never contact BDNS or BOE.

```bash
uv sync --extra dev
```

```bash
uv run pytest -n auto
```

The web demo reads a copy of a loaded database. The repository holds no data, so load a few days first ([docs/loading-months.md](docs/loading-months.md)) and then follow [deploy/README.md](deploy/README.md). Loading sends requests to a public service: keep the ranges short.

## Find your way around

```
src/boe_agent/
  domain/      one definition per concept: tax IDs, masks, calendar. Standard library only
  network/     the HTTP client. Knows no source
  sources/     what is particular to BDNS and to BOE
  parsing/     a record in, objects out
  db/          stores, dimensions, metrics, search
  chat/        questions to SQL
  web/         the demo
  commands/    the `python -m` entry points
  data/        curated CSV files: labels, mappings, chat questions
migrations/    numbered SQL files, checked by hash
deploy/        the demo in Docker, the daily job on a Mac, and AWS
tests/         one folder per package, plus scenarios, guards and helpers
docs/          how it works and why
```

Start with [docs/architecture.md](docs/architecture.md) to understand the code and [docs/glossary.md](docs/glossary.md) for the Spanish terms. [docs/README.md](docs/README.md) lists every page. [AGENTS.md](AGENTS.md) holds the working rules for people and coding agents.

Most of the code was written by coding agents. A person made the decisions, and tests, hooks and reviews checked the work.

## Data and licence

The data comes from the Base de Datos Nacional de Subvenciones (IGAE, Ministerio de Hacienda) and from the Boletín Oficial del Estado, and is reused under their terms. If you publish a figure from this project, publish its coverage with it.

Code is under the [MIT licence](LICENSE) and everything in `docs/` under [CC BY 4.0](docs/LICENSE). [NOTICE](NOTICE) explains the split and the terms of the official data.
