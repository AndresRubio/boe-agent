# AGENTS.md

Read this, then the spec for what you are changing: `docs/superpowers/specs/` is
the source of truth (`ingestion/`, `storage/`, `postproceso/`, each with a
`README`, numbered topics and an `IMPLEMENTATION-ORDER.md`).

`boe-agent` audits Spanish public spending from two ledgers that are **never
cross-summed**: subvenciones from BDNS/SNPSAP (`infosubvenciones.es`,
unauthenticated JSON REST) and contratos from BOE section 5A (XML per
announcement).

## Current state

- What is built, which months 5433 holds, the migrations, the demo copy:
  [`estado-actual.md`](docs/superpowers/specs/estado-actual.md) (*Now*). A change that moves
  the state updates *Now* there.
- What waits, and every open owner decision: [`pendientes.md`](docs/superpowers/specs/pendientes.md),
  the one register.
- A unit's suite count goes in its own `PROGRESS.md` section, and `git log` says when a page changed.
  A line every unit would rewrite conflicts between any two parallel branches, so `estado-actual.md`,
  `pendientes.md` and the `PROGRESS.md` header hold no running date or count (§92).
- **Don't read whole**: `PROGRESS.md` (§1–§13b are the first units, then the newest section
  comes first) and `docs/superpowers/plans/` (records). Read the section you need.

## Commands

Every `boe_agent` command carries a tag. **`[live]`** sends requests to BDNS or BOE, a public
service: only the owner launches it. **`[writes]`** writes the database and first applies
pending migrations, which freezes them there for good: on 5433 that is the owner's call, and a
change is verified on a clone (`.claude/skills/verify/SKILL.md`; `.agents/skills/verify/SKILL.md`
is a symlink to it, for agents that read skills from there). **`[read-only]`** applies nothing
and writes nothing to the database.

*(Exception, 2026-11-13, unit T2b: the installed launchd job `es.boe-agent.tuberia` is the owner's standing yes
for the pipeline's `[live, writes]` run on 5433, and that run writes the demo copy on 5434 too. By hand every
rule above stands: only the owner launches `tuberia`.)*

```bash
uv sync --extra dev                                                              # Python 3.12 (.python-version), uv only, never pip
uv run pytest                                                                    # offline suite; `red` deselected by default
uv run pytest -n auto                                                            # the same suite, one worker per core (pytest-xdist); never with -m red
uv run pytest -n auto -m "not db and not red and not modelo and not imagen"      # the smoke layer: the offline tests that need no Docker
uv run pytest -m red                                                             # [live] the live-API tests
uv --directory despliegue/aws run pytest                                         # the AWS deploy suite, its own uv project (Pulumi); its boot tests need Docker and ubuntu:latest
uv run ruff check                                                                # lint: defects only (E4/E7/E9, F, W, B), no style rules
uv run mypy                                                                      # type check over src/ and tests/
git config core.hooksPath .githooks                                              # runs ruff and mypy before each commit; once per clone
scripts/check.sh                                                                 # every offline check: ruff, mypy and the smoke layer, all steps run, failed ones listed; a passed tree is remembered, `--force` reruns
uv run python -m tests.apoyo.mutar FICHERO VIEJO NUEVO -- tests/x.py -q          # mutation check: exit 0 a test went red, 1 none did, 2 it proved nothing; what to mutate: `pruebas.md`
uv run python -m tests.apoyo.seleccion [BASE] -- -n auto                         # run the test files the change since the merge-base with BASE (default main) can reach; `--lista` only prints them; `pruebas.md`
uv run python -m tests.apoyo.mismo_codigo BASE [RUTA ...]                        # comment-only check: exit 0 the code of every changed `.py` equals BASE's, docstrings aside; 1 one differs; 2 nothing to compare, no such BASE, or a RUTA that is not a `.py`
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

Every command applies pending migrations first, **except `--completitud`,
`conciliacion`, `cobertura`, `retrasos`, `buscar`, `metricas`, `cola estado`, `ficha`, `evaluar_ruta`, `web`, `evaluar_preguntas`, `modelfile` and `tuberia`**. A command that writes first takes the run lock
(`db/cerrojo.py`, one writing session per database); another run holding it makes the command
exit 3. Read-only means *the database*:
`conciliacion` still costs BDNS ~15 requests. `ruff check` and `mypy` must pass
(config in `pyproject.toml`); there is no formatter, and a `noqa` or `type: ignore`
names its code and says why, as `# noqa: B023 -- why` or `# type: ignore[arg-type]  # why`
(mypy rejects other text after the bracket; `tests/guardas/test_supresiones.py` checks both). CI (`.github/workflows/comprobaciones.yml`) runs ruff and mypy in one
job, the offline suite split across parallel jobs and the AWS suite in another, on every pull
request and every push to `main`. A branch without a pull request runs it by hand:
`gh workflow run comprobaciones --ref <branch>`. Its actions are pinned to commits with a
`# vX.Y.Z` comment, and Dependabot (`.github/dependabot.yml`) proposes new versions each week.

