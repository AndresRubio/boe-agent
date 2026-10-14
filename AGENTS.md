# AGENTS.md

Read this, then the spec for what you are changing: `docs/superpowers/specs/` is
the source of truth (`ingestion/`, `storage/`, `postproceso/`, each with a
`README`, numbered topics and an `IMPLEMENTATION-ORDER.md`).

`boe-agent` audits Spanish public spending from two ledgers that are **never
cross-summed**: **subvenciones** from BDNS/SNPSAP (`infosubvenciones.es`,
unauthenticated JSON REST) and **contratos** from BOE section 5A (XML per
announcement). Current state: phase 1, ingestion units 2-5 and the BOE units
7-9 are built; unit 6 (the 2025 backfill) is in progress and **no year has
been backfilled**; the dev database on 5433 holds `0001`-`0015`, frozen on
2026-09-22 by the first real run (one BOE day, 2025-01-15); `0016` (P1, `tipo_entidad`) was applied and frozen there on 2026-09-23; `0017` (P2), `0018` (P3), `0019` (P7) and `0020` (the buyerless-contract companion) were applied and frozen there on 2026-09-23, and `0021` (O1, the work queue) the same day, and `0022` (the withdrawn-record companions, D6-3), and `0023` (S8b, `descartes de L0` counts each page once), `0024` (P3b, `buscar_adjudicatarios`) and `0025` (P7b, awardee NIF in two metric views) were applied and frozen there on 2026-09-24 at the owner's request, then `0026` (S6b, the award procedure on `contrato` and `v_metrica_procedimiento`) and `0027` (P5b, `ruta_convocatoria` and the award-route bracket `v_metrica_ruta`) on 2026-09-25, `0028` (S9b, 0,00-euro awards) on 2026-09-30, `0029` (S9c, every winner of a shared lot) on 2026-10-01, and `0030` (S9e) and `0031` (S9f) on 2026-10-02, so **0001–0031 are frozen**, and pinned offline by sha256 in `tests/db/test_migraciones_congeladas.py`; the next migration is `0032`; P4's labelled set shipped with 0 of 200 labels and was labelled 200/200 on 2026-09-24 by Claude at the owner's delegation (a written guide, a blind second reading agreeing 199/200; not a person's labels, `PROGRESS.md` §34). What exists and what the backfill costs:
[`estado-actual.md`](docs/superpowers/specs/estado-actual.md).

## Commands

```bash
uv sync --extra dev                                                              # Python 3.12, uv only -- never pip
uv run pytest                                                                    # offline suite; `red` deselected by default
uv run pytest -m red                                                             # live API -- hits a public government service
uv run ruff check                                                                # lint: defects only (E4/E7/E9, F, W, B), no style rules
uv run mypy                                                                      # type check over src/ and tests/
uv run python -m boe_agent.comandos.taxonomias                                   # load the 8 taxonomies
uv run python -m boe_agent.comandos.ingesta_de_un_dia 2026-09-03                 # ingest one day into L0
uv run python -m boe_agent.comandos.barrido 2026-09-01 2026-09-12                # sweep a day range
uv run python -m boe_agent.comandos.barrido --completitud 2025-01-01 2025-12-31  # which days were never attempted
uv run python -m boe_agent.comandos.proyeccion 2026-09-01 2026-09-12             # project L0 -> L1
uv run python -m boe_agent.comandos.proyeccion --reprocesar-cuarentena           # reprocess cuarentena from L0
uv run python -m boe_agent.comandos.entidades                                    # recompute the entity dimension (writes tipo_entidad since P1)
uv run python -m boe_agent.comandos.convocantes                                  # recompute the payer dimension
uv run python -m boe_agent.comandos.organos                                      # recompute the BOE buyer dimension
uv run python -m boe_agent.comandos.cobertura                                     # print v_cobertura, read-only
uv run python -m boe_agent.comandos.retrasos  # print v_retraso_publicacion per award month, read-only
uv run python -m boe_agent.comandos.buscar "cruz roja"  # FTS over names, descriptions and BOE awardees, read-only
uv run python -m boe_agent.comandos.metricas  # print the v_metrica_* views, each followed by its companions, read-only
uv run python -m boe_agent.comandos.ficha "cruz roja"  # one recipient: grants and contracts, never summed, read-only
uv run python -m boe_agent.comandos.conciliacion 2025                            # totals vs `grandesbeneficiarios`
uv run python -m boe_agent.comandos.recogida_boe 2025-03-12                      # BOE: one day's 5A announcements into L0
uv run python -m boe_agent.comandos.recogida_boe --re-observar 2025-03-12        # …re-asking BOE for the ones already stored
uv run python -m boe_agent.comandos.barrido_boe 2025-01-01 2025-01-31            # BOE: a range of days, one ledger row each
uv run python -m boe_agent.comandos.barrido_boe --completitud 2025-01-01 2025-01-31  # which BOE days were never attempted
uv run python -m boe_agent.comandos.proyeccion_boe 2025-03-12                    # BOE: project one day L0 -> L1
uv run python -m boe_agent.comandos.proyeccion_boe 2025-01-01 2025-01-31         # …a range, under the three quarantine guards
uv run python -m boe_agent.comandos.cola encolar bdns 2025-01-01 2025-01-31     # queue a range of days (O1)
uv run python -m boe_agent.comandos.cola procesar bdns --maximo 31             # claim and sweep one day at a time, backoff on failure
uv run python -m boe_agent.comandos.cola estado bdns 2025-01-01 2025-01-31      # the queue's state over a range, read-only
uv run python -m boe_agent.comandos.cola reabrir bdns 2025-01-03 2025-01-03     # a person reopens a dead_letter day
uv run python -m boe_agent.comandos.evaluar_ruta   # P5: the award-route regex scored, held-out first (no database)
uv run python -m boe_agent.comandos.rutas          # P5b: classify every convocatoria's title into ruta_convocatoria (writes; no request)
BOE_DEMO_DSN_PAGINAS=… BOE_DEMO_DSN_CHAT=… BOE_DEMO_MODELO=… uv run python -m boe_agent.comandos.web  # the demo on 127.0.0.1:8000, read-only (despliegue/LEEME.md)
BOE_DEMO_DSN_CHAT=… uv run python -m boe_agent.comandos.evaluar_preguntas gemma4:latest desarrollo  # score a model on the demo questions, read-only
BOE_DEMO_DSN_CHAT=… uv run python -m boe_agent.comandos.modelfile gemma4:latest > Modelfile && ollama create boe-demo-gemma4:<huella> -f Modelfile  # bake the prompt into a model (DW-19)
```

