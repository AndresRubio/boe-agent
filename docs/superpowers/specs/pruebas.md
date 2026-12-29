# Running and writing the tests

Carved out of `AGENTS.md`; the substance is unchanged. Gherkin design and
rationale: [`2026-09-12-bdd-gherkin-design.md`](2026-09-12-bdd-gherkin-design.md).

## Layout

`tests/` is a package and mirrors the package it tests (`tests/<paquete>/test_<modulo>.py`
for each `src/boe_agent/<paquete>/<modulo>.py`), plus five folders that mirror nothing,
because their subject is not a module:

| | |
|---|---|
| `tests/apoyo/` | what several test files share and must not be duplicated: `escaner_red`, `importaciones`, `migracion_texto`, `p7` (the predicates only `v_cobertura` may define; one user since §51), `servidor_concesiones`, `base_demo`, `registro` (captures the event log, §73), `ataques_demo` (the chat's attack SQL that `test_roles_demo.py` and `test_guarda_sin_revokes.py` share), `trozos` (which CI job runs which tests, §93), `dependencias` (what each `.py` of `src/` and `tests/` reaches through imports, module names and paths written in strings, §120), `conexiones` (a second session on a test's base, and the double of `escritura.abrir` that command tests use, unit T1b), `herramientas_pg` (`pg_dump` and `pg_restore` run inside the session's container with `docker exec -i`, unit T2b), `cifras_guardadas` (refreshes or drops the `mv_` views of `0048`: a test that loads rows and then reads them must refresh first, O-28), `almacen_l1` and `retencion` (the L1 store's fixture records and its quarantine), `catalogo` (what Postgres says of a table), `concesiones` and `dia_en_l0` (a BDNS fixture as `concesion` rows, or as a day in L0), `espia_sql` (which statements reach Postgres), `migraciones_previas` (a base stopped just before one migration), `periodo` (a view read with a period set), `plan_de_ventanas` (a range projection without Postgres), `reloj` (a clock the test moves); and `mutar`, the mutation check agents run from the command line (`python -m tests.apoyo.mutar`, §74), with its own tests in `test_mutar.py`; and `mismo_codigo`, the check that a change touched only comments and docstrings (`python -m tests.apoyo.mismo_codigo`), with its own tests in `test_mismo_codigo.py`; and `seleccion`, which runs the test files a change can reach (`python -m tests.apoyo.seleccion`, §120), with its own tests in `test_seleccion.py` |
| `tests/bdd/` | the Gherkin acceptance gates, with `features/` beside them |
| `tests/guardas/` | checks over the whole tree rather than over a module: `importe` is never aggregated (`test_importe_no_se_agrega.py`); the package import rules of `AGENTS.md`, and that `comandos/tuberia.py` imports neither `db/escritura` nor `migraciones.aplicar` (`test_capas.py`); the packaged demo passes `web` what `comandos.web` reads and names the model of today's huella (`test_despliegue.py`); the pre-commit hook, the CI workflow, `.python-version` and the smoke layer written here and in `AGENTS.md` agree with what they should run (`test_comprobaciones.py`, §74); the AWS demo's model carries today's huella and no live deployment file names another (`test_modelo_aws.py`, §72, merged 2026-10-26); the seven subclasses of `ParadaDura` are the closed list of hard stops (`test_paradas_duras.py`, unit T1a); `db/corridas.py` never says `UPDATE` or `DELETE`, since the runs tables are insert-only (`test_corridas_solo_insertan.py`, unit T2a); every `noqa` and `type: ignore` names its code and says why (`test_supresiones.py`, retro of T2); every pointer from a docstring to a section of the docs (`spec, «Heading»`) names a heading that exists, on the page the pointer names when it names one, or on any page of that name when several share it (`test_punteros_a_la_spec.py`, §113, §115); `scripts/check.sh` writes each run's output to a log of its own and a failed run prints its path last (`test_check_sh.py`, §117); no `PROGRESS.md` section number repeats, and from §20 up the newest comes first (`test_progress.py`, §117); the two compose files of the Mac publish every port on 127.0.0.1 only (`test_puertos_locales.py`, §119); and this table names every module of `tests/apoyo/` and every guard here (`test_pruebas_md.py`, §74) |
| `tests/fixtures/` | data captured from the real API, and the scripts that capture it |
| `tests/despliegue/` | the deploy files that are not Python: `test_mac.py` runs the Mac wrapper `despliegue/mac/tuberia.sh` against stub programs and checks its launchd plist (it needs only `bash`, so it runs in the default suite and the smoke layer); `test_imagen.py` builds the `tuberia` image from `git archive HEAD` (marker `imagen`, below) |

