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
- What waits, and every open owner decision: [`pendientes.md`](docs/superpowers/specs/pendientes.md).
- `pendientes.md` and the `PROGRESS.md` header hold no running date or count, since a line
  every unit rewrites conflicts between parallel branches (§92). The one place for them is
  `estado-actual.md`'s *Now*: 5433's loaded range and current counts live there, and the unit
  that moves them rewrites them. A unit's suite count goes in its own `PROGRESS.md` section.
- Don't read whole: `PROGRESS.md` (§1–§13b are the first units, then the newest section
  comes first) and `docs/superpowers/plans/` (records). Read the section you need.

## Commands

Every `boe_agent` command carries a tag. **`[live]`** sends requests to BDNS or BOE, a public
service: only the owner launches it. **`[writes]`** writes the database and first applies
pending migrations, which freezes them there for good: on 5433 that is the owner's call, and a
change is verified on a clone (`.claude/skills/verify/SKILL.md`, also at
`.agents/skills/verify/SKILL.md`). **`[read-only]`** applies nothing and writes nothing to the
database. Each `python -m boe_agent.comandos.*` command, its tag, which ones apply migrations
and the run lock are in [`comandos.md`](docs/superpowers/specs/comandos.md): look a command up
there before running it.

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
uv run ruff check                                                                # lint: defects (E4/E7/E9, F, W, B) and complexity (C901, PLR0912, PLR0915), no style rules
uv run mypy                                                                      # type check over src/ and tests/
git config core.hooksPath .githooks                                              # runs ruff and mypy before each commit; once per clone
scripts/check.sh                                                                 # every offline check: ruff, mypy and the smoke layer, all steps run, failed ones listed; a passed tree is remembered, `--force` reruns
uv run python -m tests.apoyo.seleccion [BASE] -- -n auto                         # run the test files the change since the merge-base with BASE (default main) can reach; `--lista` only prints them
uv run python -m tests.apoyo.mutar FICHERO VIEJO NUEVO -- tests/x.py -q          # mutation check: exit 0 a test went red, 1 none did, 2 it proved nothing
```

`ruff check` and `mypy` must pass. A `noqa` or `type: ignore` names its code and says why, as
`# noqa: B023 -- why` or `# type: ignore[arg-type]  # why` (mypy rejects other text after the
bracket; `tests/guardas/test_supresiones.py` checks both). CI runs every offline check on each pull request and each push to `main`
(`comandos.md` has the details).

While developing, run the changed module's mirror test file, its package before moving on,
the smoke layer after a batch of edits, then `seleccion` before a commit. Run the full offline suite (`uv run pytest -n auto`,
about 2 minutes) once at the finish line, before merging to `main` or reporting a unit done.
Only that full run backs a claim that the suite passes. The rules:
[`pruebas.md`](docs/superpowers/specs/pruebas.md).

Before a merge to `main` or a unit's report, a fresh agent reviews the diff against
[`CODING_STANDARDS.md`](CODING_STANDARDS.md) and the spec it implements, once the unit's
`PROGRESS.md` section and state-page edits are in the diff, and the author fixes what it finds.

Loading or re-sweeping months: follow [`carga-de-meses.md`](docs/superpowers/specs/carga-de-meses.md).

## Architecture

```
dominio/         errores · canonico · mascara · nif · calendario: one definition each, stdlib only
red/             http: Cliente, fetch + validate · sonda: a TCP connect that says whether a port listens. Knows no source.
fuentes/         source-specific knowledge: URLs, endpoints, response shapes (bdns · boe)
parseo/          pure parsers: a record in, objects out, nothing opened
db/              conexion · migraciones · cerrojo · escritura · taxonomias ·
                 paginas_redactadas · documentos_integros · conteos ·
                 observaciones_boe · concesiones_versionadas · entidades · convocantes · organos ·
                 contratos · rutas · ficha · cola · corridas · volcados · mermas · lectura ·
                 cifras_guardadas
pregunta/        the demo's text-to-SQL: allowlists, pre-check, execution, Ollama client; imports only db/ and dominio/
web/             the demo's FastAPI app; only comandos/web.py imports it
comandos/        the `python -m` entry points, one per unit. Nothing below them imports them; `web/` uses their readers and line-builders.
migraciones/     NNNN_*.sql, applied in filename order, checksum-verified
```

**Every module lives in the package of its layer**, and the package says what it may import:

- `red/` must not learn about BDNS or BOE.
- `fuentes/` must not do HTTP handling, retries or status branching.
- **Nothing under `dominio/` may acquire a dependency.** Its modules are the leaves
  of the import graph, each the only definition of its concept.
- `web/` imports `db/`, `dominio/`, `pregunta/` and the readers and line-builders of
  `comandos/`, and only its entry point imports it.
- `pregunta/traductor.py` speaks HTTP to a local Ollama with plain `httpx`, outside `red/`:
  `red.Cliente` exists for the public administration APIs, not for localhost.
