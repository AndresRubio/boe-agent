# Testing

```bash
uv sync --extra dev                     # Python 3.12, uv only
uv run pytest -n auto                   # the offline suite, one worker per core
uv run ruff check                       # defects and complexity, no style rules
uv run mypy                             # src/ and tests/
git config core.hooksPath .githooks     # ruff and mypy before each commit, once per clone
scripts/check.sh                        # ruff, mypy and the smoke layer (--force reruns)
```

## Layout

`tests/` mirrors the package (`tests/<package>/test_<module>.py`), plus folders whose subject is not one module.

| Folder | Holds |
|---|---|
| `tests/support/` | Shared helpers and command line tools: `chunks` (CI shards), `catalog`, `clock`, `connections`, `coverage_predicates`, `day_in_l0`, `demo_attacks`, `demo_database`, `dependencies`, `earlier_migrations`, `event_log`, `grants`, `grants_server`, `imports`, `l1_store`, `migration_text`, `mutate`, `network_scanner`, `period`, `pg_tools`, `retention`, `same_code`, `select_tests`, `sql_spy`, `stored_figures`, `window_plan` |
| `tests/guards/` | Checks over the whole tree: `test_ask_before_live.py`, `test_aws_model.py`, `test_check_sh.py`, `test_checks.py`, `test_deploy.py`, `test_doc_pointers.py`, `test_face_amount_not_aggregated.py`, `test_hard_stops.py`, `test_layers.py`, `test_local_ports.py`, `test_runs_insert_only.py`, `test_suppressions.py`, `test_testing_md.py` |
| `tests/bdd/` | Gherkin acceptance scenarios, with `features/` beside them |
| `tests/fixtures/` | Data captured from the real APIs, and the capture scripts |
| `tests/deploy/` | The Mac wrapper and its launchd file, the restore script and the pipeline image |

The guards hold these rules, among others: a grant's face amount is never added up, packages import only what [architecture.md](architecture.md) allows, the run tables are insert only, every `noqa` and `type: ignore` names its code and a reason, the local compose files publish ports on 127.0.0.1 only, the hook that asks before a live command knows every entry point, and this table names every support module and guard.

Every folder except `fixtures/` has an `__init__.py`, so import helpers by full path (`from tests.support...`). A path to the repository root from a test file is `Path(__file__).resolve().parents[2]`.

## Markers

| Marker | Needs | Run by default |
|---|---|---|
| `db` | Docker | yes, skipped if Docker is down |
| `network` | the live BDNS and BOE APIs | no |
| `model` | a local Ollama | no |
| `image` | Docker and a network, takes minutes | no |

A test whose fixtures reach the container gets `db` at collection. Ask for the others by name, as in `uv run pytest -m image tests/deploy/test_image.py`. `-m network` sends requests to public services, so only the owner runs it, and never with `-n`: ten workers is ten times the load on a service behind a firewall that blocks.

A `-m` on the command line replaces the default one, so the smoke layer spells every exclusion:

```bash
uv run pytest -n auto -m "not db and not network and not model and not image"
```

## What to run when

"The change" is the diff against the merge base with `main` plus the working tree.

| Rung | When | Command | Measured cost on a 10 core Mac |
|---|---|---|---|
| mirror file | after editing one module | `uv run pytest tests/<package>/test_<module>*.py` | seconds |
| mirror package | before moving to another package | `uv run pytest -n auto tests/<package>/` | tens of seconds (`tests/db/`: 50 s, 2026-10-29) |
| smoke layer | after a batch of edits | the command above | 2,589 tests, 30 to 39 s (2026-11-14) |
| reached files | before a commit | `uv run python -m tests.support.select_tests -- -n auto` | docs only: 253 tests, about 8 s (2026-11-25); `chat/guard.py`: 2,337 tests, 81 s (2026-11-24) |
| full suite | before merging to `main` or reporting work done | `uv run pytest -n auto` | 5,587 tests, 135 to 185 s (2026-11-14) |

Only the full run backs the claim that the suite passes. By hand, a change to `tests/conftest.py`, `tests/support/`, `tests/fixtures/`, `pyproject.toml`, `uv.lock`, `migrations/`, `src/boe_agent/data/` or `deploy/` skips the ladder and runs the full suite. A change to prose only needs `uv run pytest tests/guards tests/support/test_entry_points.py`.

`deploy/aws/` is a second uv project that the root suite does not collect. Run `uv --directory deploy/aws run pytest` as well. Its boot tests need Docker and a local `ubuntu:latest`, so read the summary for skips.

## Selecting tests

`select_tests [BASE] [--list]` picks whole test files from the change (`BASE` is `main` by default, untracked files count). It follows imports, module names and paths written in strings, and each `conftest.py` above a test. The doc guards always run. It runs everything when it cannot follow a path: `pyproject.toml`, `uv.lock`, `tests/fixtures/`, a file outside the areas it knows (such as `scripts/` or `docker-compose.yml`), or a `.py` file that does not parse. For a change under `deploy/aws/` it prints that suite's command.

