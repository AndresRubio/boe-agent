# Running and writing the tests

Carved out of `AGENTS.md`; the substance is unchanged. Gherkin design and
rationale: [`2026-09-12-bdd-gherkin-design.md`](2026-09-12-bdd-gherkin-design.md).

## Layout

`tests/` is a package and mirrors the package it tests — `tests/<paquete>/test_<modulo>.py`
for each `src/boe_agent/<paquete>/<modulo>.py` — plus four folders that mirror nothing,
because their subject is not a module:

| | |
|---|---|
| `tests/apoyo/` | what several test files share and must not be duplicated: `escaner_red`, `importaciones`, `migracion_texto`, `servidor_concesiones`, `base_demo` |
| `tests/bdd/` | the Gherkin acceptance gates, with `features/` beside them |
| `tests/guardas/` | checks over the whole tree rather than over a module: `importe` is never aggregated, and the package import rules of `AGENTS.md` (`test_capas.py`) |
| `tests/fixtures/` | data captured from the real API, and the scripts that capture it |

Two consequences worth knowing before adding a file:

- **`__init__.py` everywhere** (except `fixtures/`), so a test module is imported by its
  full dotted path. That is what lets `tests/bdd/test_proyeccion.py` and
  `tests/comandos/test_proyeccion.py` both exist, and it is why a helper is imported as
  `from tests.apoyo.escaner_red import ...` rather than as a top-level module that only
  resolves because pytest put `tests/` on `sys.path`.
- **A path derived from `__file__` is now two levels from the root**, not one
  (`Path(__file__).resolve().parents[2]`). `tests/apoyo/migracion_texto.py` derives the
  repo root this way, and three test modules derive `migraciones/` from it.

### The migrations point at the old names, and cannot be corrected

`0008_entidades.sql` cites `tests/test_l1.py`, `tests/test_nif.py`,
`tests/test_mascara.py`, `tests/test_proyeccion.py`, `tests/test_l1_esquema.py`,
`tests/test_bdd_unidad_4.py` and `tests/test_entidades_esquema.py` in its comments. Those
files exist, under other names. **The comments cannot be updated**: a migration's checksum
covers the whole file, comments included, so editing one raises `MigracionAlterada` — the
runner working as designed. The map, once:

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

## Environment

There is no linter or formatter configured.

Database tests start a real Postgres via testcontainers (`postgres:16-alpine`,
overridable with `BOE_AGENT_TEST_IMAGE`); they skip cleanly if Docker is
unavailable.

`BOE_AGENT_DSN` selects the target database and **defaults silently** to
`postgresql://boe:boe@localhost:5432/boe` — set it explicitly before running the
loader, or you may write to the wrong place.

### Bringing up the dev database

```bash
docker compose up -d                                          # starts db on host port 5433
export BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe   # required: default DSN assumes 5432
```

`docker-compose.yml` publishes Postgres on `5433`, not `5432`, so the DSN default
above does not match it. Export `BOE_AGENT_DSN` before running the loader or
anything else that talks to this database.

## Gherkin scenarios

`tests/bdd/features/` holds pytest-bdd scenarios in two groups:

- `invariantes/` — the four cross-cutting design invariants; step definitions in
  `tests/bdd/test_invariantes.py`.
- `unidades/` — per-unit acceptance gates: today `unidad-2-*.feature` (bound in
  `tests/bdd/test_ingesta_de_un_dia.py`), `unidad-4-*.feature`, `unidad-5-*.feature` and
  `unidad-6-*.feature`, each bound in the module named for it.

One step-definition module per group, named for it, so scenarios in the same
group share their steps.

The register is fixed and deliberate: **English keywords, Spanish domain nouns,
verbatim** (`Given the 'finalidades' taxonomy is loaded with all 21 records`).
Comments and docstrings in the bindings stay Spanish, like the rest of the suite.

Tags become pytest marks automatically, so `@red` and `@db` behave exactly as
they do elsewhere — **tag scenarios, not features**, or a scenario that needs no
database drags a Postgres container behind it.

Absolute figures from the live API are reported as drift (a `UserWarning` naming
documented, measured and gap), never asserted.

## Mutation testing is not optional

**Every scenario is mutation-tested before it is committed**: break the
production behaviour it claims to pin, run it, confirm it goes red, restore. A
scenario never observed failing is a promise, not a test — the first cut shipped
one that counted live *rows* where it should have checked *which ids* were live,
and it survived the exact mutation it existed to catch.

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
   range that were projected"` cannot be quietly turned into `"of the whole range
   requested"`; the count contradicts it.