The `imagen` marker is on the tests that build the container image of `despliegue/Dockerfile`
(`tests/despliegue/test_imagen.py`). They need Docker and a network for the base image and apt,
and take minutes, so `addopts` deselects them like `red` and `modelo`. Run them by naming the
marker: `uv run pytest -m imagen tests/despliegue/test_imagen.py`. Without Docker they skip.

Two consequences to know before adding a file:

- **`__init__.py` everywhere** (except `fixtures/`), so a test module is imported by its
  full dotted path. That is what lets `tests/bdd/test_proyeccion.py` and
  `tests/comandos/test_proyeccion.py` both exist, and it is why a helper is imported as
  `from tests.apoyo.escaner_red import ...` rather than as a top-level module that only
  resolves because pytest put `tests/` on `sys.path`.
- **A path derived from `__file__` is now two levels from the root**, not one
  (`Path(__file__).resolve().parents[2]`). `tests/apoyo/migracion_texto.py` derives the
  repo root this way, and `tests/dominio/test_mascara.py` derives `migraciones/` from it.

### The migrations point at the old names, and cannot be corrected

`0008_entidades.sql` cites `tests/test_l1.py`, `tests/test_nif.py`,
`tests/test_mascara.py`, `tests/test_proyeccion.py`, `tests/test_l1_esquema.py`,
`tests/test_bdd_unidad_4.py` and `tests/test_entidades_esquema.py` in its comments. Those
files exist, under other names. **The comments cannot be updated**: a migration's checksum
covers the whole file, comments included, so editing one raises `MigracionAlterada`, which
is the runner working as designed. Where each file went:

| the migrations say | it is now |
|---|---|
| `tests/test_l0.py` | `tests/db/test_paginas_redactadas.py` |
| `tests/test_l1.py` | `tests/db/test_concesiones_versionadas.py` |
| `tests/test_l1_esquema.py` | `tests/db/test_concesiones_versionadas_esquema.py` |
| `tests/test_entidades_esquema.py` | `tests/db/test_entidades_esquema.py` |
| `tests/test_nif.py`, `tests/test_mascara.py` | `tests/dominio/` |
| `tests/test_proyeccion.py` | `tests/comandos/test_proyeccion.py` |
| `tests/test_bdd_unidad_4.py` | `tests/bdd/test_proyeccion.py` |

One more pointer `0008` cannot correct: its header says
`TestLasCifrasDelFixtureQueEsteFicheroCongela` pins the fixture's 291 organisations and
309 masked beneficiaries. Since 2026-10-13 that class (now in
`tests/db/test_entidades_esquema.py`) keeps only the `idPersona` range; the two counts are
pinned by `tests/parseo/test_concesiones.py` (`test_las_291_…` and `test_las_309_…`),
against the real predicate.

And one more: `0008` cites `TestEsUteYFormaJuridicaDivergenYSeSabeDonde` for both halves of
the divergence between `es_ute` and `forma_juridica`. Since 2026-10-13 that class keeps only
the half where they agree; the half where they diverge, exactly on natural-person NIFs, is
pinned by `TestFormaJuridicaSoloParaPersonasJuridicas` and
`TestEntidadClaveDeDosProcedencias::test_ninguna_procedencia_fabrica_un_nif`, all three in
`tests/db/test_entidades_esquema.py`.

Since 2026-10-13 the frozen migrations also cite text checks that no longer exist:
`0018`–`0026`, `0028` and `0029` name `tests/db/test_<tema>_texto.py` files (and `0020` a
class of one) that went when their migrations were pinned (next section). What those checks
pinned about their own file, the pin covers; the rules about the current schema they carried
live on the live definition, in `tests/db/test_definiciones_vigentes.py`, or in a behaviour
test that was mutated red first. `test_ventanas_barridas_texto.py` (cited by `0017`) and
`test_ruta_convocatoria_texto.py` (cited by `0027`) still exist, and so does
`test_cobertura_texto.py` (cited by `0032`). `0032`'s own text checks,
`test_cuarentena_por_registro_y_reflejo_texto.py`, went on 2026-10-16 in the change that added
`0032` to `CONGELADAS` (unit A8).

### Frozen migrations are pinned, and rules go on the live definition

