# The commands

Carved out of `AGENTS.md` on 2026-11-30, with every command line as it was, so that every session stops loading the
whole catalogue at startup. `AGENTS.md` keeps the tag rules and the development commands. This
page keeps every `python -m boe_agent.comandos.*` line with its tag, which commands apply
migrations, the run lock and the CI details. Look a command up here before running it.

## Tags

What `[live]`, `[writes]` and `[read-only]` allow, and the one exception (the launchd job
`es.boe-agent.tuberia`), is written once, in `AGENTS.md` under Commands.

## The `boe_agent` commands

```bash
uv run python -m boe_agent.comandos.taxonomias                                   # [live, writes] load the 8 taxonomies
uv run python -m boe_agent.comandos.ingesta_de_un_dia 2026-09-03                 # [live, writes] ingest one day into L0
uv run python -m boe_agent.comandos.barrido 2026-09-01 2026-09-12                # [live, writes] sweep a day range
uv run python -m boe_agent.comandos.barrido --completitud 2025-01-01 2025-12-31  # [read-only] which days were never attempted
uv run python -m boe_agent.comandos.proyeccion 2026-09-01 2026-09-12             # [writes] project L0 -> L1
uv run python -m boe_agent.comandos.proyeccion --reprocesar-cuarentena           # [writes] reprocess cuarentena from L0
uv run python -m boe_agent.comandos.proyeccion --aceptar-merma 2025-01-22 0 "motivo"  # [writes] a person accepts a day's shrink (its total, or 0) and that day projects
uv run python -m boe_agent.comandos.entidades                                    # [writes] recompute the entity dimension (and tipo_entidad)
uv run python -m boe_agent.comandos.convocantes                                  # [writes] recompute the payer dimension
uv run python -m boe_agent.comandos.organos                                      # [writes] recompute the BOE buyer dimension
uv run python -m boe_agent.comandos.cobertura [AAAA-MM [AAAA-MM]]                # [read-only] print v_cobertura, for a month period (none: all loaded)
uv run python -m boe_agent.comandos.retrasos                                     # [read-only] the delay per award month, then per granting body, then the grants companions
uv run python -m boe_agent.comandos.buscar "cruz roja"                           # [read-only] FTS over names, descriptions and BOE awardees
uv run python -m boe_agent.comandos.metricas [AAAA-MM [AAAA-MM]]                 # [read-only] the v_metrica_* views for a month period (none: all loaded), each with its companions (CPV and SME mark since 0039)
uv run python -m boe_agent.comandos.ficha "cruz roja"                            # [read-only] one recipient: grants and contracts, never summed (CPV and SME mark since 0039)
uv run python -m boe_agent.comandos.conciliacion 2025                            # [live, read-only] totals vs `grandesbeneficiarios`, ~15 requests
uv run python -m boe_agent.comandos.recogida_boe 2025-03-12                      # [live, writes] BOE: one day's 5A announcements into L0
uv run python -m boe_agent.comandos.recogida_boe --re-observar 2025-03-12        # [live, writes] …re-asking BOE for the ones already stored
uv run python -m boe_agent.comandos.barrido_boe 2025-01-01 2025-01-31            # [live, writes] BOE: a range of days, one ledger row each (also --re-observar)
uv run python -m boe_agent.comandos.barrido_boe --completitud 2025-01-01 2025-01-31  # [read-only] which BOE days were never attempted
uv run python -m boe_agent.comandos.proyeccion_boe 2025-03-12                    # [writes] BOE: project one day L0 -> L1
uv run python -m boe_agent.comandos.proyeccion_boe 2025-01-01 2025-01-31         # [writes] …a range, under the three quarantine guards
uv run python -m boe_agent.comandos.cola encolar bdns 2025-01-01 2025-01-31      # [writes] queue the days of a range not queued yet (O1)
uv run python -m boe_agent.comandos.cola rebarrer bdns 2025-01-01 2025-01-31     # [writes] queue them and re-arm the done ones (BDNS daily re-sweep: then procesar, proyeccion)
uv run python -m boe_agent.comandos.cola procesar bdns --maximo 31               # [live, writes] claim and sweep one day at a time, backoff on failure
uv run python -m boe_agent.comandos.cola estado bdns 2025-01-01 2025-01-31       # [read-only] the queue's state over a range
uv run python -m boe_agent.comandos.cola reabrir bdns 2025-01-03 2025-01-03      # [writes] a person reopens a dead_letter day
uv run python -m boe_agent.comandos.evaluar_ruta                                 # [read-only] P5: the award-route regex scored, held-out first (no database)
uv run python -m boe_agent.comandos.rutas                                        # [writes] P5b: classify every convocatoria's title into ruta_convocatoria
uv run python -m boe_agent.comandos.tuberia                                      # [live, writes] the scheduled run (on the Mac it goes through the image, `despliegue/LEEME.md`): backs up 5433 first, then daily window, weekly phases, projection, recompute, the runs table, and, when its gate holds, publishes `boe_demo.dump` and rebuilds the copy on 5434; applies no migration and refuses (exit 2) on a schema it does not expect
BOE_DEMO_DSN_PAGINAS=… BOE_DEMO_DSN_CHAT=… BOE_DEMO_MODELO=… uv run python -m boe_agent.comandos.web  # [read-only] the demo on 127.0.0.1:8000 (despliegue/LEEME.md)
BOE_DEMO_DSN_CHAT=… uv run python -m boe_agent.comandos.evaluar_preguntas gemma4:latest desarrollo  # [read-only] score a model on the demo questions
BOE_DEMO_DSN_CHAT=… uv run python -m boe_agent.comandos.modelfile gemma4:latest > "$TMPDIR/Modelfile" && ollama create boe-demo-gemma4:<huella> -f "$TMPDIR/Modelfile"  # [read-only] bake the prompt into a model (DW-19)
```