While developing, run the tests the change implies: the changed module's mirror file
(`tests/<paquete>/test_<modulo>*.py`), its package before moving on, the smoke layer
above after a batch of edits, the test files the change can reach
(`uv run python -m tests.apoyo.seleccion -- -n auto`) before a commit, and the full offline suite (`uv run pytest -n auto`, about
2 minutes) once at the finish line, before merging to `main` or reporting a unit done.
Only that full run backs a claim that the suite passes. The rules, including which
changes skip the ladder and run the full suite directly, are in
[`pruebas.md`](docs/superpowers/specs/pruebas.md).

Before a merge to `main` or a unit's report, a fresh agent reviews the diff against
[`CODING_STANDARDS.md`](CODING_STANDARDS.md) and the spec it implements, once the unit's
`PROGRESS.md` section and state-page edits are in the diff, and the author fixes what it finds.

Loading or re-sweeping months: follow [`carga-de-meses.md`](docs/superpowers/specs/carga-de-meses.md), the runbook from backup to demo copy.

## Architecture

```
dominio/         errores · canonico · mascara · nif · calendario: one definition each, stdlib only
red/             http: Cliente, fetch + validate · sonda: a TCP connect that says whether a port listens. Knows no source.
fuentes/         source-specific knowledge: URLs, endpoints, response shapes (bdns · boe)
parseo/          pure parsers: a record in, objects out, nothing opened
db/              conexion · migraciones · cerrojo · escritura · taxonomias ·
                 paginas_redactadas · documentos_integros · conteos ·
                 observaciones_boe · concesiones_versionadas · entidades · contratos · corridas · volcados ·
                 mermas
pregunta/        the demo's text-to-SQL: allowlists, pre-check, execution, Ollama client; imports only db/ and dominio/
web/             the demo's FastAPI app; only comandos/web.py imports it
comandos/        the `python -m` entry points, one per unit. Nothing below them imports them; `web/` uses their readers and line-builders.
migraciones/     NNNN_*.sql, applied in filename order, checksum-verified
```

**Every module lives in the package of its layer.** The package a file sits
in is the first thing that says what it may import:

- `red/` must not learn about BDNS or BOE.
- `fuentes/` must not do HTTP handling, retries or status branching.
- **Nothing under `dominio/` may acquire a dependency.** Its modules are the leaves
  of the import graph, each the only definition of its concept.
- `web/` imports `db/`, `dominio/`, `pregunta/` and the readers and line-builders of
  `comandos/`, and only its entry point imports it.
- `pregunta/traductor.py` speaks HTTP to a local Ollama with plain `httpx`, outside `red/`:
  `red.Cliente` exists for the public administration APIs, not for localhost.
- **Nothing below `comandos/` imports it.** No module in `dominio/`, `red/`,
  `fuentes/` or `db/` ever does (comment in `src/boe_agent/db/__init__.py`
  ~line 17). A command may import a sibling command's pure helper, and each import
  site names it: for example `comandos/barrido_boe.py` imports `comandos/recogida_boe`
  (comment ~line 33), and `comandos/cola.py` and `comandos/ficha.py` import
  `comandos/cobertura`.

