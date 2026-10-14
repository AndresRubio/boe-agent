# BDD with Gherkin to validate the specs

> **2026-10-14, Decision B (`PROGRESS.md` §51).** The owner reversed "Overlap is accepted": *"I do not
> want repeated tests."* A scenario that replayed a unit test on the same fixture lost to the stronger side,
> or to the unit test when they were equal. `nada-filtra-hasta-probarlo.feature` is gone: its rule is the `red`
> test `tests/fuentes/test_filtros_diferenciales.py`. What follows is the design as it was.

Design agreed 2026-09-12. Status: approved; first cut implemented 2026-09-12 —
the four invariants below exist as `tests/bdd/features/invariantes/*.feature` and
`tests/bdd/test_invariantes.py`, 23 scenarios, verified by adversarial mutation
testing (22 of 23 genuinely falsifiable as of the second review round; the one
gap found — a step that measured a live-row *count* instead of *which* ids were
live — is fixed). Unit 2's acceptance gate followed on the same day —
`tests/bdd/features/unidades/unidad-2-*.feature` and `tests/bdd/test_ingesta_de_un_dia.py`,
17 scenarios (16 offline, 1 `@red`), every one of them observed failing under a
mutation of the behaviour it pins. Unit 1 has no feature file yet.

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

**2. The existing pytest tests stay.** (77 when this was written; 165 after unit 2.)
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
**Validated 2026-09-12** — see "First step" below: all three held, with
`pytest-bdd 8.1.0` on `pytest 9.1.1`. `behave` was rejected: it needs a second
runner and a duplicate Postgres fixture.

## The drift rule

BDNS states its data is *"de naturaleza dinámica ... sometidos a correcciones"*. A
scenario asserting an absolute historical count will therefore go red for correct
reasons, get muted, and stop protecting anything.

So `@red` scenarios assert **relationships that must always hold** and **report**
absolute figures:

- assert: a day's count is strictly less than the count for the month containing
  it — **never a year's count**. A year-scoped filtered count has failed five
  attempts at a 300-second timeout (`08-measurements.md:133`, `04-sync.md:63`);
  the same count succeeds month by month, and a fortiori day by day. Forbidding
  year-scoping isn't caution for its own sake — a scenario scoped to a range
  that can time out will flake for reasons that have nothing to do with the
  property it's meant to protect, and a flaky scenario gets muted, which is the
  exact failure mode this whole design exists to avoid (see "Why" above)
- assert: a bogus filter id returns exactly 0
- assert: a real filter id returns strictly between 0 and the unfiltered baseline
- assert: the reported count is itself a non-negative integer — otherwise a
  scenario that only ever "reports" has no way to fail on its own
- report: a day's count against its documented figure (`PROGRESS.md` §5) —
  divergence above 5% is surfaced as drift, not as a failure

"Surfaced" means concretely: the step emits a `UserWarning` naming the documented
figure, the measured figure and the percentage gap, and appends a line to a drift
report. The scenario still passes. Only a broken *relationship* fails a scenario.

*Implemented so far: the `UserWarning` only.* The persistent drift-report file is not
built in this first cut — nothing in the repo reads one yet, and adding a new persistence
mechanism for a single warning is more than this cut's scope of four invariant feature
files calls for. The warning alone already gives an operator watching CI output what the
rule promises; revisit the file once something downstream would consume it.

## Layout

```
tests/
  features/
    invariantes/
      forma-antes-que-estado.feature
      nada-filtra-hasta-probarlo.feature
      conteo-fallido-nunca-es-cero.feature
      vacio-sospechoso-es-error.feature
    unidades/
      unidad-2-el-dia-pedido-es-el-dia-recibido.feature
      unidad-2-cobertura-o-ninguna-cifra.feature
      unidad-2-un-bug-no-es-una-anomalia-de-la-fuente.feature
      unidad-2-ninguna-persona-fisica-llega-a-disco.feature
  test_bdd_invariantes.py        # scenario bindings and step definitions
  test_bdd_unidad_2.py           #   "          "     for unidades/unidad-2-*
```

One step-definition module per group, not one per feature file: pytest-bdd
resolves steps within the module that calls `scenarios()`, so the four unit-2
features share their `Given the day 2026-09-03 is served in pages of 200` and
`When the page is saved` instead of carrying four copies that could drift. The
file name is prefixed with the unit because unit 3's gate will sit beside it.

Feature files live under `tests/` so `testpaths = ["tests"]` keeps working and
`pyproject.toml` needs no discovery change. Step-definition modules must be named
`test_*.py` for pytest to collect them.

Two groups, mirroring how the project already reasons: `invariantes/` for the four
cross-cutting rules, and `unidades/` for per-unit acceptance gates. The
invariants get a permanent home because D1 is precisely an invariant implemented
wrong — it should have had a scenario watching it.

