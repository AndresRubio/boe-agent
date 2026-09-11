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

## Differential filter tests in CI

Every filter parameter, every run: **a bogus value must return 0, and a valid value must return strictly less than the unfiltered baseline.**

- `finalidad=999` -> 0 — passes
- `grandesbeneficiarios?ejercicio=2026` vs `=2025` -> both 148,763, identical to unfiltered — **fails**

This is the only mechanism that catches a filter silently ceasing to filter.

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
