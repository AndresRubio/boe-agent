# Commands

Every command runs as `uv run python -m boe_agent.commands.<name>`. The tables below give the name, its arguments and a tag.

| Tag | Meaning |
|---|---|
| live | Sends requests to BDNS (the national grants database) or BOE (the official gazette), both public services. Only the owner launches it |
| writes | Writes the database and first applies pending migrations (except `pipeline`), which freezes them there for good |
| read-only | Applies nothing and writes nothing to the database. It can still be live |

On the development database (port 5433), running a writing command is the owner's decision, and a change is verified on a clone first ([testing.md](testing.md)). One exception stands: once installed, the launchd job `es.boe-agent.pipeline` is the owner's standing permission for the scheduled run, which writes 5433 and the demo copy on 5434.

In Claude Code, the hook `scripts/ask_before_live.py` asks the owner before a Bash command that this page tags live, that runs the `network` tests or that starts the scheduled run. It reads the tables of this page, so a new or renamed command needs its row here. It is a net for mistakes and has holes: it reads the text of one Bash call, so it does not see inside a script file, nor notice `curl` or Python code that reaches the services by itself.

## Common behaviour

`BOE_AGENT_DSN` names the database and has no default. A command without it raises `MissingDsn`. Events go to stderr as JSON lines, separate from the normal output, and `BOE_AGENT_LOG_LEVEL` sets the level ([logging.md](logging.md)).

`-h` or `--help` alone prints the usage and exits 0 without connecting or writing. An impossible date or a range written backwards stops a command before it connects. `entities`, `grantors`, `buyers`, `routes` and `taxonomies` take no arguments, and passing one stops them with exit 1.

## Loading BDNS

L0 is the raw store and L1 the normalised one ([storage.md](storage.md)).

| Command | Tag | Does |
|---|---|---|
| `taxonomies` | live, writes | Loads the 8 taxonomies |
| `ingest_day 2026-09-03` | live, writes | Ingests one day into L0 |
| `sweep 2026-09-01 2026-09-12` | live, writes | Sweeps a range of days |
| `sweep --completeness 2025-01-01 2025-12-31` | read-only | Lists the days never attempted |
| `project 2026-09-01 2026-09-12` | writes | Projects L0 into L1 |
| `project --reprocess-quarantine` | writes | Retries quarantined records from L0 |
| `project --accept-shrinkage 2025-01-22 0 "reason"` | writes | A person accepts that a day shrank (to its new total, or 0) and projects it |

## Loading BOE

| Command | Tag | Does |
|---|---|---|
| `fetch_boe 2025-03-12` | live, writes | One day's section 5A notices into L0 |
| `fetch_boe --re-observe 2025-03-12` | live, writes | Also asks again for notices already stored |
| `sweep_boe 2025-01-01 2025-01-31` | live, writes | A range of days, one ledger row each. Accepts `--re-observe` |
| `sweep_boe --completeness 2025-01-01 2025-01-31` | read-only | Lists the days never attempted |
| `project_boe 2025-03-12` | writes | Projects one day into L1 |
| `project_boe 2025-01-01 2025-01-31` | writes | Projects a range, under the quarantine guards |

## Work queue

`queue` takes a subcommand, then `bdns` or `boe`, then usually a range.

| Command | Tag | Does |
|---|---|---|
| `queue enqueue bdns 2025-01-01 2025-01-31` | writes | Queues the days of the range not queued yet |
| `queue resweep bdns 2025-01-01 2025-01-31` | writes | Queues the missing days and re-arms the done ones |
| `queue process bdns --max 31` | live, writes | Claims and sweeps one day at a time, with backoff on failure |
| `queue state bdns 2025-01-01 2025-01-31` | read-only | Shows the queue over a range |
| `queue reopen bdns 2025-01-03 2025-01-03` | writes | A person reopens a `dead_letter` day |

`enqueue`, `resweep` and `reopen` refuse a range that ends today or later in Madrid. The procedure that uses them is in [loading-months.md](loading-months.md).

## Recomputing

These rebuild derived tables from the current rows ([dimensions.md](dimensions.md)).

| Command | Tag | Does |
|---|---|---|
| `entities` | writes | The receiving organisations and their kind |
| `grantors` | writes | The bodies that award grants |
| `buyers` | writes | The bodies that award contracts |
| `routes` | writes | Classifies how each call for applications awarded its grants |

## Reading

| Command | Tag | Does |
|---|---|---|
| `coverage [YYYY-MM [YYYY-MM]]` | read-only | Prints the coverage view for a period of months. No argument means everything loaded |
| `metrics [YYYY-MM [YYYY-MM]]` | read-only | Prints the metric views with their companion figures |
| `delays` | read-only | Publication delay per award month and per awarding body |
| `search "cruz roja"` | read-only | Full text search over names, descriptions and contract awardees |
| `dossier "cruz roja"` | read-only | One recipient, by tax ID or text: grants and contracts, never added together |
| `reconcile 2025` | live, read-only | Compares a year's totals with the BDNS large beneficiaries list, about 15 requests |