- **Nothing below `comandos/` imports it** (comment in `src/boe_agent/db/__init__.py`
  ~line 17). A command may import a sibling command's pure helper, and each import
  site names it: for example `comandos/barrido_boe.py` imports `comandos/recogida_boe`
  (comment ~line 33), and `comandos/cola.py` and `comandos/ficha.py` import
  `comandos/cobertura`.

**Twenty-three entry points**, checkable: `grep -rn 'if __name__ == "__main__"' src/` must
return one hit per module under `comandos/` and none anywhere else
(`tests/apoyo/test_puntos_de_entrada.py` holds the count to this line). The list, the
reasoning and the migration contract: [`arquitectura.md`](docs/superpowers/specs/arquitectura.md).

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
file instead, with a number above the last frozen one. A migration applied to 5433 goes into
`CONGELADAS` in `tests/db/test_migraciones_congeladas.py`, and a line there never changes once
written: a test that only passes after editing one is a frozen migration being edited. Text
checks, catalog checks and bindings:
[`pruebas.md`](docs/superpowers/specs/pruebas.md#frozen-migrations-are-pinned-and-rules-go-on-the-live-definition).

**L0 is two sibling stores, one per source, `concesiones_versionadas` is L1.**
`paginas_redactadas` is BDNS's L0 (redacted: the individual filter runs
before it); `documentos_integros` is BOE's L0 (verbatim, since publication is a
statutory duty). The tables kept their old names (`l0_paginas`, `l0_documentos`,
`concesion`, `cuarentena`) because renaming a table takes a new migration.

## Conventions

- Reviewing a diff means applying [`CODING_STANDARDS.md`](CODING_STANDARDS.md).
- Domain names are Spanish and never translated (`finalidad`, `importe`,
  `concesion`, `entidad`, `nif`…). English is for lineage columns and envelope/
  request fields that keep the source's own names (`page_size`, `total_elements`).
- Organisations only, with two bounded exceptions (BDNS's foreign-natural-person residue,
  which is measured, and BOE's sole traders, bounded by statute and not measurable). Never unmask, never re-identify. Figures:
  [`05-scope-rules.md`](docs/superpowers/specs/ingestion/05-scope-rules.md).
- `ayuda_equivalente` is authoritative for money, not `importe`: for
  GARANTÍA instruments `importe` overstates by up to 16.7×.
- Runtime dependencies are `httpx` and `psycopg[binary]`, plus the `web` extra for the demo
  and the `trazas` extra that only `comandos/trazas.py` uses. Ask before adding one. YAGNI is
  enforced in review: no ORM, no CLI framework, no async (FastAPI endpoints are plain `def`),
  no caching layer, no config system.
  *(Exception, 2026-12-28, O-28: the `mv_` materialized views of `0048` are a cache of the figures of `/metricas`
  and `/cobertura`. Only the migration and `pg_restore` fill them, never a command, so a copy's stored figures
  cannot fall behind its own rows.)*
- `tests/` mirrors `src/boe_agent/`, plus `apoyo/`, `bdd/`, `guardas/`, `fixtures/` and
  `despliegue/`. Tests marked `db` need Docker. The dev database is on port **5433** and
  `BOE_AGENT_DSN` is required: [`pruebas.md`](docs/superpowers/specs/pruebas.md).
- Never reuse a measured number from memory. Look it up in
  [`hechos-medidos.md`](docs/superpowers/specs/hechos-medidos.md).
- The event log is JSON lines on stderr. A module emits
  `logging.getLogger(__name__).info("evento", extra={"campos": {...}})`, and only an entry
  point's `__main__` configures it, through `comandos/registro.py`. An event never carries a
  database row, a query string, a visitor's address, unmasked typed text or a psycopg message.
  Catalogue: [`2026-10-20-registro-design.md`](docs/superpowers/specs/2026-10-20-registro-design.md).
- Plans in `docs/superpowers/plans/` are records: their paths are the ones that existed when
  they were written.
- `.superpowers/` is ignored by git. What tracked files cite there is copied in
  [`docs/superpowers/notas-citadas/`](docs/superpowers/notas-citadas/README.md), where
  `.superpowers/sdd/X` resolves at `notas-citadas/X`. Cite tracked files only; a
  decision or a measurement that matters goes into a tracked doc.
- Prose follows the humanizer rules ([blader/humanizer](https://github.com/blader/humanizer))
  in docs, specs, `PROGRESS.md`, commit messages, PR bodies, comments and docstrings, in
  Spanish as in English. Lead with the point, in plain sentences that name who acts. Join
  clauses with a period, comma, colon or parentheses instead of a dash, and leave out contrasts
  against a claim nobody made, one-line closers, stock AI words and decorative bold. A rewrite
  changes prose only: every number, date, migration number, hash, code span, path, link and
  quotation stays, and so do en-dash ranges such as `enero–febrero`.