The two groups are not disjoint in subject, and that is the point rather than a
duplication: `unidades/unidad-2-el-dia-pedido-es-el-dia-recibido.feature` is
`invariantes/nada-filtra-hasta-probarlo.feature` at run time, and
`unidad-2-cobertura-o-ninguna-cifra.feature` is `conteo-fallido-nunca-es-cero`
on the read path. An invariant feature says the rule holds; a unit feature says
*this unit's code* is where it is enforced, and names the guard that does it.

## Known-defect scenarios

Some scenarios describe behaviour the code does not yet have. They are written now
and tagged `@defecto-conocido`, bound to `pytest.mark.xfail(strict=True, reason=...)`
naming the defect.

`strict=True` is the point: the suite stays green while the defect stands, and the
moment the defect is fixed the strict xfail **fails**, forcing the marker's removal.
A known defect cannot be quietly fixed and left undocumented, nor quietly forgotten.

**Not applied today.** This design was written before D1 (the defect that motivated it —
see "Why" above) was fixed. A passing `strict=True` xfail is itself a failure, so the
3-of-21 `finalidades` scenario below is written as an ordinary scenario, not tagged
`@defecto-conocido`. The mechanism stays documented here for the next defect that gets a
scenario before its fix lands — there is no live use of it in this first cut.

## First cut — the four invariants

Scope agreed: the four invariants only. Unit 1 and unit 2 features follow later.

### `forma-antes-que-estado.feature`
BDNS has **four** distinct failure modes, and none of them is a normal HTTP
error status (this section originally said "three... all arrive as HTTP 200",
which undercounted and mischaracterised the fourth; corrected here to match
`68ab1f9`, which made the identical fix to the feature file): a WAF block
(latin-1 HTML, status 200); an unrecognised parameter silently dropped, still
status 200 (`nada-filtra-hasta-probarlo.feature`, below — not this one); an
error body in latin-1 where success bodies are UTF-8; and a body that is
simply empty under a non-error status such as 204 — a *success* status, so it
isn't caught by an HTTP-error check, and it isn't malformed JSON either,
because there's no JSON at all (`AGENTS.md`, `PROGRESS.md` §9c). This feature
covers everything except the silently-dropped parameter:
- A body beginning `<html` is rejected as a WAF block, not parsed
- Leading whitespace does not hide the `<html` behind it
- A success body in UTF-8 decodes correctly, non-ASCII characters intact
- A latin-1 error body is rejected before any UTF-8 decode is attempted
- A valid JSON scalar is rejected — neither paged envelope nor taxonomy array
- A paged envelope missing `advertencia` is rejected where required
- A 404 is an expected absence, not a retried failure
- A 204 with a zero-byte body is rejected, naming the status code
- A whitespace-only body is treated the same as an empty one (the code compares
  `contenido.strip()`, not bare emptiness)
- An empty-bodied 404 stays an expected absence, not an invalid response — the
  scenario that would catch someone moving the empty-body rung above the 404
  rung, which must not happen (see AGENTS.md)

### `nada-filtra-hasta-probarlo.feature` — `@red`
BDNS silently drops unrecognised parameters and returns the full unfiltered table.
- A bogus `finalidad` id returns exactly 0
- A real `finalidad` id returns strictly between 0 and the unfiltered baseline
- A one-day window returns strictly fewer than the month containing it
- An unrecognised parameter returns the unfiltered baseline — documenting the trap
- A day's unfiltered count is reported against its documented figure
  (`PROGRESS.md` §5), asserting only that it is a non-negative integer —
  divergence above 5% is a `UserWarning`, never a failure

Day-scoped, never year-scoped: `04-sync.md:63` and `08-measurements.md:133` record a
year-scoped filtered count failing five attempts at a 300-second timeout.

### `conteo-fallido-nunca-es-cero.feature`
- A failing count request raises; it does not return 0
- A failed count is never summed into a total

### `vacio-sospechoso-es-error.feature`
- An empty batch is rejected *(passes today)*
- A truncated batch of 3 of 21 `finalidades` is rejected *(D1 fixed 2026-09-12; ordinary
  passing scenario, not `@defecto-conocido` — see "Known-defect scenarios" above)*
- The absent records keep `valid_to NULL` — checked by comparing the exact set of
  live ids before and after, not by counting live rows: a count is blind to
  *which* ids are live, which is the same blindness C-1 (below) is about
- No version event is recorded: no row is tombstoned and no row is added
- A batch of the right size carrying the wrong ids is rejected — 21 incoming records
  whose ids are disjoint from the 21 live ones (C-1, `PROGRESS.md` §9d): the single most
  valuable scenario in this set, because the guard's own counter dict looked healthy
  over a wiped dimension