- **`tests/db/test_migraciones_congeladas.py`** holds `CONGELADAS`, the sha256 of every
  migration applied to 5433 (`0001`–`0032`, equal to that database's `migracion` table on
  2026-10-16), computed with `migraciones._checksum`, the function `aplicar` uses. It checks
  that each pinned file exists and keeps its hash, and that the pinned files are the start of
  `migraciones/` in apply order: a new file slotted before a frozen one, or a frozen one
  renamed, would make 5433 and a fresh database diverge. It runs offline because
  `MigracionAlterada` fires only against a database that already applied the file, and every
  `db` test runs on a fresh container that applies an edited file silently.
- **Text checks on a migration's own SQL live only while it is unfrozen.** "Writes no data",
  "the body is the previous one plus X", "`0029` is the last that defines…": once the file is
  applied to 5433 only a forbidden edit could break them. Its line goes into `CONGELADAS` in
  the same change that deletes its text checks.
- **A migration that changes the columns of a `v_` view with an `mv_` copy (`0048`, O-28)
  recreates that copy** (`DROP MATERIALIZED VIEW`, then `CREATE MATERIALIZED VIEW ... AS SELECT *
  FROM v_...`), since PostgreSQL has no `CREATE OR REPLACE MATERIALIZED VIEW`, and it must drop the
  copy before it can drop the view. `test_cada_relacion_sale_de_su_migracion` takes the first file
  that creates a relation, so a later one may create it again. A change to the body alone needs no
  `REFRESH`: every copy that is served comes from a `pg_restore`, which recomputes it.
- **A rule about the current schema goes on the live definition of the object**, never on
  one numbered file: **`tests/db/test_definiciones_vigentes.py`** applies every migration to a
  test database and reads its catalog (`pg_get_viewdef`, `pg_get_functiondef`, the
  attributes in `pg_proc`, `pg_indexes`). The migration that redefines, alters or drops the
  object is checked with no edit to the test, whatever form its SQL takes. Write the
  expressions against PostgreSQL's canonical form (qualified columns, `LIKE` as `~~`,
  `'spanish'::regconfig`), not the migration's. Until 2026-10-14 it parsed `migraciones/`
  with regular expressions, and each SQL form it hadn't foreseen was a hole. It holds only what
  no behaviour test sees (the P7 rules, `upper(nif_adjudicatario)`, `COLLATE "C"`, the search
  normaliser on both sides, among others). Before adding a rule there, mutate the last
  definition and run the area's behaviour tests: if one goes red, the rule isn't needed. And
  check the mutation can change behaviour at all: `id DESC` after `fetched_at DESC` on
  `l0_paginas` can't, because `l0_paginas_grano` makes `fetched_at` unique within a page of a
  cut.
- **A binding between SQL literals and living Python stays**: `test_ventanas_barridas_texto.py`,
  `test_ruta_convocatoria_texto.py`, `test_cobertura_texto.py` (the formalización pattern,
  literal and endpoint of `v_cobertura`, bound to `anuncios.PATRON_MODALIDAD` and
  `MODALIDAD_ADJUDICA`, and the quarantine record key it shares with
  `concesiones_versionadas`), and the bindings in `dominio/test_mascara.py`,
  `test_nif.py`, `test_tipo_entidad.py` and `parseo/test_concesiones.py`, and the one in
  `db/test_corridas.py` (the `corrida_resultado_en_el_conjunto` check bound to
  `corridas.RESULTADOS`, unit T2a). They go red when the
  Python side moves. Most read the last definition (`tests/apoyo/migracion_texto.py`, which
  goes red when the last migration to mention the object drops it); `test_tipo_entidad.py`
  (`0016`) and `parseo/test_concesiones.py` (`0007`) still name their file.
- **`.gitattributes` turns off line-ending conversion** for `migraciones/*.sql` and the three
  fixtures `HUELLAS` pins: a checkout with `core.autocrlf=true` would otherwise rewrite their
  bytes, and both pins would go red.

## Environment

`uv run ruff check` (defects: E4/E7/E9, F, W, B; complexity: C901, PLR0912, PLR0915) and `uv run mypy` (over `src/` and `tests/`) must pass;
see `AGENTS.md` and [`comandos.md`](comandos.md). There is no formatter.

Database tests start a real Postgres via testcontainers (`postgres:16-alpine`,
overridable with `BOE_AGENT_TEST_IMAGE`); they skip cleanly if Docker is
unavailable. A test whose fixtures reach the container gets the `db` mark when pytest collects it, so
the smoke layer never needs Docker (`tests/apoyo/test_sin_docker.py`). That container starts with `fsync`, `synchronous_commit` and
`full_page_writes` off: its databases are thrown away, so durability buys nothing.