**Twenty-three entry points**, checkable: `grep -rn 'if __name__ == "__main__"' src/` must
return one hit per module under `comandos/` and none anywhere else
(`tests/apoyo/test_puntos_de_entrada.py` holds the count to this line). The list with
each one's role, the full reasoning and the migration contract:
[`arquitectura.md`](docs/superpowers/specs/arquitectura.md).

## The thing that shapes everything

**BDNS has six known ways of not giving a clean answer; most arrive as HTTP 200.**

1. A WAF block arrives as a latin-1 HTML page titled *"Página Rechazada"*, status 200.
2. An unrecognised query parameter is silently dropped and the full unfiltered table comes back, status 200.
3. Error bodies are latin-1 where success bodies are UTF-8.
4. `204 No Content` with an empty body is a success status, so `raise_for_status()` never fires.
5. **An impossible date does not error**: month 13, day 32 roll forward silently to a valid date.
6. **An expensive query answers 200 with valid JSON saying the database is down** (`ERR_MANTENIMIENTO_BBDD`), after ~60 s.

Full characterisation: [`02-api-bdns.md`](docs/superpowers/specs/ingestion/02-api-bdns.md)
and [`06-validation.md`](docs/superpowers/specs/ingestion/06-validation.md). Four
rules follow, and most of the code enforces them:

- **Validate content shape before status code.** A body starting `<html` is a block whatever the status says.
- **Nothing is a filter until a differential test proves it.** A bogus value must return 0, a valid one strictly fewer than unfiltered.
- **A failed count is never folded into a sum.** An unanswered request aborts the aggregate, never counts as zero.
- **A suspiciously empty result is an error state, not data.** An empty batch is refused, never applied, except for a BDNS day whose shrink the source confirmed or a person accepted (B6: `ingestion/06-validation.md`).

## Storage rules

**Append-only.** Versioned tables carry `content_hash`, `valid_from`,
`valid_to`, `ingested_at`, `source_url`, `parser_version`; current state is
`WHERE valid_to IS NULL`. A record that disappears gets a tombstone, **nothing
is ever `DELETE`d**, and an unchanged record must issue *zero* SQL.
*(Exception, 2026-09-23, unit O1: `cola_de_trabajo` is `UPDATE`d in place, because a row there
is a lock and a counter, not a record of what a source published. It is never `DELETE`d either,
and `dead_letter` rows stay until a person reopens them.)*

**Migrations are checksummed** over the whole file, comments included.
Editing an already-applied one raises `MigracionAlterada`; add a new numbered
file instead. That error fires only against a database that applied the file,
so the frozen ones are also pinned offline, by sha256, in
`tests/db/test_migraciones_congeladas.py`. When a migration is applied to 5433,
its line goes into `CONGELADAS` in the same change that deletes its text checks:
text checks on a migration's SQL live only while it is unfrozen. The hash is
`migraciones._checksum`, the function `aplicar` stores, and a line of `CONGELADAS`
never changes once written: a test that only passes after editing one is a frozen
migration being edited. A new migration takes a number above the last frozen one.
Rules about the current schema are checked against what a migrated database
holds (its catalog, in `tests/db/test_definiciones_vigentes.py`), never against
one numbered file. Bindings
between a migration's literals and living Python constants are not text checks in
this sense and stay (`docs/superpowers/specs/pruebas.md` lists them).

**L0 is two sibling stores, one per source, `concesiones_versionadas` is L1.**
`paginas_redactadas` is BDNS's L0 (redacted: the individual filter runs
before it); `documentos_integros` is BOE's L0 (verbatim: no filter runs at
the edge, since publication is a statutory duty). The tables kept their old names
(`l0_paginas`, `l0_documentos`, `concesion`, `cuarentena`) because renaming a
table takes a new migration; editing a frozen one would break its checksum.

## Conventions