`coverage`, `metrics`, `delays` and `dossier` always read the live views, while their web pages read stored copies of the coverage, and `/metrics` and `/coverage` without a period of the rest too ([coverage-and-metrics.md](coverage-and-metrics.md)).

## Demo and evaluation

These read the demo copy through its own connection strings, not `BOE_AGENT_DSN`.

| Command | Tag | Needs | Does |
|---|---|---|---|
| `web [--host ADDRESS]` | read-only | `BOE_DEMO_PAGES_DSN`, `BOE_DEMO_CHAT_DSN`, `BOE_DEMO_MODEL`, a local Ollama | Serves the demo on 127.0.0.1:8000 ([web-demo.md](web-demo.md)) |
| `evaluate_questions gemma4:latest development` | read-only | `BOE_DEMO_CHAT_DSN`, Ollama | Scores a model on the demo questions. The split is `development`, `held_out`, `unseen`, `unseen2`, `unseen3`, `unseen4`, `unseen5` or `unseen6` ([chat.md](chat.md)) |
| `modelfile gemma4:latest` | read-only | `BOE_DEMO_CHAT_DSN` | Prints a Modelfile with the chat prompt baked in, and on stderr the `ollama create` line |
| `evaluate_route` | read-only | no database | Scores the award route classifier against labelled samples |

Baking a model, where `<fingerprint>` is the one in the `ollama create` line the command prints:

```bash
BOE_DEMO_CHAT_DSN=... uv run python -m boe_agent.commands.modelfile gemma4:latest > "$TMPDIR/Modelfile"
ollama create boe-demo-gemma4:<fingerprint> -f "$TMPDIR/Modelfile"
```

## Capturing fixtures

These live in `tests/fixtures/` and run with their full name, as in `uv run python -m tests.fixtures.capture_boe_days`. [Its README](../tests/fixtures/README.md) says what may enter git. They do not read `--help`: a live one given it starts capturing.

| Command | Tag | Does |
|---|---|---|
| `tests.fixtures.capture_boe_days` | live, read-only | Captures the BOE day fixtures, about 50 requests |
| `tests.fixtures.capture_grant_populations capture raw/` | live, read-only | Captures the three BDNS populations |
| `tests.fixtures.capture_grant_populations build raw/` | read-only | Builds their files from the captured folder |
| `tests.fixtures.capture_large_beneficiaries capture raw/` | live, read-only | Captures the rows of four large organisations |
| `tests.fixtures.capture_large_beneficiaries build raw/` | read-only | Builds their file from the captured folder |
| `tests.fixtures.measure_boe_responses` | live, read-only | Measures BOE responses, three requests |
| `tests.fixtures.sample_award_route` | read-only | Draws the calls to label by award route |

## Scheduled run

| Command | Tag | Does |
|---|---|---|
| `pipeline` | live, writes | Backs up 5433, runs the daily and weekly windows, projects, recomputes, records the run, and when its publication gate holds, writes `boe_demo.dump` and rebuilds the copy on 5434 |

It takes no arguments and reads `BOE_AGENT_DSN`, `BOE_PIPELINE_COPY_DSN`, `BOE_PIPELINE_IMAGE` and `BOE_PIPELINE_DATA`. It applies no migration and refuses with exit 2 when the schema differs from what the code expects. On the Mac it runs inside a container ([deploy/README.md](../deploy/README.md)). What each phase does is in [pipeline.md](pipeline.md).

## Migrations and the run lock

Every writing command applies pending migrations before it does anything else, except `pipeline`. The others never apply one: the `--completeness` modes, `queue state`, `reconcile`, `coverage`, `metrics`, `delays`, `search`, `dossier`, `evaluate_route`, `web`, `evaluate_questions` and `modelfile`.

Migrations are plain SQL files in `migrations/`, applied in filename order. Each file's statements and its row in the `migrations` table commit together or not at all. The checksum covers the whole file, comments included, so editing an applied file raises `AlteredMigration`. Change the schema with a new file numbered above the last one. [storage.md](storage.md) describes the history of the schema, and [testing.md](testing.md) the test that pins applied files.

A writing command first takes the run lock, a PostgreSQL session advisory lock held for as long as its connection lives. One writing session runs per database. A second one does not wait: it exits 3 having written nothing. The lock belongs to the database, so a clone does not compete with its source. The pipeline takes the same lock. Read-only commands do not.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Done |
| 1 | Failure, a range left incomplete, or bad arguments in most commands |
| 2 | Refusal before work: configuration, schema or usage, in `pipeline`, `web`, `coverage`, `metrics`, `project_boe`, `queue state`, `evaluate_questions` and `modelfile` |
| 3 | Another session holds the run lock |
| 143 | Stopped by SIGTERM |

## Decisions

Read-only commands do not apply missing migrations, even though that leaves them unable to answer on an old schema. Applying one freezes its checksum, which is too much to do in order to answer a question.

A held lock ends the command at once. A run that waited for another would then repeat it with data that had moved.