Each test gets its own database, one of two kinds (`tests/conftest.py`):

| Ask for | You get |
|---|---|
| `conexion_bd` only | a new, **empty** database, for tests of the migrations themselves (partial `aplicar`, upgrades over data, ordering) |
| `conexion_migrada`, anywhere in the test's fixture closure | a copy (`CREATE DATABASE … TEMPLATE`) of a database migrated once per session; `conexion_bd` is then the **same** connection |

A test or fixture that needs the full schema asks for `conexion_migrada` instead of
calling `aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)`: the copy costs ~65 ms, migrating
from scratch ~380 ms (median of 15, 2026-10-16). Inside a test body that already takes
`conexion_bd` or a `cli` fixture, use `@pytest.mark.usefixtures("conexion_migrada")`.
Ask for it by parameter, never by `request.getfixturevalue`: the copy is chosen from the
closure, and `conexion_migrada` fails rather than migrate an empty database in silence.
**pytest-bdd steps are that case**: they request fixtures at run time, so the `conn`
fixtures under `tests/bdd/` keep calling `aplicar(conexion_bd, …)` themselves (about
50 scenarios, ~20 s). `tests/apoyo/test_bases_de_prueba.py` pins all of this.

`uv run pytest -n auto` runs the offline suite over one pytest-xdist worker per core. On
the 10-core Mac it took 75–111 s, against 338–355 s serially (3,721 tests, 2026-10-16,
with other sessions' containers running too). Each worker is its own pytest session, so it
starts its own container and migrates its own template (~6–9 s, all workers at once).
Nothing is shared across workers: the demo roles are cluster-level (`roles_demo.sql`),
and each worker's roles live in that worker's own cluster. A new test must therefore stay
inside its own database, `tmp_path` and monkeypatches: no fixed port, no fixed path, no
state another test reads. Keep the serial run as the reference: a test that passes only
one way has a hidden dependency. Never add `-n` to `-m red`: ten workers against BDNS or
BOE is ten times the load on a public service behind a WAF.

CI runs the same suite split across four parallel jobs, because CPU is what it lacks. A
private repository's `ubuntu-latest` has 2 vCPUs, so `-n auto` gets 2 workers there, and pytest
took 309–537 s, median 407 s, while no other step passed 19 s (the 14 green runs from 2026-10-26
to 2026-11-04, read with `gh run view`). The first run split this way finished 149 s after the
push (one run, §93). `BOE_AGENT_TEST_TROZO=N/M` makes `tests/conftest.py` keep only shard N of M. The shard
comes from the crc32 of the test's node id (`tests/apoyo/trozos.py`), so each test lands in
exactly one shard whatever the order, and `test_comprobaciones.py` holds the workflow's list of
jobs to 1..M. Without the variable nothing changes, and a malformed value stops the run. To
repeat a job here: `BOE_AGENT_TEST_TROZO=2/4 uv run pytest -n 2`. Cheaper Postgres settings did
not help (§93): with the data directory on tmpfs, four alternating pairs over four
database-heavy files took 52.0 s against 53.4 s on the Mac, and CI's disk was not measured.

A test that writes a fake program and then runs it pays for a security scan on the Mac: XProtect examines every
new executable on its first run, about 0.2 s each, and the scans of all `-n auto` workers probably queue (inferred,
not measured: `hechos-medidos.md`).
So a test that races a fake program against a short timeout can lose on a loaded machine, and a test that bounds
the wall-clock time of a run fails under load. Bound the wrapper's own steps instead: the Mac wrapper's tests count
the fake `sleep`'s arguments (`Montaje.contar_pasos` and `Montaje.esperas` in `tests/despliegue/test_mac.py`), and
write a fake that every test shares once per process, not once per test.

Do not start pytest with `&` from a script: the shell makes a background job ignore Ctrl-C, its children inherit
that, and the two tests that send `SIGINT` (`test_check_sh.py` and `test_mac.py`) wait until they time out (seen 2026-12-29).

`BOE_AGENT_DSN` selects the target database and is **required**: a command run without it
stops with `DsnAusente`. Set it explicitly before running the loader.

### Bringing up the dev database

```bash
docker compose up -d                                          # starts db on host port 5433
export BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe   # required: there is no default
```

`docker-compose.yml` publishes Postgres on `5433`. Export `BOE_AGENT_DSN` before
running the loader or anything else that talks to this database.

## Which tests to run while developing

Run only the tests the change implies, and the whole suite once at the end. "The change"
is the diff against the merge-base with `main` plus the working tree: what CI will judge
when the branch lands. CI runs the full offline suite on every pull request and every push to
`main` either way. The
ladder, measured 2026-10-29 on the 10-core Mac with Docker warm (the last two rows again on 2026-11-14):

| Rung | When | Command | Measured cost |
|---|---|---|---|
| mirror file | after an edit to `src/boe_agent/<paquete>/<modulo>.py` | `uv run pytest tests/<paquete>/test_<modulo>*.py` | seconds |
| mirror package | before moving to another package, or before a commit | `uv run pytest -n auto tests/<paquete>/` | tens of seconds (`tests/db/`, the largest: 50 s) |
| smoke layer | after a batch of edits | `uv run pytest -n auto -m "not db and not red and not modelo and not imagen"` | 2,589 tests, 30–39 s (2026-11-14) |
| reached files | before a commit: the test files the change can reach, `db` tests included | `uv run python -m tests.apoyo.seleccion -- -n auto` | docs only: the doc guards, 253 tests in about 8 s (2026-11-25); one module of `src/boe_agent/`: a median of 2,039 of 6,265 tests; `pregunta/guarda.py`: 2,337 tests, 81 s (2026-11-24) |
| full suite | the finish line: before merging to `main` or reporting a unit done | `uv run pytest -n auto` | 5,587 tests, 135–185 s (2026-11-14) |

A `-m` on the command line replaces the one in `addopts`, so the smoke layer repeats
`not red and not modelo and not imagen`. The rules around the ladder:

- A changed test file runs itself; a new or renamed guard also runs
  `tests/guardas/test_pruebas_md.py`, which pins the table of guards above.
- A module with no mirror file (`comandos/entidades.py`, `comandos/taxonomias.py`) goes
  straight to its package rung.
- Working the ladder by hand, a change that touches `tests/conftest.py`, `tests/apoyo/`,
  `tests/fixtures/`, `pyproject.toml`, `uv.lock`, `migraciones/`, `src/boe_agent/datos/` or
  `despliegue/` skips the ladder and runs the full suite: data and roles that many tests
  read, or a blast radius the mirror layout cannot name. `despliegue/aws/` is also its own uv
  project with its own suite, which the root suite does not collect: run
  `uv --directory despliegue/aws run pytest` too (194 tests, 65 s on 2026-11-02, with the
  CloudWatch unit; 127 tests, 40–80 s on 2026-10-30). CI runs it in its own job, with
  `ubuntu:latest` pulled so the boot tests run. `mutar` mutates a file there through that
  project's own environment, with pytest paths relative to `despliegue/aws`; a file elsewhere
  under `despliegue/`, such as `compose.aws.yml`, runs the root project, so mutate it by hand.
- A change confined to docs and other prose runs the doc guards,
  `uv run pytest tests/guardas tests/apoyo/test_puntos_de_entrada.py` (253 tests, about
  8 s on 2026-11-25): guards read `AGENTS.md`, this file and the `despliegue/` LEEMEs, and
  `test_comprobaciones.py` pins `.github/`, `.githooks/` and `.python-version`, so the
  same command covers a change there.
- `uv run python -m tests.apoyo.seleccion` replaces the by-hand rules above with its own.
  It follows the
  imports of `src/` and `tests/`, the module names and paths written in strings, and each
  `conftest.py` above a test, and runs every test file the change can reach, plus the doc
  guards. Of the full-suite list above it runs everything only for `pyproject.toml`,
  `uv.lock`, `tests/fixtures/` and a file outside the areas it knows (`scripts/`,
  `docker-compose.yml`). It follows the other five through the graph: every test reaches
  `tests/conftest.py` and `migraciones/`, and the tests that read `despliegue/` or
  `src/boe_agent/datos/` name it in a path or a module name. That last part rests on a
  read of the tests on 2026-11-24, not on a test that checks it. A change under
  `despliegue/aws/` makes it print that suite's command. Its rules and its blind spots:
  [`2026-11-24-seleccion-de-tests-design.md`](2026-11-24-seleccion-de-tests-design.md).
- A claim that the suite passes, in `PROGRESS.md` or a handoff, is backed by the
  finish-line run, never by a subset.

The mirror rungs and the smoke layer are a convention, and `seleccion` is the tool beside
them. The `db`-marked tests are 2,683 of
the 4,645 (58%) and take about 88% of the wall time (full minus smoke, over full, in
both timed runs), and 850 of them live outside `tests/db/` (in `comandos/`, `web/`,
`bdd/`, `pregunta/` and `apoyo/`), so no directory skip removes them. pytest-testmon
would select them by real dependency, and its release notes say it supports pytest-xdist
since its 1.4 (not tried here); what rules it out is the price of a dev dependency and
its per-clone state against a full run of about two minutes. `seleccion` reads the import
graph instead: no dependency, no state, and a wider pick than coverage would give, since a
module reaches every test of whatever imports it. The blind spot of the convention:
between smoke runs, a regression in a `db`-marked test, or in a reverse dependency the
mirror cannot see (a change in `comandos/` breaking `tests/web/`), stays invisible until
the finish-line run. `seleccion` before a commit closes it for every dependency its edges
see. CI repeats the full suite on every pull request and every push to
`main`. The longest wait left
is each worker's container start and template migration (~6–9 s, measured 2026-10-16 in
the xdist paragraph above), with no known fix. A test that needs a statement cut short
sets a 200 ms limit on its own session instead of sleeping past the chat role's 10 s
(`test_ejecucion.py`, `test_flujo.py`); `TestLosAjustes` in `test_roles_demo.py` pins the
10 s itself.

