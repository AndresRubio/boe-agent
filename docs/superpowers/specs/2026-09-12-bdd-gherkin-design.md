# BDD with Gherkin to validate the specs

Design agreed 2026-09-12. Status: approved, not yet implemented.

## Why

Two audits on 2026-09-11 found problems of two distinct kinds, and neither kind
had anything watching for it:

- **Code not meeting spec** — the "suspiciously empty is an error" invariant is
  implemented as `len == 0` only, so a batch of 3 of 21 `finalidades` passes every
  guard and tombstones the other 18 (defect D1 in `PROGRESS.md` §9).
- **Specs that are simply false** — `04-metricas.md:14` claims Nov+Dec 2025 is
  7.15M; it measures 9,280,724. `04-sync.md:12` claims zero awards are published
  within 20 days; 799 records dated 2026-09-08 were queryable three days later.

Gherkin is adopted to make both kinds observable: a spec line gets an executable
scenario, and a documented measurement gets a probe that notices when it drifts.

A third finding motivates the form as much as the fact: unit 2's own "Done when"
criteria **cannot fail** (finding C3). Writing acceptance criteria as scenarios
forces them to be falsifiable, because a scenario that cannot fail is visibly
empty on the page.

## Decisions

**1. Both conformance and spec-truth, separated by tag.**
Untagged scenarios prove the code conforms to the specs — offline, against captured
fixtures, in the default suite. `@red` scenarios probe whether the specs' factual
claims about BDNS still hold, against the live API.

**2. The 77 existing pytest tests stay.**
Gherkin covers what a spec line promises; the existing tests remain as unit-level
coverage underneath. They encode detail won over several review rounds — the backoff
test that distinguishes exponential from linear decay, the WAF check that must precede
status inspection — which re-expressing as Gherkin would lose. Overlap is accepted.

**3. English keywords, Spanish domain nouns.**
`Given the 'finalidades' taxonomy returns 3 of 21 records`. This is the register the
specs already use: English prose carrying Spanish domain terms verbatim. Since the
scenarios exist to mirror spec lines, matching that register keeps the trace from
requirement to test a straight line rather than a translation.

**4. Tool: `pytest-bdd`.**
It compiles scenarios into ordinary pytest items, so the existing `red` and `db`
markers, the `addopts = "-m 'not red'"` exclusion and the session-scoped
testcontainers fixture in `tests/conftest.py` should all apply unchanged.
**This is unproven in this repo** — see "First step" below. `behave` was rejected: it
needs a second runner and a duplicate Postgres fixture.

## The drift rule

BDNS states its data is *"de naturaleza dinámica ... sometidos a correcciones"*. A
scenario asserting an absolute historical count will therefore go red for correct
reasons, get muted, and stop protecting anything.

So `@red` scenarios assert **relationships that must always hold** and **report**
absolute figures:

- assert: a month's count is strictly less than its year's count
- assert: a bogus filter id returns exactly 0
- assert: a real filter id returns strictly between 0 and the unfiltered baseline
- report: Nov+Dec 2025 against the documented 9,280,724 — divergence above 5% is
  surfaced as drift, not as a failure

"Surfaced" means concretely: the step emits a `UserWarning` naming the documented
figure, the measured figure and the percentage gap, and appends a line to a drift
report. The scenario still passes. Only a broken *relationship* fails a scenario.

## Layout

```
tests/
  features/
    invariantes/
      forma-antes-que-estado.feature
      nada-filtra-hasta-probarlo.feature
      conteo-fallido-nunca-es-cero.feature
      vacio-sospechoso-es-error.feature
  test_bdd_invariantes.py        # scenario bindings and step definitions
```

Feature files live under `tests/` so `testpaths = ["tests"]` keeps working and
`pyproject.toml` needs no discovery change. Step-definition modules must be named
`test_*.py` for pytest to collect them.

Two groups, mirroring how the project already reasons: `invariantes/` for the four
cross-cutting rules, and later `unidades/` for per-unit acceptance gates. The
invariants get a permanent home because D1 is precisely an invariant implemented
wrong — it should have had a scenario watching it.

## Known-defect scenarios

Some scenarios describe behaviour the code does not yet have. They are written now
and tagged `@defecto-conocido`, bound to `pytest.mark.xfail(strict=True, reason=...)`
naming the defect.

`strict=True` is the point: the suite stays green while the defect stands, and the
moment the defect is fixed the strict xfail **fails**, forcing the marker's removal.
A known defect cannot be quietly fixed and left undocumented, nor quietly forgotten.

## First cut — the four invariants

Scope agreed: the four invariants only. Unit 1 and unit 2 features follow later.

