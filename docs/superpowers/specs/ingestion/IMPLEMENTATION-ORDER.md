# Implementation order

Each unit can be tested on its own and leaves the system working. Build them in this order: every unit depends only on those above it.

---

### 1. Taxonomy dimensions
Fetch the 8 BDNS taxonomy endpoints into dimension tables.
**Why first:** ~300 rows and no dependencies; the bare-array response shape exercises that parser branch, and everything analytical needs `finalidades`.
**Done when:** all 8 loaded; `regiones` tree flattened; `finalidad=999` differential test in CI passes.
Spec: [02](02-api-bdns.md)

### 2. Fetch + L0 for a single BDNS day
One day, `pageSize=10000`. The organisation filter runs at the boundary, and the survivors are
re-serialised canonically and content-hashed into `l0_paginas` ([07](07-layers.md): **BDNS's L0
is a redaction layer, not raw bytes**; BOE's `l0_documentos`, added by unit 7, is the opposite and runs no edge filter).
**Why here:** proves fetch, shape validation, WAF detection and the ingest-boundary filter on a day small enough to inspect by hand.
**Done** (2026-09-12). The criteria were rewritten that day, because the previous ones could
not fail, and their figures were **re-measured on capture**: the fixture day grew from 527 to
600 records in the 24 hours between the two measurements (see below).
Fixture day **2026-09-03**, captured 2026-09-12, `tests/fixtures/README.md`:
1. summed `content` lengths across all pages equal `totalElements` (3 pages of 200/200/200 at `pageSize=200`);
2. the store holds **291** records for the day and **no stored record has a `beneficiario` beginning `*`**;
3. the discard count is **309**, per page (95 + 85 + 129) and in total; a recorded 0 must fail;
4. an injected `<html` body is rejected;
5. a second run of the same day issues zero INSERTs;
6. the canonical serialiser is deterministic: the same input gives byte-identical output.

**The day drifted while the criteria were being written.** 527 records were measured on
2026-09-11 (252 individuals / 275 organisations) and 600 on 2026-09-12 (309 / 291), a
+13.9% move in 24 hours, eight days after the award date. All 600 carry `fechaAlta` ≤
2026-09-11, so they are not next-day arrivals: 73 rows landed later on 2026-09-11 itself,
after the measurement. `fechaAlta` has day resolution, so the 527 snapshot cannot be
reconstructed. **Unit 3 must not assume a day's count is stable once observed.** Noticing
this is the count ledger's whole job, and this day is a measured example of how large the
change can get.

Spec: [02](02-api-bdns.md) · [05](05-scope-rules.md) · [07](07-layers.md)

### 3. Count ledger and day sweep
Per-day count probe, change detection, full re-page on mismatch.
**Done when:** re-running finds zero changes; a deliberately corrupted stored count triggers exactly one re-page.
Spec: [04](04-sync.md)

### 4. BDNS parse to L1
Normalise to payment events, versioned, quarantine on invariant failure.
**Done when:** quarantined records reprocess from L0 with no network calls; version history records a simulated correction.
Spec: [06](06-validation.md) · [07](07-layers.md)

### 5. Entity dimension
NIF extraction, unidentified bucket, UTE flag, raw name retention.
**Done when:** `Q2866001G` resolves to exactly one entity across **all observed name
variants, however many there are** (the criterion fixes no count); the unattributed share is
computable; **and the `nif IS NOT NULL AND forma_juridica IS NULL` population is counted and
published with its denominator**, as owner decision O1.3 requires (`PLAN.md` §O1, as amended
by integration I-6 to the K/L/M superset). *(Branch review m-14 added that last clause on
2026-09-13. This criterion and `../storage/IMPLEMENTATION-ORDER.md` §S4 both said only
"unattributed share is computable/queryable", so the quota O1.3 makes mandatory, which
`db/entidades.py` implements and prints, could have been removed with both gates still
green.)*

*(The variant count belongs to a moving window, not to the entity, so do not restate it as a
number in a test. Measured 2026-09-13, full history via `nifCif=Q2866001G`: 5,867 records,
2022-01-01 -> 2026-09-10, **133** distinct spellings, one `idPersona`. The earlier "42
variants" was correct as a 2026-YTD figure and still is today (375 records, still exactly
42), but 42 described that window and never `Q2866001G`. A test asserting "42" against the
live source goes red on its own as the window moves; the same assertion against a fixture
only checks the fixture's size. See `08-measurements.md`.)*
Spec: [05](05-scope-rules.md)

### 6. 2025 BDNS backfill
Run units 2-5 across all of 2025. Mega-days are the load test.
**Done when:**
1. per-entity totals reconcile against `grandesbeneficiarios` **summing
   `ayuda_equivalente`** (the column is named on purpose, see below), and the
   reconciliation **publishes its coverage with a denominator**, not a bare verdict;
2. **the largest day of the range, measured, completes.** Today that day is
   **2025-11-03**: 2,199,126 records, 220 pages at `pageSize=10000`, measured
   2026-09-13. Re-measure it instead of trusting this number, because the largest day
   moves as the year moves (see `04-sync.md` "The 2025-only seed is not settled");
3. L1 volume measured and recorded. **The 3-4M row estimate in `08-measurements.md`
   is refuted**: the measured order is ~0.9M (`07-layers.md` §Sizing);
4. the sweep can state which days of the range were **never attempted**, and an
   incomplete range does not exit 0.

> **Measurement showed on 2026-09-13 that two of the three original clauses were
> wrong.** The criterion read: *"per-entity totals reconcile against
> `grandesbeneficiarios`; 2025-12-01 completes; L1 volume measured and recorded."*
>
> - **"2025-12-01 completes"** named the **second** largest day of 2025. 2025-12-01
>   is 2,147,632 records. That figure was right and still is, which is why nobody
>   caught the mistake, but **2025-11-03 is 2,199,126**, 51,494 more. A bound proves
>   it: a day can only beat 2,147,632 if its month does, only three months of 2025 do
>   (Jan 2,468,555 · Nov 3,203,426 · Dec 6,073,310), and all three were swept day by
>   day: 92 days, zero failures, each month's days summing exactly to the month total.
>   A backfill that completed 2025-12-01 and fell over on 2025-11-03 would have
>   satisfied this criterion **literally while the property it protects (the system
>   survives the hardest day of the year) failed**. The acceptance criterion itself
>   had the house defect.
> - **"per-entity totals reconcile"** named no column. Measured over 19 (entity, year)
>   cells across 4 entities: `ayudaETotal` equals the sum of `ayudaEquivalente` in
>   **19 of 19**, to the cent, and the sum of `importe` in only **17 of 19**. The two
>   that diverge do so by €1,415.00 on €154M and €264,464.91 on €762M, gaps small and
>   patternless enough to pass as "source rounding" for months. `migraciones/0007`
>   already chooses the right column, but the criterion is what someone implements.
> - **"L1 volume measured"** was correct and stands.
>
> Clause 4 is new: without it the first three are unfalsifiable, because a sweep that
> skipped days in silence can satisfy all three.

Spec: [04](04-sync.md) · [07](07-layers.md)

### 7. BOE discovery and fetch
Summary -> 5A identifiers -> per-announcement XML into `l0_documentos`, **verbatim and
unfiltered**: a sibling table to `l0_paginas`, not a `fuente` value in it, and the one place
in the project where natural persons are stored ([05](05-scope-rules.md), and
[07](07-layers.md) for why the grains cannot share a table). A Sunday 404 is handled as an
**observed** absence, never an assumed one.
**Done when:** nine criteria, each of which can fail.
1. **The stored identifier set equals the declared set** for the fixture day, by set
   equality and not by count. The declared side is a literal or a `BOE-B-\d{4}-\d+` regex
   over the raw summary text, **never** the production 5A walk: deriving both sides from the
   walk makes a walk defect invisible to the criterion that exists to catch it.
2. **A bare-object department's announcement is stored, asserted by identifier**, and the
   test states how many the fixture holds, so a fixture drifting to all-lists cannot
   retire the check unnoticed.
3. **A Sunday is reported as a day with no edition and the command exits 0, *and the
   request was actually issued***, asserted by counting calls on the mock transport.
   Without the call assertion this passes on a calendar shortcut that never asks.
4. **A 404 on the summary of a non-Sunday propagates** and the command exits non-zero.
   Without this, 3 is satisfiable by swallowing every 404.
5. **A Sunday that answers 200 is stored like any other day**: the absence is observed.
6. **An incomplete day exits non-zero and names what is missing, with its denominator**
   (`45 de 46 almacenados; falta BOE-B-2025-8957`). A 404 or transport failure on an
   announcement the summary declared is a **missing document, not an expected absence**.
   Unit 6 had to add the same clause for the same reason: without it, 1-5 are all
   satisfiable by a run that drops announcements and reports success.
7. **Re-running the same day issues zero INSERTs**, so `fetched_at` cannot silently move.
8. **An injected `<html` body is rejected on the XML door too**: shape before status, the
   same ladder as the JSON door.
9. **`contenido` round-trips three ways**: `sha256(bytes received)` == stored
   `content_hash` == `sha256(stored text encoded UTF-8)`. Two-way is not enough: D7-1
   claims the hash is over *what BOE sent*, and only the three-way form ties that to the
   bytes on the wire and not to our decode.

> **Rewritten 2026-09-16, in place, as units 2 and 6 rewrote theirs.** The previous
> criterion read *"a sampled day yields the expected announcement count; Sundays produce
> no error"*, and both halves were unfalsifiable in the way this file keeps finding.
> **"The expected announcement count"** is satisfiable by storing the right *number* of
> the wrong things, which is why criterion 1 uses set equality. **"Sundays produce no
> error"** is satisfiable by a calendar shortcut that never issues the request, which is
> why criterion 3 counts transport calls and why criterion 5 exists.
>
> This unit also measured two things no criterion above could have predicted, both found
> while measuring something else: a department hangs its items from `item` **or** from
> `texto` (2025-08-15 is entirely `texto`-shaped), and **a published, ordinary weekday can
> carry no 5A section at all** (2025-01-01). Neither is a Sunday and neither is an error.

Spec: [03](03-api-boe.md) · [05](05-scope-rules.md) · [07](07-layers.md) ·
[`2026-09-16-unidad-7-boe-design.md`](../2026-09-16-unidad-7-boe-design.md)

### 8. BOE parse to L1 — **built 2026-09-17**
Label-anchored extraction with numeric-root inheritance. Both templates.

**Done when**, rewritten in place as units 2, 6 and 7 rewrote theirs, because the
original three clauses were all satisfiable by a parser that still published a false
figure:

1. **100% of formalizaciones yield ≥1 awardee**: 29 of 29 measured.
2. **The contract count equals the awardee count the raw XML declares**, with the
   declared side counted by regex *outside* the parser. Deriving both sides from the
   walk makes a walk defect invisible to the criterion that exists to catch it.
3. **An unseen heading quarantines instead of dropping**, naming the invariant it broke,
   and the rest of the day is projected anyway.
4. **`BOE-B-2026-29418` parses**: template B, root `5`, **4.946.512,18 €**. Asserted
   by amount and identifier, never by name: D7-7 fabricates every awardee name before
   a fixture reaches git, so the historical *"dropped a €4.9M award to CLECE
   SEGURIDAD S.A."* can only be pinned by what was actually lost, the money and the
   announcement.
5. **L1 carries the awardee and the award, and nothing else of the bidding**: the
   field set is closed in `Contrato` *and* in `contrato`'s columns, because a
   migration can add a column without touching the parser. This is
   [storage decision 16](../storage/00-decisions.md), *winners and final amounts
   only*, which the owner reaffirmed on 2026-09-17. It covers the two losing-offer
   values **and the offer count**.
   *Reworded 2026-09-17. It first read "L1 carries no figure it cannot compare",
   drawn from unit 8's own measurement that the three `Valor de las ofertas` fields
   are not commensurable (in 4 of 29 the selected offer exceeds the highest-cost one,
   twice by orders of magnitude, because those are unit-price contracts). That
   measurement is sound and still worth reading, but it covers only the two value
   fields, and a criterion phrased around it let `ofertas_recibidas` into `0010` and
   passed green. The decision covers more than the measurement did.*
6. **A window that was never collected raises** instead of reporting zero contracts.

*The original wording is superseded, not annotated: it said "awardee count equals value
count", which a parser reading both from its own walk satisfies trivially.*

Spec: [03](03-api-boe.md) · [06](06-validation.md) · [unit 8 design](../2026-09-17-unidad-8-boe-parseo-design.md)

### 9. 2025 BOE backfill
~12,200 announcements, N+1.
**Done when:** quarantine rate below threshold and every quarantined record explained.

> *2026-10-01: January and February 2025 are loaded on 5433 (`PROGRESS.md` §40): 59/59 days through the queue, 1,764 announcements, 1,648 contracts, **0 quarantined**. Two defects found on the way were fixed first: S9b (0,00 awards, `0028`) and S9c (several winners in one lot, `0029`). March onwards is the owner's to launch.*

### 10. Reconciliation and coverage reporting
`grandesbeneficiarios` comparison, per-day discard counts, quarantine and unattributed shares surfaced as queryable numbers.
**Done when:** every published figure can state its own coverage.
Spec: [06](06-validation.md)

> *Storage §S8 delivered part of this on 2026-09-22 (`migraciones/0014_vistas.sql`,
> `PROGRESS.md` §22). **Queryable as of `0014`:** the per-day discard counts (`v_cobertura`,
> `libro = 'concesiones'`, `figura = 'descartes de L0 (por ventana)'`, whose per-ventana rows
> sum to the whole-population row; *until `0023` (S8b, 2026-09-23) both summed every stored
> fetch of a page instead of its latest one*), the quarantine and unattributed shares for **both**
> ledgers, the unattributed **money** for both, the grants soft flag, the buyers with no
> mapped domain, and the BOE summary's `almacenados/declarados` completeness. Each is shown as
> `numerador/denominador [poblacion]`, never as a rate, and read through the twelfth entry
> point, `comandos.cobertura`. **What remains for unit 10:** the `grandesbeneficiarios`
> comparison. It stays where it already lives (`comandos/conciliacion.py` and its
> retained-quarantine euros) because the delta needs ~15 live requests and no view can
> re-derive it (design §4.2, §4.3). S8 restated no figure that already has an owner in Python.*

### O1. The work queue — **built 2026-09-23**
Decision 21's Postgres queue, built after units 6 and 9 had shown what a range sweep needs and
before any year is backfilled. `cola_de_trabajo (fuente, ventana)`, `claim/complete/fail`
with exponential backoff, a 3 h lease on a committed claim, `dead_letter` after five
attempts served as a `v_cobertura` companion per libro, and `cola` as the sixteenth entry
point (`encolar | procesar | estado | reabrir`). `procesar` runs each day through the
existing `barrer` of its source, one at a time, and never talks to `fuentes/` itself.
**Done when:** two processes claim disjoint items without blocking (`SKIP LOCKED`); a failed
day is not claimable before its backoff; the fifth failure is `dead_letter` and the row
stays; a stale lease is reclaimed without counting an attempt; `estado` on a schema without
`0021` exits 2 and creates nothing. The design's §5 has a mutation for each.
Spec: [09](09-orquestacion.md) · [design](../2026-09-23-unidad-o1-cola-design.md)

> *What the spec named and O1 did not build: `ultima_pagina` (resumption is derived from
> `l0_paginas`, see the dated note in [09](09-orquestacion.md)); `bdns_convocatorias` as a
> `fuente` (no ingest exists); cron (an environment concern); concurrency 2-4 (an intention,
> not a measured rate: the runner claims one item at a time).*

---

Then comes step 2 (storage schema) and beyond, which this spec set does not cover.

Units 1-6 deliver a complete, reconciled grants ledger with no BOE dependency. If contracts slip, the grants half still stands alone.