## Gherkin scenarios

`tests/bdd/features/` holds pytest-bdd scenarios in two groups:

- `invariantes/`: three of the four cross-cutting design invariants; step definitions in
  `tests/bdd/test_invariantes.py`. The fourth, "nothing filters until proven", is the `red` test
  `tests/fuentes/test_filtros_diferenciales.py` (Decision B, §51).
- `unidades/`: per-unit acceptance gates. Today `unidad-2-*.feature` (bound in
  `tests/bdd/test_ingesta_de_un_dia.py`), `unidad-4-*.feature`, `unidad-5-*.feature` and
  `unidad-6-*.feature`, `unidad-7-*`, `unidad-8-*` and `unidad-p1-*`, each bound in the module named for it.
  **One copy of each test, not two** (Decision B, 2026-10-14, `PROGRESS.md` §51): a scenario stays
  only where it is stronger than its unit twin, crosses modules, drives a CLI end to end or is one of
  the invariants; when the two are equal the unit test stays. Don't add a scenario that replays a unit
  test, or a unit test that replays a scenario.

One step-definition module per group, named for it, so scenarios in the same
group share their steps.

The register is fixed and deliberate: **English keywords, Spanish domain nouns,
verbatim** (`Given the 'finalidades' taxonomy is loaded with all 21 records`).
Comments and docstrings in the bindings stay Spanish, like the rest of the suite.

