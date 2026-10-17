# Storage decisions (step 2)

| # | Decision |
|---|---|
| 11 | **Contract grain is anuncio -> lote -> adjudicación.** Unawarded lots retained with a nullable award. **Amended 2026-09-22:** the grain survived and the two tables did not (see below). |
| 12 | **CPV stored as published; a derived `dominio_politica` from the buyer provides the common axis.** No CPV -> finalidad crosswalk. |
| 13 | **`finalidad` denormalised onto the grant row**, nullable, with an invariant asserting 100% coverage. |
| 14 | **Source-derived columns keep Spanish names**; system/lineage columns are English. |
| 15 | **`ayuda_equivalente` is the authoritative aggregate column.** `importe` is detail-only, excluded from the rollup view, enforced by a CI test. **Corroborated from outside 2026-09-13**: BDNS's own `grandesbeneficiarios` aggregate matches a sum of `ayudaEquivalente` in 19 of 19 (entity, year) cells and a sum of `importe` in 17 of 19 (see [02-importes.md](02-importes.md) §Corroborated). |
| 16 | **Winners and final amounts only.** Losing-bid values and offer counts are not stored. **Reaffirmed by the owner 2026-09-17**, after unit 8 had shipped `ofertas_recibidas` in `contrato`, in their own terms: *"I do not want to track bids, I only want final winner or consolidated assignations; the intention is to know how money is assigned and who, not to track how bids evolve"*. See below. *2026-09-25 (unit S6b): the two closed sets widened by exactly four names, for the award procedure and the contract type, which describe the buyer and not the bids; see below.* |
| 17 | **BOE stays in v1**, on a narrower rationale than before. |
| 18 | **`forma_juridica` (objective) and `tipo_entidad` (derived)** are separate columns. **Corrected 2026-09-13**: this row previously said "`Q` and `V` resolve via a curated exception list"; that premise does not survive measurement for `V` (420 distinct NIFs in 12 days, only 16 repeat, 71.1% of `V`'s money in single-film companies that mint a new NIF each time) and `tipo_entidad` is **out of scope for unit 5** entirely (no curated-list data directory exists, no code path to fill it). `Q` resolves better via a curated list (25 NIFs -> 95% of `Q`'s money, measured) but that is a design note for P1, not something built here. See [03-entidades.md](03-entidades.md) §Mapping and `PLAN.md` D-1 (open, owner's decision). *(2026-10-16, E13: the open question is unit 5's `_medido.md` D-1, with its four options; the plan's D-1 only records that the curation premise is refuted. Both are copied in [`../../notas-citadas/unidad-5-entidades/`](../../notas-citadas/unidad-5-entidades/).)* *2026-09-22: built by P1. Migration `0016` adds `entidad.tipo_entidad` (five literals, `sin_clasificar` the unknown), filled from two CSVs in `src/boe_agent/datos/` by `proyectar_entidades`; the curated `Q` list is twenty NIFs and on January 2025 its top-25 equivalent resolves 59.05% of `Q`'s money, not 95%; `V` is `sin_clasificar` by an explicit row, D-1 still open.* |

## 11 - contract grain

One announcement can carry many lots, many awards, and one winner across several lots. `BOE-B-2026-24087` announced 22 lots and awarded 13, with ALEXANDER MEDITERRANEA S.L.U. taking seven and Acaso Integra S.L. four. Two awardees are autónomos with masked NIFs.

There is **no announcement-level total**: `13. Valor de las ofertas:` is only a heading.

Unawarded lots are retained because 9 of 22 deserted is an audit signal, and L0 filtering is already irreversible: dropping them now would lose the deserted-lot rate per body for good.

Never expose a raw `count(*)`: always "13 awards across 22 lots in 1 announcement".

BDNS needs no equivalent, because a `concesión` is already one award.

> **Amended 2026-09-22 (unit S7).** `anuncio` and `lote` are **not tables and never were**.
> Decision 16's reaffirmation collapsed the pair into a single `contrato` row per award
> (`migraciones/0010_l1_contratos.sql`), keeping `documento_id` and `lote` as columns, so
> the *grain* above still holds while the wording of this row does not. Two consequences
> went unrecorded at the time: `contrato.adjudicatario_raw` is `NOT NULL`, so *"unawarded lots
> retained with a nullable award"* has no row shape to live in as written; and **the buyer
> fell out with the bid fields**: no table had `nif_organo` until `0013`'s `ALTER
> TABLE`.
> `01-model.md` carries the full amendment.

## 16 - winners only

Dropped: `valor_oferta_mayor_coste`, `valor_oferta_menor_coste`, `numero_ofertas_recibidas`, `numero_ofertas_pymes`.

**What this costs, recorded deliberately:** the single-bidder rate (measured 33.1%), the 10x spread across ministries (Sanidad 64.7% down to Interior 6.1%), PYME participation, and award-vs-lowest-offer spread. These were the strongest findings in the contracts corpus and BDNS cannot supply them.

`es_pyme` survives because it describes the **winner**, not the bidders.

## Decision 16, reaffirmed 2026-09-17 — and the column it removed after the fact

**Unit 8 stored `ofertas_recibidas` anyway.** `migraciones/0010_l1_contratos.sql` shipped
2026-09-17 with an integer column for the offer count, a `contrato_ofertas_positivas`
CHECK calibrated from the corpus, and the field on `parseo.anuncios.Contrato`. Decision 16
names `numero_ofertas_recibidas` explicitly as dropped. Nothing went red, because nothing
tested it.

**How it got in matters more than the column.** The unit argued the exclusion from a
*measurement* it made itself (the three `Valor de las ofertas` fields are incommensurable:
4 of 29 have a selected offer above the "highest" one), and that measurement covers
`mayor coste` and `menor coste` and **stops there**. An offer *count* is a plain comparable
integer, so the unit's own reasoning argued for keeping it. It then found corroboration in
[`../ingestion/05-scope-rules.md`](../ingestion/05-scope-rules.md), which listed
"single-bidder by ministry (BOE)" among the headline metrics. Decision 16 had invalidated
that sentence and nobody had amended it, so two sources that looked independent agreed
because both were downstream of the same gap.

**The fix.** The column, the CHECK and the field were removed on 2026-09-17. Editing
`0010` in place was legal because it had not been applied to any persistent database.
The stale sentence in `05-scope-rules.md` is amended. The rule is now enforced as a
**closed set in two places**, not as a ban on particular names:

- `tests/parseo/test_anuncios.py::TestL1NoLlevaNadaDeLaPuja` pins `Contrato._fields` exactly
- `tests/db/test_contratos_esquema.py::TestLaTablaNoTieneColumnaParaLaPuja` pins `contrato`'s
  columns from `information_schema`, because a migration can add one without touching `Contrato`

The previous guard was a blacklist of field names containing `mayor`, `menor`, or equal to
`importe`. A mutation on 2026-09-17 showed that it passes `ofertas_pymes`, the fourth field
decision 16 names. A blacklist only forbids the names someone thought of.

**What it costs is unchanged and already recorded** in
[`../postproceso/04-metricas.md`](../postproceso/04-metricas.md) §*Removed by decision 16*:
the single-bidder rate (33.1% measured), its 10x spread across ministries, PYME
participation. `l0_documentos` keeps the exact bytes, so restoring them takes an
`ALTER TABLE ... ADD COLUMN` in a new migration and a re-parse, with no re-fetch.

## Decision 16, widened 2026-09-25 (unit S6b) — the procedure and the contract type are not bid data

The two closed sets that enforce this decision each gained **exactly four names**:
`procedimiento_codigo`, `procedimiento_raw`, `tipo_contrato_codigo` and `tipo_contrato_raw`.
They are `Contrato._fields` in `tests/parseo/test_anuncios.py::TestL1NoLlevaNadaDeLaPuja`
and `contrato`'s columns in `tests/db/test_contratos_esquema.py::TestLaTablaNoTieneColumnaParaLaPuja`,
the latter added by `migraciones/0026_procedimiento.sql`. Any other new name still turns
both red.

**Why these four are not bid data.** Decision 16 drops what describes the **bidders**: the
highest and lowest offers, the offer count and the SME offer count. The award procedure and
the contract type describe how the **buyer** contracted. The announcement's `<analisis>`
block publishes them once; they are the same for every bidder and are fixed before the
first offer. Decision 17 already names `procedimiento` as the competition signal BOE keeps.

Both are stored raw, code and label as published, with no mapping and no CHECK on the
code, because one BOE day showed two procedure codes and the empty one (the owner's
decision 4, S6b §6). Design: [`../2026-09-25-unidad-s6b-procedimiento-propuesta.md`](../2026-09-25-unidad-s6b-procedimiento-propuesta.md).

## Decision 16, widened 2026-10-16 (A2 + A3) — what was bought, and whether the winner is an SME

The same two closed sets gained **exactly three names**: `cpv_codigos`, `cpv_raw` and
`es_pyme`, added to `contrato` by `migraciones/0034_cpv_pyme.sql`. `es_pyme` is the one this
decision already kept: it describes the **winner**. CPV describes the **object** bought,
published once per announcement in `<analisis>/<materias_cpv>` and the same for every bidder.
The bidders' SME count (`Número de ofertas recibidas de PYMEs`) stays out. `es_pyme` is `true`
or `NULL`, never `false`: the BOE prints «El adjudicatario es una PYME.» when the flag is set and
nothing otherwise, so `NULL` means *the announcement does not say* (the owner, 2026-10-16).
Design: [`../2026-10-16-unidad-a2-a3-cpv-pyme-design.md`](../2026-10-16-unidad-a2-a3-cpv-pyme-design.md).

## 17 - BOE stays, on a narrower rationale

BOE 5A was originally included *because* it supplied competition metrics absent from BDNS. Decision 16 removes those, so the case is restated:

- Contracts are a distinct instrument: 10% of sampled awardees also received grants, which is the cross-instrument link the project exists to surface
- `procedimiento` remains a genuine competition signal; *negociado sin publicidad* is a named risk indicator in the CNMC guidance and EU anti-corruption literature. Sample: 52% Abierto, 23% Abierto simplificado, 3% Negociado con publicidad
- CPV says what was bought, 100% coded
- Buyer identity comes with a NIF, which BDNS lacks entirely

~12,200 records for 2025 against BDNS's 19.7M, with a parser already specified and proven against both templates. BOE is cheap and complements BDNS, though it is not irreplaceable.

## Amendment to decision 3 - hard vs soft invariants

Decision 3 said quarantine on invariant failure. Two tiers are needed:

- **Hard** -> quarantine: no awardee, awardee/value count mismatch, unknown heading label
- **Soft** -> keep, flag, publish the flag rate: `ayuda_equivalente > importe`

Without the split, a record with a usable award but one suspect secondary field would be discarded entirely.

Decision 16 removed the BOE soft cases (the inconsistent offer values in `BOE-B-2026-29376` are no longer stored), leaving `ayuda_equivalente > importe` as the only soft check. **Decided in the absence of an explicit answer, and flagged here for review.**
