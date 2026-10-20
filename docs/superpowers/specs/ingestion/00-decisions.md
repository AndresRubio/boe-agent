# Decisions

| # | Decision | Detail |
|---|---|---|
| 1 | **Two ledgers**, grants (BDNS) and contracts (BOE 5A), sharing one entity dimension. Never cross-summed. | [01](01-sources.md) |
| 2 | **NIF is the sole recipient key where one exists.** No name matching, ever. **Amended 2026-09-13**: see below for the no-NIF bucket. UTEs first-class, never decomposed. | [05](05-scope-rules.md) |
| 3 | **Quarantine on invariant failure**, separate reviewable store, reprocessed from L0 without re-fetching. | [06](06-validation.md) |
| 4 | **Append-only version history**, current-state view on top. | [07](07-layers.md) |
| 5 | **Commitments, not disbursements**, labelled everywhere. | — |
| 6 | **Both dates stored**; publication truncation annotated, never hidden. Dormant while corpus is 2025-only. | [04](04-sync.md) |
| 7 | **Corpus is an expandable day-partitioned window.** Seed = 2025 only, both sources. | [01](01-sources.md) |
| 8 | **Two unjoinable payer dimensions**: BDNS has no payer NIF, BOE does. No crosswalk. | [05](05-scope-rules.md) |
| 9 | **No BDNS individual persisted**, including in L0, **except a small, bounded, owner-accepted exception measured 2026-09-13** (foreign natural persons BDNS itself publishes unmasked, 29 of 29,413). **Second exception, BOE, added 2026-09-16 with unit 7:** no natural-person filter runs at the BOE edge at all, so sole traders are kept with their names in `l0_documentos`. It is **bounded by statute and not measured**: publication of a contract awardee is a transparency duty, and [05](05-scope-rules.md) shows the sole-trader/company distinction is unmakeable from a masked NIF, so there is no percentage to quote and there never will be. **Neither exception touches git**: every committed fixture fabricates every natural person (D7-7, 2026-09-16). | [05](05-scope-rules.md) |
| 10 | **The individual/organisation rule differs per source.** | [05](05-scope-rules.md) |
| 21 | **Postgres work queue plus cron.** No Temporal, no DBOS. | [09](09-orquestacion.md) |

## Decision 2, amended 2026-09-13 (`PLAN.md` §O2)

The original wording sent every record with no usable NIF to one synthetic "unidentified
recipient" **per source**. Measured (BDNS, 2025-11-20): the 144 records with no extractable
NIF that day are **31 distinct `idPersona`, 1:1**. BDNS already separates them, and one of
those 31 alone (a foreign airline) holds 114 of the 144 records. Collapsing all 31 into one
synthetic entity would erase that a single recipient dominates the bucket.

**For BDNS, the no-NIF bucket is one entity per `idPersona`**, the identifier BDNS itself
issues, instead of a synthetic entity per source. This is not name matching: `idPersona` is a
source-issued identifier, and the ban on matching by name text stands exactly as written,
with no exception, including for a legal-form suffix such as `A.I.E.` (see
`../storage/03-entidades.md`).

**For BOE, this is unchanged**, which is **a reading of O2 by unit 5, not O2's own words**. BOE's
masked-NIF awardees still go to one synthetic "unidentified recipient" per source, because
BOE carries no field equivalent to `idPersona`, and this amendment was not measured there.
The reasoning is sound and is stated out loud here, but **the owner's text in `PLAN.md` §O2
does not scope the amendment to BDNS**: it says "one entity per `idPersona`" and no more.
The scoping is unit 5's inference. Flagged 2026-09-13 (branch review, m-6) because a
decision recorded wrongly becomes the decision; if the owner meant something wider, this is
the sentence to reopen with them.

Consequence for the schema (the exact column design belongs to the schema task, not this
document): `entidad` needs a key that admits both provenances (NIF, and for BDNS's unkeyable
records, `idPersona`). Fabricating a NIF for the bucket is not acceptable: it would be a
value with the shape of a published key that nobody published.

## What the system is

A recipient-centric record of Spanish public money: **to whom, for what, by which body**, traceable to source.

It measures **commitments** (grants awarded, contracts formalised), **not disbursements**. Every published figure carries that label.
