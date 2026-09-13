# Validation and quarantine

## Three failure modes that all return HTTP 200

1. **WAF block** — latin-1 HTML page titled *"Página Rechazada"*, served from `webpub2.igae.hacienda.gob.es` with a support ticket number. Status 200.
2. **Silently ignored filter** — unknown parameters are dropped and the full unfiltered table is returned. Status 200.
3. **Wrong-encoding body** — error pages are latin-1 where success is UTF-8.

**Therefore: validate content shape before status code.** A body beginning `<html` is a block, not data.

## Invariants

Violation means **quarantine**, never best-effort admission.

| Invariant | Source |
|---|---|
| every `Formalización contrato` yields >=1 awardee | BOE |
| awardee count **==** selected-offer-value count | BOE (held 176/176) |
| any `<dt>` heading label never seen before -> quarantine + alert | BOE |
| re-paged day count **==** count-ledger probe | BDNS |
| per-entity totals reconcile against `grandesbeneficiarios` | BDNS |
| `advertencia` field present on paged responses | BDNS |
| **a failed count is never folded into a sum** — it is an explicit error state, not a zero | both |
| **a suspiciously empty result is an error state, not data** — an empty batch is never applied | both |
| `finalidad` coverage on ingested concesiones is 100% | BDNS |

## Differential filter tests in CI

Every filter parameter, every run: **a bogus value must return 0, and a valid value must return strictly less than the unfiltered baseline.**

- `finalidad=999` -> 0 — passes
- `grandesbeneficiarios?ejercicio=2026` vs `=2025` -> both **148,916**, identical to unfiltered — **fails** (re-measured 2026-09-13; this line recorded **148,763** until then, the count measured 2026-09-11 — the total grows, and `ejercicio` still does not filter it. The verdict of the differential test does not change; the figure does. See `02-api-bdns.md` and `08-measurements.md`, which were annotated on the branch while this copy was missed.)

This is the only mechanism that catches a filter silently ceasing to filter.

### Why the failed-count invariant exists

Summing 2025 concesiones across all 21 `finalidad` values gave "62.99% uncoded". The largest slice had timed out and been treated as absent. The true figure is **0.000% uncoded**.

Same failure family as the other three: a silent failure producing a confident, wrong number. Treat an unanswered request as an error that aborts the aggregate, never as a zero.

## Quarantine store

Separate from the ledger, reviewable. Each record retains:

- its L0 raw reference
- the invariant it violated
- the parser version
- whatever partially parsed

A parser fix **reprocesses quarantined records from L0 with no network traffic**.

## Coverage as a published number

Every view carries `N records quarantined · €X unattributed` beside the headline — not in a methodology page nobody opens. Quarantine above threshold pages a human rather than quietly degrading.

**Rationale.** The value proposition is that these numbers are auditable. A system that under-reports by a stated amount is credible. One that silently reports wrong numbers is worthless, and you cannot tell which you have.

This is not hypothetical: a number-anchored BOE parser ran clean, reported 60/60 success, dropped 11.4% of announcements including a €4.9M contract, and produced a single-bidder rate 12 points wrong.

## Why the empty-result invariant exists

The same failure family, one layer down. The taxonomy loader treated "no ids in
this batch" as "every id was withdrawn", so a BDNS `200` carrying an empty array
would tombstone an entire dimension — all 21 `finalidades`, all 186 `objetivos` —
return a cheerful counter dict, and raise nothing. The next run would reinsert
them as new records, fabricating a version-change event that never happened.

`WHERE valid_to IS NULL` is what every downstream join reads, so the coverage
figure would have gone to zero while every check passed.

Caught in review, before it ran against real data. It is recorded here because
the original rule was written about *counts* and stopped there: an aggregate
refusing to swallow a failed count is worth little if the batch beneath it can
still arrive empty and be believed. **Neither a count nor a batch is allowed to
fail quietly.**

Guard at both layers — the source rejects an empty array from an endpoint that
is never legitimately empty, and the loader refuses an empty batch before
touching the database.

## Provenance must reproduce the fetch

A `source_url` that cannot be replayed is worse than no column at all: it
invites a reader to trust a check nobody can actually run.

The taxonomy loader first recorded a URL built from the endpoint name, which omitted the
`vpd=GE` selector that the real request carried. Lineage is now taken from the request
that actually went out, not re-assembled afterwards.

**Corrected 2026-09-12 — right conclusion, wrong reason.** This passage used to say the
stored URL pointed at "a different vertical, or none". It does not: `vpd=GE` and `vpd=`
return byte-identical responses, so the value selects nothing ([02](02-api-bdns.md)). The
real defect is replayability — replaying `finalidades` without `vpd` returns **HTTP 400**,
not different data. A provenance URL that 400s on replay is exactly the unusable check
this section warns about, so the rule stands unchanged.
