---
name: verify
description: How to verify a boe-agent change at its real surfaces (the `python -m` commands and the web demo) without touching 5433's data or hitting BDNS/BOE live.
---

# Verifying boe-agent

Surfaces: the `python -m boe_agent.comandos.*` commands and the demo web app.

**Never run these. They send requests to BDNS or BOE, and only the owner launches them:**
`taxonomias`, `ingesta_de_un_dia`, `barrido`, `barrido_boe`, `recogida_boe`, `conciliacion`
and `cola procesar`. The `--completitud` mode of `barrido` and `barrido_boe` is the exception:
it reads the database and sends nothing. `AGENTS.md`'s Commands block tags every command
`live`, `writes` or `read-only`.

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
Point `BOE_AGENT_DSN` at `127.0.0.1:55433`. Useful ranges: `proyeccion 2025-01-15 2025-01-17`,
`proyeccion_boe 2025-01-01 2025-01-07` (exit 0 since 2026-10-16, B11: its 4 holiday/Sunday windows are `vacias_por_la_fuente`, not failures).

For a refactor, the strongest evidence is old against new: `git worktree add --detach <scratch>/antes <base>`,
`uv sync --extra dev` there, then run the same command list against the clone with each tree and `diff` the
outputs. Tracebacks differ only in paths and caret lines (the venvs' Python versions differ).
Clean up afterwards: `docker rm -f verify-clone`, `git worktree remove --force <scratch>/antes`.

## Web demo

`preview_start {name: "demo-web"}` (5434 + Ollama `boe-demo-gemma4:27f0f04ff1fd` since C9, 2026-10-18, after §62's `6e4150687978`; until the owner rebuilds 5434 after O-7, the merged code refuses today's 5434 and the old model `boe-demo-gemma4:3ef39f777eb8`). `.claude/launch.json`
is local and not in git; on a fresh machine create a `demo-web` entry that runs `AGENTS.md`'s
`comandos.web` line with the two DSNs of `despliegue/LEEME.md` (*Conexiones*) and
`BOE_DEMO_MODELO=boe-demo-gemma4:27f0f04ff1fd`, through `uv run --extra web`, on port 8000.
The first start sometimes never binds port 8000 and logs nothing: stop it and start it again.
Pages: `/`, `/metricas` (8 tables), `/cobertura`, `/retrasos`, `/buscar?q=`, `/ficha?q=` (2 tables),
`/preguntar?q=` (chat, a few seconds per question). Drive the chat through the form at least once.
