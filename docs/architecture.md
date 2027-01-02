# Architecture

boe-agent audits Spanish public spending from two ledgers that are never added together: grants from BDNS (Base de Datos Nacional de Subvenciones, the national grants database, an unauthenticated JSON REST API) and contracts from section 5A of the BOE (Boletín Oficial del Estado, the official gazette, one XML document per notice). The code lives in `src/boe_agent/`, and every module sits in the package of its layer. The package tells you what the module may import.

## Layers

| Package | Holds | May import, within `boe_agent` |
|---|---|---|
| `domain/` | The single definition of each shared concept: errors, canonical serialiser, tax ID masking, NIF (the Spanish tax ID), calendar, periods, shares, classifiers | Nothing else. Standard library only |
| `network/` | The HTTP client, which fetches and validates, and a TCP probe that says whether a port listens. It knows no source | `domain` |
| `sources/` | What is specific to BDNS and BOE: URLs, endpoints, response shapes | `domain`, `network` |
| `parsing/` | Pure parsers: a record in, objects out, nothing opened | `domain` |
| `db/` | The SQL of every store, the connection, the migration runner, the run lock, dumps | `domain`, `sources`, `parsing` |
| `chat/` | The demo's text-to-SQL: allowlists, pre-check, execution, the Ollama client | `domain`, `db` |
| `web/` | The demo's FastAPI application | `domain`, `db`, `chat`, and the readers and line builders of `commands` |
| `commands/` | The `python -m` entry points | Anything. Only `commands.web` imports `web` |

Two folders hold no code: `src/boe_agent/data/` has the curated CSV lists, and `migrations/` has the numbered SQL files.

## Why the boundaries are there

`network/` must not learn about BDNS or BOE, and `sources/` must not handle HTTP, retry or branch on a status code. Each side can then change without the other: a new source adds a module in `sources/` and reuses the client as it is.

Nothing under `domain/` may acquire a dependency. Its modules are the leaves of the import graph and the only definition of their concept. Two copies of one rule drift apart, for instance a mask pattern that a database check widens and its Python twin does not.

`parsing/` receives a record that the fetch layer already obtained: a `dict` for BDNS, the XML text of a notice for BOE. It opens nothing, which is why the canonical serialiser lives in `domain/`. A pure parser that needed it from `db/` would pull in `psycopg`.

Nothing below `commands/` imports it. A command may import a pure helper of a sibling command, and the import line says so. `commands/` decides when to connect and migrate, in what order a batch runs and what gets printed. The web application opens its own read-only connections to the demo copy. In `db/`, the stores receive a connection and never open one, and only `writing` applies migrations. `db/dumps` is the exception that opens its own: it runs `pg_dump` and `pg_restore` and swaps a database by renaming, something that cannot run from inside the database being renamed.

`chat/translator` speaks HTTP to a local Ollama with plain `httpx`, outside `network/`, because `network`'s client exists for the public administration APIs.

One known leak: the client in `network/` knows the `advertencia` field of the BDNS response envelope. It stays until a second source needs the same thing.

`tests/guards/test_layers.py` reads every import and enforces these directions. It also checks that `db/writing` is the only caller of the migration runner, and that the pipeline imports neither. It does not see module names written as strings, which is how `domain/` reads its CSV files.

## Entry points

There are **twenty-three entry points**, all under `commands/`. This command lists them, and `tests/support/test_entry_points.py` holds the count claimed in `AGENTS.md` to it:

```bash
grep -rn 'if __name__ == "__main__"' src/
```

The `== "__main__"` matters: a looser pattern also matches the package docstring that quotes the command.

| Group | Commands |
|---|---|
| Loading BDNS | `taxonomies`, `ingest_day`, `sweep`, `project` |
| Loading BOE | `fetch_boe`, `sweep_boe`, `project_boe` |
| Work queue | `queue` |
| Recomputing | `entities`, `grantors`, `buyers`, `routes` |
| Reading | `coverage`, `metrics`, `delays`, `search`, `dossier`, `reconcile` |
| Demo and evaluation | `web`, `evaluate_questions`, `modelfile`, `evaluate_route` |
| Scheduled run | `pipeline` |

The rest of the folder supports them: `arguments` (reads dates before anything connects), `recomputation` (the shared main of the four recompute commands), `event_log`, `traces`, and the five `run_*` modules that split the pipeline. What each command does is in [commands.md](commands.md).

## Dependencies

The runtime needs `httpx` and `psycopg[binary]`. Three extras add the rest: `web` for the demo, `traces` for optional tracing of model calls, and `dev` for tests and linters. Python is 3.12, managed with `uv`, never `pip`.

A new dependency needs the owner's yes. There is no ORM, no command line framework, no async (FastAPI endpoints are plain `def`), no caching layer and no configuration system.

The one cache is a set of `mv_` materialized views with the figures shown on the metrics and coverage pages and the coverage lines of the delays and dossier pages. Only a migration and `pg_restore` fill them, never a command, so a copy's stored figures cannot fall behind its own rows. See [coverage-and-metrics.md](coverage-and-metrics.md).

## Decisions

Arguments are read by hand from `sys.argv` (only `web` uses `argparse`). A framework would add a dependency for a handful of dates and flags.

Arguments are checked before connecting, because a command that writes applies pending migrations when it opens the database, and an applied migration cannot be taken back.

There are two raw stores, one per source, and not one table with a source column. A BDNS page is a slice of a declared universe with a page size and a total, while a BOE document is a whole thing with its own identifier. [storage.md](storage.md) has the rest.
