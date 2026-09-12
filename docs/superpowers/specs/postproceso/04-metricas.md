# Metrics

What is computable from the agreed schema, and what was deliberately given up.

## Concentration — both ledgers

- **Recipient concentration per body**: top-1 / top-3 share, HHI. Cruz Roja's largest single funder supplied EUR 7.95M of its EUR 33.4M in 2026 YTD
- **Funder dependency per recipient**: share of an entity's money from one body
- **Repeat pairs**: same body -> same recipient across periods

## Timing — BDNS only

- **`retraso_publicacion` per body**, against the LGS statutory deadline. Population
  figures withdrawn 2026-09-12 as unreproducible (see `ingestion/08-measurements.md`);
  measure per award month and mark truncation. **A statutory compliance metric must not
  be published on figures that cannot be reproduced.**
- **Month-end and year-end concentration**. 2025-12-01 alone carries 2,147,632 awards (verified 2026-09-12); Nov+Dec 2025 together **9,280,724** (3,203,308 + 6,077,416, measured 2026-09-12 — the earlier 7.15M was wrong). Both figures count records the no-individuals rule discards; the store would hold roughly 134k for 2025-12-01

## Composition

- Money by `tipo_entidad` — empresa / sin_animo_lucro / administracion / otros
- Money by `finalidad` (grants) and `dominio_politica` (both)
- Money by `nivel1` — ESTATAL / AUTONOMICA / LOCAL
- Money by `instrumento`, using `ayuda_equivalente`

## Award route — grants

Direct-award share by level. **Gated on [03](03-clasificacion.md)** — no labelled set, no publication.

## Contracts — BOE

- **Procedure mix**. Sample: 52% Abierto, 23% Abierto simplificado, 3% Negociado con publicidad. *Negociado sin publicidad* is a named risk indicator in CNMC guidance and the EU anti-corruption literature
- **Deserted-lot rate per body** — `BOE-B-2026-24087` announced 22 lots and awarded 13. Procurement that failed to attract a bidder
- **Cross-ledger entity overlap** — 10% of sampled awardees also received grants. Eurostar Mediagroup S.L. holds a state contract and EUR 632k in grants

## Data quality, published as first-class numbers

Quarantine rate · unattributed share · `sin_clasificar` share · `sin_determinar` share · soft-flag rate (`ayuda_equivalente > importe`) · per-day discard counts · reconciliation delta against `grandesbeneficiarios`.

## Removed by decision 16

**Single-bidder rate** (measured 33.1%), the **10x spread across ministries** (Sanidad 64.7% down to Interior 6.1%), **PYME participation**, and **award-vs-lowest-offer spread**.

These were the strongest findings in the contracts corpus and BDNS cannot supply them. Recorded so the absence is a decision on the record, not a mystery. Restoring them means storing `numero_ofertas_recibidas` and `numero_ofertas_pymes` — two integers per lot, no bidder identities.

## The caveat that must accompany any priorities chart

**Record counts are not euros, and grants are not spending.**

Sampling 2026-09-01..11 by amount: cultura 736 grants / EUR 33.7M · servicios sociales 820 / EUR 12.8M · educación 238 / EUR 9.0M · **sanidad 25 / EUR 672k · defensa 0**.

Health and defence barely appear because they are funded through budgets and contracts, not subsidies. Any "government priorities" figure drawn from grants alone is systematically wrong in a known direction, and must say so where it is displayed.
