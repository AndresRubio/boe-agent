# Amounts

## Grants: `ayuda_equivalente` is authoritative

BDNS ships two amount fields. They agree in **99.3%** of sampled records — and every divergence is a `GARANTÍA`:

```
GARANTÍA   importe 499,697.91   ayuda_equivalente 29,981.87   MAGNA GENERAL CONT (B86755121)
GARANTÍA   importe 400,000.00   ayuda_equivalente 40,000.00
GARANTÍA   importe 150,000.00   ayuda_equivalente 15,000.00   AGRICOLA HERMANOS
GARANTÍA   importe  17,500.00   ayuda_equivalente  1,750.00
```

For a guarantee the state has not handed over money — it has assumed risk. `importe` is the face value; `ayuda_equivalente` is the subsidy actually committed. On the first record, aggregating `importe` overstates public money by **16.7x**.

`ayuda_equivalente` is strictly better: identical in 99.3% of cases, correct in the 0.7% where they differ.

### Corroborated from outside, 2026-09-13

Until now this decision rested on this file alone. It now has a second, independent
source: **BDNS's own `grandesbeneficiarios` aggregate sums the same column.** Measured over
19 (entity, year) cells from four entities, `ayudaETotal` equals our sum of
`ayudaEquivalente` in **19 of 19, to the cent**, and our sum of `importe` in **17 of 19**
(`../ingestion/06-validation.md` §"Reconciling by the wrong column", with both misses and
their sizes). The administration aggregates by `ayudaEquivalente` too.

**Why that matters beyond being reassuring.** It converts the reconciliation invariant
from a check that could be implemented either way into one that only works one way, and it
turns the two divergences into a diagnostic: €1,415.00 on €154M and €264,464.91 on €762M
are exactly the size that gets excused as source rounding. Anyone summing `importe`
reconciles most entities and fails a patternless minority — the failure mode this
project's CI test against aggregating `importe` already exists to prevent, now with an
external witness.

### 2025 instrument mix

```
1  SUBVENCIÓN Y ENTREGA DINERARIA   19,640,832   99.74%
4  GARANTÍA                             24,785
5  VENTAJA FISCAL                       17,257
2  PRÉSTAMO                              9,182
6  APORTACIÓN FINANCIACIÓN RIESGO            2
7  OTROS                                  ~380   (by subtraction; id 3 does not exist)
```

Non-grant instruments are 0.26% of records — small, but they are exactly the ones where the wrong column is badly wrong.

### Enforcement

The Spanish naming rule costs a safety property: `importe` sits next to `ayuda_equivalente` looking more authoritative than it is. Replaced with mechanical enforcement:

1. `ayuda_equivalente` is documented as the aggregate column
2. The rollup view exposes only `ayuda_equivalente`; `importe` is available on the detail row
3. **A CI test asserts no aggregate query references `importe`**

### Soft invariant

`ayuda_equivalente > importe` should never hold. Violations are **flagged, not quarantined**, and the flag rate is published per body.

## Contracts: `valor_oferta_seleccionada` only

The losing bids are not stored ([decision 16](00-decisions.md)). `valor_oferta_seleccionada` is the sole contract amount.

This removed the only observed BOE data-quality contradiction — `BOE-B-2026-29376` declared a selected offer of EUR 28,126.00 against a "highest" of EUR 188.51. The award was always sound; the discarded fields were the nonsense.

## Cross-ledger

**Never sum `ayuda_equivalente` and `valor_oferta_seleccionada` into one total.** Different instruments, and incompatible source coverage — BOE 5A is 99.5% state-level while BDNS covers all three tiers.

Verified reference figure: **Cruz Roja Española (`Q2866001G`), 2025 — 1,290 grants, EUR 193,750,341.87**, identical under both amount columns (all straight subvenciones). 2026 YTD (measured 2026-09-11): 372 grants, EUR 33,443,097.41 — the count has since moved to 375 (measured 2026-09-13, still the same organisation under `nifCif=Q2866001G`), see `../ingestion/08-measurements.md`.