- Reviewing a diff means applying [`CODING_STANDARDS.md`](CODING_STANDARDS.md).
- **Domain names are Spanish and never translated** (`finalidad`, `importe`,
  `concesion`, `entidad`, `nif`…). English is for lineage columns and envelope/
  request fields that keep the source's own names (`page_size`,
  `total_elements`).
- **Organisations only, with two bounded exceptions**, and only one is
  measured: BDNS's foreign-natural-person residue is 29 of 29,413
  organisations (0.099%) on the measured branch; BOE's sole-trader exception
  is bounded by statute and cannot be measured. Never unmask, never
  re-identify. Figures: [`05-scope-rules.md`](docs/superpowers/specs/ingestion/05-scope-rules.md)
  and [`hechos-medidos.md`](docs/superpowers/specs/hechos-medidos.md).
- **`ayuda_equivalente` is authoritative for money, not `importe`**: for
  GARANTÍA instruments `importe` overstates by up to 16.7×.
- Runtime dependencies are `httpx` and `psycopg[binary]`, plus the `web` extra
  (`fastapi`, `uvicorn`, `jinja2`, `markupsafe`) used only by the demo and the `trazas` extra
  (OpenTelemetry and the OpenInference names) that only `comandos/trazas.py` uses, under
  `BOE_TRAZAS_ENDPOINT`, in development and evaluation; ask before adding
  one. YAGNI is enforced in review: no ORM, no CLI framework, no async (FastAPI
  endpoints are plain `def`), no caching layer, no config system.
- `tests/` is a package mirroring `src/boe_agent/`, plus `tests/apoyo/`
  (shared helpers), `tests/bdd/` (Gherkin gates), `tests/guardas/`,
  `tests/fixtures/` and `tests/despliegue/` (the image and the Mac wrapper). Tests marked `db` need Docker (testcontainers); the dev
  database is on port **5433** and `BOE_AGENT_DSN` is required (no default since T1b; a command without it raises `DsnAusente`):
  [`pruebas.md`](docs/superpowers/specs/pruebas.md).
- **Never reuse a measured number from memory.** Look it up in
  [`hechos-medidos.md`](docs/superpowers/specs/hechos-medidos.md).
- The event log is JSON lines on stderr, one per event
  ([`2026-10-20-registro-design.md`](docs/superpowers/specs/2026-10-20-registro-design.md) has the
  catalogue). A module emits `logging.getLogger(__name__).info("evento", extra={"campos": {...}})`
  and imports nothing for it; only an entry point's `__main__` block configures it, through
  `comandos/registro.py`, and a command module names its logger literally (`"boe_agent.comandos.X"`:
  under `python -m` its `__name__` is `__main__`). A command's stdout does not change, except the
  web's: its per-question line moved to the log as `chat.pregunta`. An event never carries a
  database row, a query string, a visitor's address, unmasked typed text or a psycopg message.
- Plans in `docs/superpowers/plans/` are records: a rename does not reach
  them, so a plan's paths are the ones that existed when it was written.
- **`.superpowers/` is ignored by git**: the plugin's per-unit working notes. What tracked
  files cite there (`PLAN.md` §O1, `_medido.md` §4.3, review ids such as I-6 or m-14) is
  copied in [`docs/superpowers/notas-citadas/`](docs/superpowers/notas-citadas/README.md),
  where `.superpowers/sdd/X` resolves at `notas-citadas/X`. Cite tracked files only; a
  decision or a measurement that matters goes into a tracked doc.
- **Prose follows the humanizer rules** ([blader/humanizer](https://github.com/blader/humanizer)),
  whichever agent writes it: docs, specs, `PROGRESS.md` sections, commit messages, PR bodies,
  and the comments and docstrings in the code (what a comment may hold:
  [`CODING_STANDARDS.md`](CODING_STANDARDS.md)), in Spanish as in English. Lead with the point, in plain sentences that name who acts. Join
  clauses with a period, comma, colon or parentheses instead of a dash, and leave out contrasts
  against a claim nobody made, one-line closers, stock AI words and decorative bold. A rewrite
  changes prose only: every number, date, migration number, hash, code span, path, link and
  quotation stays as it is, and so do en-dash ranges such as `enero–febrero`.