Every command applies pending migrations first, **except `--completitud`,
`conciliacion`, `cobertura`, `retrasos`, `buscar`, `metricas`, `cola estado`, `ficha`, `evaluar_ruta`, `web`, `evaluar_preguntas` and `modelfile`** — read-only means *the database*;
`conciliacion` still costs BDNS ~15 requests. `ruff check` and `mypy` must pass
(config in `pyproject.toml`); there is no formatter, and a `noqa` or `type: ignore`
names its code and says why.

## Architecture

```
dominio/         errores · canonico · mascara · nif · calendario -- one definition each, stdlib only
red/             http: Cliente, fetch + validate. Knows no source.
fuentes/         source-specific knowledge: URLs, endpoints, response shapes (bdns · boe)
parseo/          pure parsers: a record in, objects out, nothing opened
db/              conexion · migraciones · taxonomias · paginas_redactadas ·
                 documentos_integros · conteos · observaciones_boe ·
                 concesiones_versionadas · entidades · contratos
pregunta/        the demo's text-to-SQL: allowlists, pre-check, execution, Ollama client — imports only db/ and dominio/
web/             the demo's FastAPI app — only comandos/web.py imports it
comandos/        the `python -m` entry points, one per unit. Nothing below them imports them; `web/` uses their readers and line-builders.
migraciones/     NNNN_*.sql, applied in filename order, checksum-verified
```

**Every module lives in the package of its layer** — the package a file sits
in is the first thing that says what it may import:

- `red/` must not learn about BDNS or BOE.
- `fuentes/` must not do HTTP handling, retries or status branching.
- **Nothing under `dominio/` may acquire a dependency** — those are the leaves
  of the import graph, each the only definition of its concept.
- `web/` imports `db/`, `dominio/`, `pregunta/` and the readers and line-builders of
  `comandos/`, and only its entry point imports it.
- `pregunta/traductor.py` speaks HTTP to a local Ollama with plain `httpx`, outside `red/`:
  `red.Cliente` exists for the public administration APIs, not for localhost.
