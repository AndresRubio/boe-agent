# Cited excerpts — `unidad-3-conteos/PLAN.md`

Source: `.superpowers/sdd/unidad-3-conteos/PLAN.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **the whole file**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The whole file

Cited by: `migraciones/0006_conteos_dia.sql:15`, `migraciones/0006_conteos_dia.sql:63`, `tests/comandos/test_barrido.py:13`, `tests/db/test_conteos.py:100`, `PROGRESS.md:1145`, `PROGRESS.md:1178`, `PROGRESS.md:1312`, `PROGRESS.md:1364`.

Source lines 1–343:

~~~~~text
# Unidad 3 — Count ledger and day sweep

Per-day count probe, change detection, full re-page on mismatch.
Spec: `docs/superpowers/specs/ingestion/04-sync.md`, unit 3 of
`docs/superpowers/specs/ingestion/IMPLEMENTATION-ORDER.md`.

## Global constraints (bind every task)

1. **No individuals persisted anywhere, at any layer, including raw.** GDPR
   minimisation. Unit 3 writes no records — only counts — but a count row must
   never carry a beneficiary name or any per-record data.
2. **Spanish domain field names, never translated.** Only lineage columns are
   English (`content_hash`, `valid_from`, `valid_to`, `ingested_at`,
   `source_url`, `parser_version`, `fetched_at`, `page_size`,
   `total_elements`). Comments and docstrings in Spanish, like the rest of the
   codebase.
3. **Day-scoped queries only.** A year-scoped filtered count has been measured
   failing five attempts at a 300-second timeout. Never issue one.
4. **A failed probe is an explicit error state that aborts the run for that
   day — never a zero** (`04-sync.md`, "Query scoping").
5. **A suspiciously empty result is an error, not a data point** (invariant 4).
   `totalElements: 0` already raises `bdns.VentanaVacia` at window grain.
6. Use `boe_agent.red.http.Cliente` for every request. Real User-Agent, retries,
   backoff. Never add headers; never put an email or personal identifier in a
   request.
7. `uv` only, never pip. Python 3.12. No linter is configured.
8. **Do not push.** Local commits only.
9. Another session is concurrently editing `tests/features/**` and
   `tests/test_bdd_invariantes.py`. **Do not touch either.** Not a line.

## The defect this project keeps producing

*A guard, criterion, or test that is satisfied while the property it protects
is violated.* Eight instances were found and closed while building units 1-2;
five of them were introduced by fix rounds written to prevent it. Two lessons
were paid for and both bind you:

- **Mutation-test every guard.** Break the property, watch the test go red,
  restore. Never reason about whether a test would fail.
- **A carve-out from an invariant is the moment to go looking for the case you
  just excluded.** Both defects that survived per-task review sat in a *read*
  path added to protect a *write* path, while the write path's tests stayed
  green.

## The load-bearing design decision (settled by the coordinator — do not redesign)

**The ledger is an observation log, not a cache of the truth.**

The baseline that "has this day changed?" compares against is **L0 itself**,
via `paginas_redactadas.cobertura(conn, ventana=...)` — never a count copied into the ledger
and compared against later.

Why. If the comparison baseline were the last *probe* we recorded, then a day
whose probe succeeded but whose re-page then crashed would, on the next sweep,
probe the same number, match its own stored probe, and report "no change"
forever. The day would never heal, and the sweep would report a confident
all-clear over a hole. That is exactly this project's signature defect, and it
is the single most likely way unit 3 goes wrong. Asking L0 what it actually
holds is the same device as `taxonomias._tabla_tiene_jerarquia` and
`paginas_redactadas._CHECKS_DE_LA_FUENTE`'s completeness test: **ask the table rather than keep
a second copy of the truth.**

So what is the ledger *for*? Three things L0 cannot answer:

- **Proof of verification on a quiet day.** A day that is checked and found
  unchanged writes *nothing* to L0 (`guardar_pagina` returns `sin_cambios` and
  issues no write). Without a ledger there is no way to distinguish "verified
  today, unchanged" from "never looked at".
- **The history of how counts move.** A day's count moved +13.9% in 24 hours
  eight days after the award date, and a fourteen-month-old day still gained a
  record. This history is the project's evidence base, not a cache.
- **When a day was last checked.** `04-sync.md` calls a periodic full re-sweep
  the mitigation for the known gap that an in-place correction leaving the
  count unchanged is invisible to the probe. **That claim is false and was
  retracted during this unit** (whole-branch review, finding I3): a re-sweep
  runs the same probe, so it detects exactly nothing a sweep would not —
  measured, three passes, zero traversals, hashes untouched. A real mitigation
  would have to re-page regardless of the count and compare content hashes;
  none is built, and the gap stands open. What the ledger genuinely provides
  here is the timestamp such a mechanism would need, not the mechanism. The
  truthful statement of what this unit guarantees lives in `barrido.py`'s
  module docstring, where unit 4 will read it: **the record count of a window,
  never its content.**

## Done criteria — every one must be falsifiable

Unit 2's original criteria were rewritten because **they could not fail**.
These are written so that each one has a specific mutation that turns it red,
and each task must demonstrate that mutation.

1. **A sweep over an already-ingested window performs zero INSERTs into
   `l0_paginas`** and reports every day unchanged. Assert by counting
   `l0_paginas` rows before and after — *not* by reading the returned summary,
   which is the thing under test.
2. **Corrupting the stored count for exactly one day triggers exactly one
   re-page.** UPDATE the latest observation's `total_elements` for one day in
   the window, sweep, and assert: that day was re-paged, the count of re-paged
   days is exactly 1, and the other days issued no traversal requests. Count
   HTTP requests, not summary fields.
3. **A probe that fails does not become a count.** With one day's probe raising
   a transport error: no count row is recorded for it, the day is not re-paged,
   the remaining days are still swept, and the run reports a non-zero failure
   tally (and the CLI exits non-zero).
4. **A probe of zero is never stored as a count of zero.** The count column
   must be structurally incapable of holding 0 — a database CHECK, not a code
   path. Assert the INSERT is rejected.
5. **A quiet day still leaves proof it was checked.** After a sweep that writes
   nothing to `l0_paginas`, the ledger holds an observation for that day, with
   its timestamp. This is the ledger's reason to exist; if it can be removed
   without a test going red, it has no reason to exist.
6. **A day never seen before is ingested**, and is distinguishable in the
   ledger from a day seen and unchanged.

## Task 1 — the ledger table and its module

Files (yours alone): `migraciones/0006_conteos_dia.sql`,
`src/boe_agent/db/conteos.py`, `tests/test_conteos.py`.

The table `conteos_dia`, append-only, one row per day per sweep, recording what
the source declared and what we did about it:

```
id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY
fuente        text        NOT NULL
endpoint      text        NOT NULL
ventana       text        NOT NULL      -- 'YYYY-MM-DD', same label as l0_paginas.ventana
observado_en  timestamptz NOT NULL DEFAULT now()
total_elements integer                  -- NULL exactly when the probe did not yield one
error         text                      -- NULL exactly when it did
accion        text        NOT NULL      -- what the sweep did about it
```

Binding constraints:

- `CHECK ((total_elements IS NULL) <> (error IS NULL))` — a failure can never
  masquerade as a count, and a count never hides a failure.
- `CHECK (total_elements IS NULL OR total_elements > 0)` — **strictly
  positive**. This is criterion 4 made structural: "never a zero" stops being a
  rule someone must remember and becomes something the database refuses.
  A genuinely empty day is an error row (`bdns.VentanaVacia`), not a zero.
- `CHECK (accion IN (...))` over the closed set you define.
- A UNIQUE grain over `(fuente, endpoint, ventana, observado_en)`.

Follow `paginas_redactadas.py`'s classification of CHECK constraints into
`_CHECKS_DE_LA_FUENTE` (a source anomaly, wrapped in a domain error) versus
this code's own bugs (propagate raw — a bug must not be swallowed), **including
the completeness test that queries `pg_constraint` and requires every CHECK on
the table to appear in exactly one list**. That test caught two unclassified
constraints the first time it ran; it earns its place.

Module surface, minimum: record an observation; read the most recent
observation for a window; list windows not verified since a given instant (what
the periodic re-sweep will need). Keep the transaction discipline `paginas_redactadas.py`
uses and states: the caller owns the transaction, and this module does not
close one it did not open.

## Task 2 — the sweep

Files (yours alone): `src/boe_agent/barrido.py`, `tests/test_barrido.py`, and
its CLI entry point. Depends on task 1's module, `paginas_redactadas.ingerir_dia`,
`paginas_redactadas.cobertura`, and `bdns.contar_concesiones`.

Per day in an explicit `[desde, hasta]` range — no implicit "active window":

```
probe pageSize=1 -> totalElements            # one cheap request per day
baseline = paginas_redactadas.cobertura(ventana)             # ask L0 what we actually hold
if the window is absent, irreconcilable, or its total differs:
    re-page the day in full via paginas_redactadas.ingerir_dia
record the observation and the action in the ledger
```

Required behaviours, each with a test:

- A day absent from L0 is ingested. A day whose `cobertura` raises
  `CoberturaIrreconciliable` is re-paged — that is the self-healing path — but
  if it is *still* irreconcilable after one re-page, record the failure rather
  than re-paging in a loop.
- **One failing day never aborts the sweep**, and never silently vanishes: the
  summary carries an explicit failure tally and the CLI exits non-zero when it
  is non-zero. A sweep that swallows per-day errors and reports "0 changes" is
  the false all-clear this unit exists to prevent.
- Report progress **per day as it completes**, not at the end — same reason and
  same shape as `paginas_redactadas.ingerir_dia(al_completar=)` and
  `taxonomias.cargar_todas(al_completar=)`: a summary emitted only at the end
  is taken out by the exception, and on a long sweep it is the only sign of
  progress.
- The count the ledger records for a re-paged day should be traceable to what
  actually happened; note explicitly (in a docstring) that the probe's count
  and the traversal's `total_elements` can differ, because the day can move
  between the two requests. That divergence is information, not an error.

Sequential unless the spike shows otherwise. `04-sync.md` permits self-imposed
concurrency 2-4, but simplest-correct wins unless the measurement says the
sweep is too slow to run.

---

## Addendum — measured facts from the spike (2026-09-12, 69 live requests)

Full document: `scratchpad/unidad3-spike.md`. These are measurements, not
opinions; where one contradicts something above, the measurement wins.

**The load-bearing assumption holds.** A `pageSize=1` probe reports exactly the
same `totalElements` as a full traversal, and `pageSize` is irrelevant to the
figure: 2026-09-03 returned 600 at pageSize 1/2/10/200/10000 and from full
traversals at 200 and 10000; 2025-07-15 returned 26,144 at all five. The probe
is a sound proxy for the universe size.

**Sequential is plainly fast enough.** 30 probes in 2.74 s (median 31 ms); the
whole 1,716-day history extrapolates to under three minutes, and even the
2.1M-record mega-day probes in 0.80 s. **Do not implement concurrency.** The
2-4 permitted by `04-sync.md` would be complexity bought for nothing.

### A fifth HTTP failure mode, undocumented until now — and it is aimed at you

The four known modes are a latin-1 HTML WAF block served at 200, silently
dropped unknown parameters returning the unfiltered table, latin-1 error
bodies, and 204 with an empty body. The spike found a fifth:

**An impossible date silently rolls over.** `fechaDesde=32/13/2025` does not
error — it returns **status 200 with 7 records for 2026-02-01**. Month 13 and
day 32 roll forward.

**Unit 3 is the first module in this project to generate dates
arithmetically**, so it is the first that can produce one. A sweep that built
its days by string arithmetic would probe a day that is not the day it thinks
it is, and record the count under the wrong `ventana` label — a count that is
real, plausible, and attached to the wrong thing. Iterate with
`datetime.date` and `timedelta`, and format through exactly one guarded path.

### Collapse the two date-formatting paths (adopt)

`contar_concesiones(cliente, **filtros)` takes raw strings and forwards them
untouched, while `recorrer_dia` formats through the private `_fecha_bdns`.
The probe and the traversal therefore reach the same API by two different
routes and only one is guarded. Add a small `bdns.contar_dia(cliente, dia:
date)` that takes a `date` and formats through `_fecha_bdns`, and have the
sweep use it.

**Additive only.** Do not change `contar_concesiones`'s signature or
behaviour: it is what the differential tests use to prove that an unknown
parameter is silently dropped, and `tests/test_bdd_invariantes.py` — which
another session is editing right now — calls it directly. Leave it alone.

### Correction to the baseline decision above

The spike found that `paginas_redactadas.cobertura` **refuses exactly when a shrunken day most
needs an answer**, because an append-only store keeps the stale observations of
pages that no longer exist. Two things follow.

**Keep `cobertura` as the baseline.** It answers the two-part question change
detection actually needs — *is the day complete as stored, and at what declared
total?* The tempting alternative, reading the latest observation's
`total_elements` directly, reintroduces the very defect the baseline decision
exists to prevent: after a re-page that crashed halfway, the pages already
written carry the **new** total, so the probe would match, the day would report
"unchanged", and the hole would never heal. `cobertura` refuses in that case
precisely because the stored pages do not sum to the declared total. That
refusal is the feature.

**But a shrinking day may not converge, and that is a known limit, not a bug to
fix here.** When a day loses a whole page, the vanished page's last observation
lingers and `cobertura` stays irreconcilable however often it is re-paged. So:
re-page a day whose coverage is irreconcilable, and **if it is still
irreconcilable after that one re-page, record it as failed — never re-page in a
loop.** Document the limit where a reader will hit it. Note the shape of the
risk honestly: days growing is *measured* (+13.9% in 24 h; a 14-month-old day
gaining a record), days shrinking is *hypothesised*, and at the default
`pageSize=10000` a day only fails to converge if it loses an entire page.

**A day that shrinks to zero cannot be recorded in L0 at all** — the
`l0_paginas_pagina_no_vacia` CHECK makes a zero-record window unrepresentable,
and `recorrer_dia` raises `VentanaVacia` rather than storing one. This is why
the ledger needs its own "confirmed empty" observation, which the error row
with `total_elements IS NULL` already provides. Task 1's strictly-positive
CHECK is therefore not merely a rule made structural; it is the only place a
day known to be empty can be recorded at all.

### Rejected, with reasons, so it is not re-derived

**Month-then-day probing.** Counts are exactly additive over ranges — June 2025
in one request returned 830,327 in 0.127 s, exactly the sum of its 30 daily
probes — so a month probe could skip 30 day probes and cut a sweep to ~56
requests. **Rejected.** A month total is unchanged when one day gains what
another loses, so the optimisation is blind to offsetting intra-month changes:
a cheaper check that is satisfied while the property it protects is violated,
which is the defect this project keeps producing, in optimisation form. The
sweep is already under three minutes for all of history.

### Two documentation discrepancies, for later, not for this unit

- The 400 body on `concesiones/busqueda` is **UTF-8**, while `http.py`'s module
  docstring says error bodies are latin-1. The claim may be overbroad rather
  than false — the latin-1 body was observed on the WAF block. Verify which
  before editing anything.
- The all-time count is **29,544,204** today against **29,535,397** recorded in
  `08-measurements.md`.

---

## Correction to the Addendum — growth does not converge either (2026-09-12)

The Addendum said days growing is the measured case and converges, and that
only a day *shrinking* past a page boundary fails to reconcile. **That is
wrong, and task 2 found it.** Verified in the code by the coordinator:

- `paginas_redactadas.guardar_pagina`'s change-detection SELECT (`paginas_redactadas.py:432`) reads
  `content_hash, registros_descartados` — **`total_elements` is not among
  them**. A page whose content is unchanged is therefore `sin_cambios`, no row
  is written, and its stored observation keeps the **old** declared total.
- `paginas_redactadas.cobertura` (`paginas_redactadas.py:643`) computes `count(DISTINCT total_elements)` over
  the latest observation of each page, and refuses when the window's pages do
  not agree on the total.

So a day of more than one page that **grows**: the untouched pages keep the old
total, the new or changed page carries the new one, the window's pages disagree
forever, and `cobertura` refuses however many times the day is re-paged. Task 2
measured three re-pages changing nothing.

**This is worse than the limit it replaces**, for two reasons. Growth is the
*measured* behaviour of this source — +13.9% in 24 hours, and a fourteen-month
-old day still gaining a record — where shrinkage was only ever hypothesised.
And at the default `pageSize=10000` it bites exactly the days that carry the
most money: 2025-07-15 (26,144 records, 3 pages), 2026-03-12 (124,097, 13
pages), 2025-12-01 (2,147,632, 215 pages). Single-page days are unaffected,
which is why unit 2's tests never saw it.

**It must be fixed, and the fix belongs in `paginas_redactadas.guardar_pagina`, not in the
sweep.** Task 2 was right to refuse to reach into another unit's module and to
record an actionable failure instead.

The fix has a precedent to follow exactly. Unit 2's fix round 1 faced the same
shape — a page whose stored hash matched while a figure outside the hash had
gone stale — and resolved it by **widening the comparison, not the hash**:
`content_hash` must remain the sha256 of `contenido` alone, because
`_verificar_ida_y_vuelta` asserts it, `l0_paginas_hash_es_sha256_hex`
constrains it and unit 4's replay depends on it. Widen the comparison to
include the declared `total_elements`, the same way it was widened to include
`registros_descartados`, and give the resulting write its own state rather than
folding it into an existing one — `recontada` already means "same content,
different discard count", and a third meaning stacked on it would hide which
of the two actually moved.
~~~~~
