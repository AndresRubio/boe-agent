---
name: verify
description: How to verify a boe-agent change where it really runs (the `python -m` commands, the web demo, and the AWS files under `deploy/aws/`) without touching the data on port 5433 or sending requests to BDNS or BOE.
---

# Verifying boe-agent

Never run a command tagged live in `docs/commands.md`. It sends requests to BDNS or BOE, and only the owner launches it: `taxonomies`, `ingest_day`, `sweep`, `sweep_boe`, `fetch_boe`, `reconcile`, `pipeline` and `queue process`. `sweep --completeness` and `sweep_boe --completeness` are safe: they only read the database.

## Databases

`docker ps --format '{{.Names}} {{.Ports}}'` lists `boe-agent-db-1` on 5433 and `boe-demo-db-1` on 5434, the demo's copy. If you need one and it is stopped, start the existing container by name, and stop it when you finish. Never run `docker compose up` from a worktree: it names the project after the folder and creates an empty database. If the container does not exist, say which check could not run.

## Read-only commands, on 5433

```bash
export BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe PYTHONDONTWRITEBYTECODE=1
uv run python -m boe_agent.commands.coverage
uv run python -m boe_agent.commands.dossier cruz roja
```

If the permission policy refuses the connection, give the owner the command.

## Writing commands, on a clone

Every writing command first applies pending migrations, which freezes them. Clone the database and point `BOE_AGENT_DSN` at 55433:

```bash
docker run -d --rm --name verify-clone -e POSTGRES_USER=boe -e POSTGRES_PASSWORD=boe -e POSTGRES_DB=boe -p 127.0.0.1:55433:5432 postgres:16
```

```bash
docker exec boe-agent-db-1 pg_dump -U boe -d boe -Fc | docker exec -i verify-clone pg_restore -U boe -d boe --no-owner
```

The restore reports ignored errors about a `chunk` table and the `vector` extension, which no migration uses. Useful ranges: `project 2025-01-15 2025-01-17` and `project_boe 2025-01-01 2025-01-07`. Remove the clone with `docker rm -f verify-clone`.

For a refactor, compare old with new: check out the base in a second worktree, run the same commands against the clone from both trees and `diff` the output.

## Web demo

`preview_start` reads `.claude/launch.json` of the checkout the session works in, which is local and not in git. In a worktree, create it with this entry under `configurations`, start `demo-web-worktree`, and delete it when you finish:

```json
{
  "name": "demo-web-worktree",
  "runtimeExecutable": "env",
  "runtimeArgs": [
    "BOE_DEMO_PAGES_DSN=postgresql://boe_demo_pages:boe_demo_pages@localhost:5434/boe",
    "BOE_DEMO_CHAT_DSN=postgresql://boe_demo_chat:boe_demo_chat@localhost:5434/boe",
    "BOE_DEMO_MODEL=boe-demo-gemma4:<fingerprint>",
    "PYTHONDONTWRITEBYTECODE=1",
    "uv", "run", "--directory", "<absolute path of the worktree>", "--extra", "web",
    "python", "-m", "boe_agent.commands.web"
  ],
  "port": 8000
}
```

`<fingerprint>` is `instructions.FINGERPRINT` as the copy on 5434 gives it. With another one the web exits with 2. The server listens some seconds after the tool says it started. If it never listens and logs nothing, macOS may be waiting for someone to allow the app into the Desktop folder: run the same command from the shell instead. Before reading a page, check that `ps -o command= -p $(lsof -ti tcp:8000 -sTCP:LISTEN)` shows the worktree's `.venv`.

Pages: `/`, `/metrics`, `/coverage`, `/delays`, `/search?q=`, `/dossier?q=`, `/ask?q=`. Ask through the form and read the result in the `chat.question` log line. A line with `"sql": null` proves nothing about SQL, so ask at least one plain data question.

For a check that depends on a cold cache or a slow disk, use the throttled copy in [slow-copy.md](slow-copy.md).

## After loading months and rebuilding the copy

Every chat answer reads the coverage view, and that read grows with each month. Time it for each ledger as the chat role and compare it with the pages role's 30 s limit in `deploy/demo_roles.sql`:

```bash
docker exec -i -e PGPASSWORD=boe_demo_chat boe-demo-db-1 psql -U boe_demo_chat -d boe -h localhost <<'SQL'
\timing on
SET statement_timeout = '120s';
SET jit = off;
SELECT ledger, figure, numerator, denominator, population FROM v_coverage WHERE day_window IS NULL AND ledger = 'grants' ORDER BY ledger, figure;
SELECT ledger, figure, numerator, denominator, population FROM v_coverage WHERE day_window IS NULL AND ledger = 'contracts' ORDER BY ledger, figure;
SQL
```

The code also turns JIT off. Time this exact query: inside `count(*)` the planner drops the work.

## Does a test guard it?

Run `tests/support/mutate.py` against each branch of a new regex or function. A mutation that survives needs a test, or the code is dead.

```bash
uv run python -m tests.support.mutate FILE OLD NEW -- tests/x.py -q
```

`--batch FILE` runs a list of mutations and `--target` names the test that must fail. `docs/testing.md` explains the exit codes.

## AWS files

They run nowhere on this machine, and every `aws` or `pulumi` command is the owner's. Verify them with their own suite, whose summary must list no skipped test: `uv --directory deploy/aws run pytest`. Its boot tests need Docker and a local `ubuntu:latest`.