### `forma-antes-que-estado.feature`
All three failure modes below arrive as **HTTP 200**.
- A body beginning `<html` is rejected as a WAF block, not parsed
- Leading whitespace does not hide the `<html` behind it
- A latin-1 error body is rejected; success bodies are UTF-8
- A valid JSON scalar is rejected — neither paged envelope nor taxonomy array
- A paged envelope missing `advertencia` is rejected where required
- A 404 is an expected absence, not a retried failure

### `nada-filtra-hasta-probarlo.feature` — `@red`
BDNS silently drops unrecognised parameters and returns the full unfiltered table.
- A bogus `finalidad` id returns exactly 0
- A real `finalidad` id returns strictly between 0 and the unfiltered baseline
- A one-day window returns strictly fewer than the month containing it
- An unrecognised parameter returns the unfiltered baseline — documenting the trap

Day-scoped, never year-scoped: `04-sync.md:58` and `08-measurements.md:117` record a
year-scoped filtered count failing five attempts at a 300-second timeout.

### `conteo-fallido-nunca-es-cero.feature`
- A failing count request raises; it does not return 0
- A failed count is never summed into a total

### `vacio-sospechoso-es-error.feature`
- An empty batch is rejected *(passes today)*
- A truncated batch of 3 of 21 `finalidades` is rejected *(`@defecto-conocido`, D1)*
- The absent records keep `valid_to NULL`
- No version event is recorded

## The shrinkage rule (decided 2026-09-12)

A batch is rejected when it holds **fewer rows than 80% of the rows currently live**
for that dimension.

```
rechazar si  len(registros) < UMBRAL_MERMA * len(actuales)      # UMBRAL_MERMA = 0.8
```

One constant, all eight tables. **No per-table floors and no override**, deliberately:

- **It costs nothing.** `cargar` already reads `SELECT id, content_hash ... WHERE
  valid_to IS NULL` into `actuales` before it writes anything. `len(actuales)` is the
  stored count, already in hand. The guard is a comparison, not a query.
- **It maintains itself.** Declared per-table floors are a second copy of the truth that
  rots as BDNS grows; a proportion of what is actually stored never needs revisiting.
- **First load is handled by falling out.** With nothing stored the threshold is zero, so
  only the existing empty-batch guard applies — which is right, as there is nothing to
  compare against yet.
- **No override, on purpose.** Refusing leaves reference data *stale*, which is strictly
  safer than leaving it *deleted*, and the refusal is loud. A speculative escape hatch
  now would be built before a single real case has shown what it should look like.

What it catches, at today's row counts — the floor is the smallest batch still accepted:

| dimension | live rows | floor | dimension | live rows | floor |
|---|---:|---:|---|---:|---:|
| `finalidades` | 21 | 17 | `beneficiarios` | 5 | 4 |
| `instrumentos` | 6 | 5 | `objetivos` | 186 | 149 |
| `actividades` | 22 | 18 | `reglamentos` | 9 | 8 |
| `regiones` | 153 | 123 | `sectores` | 24 | 20 |

The 3-of-21 case that motivated this is refused outright. Losing up to four `finalidades`
at once still loads, which is the intended tolerance for genuine retirement.

**Where the guard goes:** immediately after `actuales` is read and before the write loop,
so the rollback path it raises into has nothing to undo. It cannot join
`_verificar_lote_no_vacio` and `_verificar_sin_ids_duplicados`, which run before the
cursor opens — `cargar`'s docstring promise that it raises "sin tocar la base de datos"
stops being true for this one, and must be amended.

**Suggested name:** `LoteMenguado`, a sibling of `LoteVacio`. It says what was observed —
the batch shrank — without asserting a cause, matching how this codebase already treats a
tombstone as "una observación, no una señal".

## First step, before writing fifty scenarios

Write one throwaway feature with two scenarios — one `@red`, one needing the `db`
fixture — and confirm that pytest-bdd honours the existing markers, the `addopts`
exclusion and the testcontainers fixture. Decision 4 rests on this and it is untested.

## What this does not do

- It will not catch a spec whose prose is vague rather than false.
- The `@red` half cannot gate CI — it is a scheduled truth-check, not a build gate.
- It adds a second test idiom to the repo. Accepted under decision 2.

## Coordination

A separate queued session implements unit 2 and fixes defects D1 and D2. **This work
writes scenarios; it does not fix those defects.** The `@defecto-conocido` scenarios
become that session's proof of fix — when it lands, the strict xfail forces the marker
out. Sessions must not both edit `src/boe_agent/fuentes/bdns.py` or
`src/boe_agent/db/taxonomias.py`.
