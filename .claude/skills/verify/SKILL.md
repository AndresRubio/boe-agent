---
name: verify
description: How to verify a boe-agent change at its real surfaces (the `python -m` commands, the web demo, and the AWS deploy files under `despliegue/aws/`) without touching 5433's data or hitting BDNS/BOE live.
---

# Verifying boe-agent

Surfaces: the `python -m boe_agent.comandos.*` commands, the demo web app, and for the AWS deploy
files their own suite (*AWS deploy files*, below).

**Never run these. They send requests to BDNS or BOE, and only the owner launches them:**
`taxonomias`, `ingesta_de_un_dia`, `barrido`, `barrido_boe`, `recogida_boe`, `conciliacion`,
`tuberia` and `cola procesar`. The `--completitud` mode of `barrido` and `barrido_boe` is the exception:
it reads the database and sends nothing. `docs/superpowers/specs/comandos.md` tags every command
`live`, `writes` or `read-only`.

## Before you start: the databases are up

`docker ps --format '{{.Names}} {{.Ports}}'` must list `boe-agent-db-1` on 5433 and, for the
demo, `boe-demo-db-1` on 5434. If one is missing, start the existing container by name, and stop
it again when you are done if you started it:

```bash
docker start boe-agent-db-1    # 5433
docker start boe-demo-db-1     # 5434, the demo's copy
```

Starting a stopped container changes no data. Avoid `docker compose up` from a worktree: the root
`docker-compose.yml` has no `name:`, so compose names the project after the folder and creates a
new, empty database. If the container does not exist, say which check could not run; a run
against a database that is down fails the same way on every tree and proves nothing.

## From a worktree

Every unit is built in a worktree, but `preview_start` reads the main checkout's
`.claude/launch.json` and its `uv run` starts the main checkout's `.venv`, whatever entry you
name, so the preview serves `main`'s code. Copy that file to the scratchpad (it is local and
not in git), add this entry to its `configurations`, start it with
`preview_start {name: "demo-web-worktree"}`, and put the copy back when you are done:

```json
{
  "name": "demo-web-worktree",
  "runtimeExecutable": "env",
  "runtimeArgs": [
    "BOE_DEMO_DSN_PAGINAS=postgresql://boe_demo_paginas:boe_demo_paginas@localhost:5434/boe",
    "BOE_DEMO_DSN_CHAT=postgresql://boe_demo_chat:boe_demo_chat@localhost:5434/boe",
    "BOE_DEMO_MODELO=boe-demo-gemma4:<huella>",
    "PYTHONDONTWRITEBYTECODE=1",
    "uv", "run", "--directory", "<absolute path of the worktree>", "--extra", "web",
    "python", "-m", "boe_agent.comandos.web"
  ],
  "port": 8000
}
```

`<huella>` is the fingerprint of the prompt that the copy on 5434 gives: `27f0f04ff1fd` until O-24
(`docs/superpowers/specs/pendientes.md`) is done, and then `instrucciones.HUELLA`. With the wrong one the web
exits with 2.

Only one entry can hold port 8000: stop `demo-web` first if it runs. `preview_start` reports
"Server started on port 8000" before the server listens, and also for a run that dies without
answering. Wait with this loop (`run_in_background`); it is done when it prints `listo`, and
`murio` or `espera_agotada` send you to `preview_logs`:

```bash
for i in $(seq 1 150); do lsof -ti tcp:8000 -sTCP:LISTEN >/dev/null && { echo listo; exit 0; }; pgrep -f comandos.web >/dev/null || { echo murio; exit 1; }; sleep 1; done; echo espera_agotada
```

Then confirm the right code is running before you read any page:
`ps -o command= -p $(lsof -ti tcp:8000 -sTCP:LISTEN)` must show `<worktree>/.venv/bin/python3 -m boe_agent.comandos.web`. Commands need
no trick: `uv run` inside the worktree uses its own `.venv` (3.12, pinned by `.python-version`). A new
worktree's `.venv` holds only the base dependencies, so run `uv sync --extra dev` there before `pytest`, ruff or mypy.

