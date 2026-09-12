# BDD with Gherkin to validate the specs

Design agreed 2026-09-12. Status: approved; first cut implemented 2026-09-12 —
the four invariants below exist as `tests/features/invariantes/*.feature` and
`tests/test_bdd_invariantes.py`, 23 scenarios, verified by adversarial mutation
testing (22 of 23 genuinely falsifiable as of the second review round; the one
gap found — a step that measured a live-row *count* instead of *which* ids were
live — is fixed). Unit 1 and unit 2 features (`unidades/`) are not started.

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

**Done 2026-09-12, result: holds.** A throwaway `tests/features/_spike/spike.feature`
with one `@red` scenario (a live call to BDNS `finalidades`) and one `@db` scenario
(a query against `conexion_bd`) was bound in a throwaway `tests/test_bdd_spike.py` and
run three ways, alone and combined with the full existing suite:

- bare `uv run pytest` deselected the `@red` scenario (the `addopts = "-m 'not red'"`
  exclusion applied to it exactly as it does to a plain `pytest.mark.red` test);
- `uv run pytest -m red` ran it, genuinely against the live API (measured ~0.09s,
  21 `finalidades` records back — not a mock);
- the `@db` scenario received a real `psycopg` connection from the session-scoped
  `dsn_contenedor`/`conexion_bd` fixtures and ran `SELECT 1` against it successfully;
  running it alongside `tests/test_taxonomias.py` in the same session did not start a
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