- **Nothing below `comandos/` imports it** — no module in `dominio/`, `red/`,
  `fuentes/` or `db/` ever does (comment in `src/boe_agent/db/__init__.py`
  ~line 9). *(Reworded, 2026-09-23, F1's final review: the rule was stated as
  "nothing imports `comandos/`", which stopped being true once one command
  started importing another's pure helpers — `comandos/barrido_boe.py`
  imports `comandos/recogida_boe` (comment ~line 50), and `comandos/cola.py`
  and `comandos/ficha.py` import `comandos/cobertura`. What never happens is
  a module BELOW `comandos/` importing it; a command importing a sibling
  command's pure helper is allowed and named at each import site.)*

**Twenty-two entry points**, checkable: `grep -rn 'if __name__ == "__main__"' src/` must
return exactly `comandos.taxonomias` (1), `comandos.ingesta_de_un_dia` (2),
`comandos.barrido` (3), `comandos.proyeccion` (4), `comandos.entidades` (5),
`comandos.conciliacion` (6), `comandos.recogida_boe` (7),
`comandos.proyeccion_boe` (8), `comandos.barrido_boe` (9),
`comandos.convocantes` (10), `comandos.organos` (11),
`comandos.cobertura` (12), `comandos.retrasos` (13),
`comandos.buscar` (14), `comandos.metricas` (15),
`comandos.cola` (16), `comandos.ficha` (17), `comandos.evaluar_ruta` (18), `comandos.rutas` (19), `comandos.web` (20), `comandos.evaluar_preguntas` (21), `comandos.modelfile` (22). Full reasoning and the migration contract:
[`arquitectura.md`](docs/superpowers/specs/arquitectura.md).

## The thing that shapes everything

**BDNS has six known ways of not giving a clean answer; most arrive as HTTP 200.**

1. A WAF block arrives as a latin-1 HTML page titled *"Página Rechazada"* — 200.
2. An unrecognised query parameter is silently dropped and the full unfiltered table comes back — 200.
3. Error bodies are latin-1 where success bodies are UTF-8.
4. `204 No Content` with an empty body — a success status, so `raise_for_status()` never fires.
5. **An impossible date does not error**: month 13, day 32 roll forward silently to a valid date.
6. **An expensive query answers 200 with valid JSON saying the database is down** (`ERR_MANTENIMIENTO_BBDD`), after ~60 s.

Full characterisation: [`02-api-bdns.md`](docs/superpowers/specs/ingestion/02-api-bdns.md)
and [`06-validation.md`](docs/superpowers/specs/ingestion/06-validation.md). Four
rules follow, and most of the code exists to enforce them:

- **Validate content shape before status code.** A body starting `<html` is a block whatever the status says.
- **Nothing is a filter until a differential test proves it.** A bogus value must return 0, a valid one strictly fewer than unfiltered.
- **A failed count is never folded into a sum.** An unanswered request aborts the aggregate, never counts as zero.
- **A suspiciously empty result is an error state, not data.** An empty batch is refused, never applied.

## Storage rules

**Append-only.** Versioned tables carry `content_hash`, `valid_from`,
`valid_to`, `ingested_at`, `source_url`, `parser_version`; current state is
`WHERE valid_to IS NULL`. A record that disappears gets a tombstone, **nothing
is ever `DELETE`d**, and an unchanged record must issue *zero* SQL.
*(Exception, 2026-09-23, unit O1: `cola_de_trabajo` is `UPDATE`d in place — a row there is
a lock and a counter, not a record of what a source published; it is never `DELETE`d either,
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
`paginas_redactadas` is BDNS's L0 (redacted — the individual filter runs
before it); `documentos_integros` is BOE's L0 (verbatim — no filter runs at
the edge, publication is a statutory duty). The tables kept their old names —
`l0_paginas`, `l0_documentos`, `concesion`, `cuarentena` — because renaming a
table means a new migration, not an edit to a frozen checksum.

## Conventions

- **Domain names are Spanish and never translated** (`finalidad`, `importe`,
  `concesion`, `entidad`, `nif`…). English is for lineage columns and envelope/
  request fields that keep the source's own names (`page_size`,
  `total_elements`).
- **Organisations only, with two bounded exceptions**, and only one is
  measured: BDNS's foreign-natural-person residue is **29 of 29,413
  organisations (0.099%)** on the measured branch; BOE's sole-trader exception
  is bounded by statute and cannot be measured. Never unmask, never
  re-identify. Figures: [`05-scope-rules.md`](docs/superpowers/specs/ingestion/05-scope-rules.md).
- **`ayuda_equivalente` is authoritative for money, not `importe`** — for
  GARANTÍA instruments `importe` overstates by up to 16.7×.
- Runtime dependencies are `httpx` and `psycopg[binary]`, plus the `web` extra
  (`fastapi`, `uvicorn`, `jinja2`, `markupsafe`) used only by the demo; ask before adding
  one. YAGNI is enforced in review: no ORM, no CLI framework, no async (FastAPI
  endpoints are plain `def`), no caching layer, no config system.
- `tests/` is a package mirroring `src/boe_agent/`, plus `tests/apoyo/`
  (shared helpers), `tests/bdd/` (Gherkin gates), `tests/guardas/` and
  `tests/fixtures/`. Tests marked `db` need Docker (testcontainers); the dev
  database is on port **5433** and `BOE_AGENT_DSN` defaults silently:
  [`pruebas.md`](docs/superpowers/specs/pruebas.md).
- **Never reuse a measured number from memory** — look it up in
  [`hechos-medidos.md`](docs/superpowers/specs/hechos-medidos.md).
- Plans in `docs/superpowers/plans/` are records: a rename does not reach
  them, so a plan's paths are the ones that existed when it was written.
