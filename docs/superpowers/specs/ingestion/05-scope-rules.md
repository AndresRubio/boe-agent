# Scope and identity rules

## Recipient key: NIF only

**No name matching.** Cruz Roja Española (`Q2866001G`) appears under **42 distinct spellings** in 372 records — four languages (`CREU ROJA`, `CRUZ VERMELLA`, `MUNGIALDEKO GURUTZE GORRIA`) plus three mojibake corruptions (`ESPAÃ‘OLA`, `ESPAÐOLA`, `ESPA&XD1OLA`). Name matching would shatter one entity into dozens, or silently merge two distinct ones. Both errors are invisible and both corrupt the concentration metrics.

- NIF is the sole key; names are display-only (most frequent variant shown)
- Records without a usable NIF stay in the ledger against a synthetic **"unidentified recipient"**, so body-level totals remain correct
- The **unattributed share is published** beside entity rankings
- Raw name strings are retained per record, so a candidate-match table can be generated later without re-fetching

### UTEs

`U`-prefix NIFs are joint ventures — 2.4% of sampled awardees. Participation shares are not public (Civio's FOI request *and* appeal both failed). Treated as **first-class entities, never decomposed**.

## Payer key: two dimensions, unjoinable

| | Payer identity |
|---|---|
| BDNS | **no NIF.** `nivel1/2/3` free text; `codigoInvente` NULL in **67.8%** |
| BOE | órgano NIF in field `1.2` (e.g. `S2813001A`) |

No shared identifier, and a 32%-populated code cannot carry a join. Building a name crosswalk would be the name-matching forbidden above, applied to a messier field.

**Accepted.** It costs almost nothing, because every headline metric is already single-ledger: single-bidder by ministry (BOE), direct-award share by body (BDNS), publication lag by body (BDNS), concentration per body (within-ledger). The only loss is "total from Ministry X across both" — which decision 1 forbids anyway.

- BDNS payer key: normalised `(nivel1, nivel2, nivel3)`, raw string retained
- BOE payer key: órgano NIF
- `codigoInvente` stored where present as a future bridge; nothing depends on it

## Individual vs organisation

Applied **at the ingest boundary, before L0**.

### The governing principle (decided 2026-09-12)

**Mirror the source's own disclosure decision. Never store what the source chose to
withhold; never withhold what the source published under a statutory transparency duty.**

This replaces the earlier "citizens receiving welfare vs economic operators" reasoning,
which could not be applied: it required deciding whether each masked BOE awardee was a
sole trader or a company, and the masking hides the NIF prefix letter that would tell
you. `Supeim, S.L.` is a limited company with the masked NIF `****6112*`; an autónomo
looks identical. The distinction is unmakeable, so no rule may depend on it.

The new principle needs no such judgement:

- **BDNS masks the beneficiary's name.** The source itself has decided this person is not
  to be identified. We honour that and drop the record — we never attempt to re-identify.
- **BOE publishes the awardee's name in full.** Publication of the awardee of a public
  contract is a statutory transparency obligation, and the name is already public record.
  Withholding it would remove public money from scrutiny. A masked NIF means *no usable
  key*, not a signal to withhold — so the record is kept and bucketed as unidentified.

**Consequence, stated plainly:** some BOE awardees are natural persons — sole traders who
contract with the state. They are retained, because the state publishes them by law and
their contracts are public spending. This is a deliberate, bounded exception to
"no individuals anywhere", which holds absolutely for BDNS.

**The minimisation guard:** store the name exactly as published and nothing further. No
enrichment, no inference, no cross-source linking of a natural person, and keys remain
NIF-only. We never make an individual easier to profile than the source already does.

| Source | Rule |
|---|---|
| **BDNS** | `beneficiario` beginning `*` -> individual -> **dropped, never persisted** |
| **BOE** | **All awardees kept.** The ~4% with masked NIFs have no usable key -> "unidentified recipient" |

**The BDNS rule is verified safe:** across 2,622 records from six days spanning 2025 and 2026, **zero** masked records had an organisation-like name. Masking there means natural person.

**The BDNS rule must not be applied to BOE:** dropping masked awardees there would delete
real contract awards — `Supeim, S.L.` is a limited company carrying the masked NIF
`****6112*` — and would withhold spending the state publishes by law.

**Per-day discard counts are recorded**, so coverage is stated rather than silent:
*"of 2,147,632 records on 2025-12-01, 2,013,406 were individual beneficiaries excluded by scope."*

> **Consequence that must appear in the UI:** the headline is never "total 2025 grants". It is "total 2025 grants **to organisations**", with the excluded individual total published beside it.

**Accepted irreversibility:** filtering before L0 means a misclassified record needs a re-fetch to recover. Measured risk is effectively zero for BDNS.
