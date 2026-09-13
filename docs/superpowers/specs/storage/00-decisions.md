# Storage decisions (step 2)

| # | Decision |
|---|---|
| 11 | **Contract grain is anuncio -> lote -> adjudicación.** Unawarded lots retained with a nullable award. |
| 12 | **CPV stored as published; a derived `dominio_politica` from the buyer provides the common axis.** No CPV -> finalidad crosswalk. |
| 13 | **`finalidad` denormalised onto the grant row**, nullable, with an invariant asserting 100% coverage. |
| 14 | **Source-derived columns keep Spanish names**; system/lineage columns are English. |
| 15 | **`ayuda_equivalente` is the authoritative aggregate column.** `importe` is detail-only, excluded from the rollup view, enforced by a CI test. **Corroborated from outside 2026-09-13**: BDNS's own `grandesbeneficiarios` aggregate matches a sum of `ayudaEquivalente` in 19 of 19 (entity, year) cells and a sum of `importe` in 17 of 19 — see [02-importes.md](02-importes.md) §Corroborated. |
| 16 | **Winners and final amounts only.** Losing-bid values and offer counts are not stored. |
| 17 | **BOE stays in v1**, on a narrower rationale than before. |
| 18 | **`forma_juridica` (objective) and `tipo_entidad` (derived)** are separate columns. **Corrected 2026-09-13** — this row previously said "`Q` and `V` resolve via a curated exception list"; that premise does not survive measurement for `V` (420 distinct NIFs in 12 days, only 16 repeat, 71.1% of `V`'s money in single-film companies that mint a new NIF each time) and `tipo_entidad` is **out of scope for unit 5** entirely (no curated-list data directory exists, no code path to fill it). `Q` resolves better via a curated list (25 NIFs -> 95% of `Q`'s money, measured) but that is a design note for P1, not something built here. See [03-entidades.md](03-entidades.md) §Mapping and `PLAN.md` D-1 (open, owner's decision). |

## 11 - contract grain

One announcement can carry many lots, many awards, and one winner across several lots. `BOE-B-2026-24087`: **22 lots announced, 13 awarded**, ALEXANDER MEDITERRANEA S.L.U. taking seven and Acaso Integra S.L. four. Two awardees are autónomos with masked NIFs.

There is **no announcement-level total** — `13. Valor de las ofertas:` is only a heading.

Unawarded lots are retained because **9 of 22 deserted is an audit signal**, and L0 filtering is already irreversible — drop them now and a deserted-lot rate per body is gone forever.

Never expose a raw `count(*)`: always "13 awards across 22 lots in 1 announcement".

BDNS needs no equivalent — a `concesión` is already one award.

## 16 - winners only

Dropped: `valor_oferta_mayor_coste`, `valor_oferta_menor_coste`, `numero_ofertas_recibidas`, `numero_ofertas_pymes`.

**What this costs, recorded deliberately:** the single-bidder rate (measured 33.1%), the 10x spread across ministries (Sanidad 64.7% down to Interior 6.1%), PYME participation, and award-vs-lowest-offer spread. These were the strongest findings in the contracts corpus and BDNS cannot supply them.

`es_pyme` survives — it describes the **winner**, not the bidders.

## 17 - BOE stays, on a narrower rationale

BOE 5A was originally included *because* it supplied competition metrics absent from BDNS. Decision 16 removes those, so the case is restated:

- **Contracts are a distinct instrument** — 10% of sampled awardees also received grants, which is the cross-instrument link the project exists to surface
- **`procedimiento`** remains a genuine competition signal; *negociado sin publicidad* is a named risk indicator in the CNMC guidance and EU anti-corruption literature. Sample: 52% Abierto, 23% Abierto simplificado, 3% Negociado con publicidad
- **CPV** — what was bought, 100% coded
- **Buyer identity with a NIF**, which BDNS lacks entirely

~12,200 records for 2025 against BDNS's 19.7M, with a parser already specified and proven against both templates. Cheap and complementary rather than irreplaceable.

## Amendment to decision 3 - hard vs soft invariants

Decision 3 said quarantine on invariant failure. Two tiers are needed:

- **Hard** -> quarantine: no awardee, awardee/value count mismatch, unknown heading label
- **Soft** -> keep, flag, publish the flag rate: `ayuda_equivalente > importe`

Without the split, a record with a usable award but one suspect secondary field would be discarded entirely.

Decision 16 removed the BOE soft cases (the inconsistent offer values in `BOE-B-2026-29376` are no longer stored), leaving `ayuda_equivalente > importe` as the only soft check. **Decided in the absence of an explicit answer — flagged here for review.**