- The rejection is total — the previously live rows still have `valid_to IS NULL`, and no
  new version rows exist; a guard that raises after writing is not a guard

## Second cut — unit 2's acceptance gate

Written 2026-09-12, after the whole-branch review of unit 2. The first cut was
scoped to the four invariants on purpose; unit 2 then landed with guards of its
own, and three of them are invariant-shaped and were unguarded. One — invariant 4
at window grain — turned out to hide a Critical (`recorrer_dia` accepted
`totalElements: 0` as a complete traversal) and got its scenarios in
`vacio-sospechoso-es-error.feature`, where the invariant lives. The rest are here.

The selection rule used, since "everything unit 2 does" would be a second copy of
`tests/db/test_paginas_redactadas.py`: a unit-2 behaviour earns a scenario when losing it would
violate a property the whole project rests on, not merely break this unit. Four
qualified, and every one of them is a place where this project's signature
failure — a guard satisfied while the property it protects is violated — has
already happened at least once.

### `unidad-2-el-dia-pedido-es-el-dia-recibido.feature`
`nada-filtra-hasta-probarlo` at run time, on every page of every download rather
than once in CI on one day. Two parameters can be silently dropped and each has
its own guard: `fechaDesde`/`fechaHasta` (`FiltroDeFechaIgnorado`, caught because
every record carries its own `fechaConcesion`) and `page` (`PaginacionIncompleta`
arm 4, caught because no page may begin with a record already seen — the sum
criterion alone is satisfied while two thirds of the day are missing).
- A record from another day is refused
- A record with no `fechaConcesion` fails closed — a `.get(..., dia)` default
  turns this scenario red and no other
- The whole unfiltered table under one day's label is caught on page 0: every
  record of the page is checked, not just the first, and nothing is stored
- A repeated page is refused *at the repetition*, not by a final sum that would
  have matched
- `@red`: `09/03/2026` — 2026-09-03 with day and month swapped — answers a
  *different day* rather than failing. Asserts only that the two counts are
  non-negative integers and differ; reports the swapped day against the
  documented 124,471 as a `UserWarning` above 5%. Day-scoped on both sides.
  Measured again on writing: 600 and 124,471, gap 0.0%

### `unidad-2-cobertura-o-ninguna-cifra.feature` — `@db`
`conteo-fallido-nunca-es-cero` on the read path. Earns a gate of its own because
`cobertura` was added in fix round 1 to stop a wrong published number and was
then found, in fix round 2, to be a new way to produce one.
- Pages that do not sum to the recorded `total_elements` state no coverage
- A window never ingested is refused, never reported as zero
- Pages declaring different totals are two states of the source, not one coverage
- A window re-ingested at another `pageSize` reports the current slice (1 page of
  10000), not the mix (4 pages, 477/523/1000) — the four rows stay on disk
- A window ingested whole **does** state its coverage. Load-bearing: without it a
  `cobertura` that refused everything would satisfy the other four

### `unidad-2-un-bug-no-es-una-anomalia-de-la-fuente.feature` — `@db`
The `ErrorIngesta` boundary, which matters because unit 3's orchestrator catches
`ErrorIngesta` and continues: a bug wrapped as a source anomaly is a page skipped
and a broken process carrying on.
- A page that does not fit its `page_size` is wrapped as `PaginaIncoherente`, and
  the message names the constraint
- A `content_hash` that is not a sha256 propagates raw
- A CHECK in neither list propagates raw — the safe direction, and the branch no
  other test reaches: classifying by "is it in `_CHECKS_DE_ESTE_CODIGO`?" instead
  of "is it absent from `_CHECKS_DE_LA_FUENTE`?" leaves every other scenario and
  all of `TestQueSeEnvuelveYQueNo` green

Each of the three closes on "nothing is written **and the connection is left
usable for the next page**". The first half is Postgres' doing — a CHECK
violation cannot write — and on its own would be a step that cannot fail, which
is what this whole design exists to avoid. The second half is ours, and it is
the one unit 3 depends on: it catches the wrapped failure and carries on, and a
connection left in a failed transaction would abort the next page for a reason
having nothing to do with it. Reading the table checks both at once, since on an
aborted transaction the read itself raises; removing `guardar_pagina`'s
`conn.rollback()` turns all three red.

That the classification stays *complete* is deliberately **not** re-asserted:
`test_toda_restriccion_check_de_la_tabla_esta_clasificada` already asks
`pg_constraint` what the table has. A second copy here would be the second copy
of the truth that test exists to avoid.

### `unidad-2-ninguna-persona-fisica-llega-a-disco.feature`
The binding constraint of the project (`PROGRESS.md` §6). `@db` on two scenarios,
on neither of the other two.
- Masked beneficiaries are discarded **and counted**: 600 received, 291 stored,
  309 discarded. The positive side, and load-bearing for the same reason as above
