# Running and writing the tests

Carved out of `AGENTS.md`; the substance is unchanged. Gherkin design and
rationale: [`2026-09-12-bdd-gherkin-design.md`](2026-09-12-bdd-gherkin-design.md).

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

`tests/features/` holds pytest-bdd scenarios in two groups:

- `invariantes/` — the four cross-cutting design invariants; step definitions in
  `tests/test_bdd_invariantes.py`.
- `unidades/` — per-unit acceptance gates: today `unidad-2-*.feature` (bound in
  `tests/test_bdd_unidad_2.py`), `unidad-4-*.feature`, `unidad-5-*.feature` and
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
