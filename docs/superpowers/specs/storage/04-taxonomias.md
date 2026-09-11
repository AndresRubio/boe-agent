# Taxonomies

## Grants: `finalidad`

21 policy areas matching the PGE spending categories. **100% coverage, verified on both entities** — 2026 convocatorias (coded sum equals total, both "unknown" buckets empty) and 2025 concesiones (19,692,438 of 19,692,438, **0 uncoded**), including concessions under calls published years earlier.

Stored **denormalised** on the grant row rather than joined at query time, because the API cannot answer year-scope aggregates: `finalidad=15` over 2025 failed five attempts at a 300-second timeout. Aggregation has to live in our store.

Nullable plus an invariant is defensive: an uncoded record surfaces as a failing assertion, never as a silently missing slice.

Reference tables loaded from the 8 BDNS taxonomy endpoints — `finalidades` (21), `instrumentos` (6), `actividades` (22 CNAE sections), `regiones` (NUTS tree), `beneficiarios` (5), `objetivos` (186), `reglamentos` (9), `sectores` (24). These return a **bare JSON array**, not the paged envelope.

### Distribution

2025 concesiones: transporte 12,403,428 (**63.0%**) · agricultura/pesca 2,555,645 · educación 1,668,750 · comercio/turismo/PYMEs 598,511 · cultura 461,317 · servicios sociales 331,614 · defensa 1,287.

The transporte slice is the Canarias/Baleares/Ceuta/Melilla resident air-travel discount — ~100% individual beneficiaries at median EUR 88.50 — and is discarded by the individual-exclusion rule. It alone explains the 2025 volume anomaly.

> **Record counts are not euros.** Sampling 2026-09-01..11 by amount: cultura 736 grants/EUR 33.7M · servicios sociales 820/EUR 12.8M · educación 238/EUR 9.0M · **sanidad 25/EUR 672k · defensa 0**. Health and defence are funded through budgets and contracts, not subsidies — so grants alone systematically misrepresent government priorities. This must be stated wherever a priorities chart appears.

## Contracts: CPV, as published

100% coverage via `<materias_cpv>`. Stored verbatim, never mapped to `finalidad`.

Sampled divisions: 50 repair/maintenance (20) · 45 construction (12) · 72 IT services (11) · 71 engineering (10) · 79 business services (8) · 90 environmental (7).

## The common axis: `dominio_politica` (derived)

CPV says what was **bought**; `finalidad` says what the money is **for**. A crosswalk cannot be faithful — CPV 45 is construction whether the building is a hospital, a school or a barracks — and would manufacture a cross-ledger chart that looks comparable and is not.

Instead `dominio_politica` is derived from the **contracting body**: a contract let by Ministerio de Sanidad is health spending whatever it purchased. A small, stable, auditable mapping of ~22 state buyers against 21 policy areas, **published as data**.

**Stated limitation:** cross-cutting buyers break it. Hacienda procures IT for the whole administration; Defensa builds housing. Those land in the buyer's domain, not the beneficiary's. For a 99.5% state-level corpus with ~22 buyers the error is bounded and inspectable — unlike a CPV crosswalk, where it would be spread across thousands of codes and invisible.