- A record with no readable `beneficiario` fails closed
- A masked beneficiario at the persistence boundary is refused, nothing written
- The guard reads the **bytes about to be written**, not the list it was handed —
  a clean list with a poisoned serialisation is still refused, which is the only
  mutation that separates this scenario from the one above it

### Mutation testing

Every one of the 17 was observed failing under a mutation of the production
behaviour it claims to pin, and the production tree was confirmed unmodified
afterwards. This is not a formality: the first cut shipped a step that counted
live *rows* instead of checking *which* ids were live, and it passed under the
exact mutation it existed to catch. Where a scenario claims to be the only one
that catches something, the mutation was run against the neighbouring scenarios
and the existing pytest tests to confirm they stay green — that is how the
unclassified-CHECK and the reads-the-bytes scenarios earned their place.

## The shrinkage rule (decided 2026-09-12, corrected 2026-09-12)

A batch is rejected when it *keeps* **fewer survivors than 80% of the rows currently
live** for that dimension — survivors, not arrivals:

```
supervivientes = len(ids_entrantes & set(actuales))
rechazar si  supervivientes < UMBRAL_MERMA * len(actuales)      # UMBRAL_MERMA = 0.8
```

**This corrects the rule as first decided**, which read:

```
rechazar si  len(registros) < UMBRAL_MERMA * len(actuales)      # wrong — kept on this
                                                                  # page, not deleted
```

That formula was implemented, passed per-task review, and was only then proved wrong by
a whole-branch review briefed to hunt interactions rather than re-check each fix in
isolation (`PROGRESS.md` §9d, C-1): it measures how many records *arrived*, not how many
of the live rows *survived*. A batch of 21 records carrying ids 101–121, against a table
holding ids 1–21, satisfies `21 >= 0.8 * 21` and passes — while tombstoning all 21
previously-live rows and returning the healthy-looking `{nuevos: 21, tombstones: 21}`,
which is exactly the silent wipe D1 (and this whole guard) exists to prevent. It stays on
this page instead of being quietly replaced because it is a worked example of this
project's signature failure mode — a guard satisfied while the property it protects is
violated — reproduced by the very guard written to end that failure mode. Fixed in
`0f62088`: see `_verificar_lote_no_menguado` in `src/boe_agent/db/taxonomias.py`, whose
message now also distinguishes "too few rows" from "enough rows, wrong ids", because an
operator seeing a rejection beside "21 registros frente a 21 vigentes" would otherwise be
baffled about which one happened.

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

What it catches, at today's row counts — the floor is the smallest batch still accepted,
*for a batch that is a subset of the currently-live ids* (the ordinary shrinking case).
A same-size or larger batch whose ids don't overlap the live ones is rejected regardless
of size — that is exactly the correction above, and no floor column captures it:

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

**Done 2026-09-12, result: holds.** A throwaway `tests/bdd/features/_spike/spike.feature`
with one `@red` scenario (a live call to BDNS `finalidades`) and one `@db` scenario
(a query against `conexion_bd`) was bound in a throwaway `tests/test_bdd_spike.py` and
run three ways, alone and combined with the full existing suite:

- bare `uv run pytest` deselected the `@red` scenario (the `addopts = "-m 'not red'"`
  exclusion applied to it exactly as it does to a plain `pytest.mark.red` test);
- `uv run pytest -m red` ran it, genuinely against the live API (measured ~0.09s,
  21 `finalidades` records back — not a mock);
- the `@db` scenario received a real `psycopg` connection from the session-scoped
  `dsn_contenedor`/`conexion_bd` fixtures and ran `SELECT 1` against it successfully;
  running it alongside `tests/db/test_taxonomias.py` in the same session did not start a
  second container.

`pytest-bdd` applies each Gherkin tag as `pytest.mark.<tag>` automatically
(`pytest_bdd_apply_tag`, `pytest_bdd/plugin.py`), which is why the pre-registered
`red`/`db` markers and `addopts` needed no change. All three checks passed with
`pytest-bdd 8.1.0` on `pytest 9.1.1`, Python 3.12. The throwaway feature and its
bindings were deleted once this was confirmed, per this section's instruction.

## What this does not do

- It will not catch a spec whose prose is vague rather than false.
- The `@red` half cannot gate CI — it is a scheduled truth-check, not a build gate.
- It adds a second test idiom to the repo. Accepted under decision 2.

## Coordination

Written when D1 and D2 were still open; both were fixed in this same session before this
first cut was implemented (`PROGRESS.md` §9c) — there is no `@defecto-conocido` scenario
in this cut proving either fix, per the corrections above. The constraint below still
applies to whatever implements unit 2 next: **this work writes scenarios; it does not
change production code.** Sessions must not both edit `src/boe_agent/fuentes/bdns.py` or
`src/boe_agent/db/taxonomias.py`.