## Does a test guard it? A mutation check

Before recording a unit, run `mutar` against every lookaround, alternative and branch of each
new regex or function. A survivor gets a test, or goes as dead code. A test written in the same
pass as its code was never seen red, and hand-picked mutations miss: on 2026-11-03, 29 were
caught and two picked later survived (an IBAN pattern's left border, and a `.upper()` that did nothing).

Use `tests/apoyo/mutar.py` (its line is in `AGENTS.md`'s Commands block) and keep its verdict, its
last line, as it prints it. For many mutations, one run takes a batch:
`uv run python -m tests.apoyo.mutar --lote FICHERO -- <pytest args>`. FICHERO is one Python
literal, a list of dicts with keys `fichero`, `viejo`, `nuevo` and optionally `objetivo` and
`ocurrencia` (raw strings and triple quotes work, so regexes need no escaping). It prints only
what was not caught, then a summary line, and exits 0 when all were caught, 1 if any survived,
2 if any proved nothing. A single mutation changes one occurrence of a string, runs the pytest arguments you give it and puts
the file back byte for byte with its mtime. It answers `no_prueba_nada` (exit 2) when the filter
selected no test, when `--objetivo` names a test that did not run or was skipped, when the
mutation broke collection, or when the string occurs a different number of times than asked.
Pass `--objetivo` with the test you mean to prove. One trap it cannot see: a mutation the test
harness itself hides, such as lowering an event to DEBUG while `tests/apoyo/registro.py`
captures DEBUG. Mutate something the assertion reads.

## AWS deploy files

`despliegue/aws/` (Pulumi, the boot script, `demo.sh`) and the compose files run nowhere on this
machine: deploying them, and every `aws` or `pulumi` command, is the owner's. Their surface is the
AWS suite, `uv --directory despliegue/aws run pytest`, and its summary lists no skipped test (the
boot tests skip without Docker or a local `ubuntu:latest`). `mutar` mutates a file there through
that project's own environment, with pytest paths relative to it:
`uv run python -m tests.apoyo.mutar despliegue/aws/demo.sh VIEJO NUEVO -- tests/test_scripts.py -q`.

A check that depends on a cold cache or a slow disk, such as the web's boot or a page near the pages
role's 30 s on a `db.t4g.micro`, runs on a throttled copy of the demo database:
[`.claude/skills/verify/copia-lenta.md`](copia-lenta.md).

## Read-only commands, straight on 5433

```bash
export BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe PYTHONDONTWRITEBYTECODE=1
uv run python -m boe_agent.comandos.cola estado bdns 2025-01-01 2025-01-31
uv run python -m boe_agent.comandos.{cobertura,metricas,retrasos}   # one at a time
uv run python -m boe_agent.comandos.ficha cruz roja
```

If the session's permission policy refuses the connection, hand the owner the command instead
of working around it.

## Writing commands: on a clone

`proyeccion`, `proyeccion_boe`, `entidades`, `convocantes`, `organos`, `rutas`, and `cola
encolar|reabrir|rebarrer` make no network request but write, and every writing command
applies pending migrations, which freezes them on 5433. Clone it (~12 s, 190 MB):

```bash
docker run -d --rm --name verify-clone -e POSTGRES_USER=boe -e POSTGRES_PASSWORD=boe -e POSTGRES_DB=boe -p 127.0.0.1:55433:5432 postgres:16
docker exec boe-agent-db-1 pg_dump -U boe -d boe -Fc | docker exec -i verify-clone pg_restore -U boe -d boe --no-owner
```

The restore reports 6 ignored errors: a pgvector `chunk` table that is not part of the migrations. They are harmless.
Restoring `despliegue/datos/boe_demo.dump` instead reports 2 (the `vector` extension; `chunk` is excluded from that dump).
A `VACUUM ANALYZE` on the fresh clone can fail with `could not resize shared memory segment … No space left on device`:
the container's `/dev/shm` is 64 MB and parallel maintenance wants more. Run `SET max_parallel_maintenance_workers = 0`
first (same psql session), or skip the VACUUM when you don't need index-only scans or the visibility map.
Point `BOE_AGENT_DSN` at `127.0.0.1:55433`. Useful ranges: `proyeccion 2025-01-15 2025-01-17`,
`proyeccion_boe 2025-01-01 2025-01-07` (exit 0 since 2026-10-16, B11: its 4 holiday/Sunday windows are `vacias_por_la_fuente`, not failures).

For a refactor, the strongest evidence is old against new: `git worktree add --detach <scratch>/antes <base>`,
`uv sync --extra dev` there, then run the same command list against the clone with each tree and `diff` the
outputs. Tracebacks differ only in paths (and in caret lines, if the base predates `.python-version` and its venv got another Python).
Clean up afterwards: `docker rm -f verify-clone`, `git worktree remove --force <scratch>/antes`.

## Web demo

`preview_start {name: "demo-web"}` (5434 + Ollama `boe-demo-gemma4:<huella>`, the one of *From a worktree*; when 5434 was last rebuilt is in `docs/superpowers/specs/estado-actual.md`). `.claude/launch.json`
is local and not in git; on a fresh machine create a `demo-web` entry that runs `comandos.md`'s
`comandos.web` line with the two DSNs of `despliegue/LEEME.md` (*Conexiones*) and
`BOE_DEMO_MODELO=boe-demo-gemma4:<huella>`, through `uv run --extra web`, on port 8000.
Pages: `/`, `/metricas` (8 tables), `/cobertura`, `/retrasos`, `/buscar?q=`, `/ficha?q=` (2 tables),
`/preguntar?q=` (chat, a few seconds per question).

Drive the chat through the form, and read each result in its `chat.pregunta` log line
(`preview_logs` with a search for `chat.pregunta`, repeated until the line appears). A line with
`"sql": null` proves nothing about the `sql` field: on 2026-11-03 gemma4 answered `sin_sql` twice
to a data question padded with contact details. So after the last code change, ask one plain data
question and confirm a line with real SQL. The report names the inputs tried and says whether `sql`
was null. Write "every" only when the list of inputs is the whole set.

## After months are loaded into 5433 and 5434 is rebuilt

The coverage read that goes with every chat answer (`ejecucion.CONSULTA_COBERTURA`) grows with each month
loaded (since `0040` it reads each source once, PROGRESS §79). Time it for each ledger as the chat role, with that role's
10 s limit lifted for the session, and compare it with `ejecucion.LIMITE_COBERTURA` (30 s) and the pages
role's 30 s `statement_timeout` (`despliegue/roles_demo.sql`):

```bash
docker exec -i -e PGPASSWORD=boe_demo_chat boe-demo-db-1 psql -U boe_demo_chat -d boe -h localhost <<'SQL'
\timing on
SET statement_timeout = '120s';
SET jit = off;
SELECT libro, figura, numerador, denominador, poblacion FROM v_cobertura WHERE ventana IS NULL AND libro = ANY('{concesiones}') ORDER BY libro, figura;
SELECT libro, figura, numerador, denominador, poblacion FROM v_cobertura WHERE ventana IS NULL AND libro = ANY('{contratos}') ORDER BY libro, figura;
SQL
```

`SET jit = off` is what `db/conexion.conectar` does for the code (§79): psql alone keeps JIT on and adds 4–5 s.
Time the exact query: wrapped in `count(*)` the planner drops the figures' subqueries and the time means
nothing. On January–June with `0036`, `concesiones` took 10.3 s and `contratos` about a second or less
(PROGRESS §76); on the whole of 2025 with `0040` and JIT off, 3.2–3.7 s on a clone (§79). Timings move with load. A time near 30 s means the chat will show the coverage-timeout notice and the pages are
close to their own limit. Then ask the chat one question per ledger through the form (a grants count, a
contracts count) and check that each card shows rows and its quality lines, not that notice.