Tags become pytest marks automatically, so `@red` and `@db` behave exactly as
they do elsewhere. **Tag scenarios, not features**, or a scenario that needs no
database drags a Postgres container behind it.

Absolute figures from the live API are reported as drift (a `UserWarning` naming
documented, measured and gap), never asserted.

## Mutation testing is not optional

**Every scenario is mutation-tested before it is committed**: break the
production behaviour it claims to pin, run it, confirm it goes red, restore. A
scenario nobody has seen fail proves nothing yet: the first cut shipped one that
counted live *rows* where it should have checked *which ids* were live, and it
survived the exact mutation it existed to catch.

### Mutate a constant back to the value it replaced

Added 2026-11-03. `LIMITE_LISTAS` went red at `"1ms"` and stayed green at `"10s"`, the role's limit
that made the web's boot fail, because its tests only needed a limit above their 0.3 s waits.
`LIMITE_COBERTURA` survived `"10s"` too. A distant value shows that something reads the constant; the
old value and its neighbours show that a test holds what the constant is for. So a new or changed
constant gets at least one mutation to the value it replaced.

### Mutate the sentence the operator reads, not only the number it contains

Added 2026-09-14 after two independent reviews of the same guard. Its threshold
and both its floors died against their *neighbouring* values, while everything
between *deciding to stop* and *saying why* survived: the partial report could be
deleted whole with the suite green (the run then printed the word `None`), the
population's name could be replaced by one that meant the opposite, and the
message could name a different window from the one the run stopped at.

Two rules fall out, both cheap:

1. **Assert on something only the thing you are watching can produce.** A value
   that is also a range endpoint, also a line of the per-window report, or also
   the threshold itself, proves nothing.
2. **Give every published population a quantity.** `"for the 2 window(s) of the
   range that were projected"` cannot be silently turned into `"of the whole range
   requested"`; the count contradicts it.
