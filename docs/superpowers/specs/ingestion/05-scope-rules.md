# Scope and identity rules

## Recipient key: NIF only

**No name matching.** Cruz Roja Española (`Q2866001G`) appears under **133 distinct spellings** across its full history (5,867 records, 2022-01-01 -> 2026-09-10, one `idPersona`, measured 2026-09-13 via `nifCif=Q2866001G` — see `08-measurements.md`) — four languages (`CREU ROJA`, `CRUZ VERMELLA`, `MUNGIALDEKO GURUTZE GORRIA`) plus **five** mojibake corruptions of `ESPAÑOLA`. The earlier "42 spellings in 372 records" was correct as a 2026-YTD snapshot and still is today (2026-09-13: 375 records, still exactly 42) — it was never wrong, only a moving-window figure mistaken for a property of the entity. **`ESPA&XD1OLA`, cited here previously, was not reproduced in the 5,867-record re-measurement** — that is not a claim that it does not exist, only that it was not found there. Name matching would shatter one entity into dozens, or silently merge two distinct ones. Both errors are invisible and both corrupt the concentration metrics.

> *Corrected 2026-09-23 (unit P3): `ESPA&XD1OLA` **is** in the records. `tests/fixtures/concesiones_nif_Q2866001G.json` — 1,925 of those 5,867, captured the same 2026-09-13 — contains it **14 times** as one spelling (`Q2866001G CRUZ ROJA ESPA&XD1OLA`), a mutilated HTML entity `&#XD1;`. The 2026-09-13 re-measurement missed it, most likely because it searched for the five UTF-8/latin-1 shapes and not for an entity. Mojibake is therefore **six** families, and `normalizar_busqueda` in `migraciones/0018_busqueda.sql` handles all six.*

- NIF is the sole key **for entities that have one**; for BDNS's no-NIF bucket the key is the source-issued `idPersona` (amended 2026-09-13 — see the next bullet and `00-decisions.md` decision 2). Names are display-only (most frequent variant shown) and **never** a key, without exception. *(This bullet read "NIF is the sole key; names are display-only" until 2026-09-13 — the premise the very next bullet amends, left standing in the document decision 2 points at as its detail page. `00-decisions.md:6` and `../storage/03-entidades.md:3` were amended then; this copy was missed, because a numeric sweep cannot see a premise that carries no digits.)*
- Records without a usable NIF stay in the ledger — for BOE, against a synthetic **"unidentified recipient"** per source. **For BDNS, amended 2026-09-13** (`00-decisions.md` decision 2, `PLAN.md` §O2): one entity per `idPersona`, because BDNS already separates these records itself (measured: 144 no-NIF BDNS records on 2025-11-20 are 31 distinct `idPersona`, 1:1). Either way, body-level totals remain correct
- The **unattributed share is published** beside entity rankings
- Raw name strings are retained per record, so a candidate-match table can be generated later without re-fetching

### UTEs

