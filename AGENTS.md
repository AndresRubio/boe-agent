# AGENTS.md

Working rules for people and coding agents. [README.md](README.md) says what the project does and [docs/README.md](docs/README.md) lists every page. Read the page about what you are changing first. The pages in `docs/` are the source of truth: when a page and the code disagree, fix whichever is wrong in the same change.

boe-agent audits Spanish public spending from two ledgers that are **never added together**: grants from BDNS and contracts from BOE section 5A. [docs/status.md](docs/status.md) says what is built, what is loaded, the known limits and the open owner decisions. A change that moves any of these updates that page.

## Before you run a command

Each command has a tag in [docs/commands.md](docs/commands.md). Look it up first.

- A `live` command sends requests to BDNS or BOE, a public service. Only the owner launches it.
- A `writes` command writes the database and first applies pending migrations, which freezes them there for good. On the development database (port 5433) that is the owner's decision. Verify a change on a clone, as `.claude/skills/verify/SKILL.md` explains.
- A `read-only` command applies nothing and writes nothing to the database.

Once the owner installs the launchd job `es.boe-agent.pipeline`, that job is their standing permission for the scheduled run. By hand the rules above still stand.

```bash
uv sync --extra dev                                    # Python 3.12, uv only, never pip
git config core.hooksPath .githooks                    # ruff and mypy before each commit; once per clone
uv run pytest -n auto                                  # the full offline suite; its tests marked db need Docker
uv run pytest -n auto -m "not db and not network and not model and not image"   # the smoke layer, no Docker
uv run ruff check
uv run mypy
scripts/check.sh                                       # ruff, mypy and the smoke layer; remembers a tree that passed
uv run python -m tests.support.select_tests main -- -n auto                     # only the test files a change can reach
uv run python -m tests.support.mutate FILE OLD NEW -- tests/x.py -q             # does a test notice this mutation?
uv --directory deploy/aws run pytest                   # the AWS suite, a separate uv project
uv run pytest -m network                               # live: sends requests to BDNS and BOE
```

Run the test file that mirrors the module while you work, `scripts/check.sh` before a commit, and the full suite once before you call the work done. Only that full run supports the claim that the suite passes. [docs/testing.md](docs/testing.md) has the rest.

## Layers

```
domain/      one definition per concept. Imports the standard library only
network/     the HTTP client and a port probe. Knows no source
sources/     URLs, endpoints and response shapes of BDNS and BOE. No retries, no status handling
parsing/     a record in, objects out. Opens nothing
db/          stores, dimensions, metrics, search. Does no networking
chat/        questions to SQL. Imports db/ and domain/ only
web/         the FastAPI demo. Only commands/web.py imports it
commands/    the `python -m` entry points. Nothing below imports them
```

`tests/guards/test_layers.py` checks these rules. There are **twenty-three entry points**, one per runnable module in `commands/`, and `tests/support/test_entry_points.py` compares that number with this line. [docs/architecture.md](docs/architecture.md) gives the reasons.

## Rules that protect the figures

BDNS has six known ways of answering wrong, most of them with status 200 ([docs/sources/bdns.md](docs/sources/bdns.md)).

- Check the shape of the content before the status code. A body that starts with `<html` is a block.
- Nothing is a filter until a differential test proves it: a made-up value returns 0 and a valid one fewer rows than no filter.
- A failed count stops the total. It never counts as zero.
- A suspiciously empty answer is an error. An empty batch is refused, except for a day whose shrinkage the source confirmed or a person accepted ([docs/ingestion.md](docs/ingestion.md)).
- A figure is printed with its denominator.
- A grant's money is `aid_equivalent`. Never add up `face_amount`: for guarantees it overstates by up to 16.7 times.
- Never repeat a measured number from memory. Look it up in [docs/measurements.md](docs/measurements.md).

## Rules that protect the data

- Versioned tables only grow. A changed record gets a new version, one that disappears is closed, and nothing is deleted. An unchanged record issues no SQL. `work_queue` is the one table updated in place.
- Migrations are checked by a hash of the whole file, comments included. Never edit an applied one: add a file with the next number. One applied to 5433 goes into `FROZEN` in `tests/db/test_frozen_migrations.py`, and its line there never changes.
- Keep organisations only. Never unmask or re-identify a natural person ([docs/scope-and-privacy.md](docs/scope-and-privacy.md)).
- An event in the log never carries a database row, a query string, a visitor's address, unmasked typed text or a psycopg message ([docs/logging.md](docs/logging.md)).

## Code

- English everywhere, with the words of [docs/glossary.md](docs/glossary.md). Field names inside a source's response and published text stay as the source wrote them.
- `httpx` and `psycopg` are the only runtime dependencies, plus the `web` and `traces` extras. Ask before adding one. No ORM, no command-line framework, no async, no cache, no configuration system.
- A stored figure is a materialized view (`mv_`). Only a migration or `pg_restore` fills it, so a copy's figures always match its own rows.
- `tests/` mirrors `src/boe_agent/`. `support/` holds helpers, `guards/` holds rules about the repository, `bdd/` holds the behaviour an owner can read, and `fixtures/` holds captured answers.
- A `noqa` or `type: ignore` names its code and its reason.
- Comments say what the code cannot. [CODING_STANDARDS.md](CODING_STANDARDS.md) is what a reviewer applies to a diff.
- Before a merge, a reviewer who did not write the change reads the diff against that file.

Write docs, comments, commit messages and pull requests in plain sentences that lead with the point. Avoid dashes between clauses, bold for decoration and stock phrases.
