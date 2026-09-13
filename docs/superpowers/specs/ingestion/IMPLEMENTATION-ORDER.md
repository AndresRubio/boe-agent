# Implementation order

Each unit is independently testable and leaves the system working. Build in this sequence — every unit depends only on those above it.

---

### 1. Taxonomy dimensions
Fetch the 8 BDNS taxonomy endpoints into dimension tables.
**Why first:** ~300 rows, no dependencies, bare-array response shape exercises the parser branch, and `finalidades` is needed by everything analytical.
**Done when:** all 8 loaded; `regiones` tree flattened; `finalidad=999` differential test in CI passes.
Spec: [02](02-api-bdns.md)

### 2. Fetch + L0 for a single BDNS day
One day, `pageSize=10000`. Organisation filter applied at the boundary, survivors re-serialised
canonically and content-hashed into L0 ([07](07-layers.md) — L0 is a redaction layer, not raw bytes).
**Why here:** proves fetch, shape validation, WAF detection and the ingest-boundary filter on a day small enough to inspect by hand.
**Done** (2026-09-12). Criteria rewritten that day — the previous ones could not
fail — and their figures **re-measured on capture**, because the fixture day grew
from 527 to 600 records in the 24 hours between the two measurements (see below).
Fixture day **2026-09-03**, captured 2026-09-12, `tests/fixtures/README.md`:
1. summed `content` lengths across all pages equal `totalElements` (3 pages of 200/200/200 at `pageSize=200`);
2. the store holds **291** records for the day and **no stored record has a `beneficiario` beginning `*`**;
3. the discard count is **309**, per page (95 + 85 + 129) and summing — a recorded 0 must fail;
4. an injected `<html` body is rejected;
5. a second run of the same day issues zero INSERTs;
6. the canonical serialiser is deterministic — same input, byte-identical output.

**The day drifted while the criteria were being written.** 527 records measured
2026-09-11 (252 individuals / 275 organisations); **600** measured 2026-09-12
(309 / 291), a **+13.9% move in 24 hours**, eight days after the award date. All
600 carry `fechaAlta` ≤ 2026-09-11, so these are not next-day arrivals: 73 rows
landed later on 2026-09-11 itself, after the measurement. `fechaAlta` has
day resolution, so the 527 snapshot is not reconstructible. **Unit 3 must not
assume a day's count is stable once observed** — the count ledger's whole job is
to notice this, and here is a measured instance of the size it can reach.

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
variants, however many there are** — not a fixed count; unattributed share is computable;
**and the `nif IS NOT NULL AND forma_juridica IS NULL` population is counted and published
with its denominator**, as owner decision O1.3 requires (`PLAN.md` §O1, as amended by
integration I-6 to the K/L/M superset). *(That last clause was added 2026-09-13, branch
review m-14: this criterion and `../storage/IMPLEMENTATION-ORDER.md` §S4 both said only
"unattributed share is computable/queryable", so the quota O1.3 makes mandatory —
implemented and printed by `db/entidades.py` — could have been removed with both gates
still green.)*

*(The variant count is a property of a moving window, not of the entity — do not restate it
as a number in a test. Measured 2026-09-13, full history via `nifCif=Q2866001G`: 5,867
records, 2022-01-01 -> 2026-09-10, **133** distinct spellings, one `idPersona`. The earlier
"42 variants" was correct as a 2026-YTD figure — it still is, today: 375 records, still
exactly 42 — but 42 was never a property of `Q2866001G`, only of that window. A test
asserting "42" against the live source goes red on its own as the window moves; the same
assertion against a fixture only checks the fixture's size. See `08-measurements.md`.)*
Spec: [05](05-scope-rules.md)

### 6. 2025 BDNS backfill
Run units 2-5 across all of 2025. Mega-days are the load test.
**Done when:**
1. per-entity totals reconcile against `grandesbeneficiarios` **summing
   `ayuda_equivalente`** — the column is named on purpose, see below — and the
   reconciliation **publishes its coverage with a denominator**, not a bare verdict;
2. **the largest day of the range, measured, completes.** Today that day is
   **2025-11-03** — 2,199,126 records, 220 pages at `pageSize=10000`, measured
   2026-09-13. Re-measure it rather than trusting this number: the largest day moves
   because the year moves (see `04-sync.md` "The 2025-only seed is not settled");
3. L1 volume measured and recorded — **the 3-4M row estimate in `08-measurements.md`
   is refuted**, the measured order is ~0.9M (`07-layers.md` §Sizing);
4. the sweep can state which days of the range were **never attempted**, and an
   incomplete range does not exit 0.

> **Two of the three original clauses were wrong, and measurement is what showed it
> (2026-09-13).** The criterion read: *"per-entity totals reconcile against
> `grandesbeneficiarios`; 2025-12-01 completes; L1 volume measured and recorded."*
>
> - **"2025-12-01 completes"** named the **second** largest day of 2025. 2025-12-01
>   is 2,147,632 records — that figure was, and still is, exactly right, which is why
>   nobody caught it — but **2025-11-03 is 2,199,126**, 51,494 more. Proved by
>   bounding: a day can only beat 2,147,632 if its month does, only three months of
>   2025 do (Jan 2,468,555 · Nov 3,203,426 · Dec 6,073,310), and all three were swept
>   day by day — 92 days, zero failures, each month's days summing exactly to the
>   month total. A backfill that completed 2025-12-01 and fell over on 2025-11-03
>   would have satisfied this criterion **literally while the property it protects —
>   the system survives the hardest day of the year — failed**. The house defect, in
>   the acceptance criterion itself.
> - **"per-entity totals reconcile"** named no column. Measured over 19 (entity, year)
>   cells across 4 entities: `ayudaETotal` equals the sum of `ayudaEquivalente` in
>   **19 of 19**, to the cent, and the sum of `importe` in only **17 of 19**. The two
>   that diverge do so by €1,415.00 on €154M and €264,464.91 on €762M — small enough,
>   and patternless enough, to read as "source rounding" for months. `migraciones/0007`
>   already chooses the right column; the criterion is what someone implements.
> - **"L1 volume measured"** was correct and stands.
>
> Clause 4 is new: without it the first three are unfalsifiable, because a sweep that
> skipped days in silence can satisfy all three.

Spec: [04](04-sync.md) · [07](07-layers.md)

### 7. BOE discovery and fetch
Summary -> 5A identifiers -> per-announcement XML into L0. Sunday 404 handled as expected absence.
**Done when:** a sampled day yields the expected announcement count; Sundays produce no error.
Spec: [03](03-api-boe.md)

### 8. BOE parse to L1
Label-anchored extraction with numeric-root inheritance. Both templates.
**Done when:** 100% of sampled formalizaciones yield >=1 awardee; awardee count equals value count; an unseen heading quarantines rather than drops. Regression fixture: `BOE-B-2026-29418` (template B, €4.9M) must parse.
Spec: [03](03-api-boe.md) · [06](06-validation.md)

### 9. 2025 BOE backfill
~12,200 announcements, N+1.
**Done when:** quarantine rate below threshold and every quarantined record explained.

### 10. Reconciliation and coverage reporting
`grandesbeneficiarios` comparison, per-day discard counts, quarantine and unattributed shares surfaced as queryable numbers.
**Done when:** every published figure can state its own coverage.
Spec: [06](06-validation.md)

---

**Then** step 2 (storage schema) and beyond — not covered by this spec set.

Units 1-6 deliver a complete, reconciled grants ledger with no BOE dependency. If contracts slip, the grants half still stands alone.