`U`-prefix NIFs are joint ventures. **2.4% of sampled awardees is a BOE contract-award figure** (`08-measurements.md`: `U` 4 among **167** full-NIF-bearing awardees sampled, out of 176 BOE 5A announcements — 176 is the announcement count, not the awardee denominator; 4/167 = 2.4%, not 4/176) and **does not transfer to BDNS grants** — it measures a different population. Measured on BDNS grants (12-day sample, 2026-09-13, `08-measurements.md`): UTEs are far rarer there — **5 of 29,413 grant organisations (0.017%)**, 5 distinct NIFs, none repeating across more than one of the 12 sampled days, carrying **€63,278.10 of the €1,050,988,328.33 sampled (0.006%)**. Participation shares are not public (Civio's FOI request *and* appeal both failed). Treated as **first-class entities, never decomposed**.

## Payer key: two dimensions, unjoinable

| | Payer identity |
|---|---|
| BDNS | **no NIF.** `nivel1/2/3` free text; `codigoInvente` NULL in **67.8%** |
| BOE | órgano NIF in field `1.2` (e.g. `S2813001A`) |

No shared identifier, and a 32%-populated code cannot carry a join. Building a name crosswalk would be the name-matching forbidden above, applied to a messier field.

**Accepted.** It costs almost nothing, because every headline metric is already single-ledger: procedure type by ministry (BOE — *negociado sin publicidad* is the named risk indicator that survives decision 16, see [storage/00-decisions.md](../storage/00-decisions.md) decision 17; **planned, not available: `procedimiento` is not stored yet**, and `contrato`'s column set is closed, so adding it is a deliberate edit to two tests), direct-award share by body (BDNS), publication lag by body (BDNS), concentration per body (within-ledger). The only loss is "total from Ministry X across both" — which decision 1 forbids anyway.

*This sentence led with **single-bidder by ministry (BOE)** until 2026-09-17. Decision 16 had removed that metric — it needs `numero_ofertas_recibidas`, which is not stored — and this copy went on citing it as a headline. It is the same failure mode as the amended bullet above: a decision recorded in one document and a premise left standing in another. Found while unit 8 was building `contrato`, after the column had already been written on the strength of **this** sentence.*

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
"no individuals anywhere".

**This document previously said that exception "holds absolutely for BDNS". That is
false, measured 2026-09-13** (12 days, `08-measurements.md`): BDNS also publishes a small
number of natural persons unmasked — foreign individuals identified by a non-Spanish id,
with no leading `*` for the boundary filter to catch. See "The BDNS rule is verified safe"
below for the figures and the owner's decision to keep them.

**The minimisation guard:** store the name exactly as published and nothing further. No
enrichment, no inference, no cross-source linking of a natural person, and keys remain
NIF-only. We never make an individual easier to profile than the source already does.

| Source | Rule |
|---|---|
| **BDNS** | `beneficiario` beginning `*` -> individual -> **dropped, never persisted** |
| **BOE** | **All awardees kept.** The ~4% with masked NIFs have no usable key -> "unidentified recipient" |

**The BDNS rule is verified safe:** across 2,622 records from six days spanning 2025 and 2026, **zero** masked records had an organisation-like name. Masking there means natural person.

**What that verification does not cover: the converse.** "Masked implies natural person" is
not "unmasked implies organisation", and that direction was never tested until now. Measured
2026-09-13 against live BDNS (12 days, 205,485 records received, 29,413 surviving
organisations — see `08-measurements.md`): **29 of those 29,413 organisations (0.099%)**,
and **29 of the 205,485 records received (0.014%)**, are foreign natural persons that BDNS
publishes with full name and surname and **without** the `*` mask. Five distinct identifier
forms, all foreign (an Italian *codice fiscale*, a 9-digit numeric id, a 10-digit numeric id,
a Georgian id, a zero-padded 10-digit id), concentrated in 2 of the 12 sampled days. None
begins with `*`, so `es_persona_fisica` — the boundary filter — passes every one of them as
an organisation: they reach L0, parse as valid grant records with `nif_beneficiario = None`,
and are stored with the person's full name in the raw beneficiary field, today, in
production.

**Owner's decision (2026-09-13, `PLAN.md` §O1): they are kept, with the name.** Reason, in
the owner's own terms: this is information needed to trace where the money went and who —
person or company — received it.

**This does not reverse the governing principle above; it applies it.** That principle
reads: "Never store what the source chose to withhold; never withhold what the source
published under a statutory transparency duty." BDNS **published** these 29 names — it did
not choose to withhold them the way it withholds a masked record. What was wrong was the
belief that the `*` mask alone captured every natural person; the correction is to that
belief, not to the rule.

**What stays absolute, restated:** never unmask a record BDNS chose to mask; never
re-identify one; never store what the source withheld. A `beneficiario` beginning `*` still
never reaches L1, and a masked record recovered by other means is still `PersonaFisicaEnL1`
territory — a raw abort, never a quarantine, because a quarantined row is still persistence.
The minimisation guard above is unchanged, word for word: the name is stored exactly as
published and nothing further — no enrichment, no inference, no cross-source linking of a
natural person, and keys remain NIF-only where a NIF exists.

**Affirmed, not overclaimed:** this is 29 **found**, in a 12-day sample — not a claim that 29
is the total, nor that these five identifier forms are the only ones a natural person can
arrive under unmasked.

**The BDNS rule must not be applied to BOE:** dropping masked awardees there would delete
real contract awards — `Supeim, S.L.` is a limited company carrying the masked NIF
`****6112*` — and would withhold spending the state publishes by law.

**Per-day discard counts are recorded**, so coverage is stated rather than silent:
*"of 2,147,632 records on 2025-12-01, N were individual beneficiaries excluded by scope."*

**That N no longer needs estimating: the whole day has been paginated and counted**
(unit 6 task 6, 2026-09-14). 2025-12-01 was swept end to end — 215 pages at
`pageSize=10000`, 2,147,632 records received — and `paginas_redactadas.cobertura` balanced it:

| 2025-12-01, measured end to end | |
|---|---|
| records received (`totalElements`) | **2,147,632** |
| **N — masked individuals excluded by scope** | **2,143,341** |
| **organisations surviving into L0** | **4,291 = 0.1998%** |

The same sweep measured the year's largest day, 2025-11-03: 220 pages, 2,199,126
received, **4,596 organisations (0.209%)**, 2,194,530 discarded.

**Two earlier figures occupied this sentence, and both ran long — each for its own
reason.** They are kept here because the pattern matters more than either number:

- **2,013,406** was the day's `finalidad=15` count, which is not what the scope rule
  discards — the rule drops every `beneficiario` beginning `*`, in every `finalidad`.
  It silently equated "individual" with "transport subsidy", and implied 134,226
  survivors.
- **~30,000** (the 1.385% below) corrected that by ~4x, but was measured over **20,000
  records: pages 0 and 100**. Page 0 heavily over-represents organisations — of that
  sample's 277 organisations, 276 were on page 0 — so the extrapolation runs **~7x
  long** against the measured 4,291.

The lesson is not carelessness; it is that **a mega-day cannot be sampled by page**: the
organisation share falls with offset depth, which `04-sync.md` had already measured (page
0 of 2025-11-03 carries 337 organisations per 10,000, page 100 carries 10). Any per-day
share quoted from a page sample must say which pages, and prefer the end-to-end count now
that one exists.

> **Consequence that must appear in the UI:** the headline is never "total 2025 grants". It is "total 2025 grants **to organisations**", with the excluded individual total published beside it.

**Accepted irreversibility:** filtering before L0 means a misclassified record needs a re-fetch to recover. Measured risk is effectively zero for BDNS.