`cobertura` and `metricas` always read the live views. The web's `/cobertura` and `/metricas` without a
period read the figures stored by `0048` ([`04-metricas.md`](postproceso/04-metricas.md)).

`--help` (or `-h`) alone prints the usage of any command and exits 0 without connecting, asking for anything or
writing. `entidades`, `convocantes`, `organos`, `rutas` and `taxonomias` take no arguments, and one that is passed
stops them with exit 1. A day that does not exist or a range written backwards stops a command before it connects.

## Migrations and the run lock

Every command applies pending migrations first, **except `--completitud`, `conciliacion`,
`cobertura`, `retrasos`, `buscar`, `metricas`, `cola estado`, `ficha`, `evaluar_ruta`, `web`,
`evaluar_preguntas`, `modelfile` and `tuberia`**. A command that writes first takes the run lock
(`db/cerrojo.py`, one writing session per database), and another run holding it makes the
command exit 3. Read-only means *the database*: `conciliacion` still costs BDNS ~15 requests.
The database needs `BOE_AGENT_DSN`: there is no default since T1b, and a command without it
raises `DsnAusente`.

## Checks and CI

```bash
uv run python -m tests.apoyo.mismo_codigo BASE [RUTA ...]                        # comment-only check: exit 0 the code of every changed `.py` equals BASE's, docstrings aside; 1 one differs; 2 nothing to compare, no such BASE, or a RUTA that is not a `.py`
```

`ruff check` and `mypy` take their config from `pyproject.toml`, and there is no formatter. CI
(`.github/workflows/comprobaciones.yml`) runs ruff and mypy in one job, the offline suite split
across parallel jobs and the AWS suite in another, on every pull request and every push to
`main`. A branch without a pull request runs it by hand: `gh workflow run comprobaciones --ref
<branch>`. Its actions are pinned to commits with a `# vX.Y.Z` comment, and Dependabot
(`.github/dependabot.yml`) proposes new versions each week.