It cannot see a path built from variables, a module name assembled at run time, or data one test reads from the database that another module wrote. The full run and CI catch those.

## Database tests

`db` tests start a real PostgreSQL through testcontainers (`postgres:16-alpine`, or `BOE_AGENT_TEST_IMAGE`) with durability off. Each test gets its own database:

| Fixture asked for | Database |
|---|---|
| `db_connection` alone | new and empty, for tests of the migrations themselves |
| `migrated_connection` | a copy of a template migrated once per session, about 65 ms against 380 ms to migrate (2026-10-16). `db_connection` is then the same connection |

Ask for `migrated_connection` as a parameter or with `@pytest.mark.usefixtures`, never through `request.getfixturevalue`: it fails rather than migrate an empty database silently. pytest-bdd steps request fixtures at run time, so the BDD fixtures apply the migrations themselves.

With `-n auto` each worker has its own container. A test must stay inside its own database, `tmp_path` and monkeypatches: no fixed port or path. The serial run is the reference.

Two traps on the Mac. Its malware scan examines every new executable on first run, so do not race a freshly written fake program against a short timeout. Do not start pytest with `&` from a script: the background job ignores Ctrl-C and the tests that send `SIGINT` hang.

## CI

CI runs on pull requests, on pushes to `main` and by hand (`gh workflow run checks --ref <branch>`). One job runs ruff and mypy, four run shards of the suite, and one runs the AWS suite. Each test falls in exactly one shard by a checksum of its id. Repeat shard 2 locally with `BOE_AGENT_TEST_SHARD=2/4 uv run pytest -n 2`.

## BDD scenarios

`tests/bdd/features/` has two groups. `rules/` covers three rules that cross modules: check the shape of an answer before its status, never count a failed request as zero, and treat a suspiciously empty result as an error. The fourth rule, that no filter is trusted until a differential test proves it, is a `network` test, `tests/sources/test_differential_filters.py`. `workflows/` holds what each command promises, from sweep to report. Tags become marks, so tag scenarios and not whole features. Live figures are reported as drift warnings, never asserted.

A scenario exists only where it is stronger than a unit test: it crosses modules, drives a command end to end or states an invariant.

## Mutation checks

A test nobody has seen fail proves nothing yet. Break the behaviour, watch it go red, restore.

```bash
uv run python -m tests.support.mutate FILE OLD NEW -- tests/x.py -q
```

Exit 0 means a test went red, 1 that none did, 2 that the run proved nothing (no test selected, collection broke, or `OLD` occurs a different number of times than expected). `--batch` runs a list of mutations and `--target` names the test that must fail. It restores the file byte for byte. It cannot see a mutation the harness itself hides.

Run it against every branch and lookaround of a new pattern or function. Mutate a changed constant back to its old value. Where an operator reads a message, mutate its words as well as its numbers.

For comment only changes, `uv run python -m tests.support.same_code BASE` checks that the code of every changed `.py` file equals `BASE`.

## Frozen migrations

`tests/db/test_frozen_migrations.py` pins the SHA-256 of every migration applied to the development database, and requires them to be the first files in apply order. It runs offline, which matters: every `db` test starts from a fresh database that would accept an edited file silently. Applying a migration to 5433 adds its line, and that line never changes. `.gitattributes` disables line ending conversion for migrations and pinned fixtures.

Rules about the current schema go in `tests/db/test_live_definitions.py`, which reads the catalog of a migrated database, so a later migration that redefines an object is checked without editing the test. A migration that changes the columns of a view with an `mv_` copy must drop and recreate the copy.

## The development database

```bash
docker compose up -d     # PostgreSQL on 127.0.0.1:5433
export BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe
```

From a git worktree, do not run `docker compose up`: compose names the project after the folder and creates a new empty database. Use `docker start boe-agent-db-1`.

Verify a writing command on a clone, never on 5433:

```bash
docker run -d --rm --name verify-clone -e POSTGRES_USER=boe -e POSTGRES_PASSWORD=boe \
  -e POSTGRES_DB=boe -p 127.0.0.1:55433:5432 postgres:16
docker exec boe-agent-db-1 pg_dump -U boe -d boe -Fc |
  docker exec -i verify-clone pg_restore -U boe -d boe --no-owner
```

The restore reports ignored errors for a leftover vector table that no migration creates. Point `BOE_AGENT_DSN` at port 55433 and remove the clone afterwards.

## Decisions

BDD scenarios run on pytest-bdd, so they are ordinary pytest tests with the same markers and containers. `behave` was rejected: it needs a second runner and a duplicate database fixture.

Selection picks whole files from the import graph. pytest-testmon was rejected for the development dependency and per clone state it needs, and asking a model which tests a diff affects was rejected because it could answer differently on the same diff.
