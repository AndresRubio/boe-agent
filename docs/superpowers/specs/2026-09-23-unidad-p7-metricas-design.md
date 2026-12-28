# Unit P7 — Metric views, each chained to its companions. Design, 2026-09-23

S8 drew the line: *"S8 publishes no metric. It publishes the two populations a metric
would be computed over, and the companions every metric will have to carry. P7 publishes
the metrics and enforces the carrying."* This unit builds the metrics `04-metricas.md`
lists as computable today, on top of `v_concesion_rollup`, `v_adjudicacion` and the
dimensions, and makes the carrying structural: every metric view names its `libro`, the
reporter cannot print a metric without printing that libro's `v_cobertura` rows after it,
and no metric view defines a coverage figure of its own.

Zero live requests were spent on this document. Every figure is a read-only `SELECT`
over the dev database on 5433 (January 2025 BDNS, 41,170 current grants, 421 convocantes,
27,374 entidades; one BOE day, 7 contracts, 7 órganos), taken 2026-09-23. Nothing was
written.

Spec: [`postproceso/04-metricas.md`](postproceso/04-metricas.md);
[`postproceso/IMPLEMENTATION-ORDER.md`](postproceso/IMPLEMENTATION-ORDER.md) §P7;
[`2026-09-22-unidad-s8-vistas-design.md`](2026-09-22-unidad-s8-vistas-design.md) §2, §4.

---

## 1. The population, measured 2026-09-23 on January 2025

### 1.1 Concentration per convocante (`v_concesion_rollup`, `ayuda_equivalente`)

The recipient key is the entidad key (`'nif:' || nif` or `'idp:' || id_persona`), so the
no-NIF bucket is one recipient per `idPersona`, never one lump.

| | value |
|---|---:|
| convocantes with money | 421 (0 rollup rows without a convocante) |
| convocantes with one recipient (top-1 = 100%, HHI = 10,000) | 126 of 421 |
| convocantes with HHI > 2,500 | 277 of 421 |
| median HHI | 3,926 |

The five largest by money:

| convocante_id | recipients | € | top-1 | top-3 | HHI |
|---:|---:|---:|---:|---:|---:|
| 122 | 1 | 81,191,992 | 100.0% | 100.0% | 10,000 |
| 240 | 235 | 55,864,197 | 3.7% | 10.1% | 103 |
| 133 | 8,894 | 47,928,329 | 27.0% | 27.1% | 733 |
| 135 | 59 | 40,848,393 | 21.7% | 53.5% | 1,200 |
| 234 | 274 | 31,225,204 | 3.5% | 8.4% | 130 |

One month is not a concentration finding: convocante 122's single recipient is one
month's single call. The view serves the numbers with their populations; the reading is
the analyst's.

### 1.2 Funder dependency per recipient

27,374 recipients; 26,501 (96.8%) received from exactly one convocante in the month, so
"share from the largest funder" is 100% for almost everyone on a one-month base. The view
exists because the backfill will change that; the January value is a floor, not a figure.

### 1.3 Repeat pairs

28,263 distinct (convocante, recipient) pairs; 3,968 carry more than one grant. Across
periods the count is 0, by construction: one award month is loaded. The view counts
distinct award months per pair and the test seeds two months.

### 1.4 Composition, `ayuda_equivalente` (grants) and `importe_adjudicacion` (contracts)

| axis | values (€) |
|---|---|
| `tipo_entidad` | empresa 355,613,728 · administracion 211,344,326 · sin_animo_lucro 130,720,870 · sin_clasificar 27,602,659 · otros 8,265,398 (only grants whose NIF has an `entidad` row) |
| `nivel1` | ESTADO 294,316,746 · AUTONOMICA 220,368,356 · LOCAL 215,233,494 · OTROS 3,810,739 |
| `instrumento` | 1 SUBVENCIÓN 694,230,815 · 2 PRÉSTAMO 20,494,260 (importe 107,262,248) · 4 GARANTÍA 18,497,709 (importe 174,437,708) · 5 · 7 |
| `dominio_politica` (contracts) | 10 → 2,157,000 · 16 → 124,243.67 · 0 → 84,125 · 2 → 76,047.78 · 11 → 50,160 · 3 → 12.06 |

`finalidad` is not computable: `concesion` has no such column (S8 §4.2), so "money by
`finalidad`" stays absent, named. `ayuda_equivalente` and never `importe`, per S8: for
PRÉSTAMO and GARANTÍA the two differ by 5–9×.

### 1.5 Timing: day-of-month concentration

Grant money by award day, January 2025: day 27 €101.3M (397 grants) · day 1 €79.0M
(1,585) · day 22 €59.8M · day 20 €51.9M · day 29 €45.6M. The last calendar day (31) holds
992 grants. "Month-end concentration" is served as euros in the last 1 and last 3 calendar
days of each award month against the month's euros, never as a claim about why.

### 1.6 Contracts, and what is not there

7 current contracts, 7 órganos, one each, €2,491,588.51; largest `Q2828001D` €2,157,000
(dominio 10). Cross-ledger overlap: 0 of 7 awardee NIFs have an `entidad` row. Procedure
mix, deserted lots and the decision-16 removals are not computable from `contrato`
(S8 §4.2) and are named absent, not zero. The award-route share is gated on P4/P5.

---

## 2. What P7 builds — migration `0019`

Every view is plain (S8 §5 measured plain views as adequate), named `v_metrica_*`, and
carries a `libro` column (`'concesiones'` or `'contratos'`) as its first column. That
prefix and that column are what the enforcement reads.

| view | grain | columns after `libro` |
|---|---|---|
| `v_metrica_concentracion_convocante` | one row per convocante with current grants | `convocante_id, concesiones, beneficiarios, euros, euros_top1, euros_top3, hhi` (`hhi` = Σ share² × 10,000, `numeric`) |
| `v_metrica_dependencia_beneficiario` | one row per recipient key | `clave, concesiones, convocantes, euros, euros_convocante_principal, convocante_principal` |
| `v_metrica_pares_repetidos` | one row per (convocante, recipient) | `convocante_id, clave, concesiones, meses_distintos, euros` |
| `v_metrica_composicion` | tall: one row per (eje, valor) | `eje ∈ {tipo_entidad, nivel1, instrumento, dominio_politica}, valor text, filas, euros`; grants axes over `v_concesion_rollup` (+ `entidad` for `tipo_entidad`, only joined rows; the rest is `beneficiario sin fila en entidad` in `v_cobertura`), contracts axis over `v_adjudicacion` |
| `v_metrica_fin_de_mes` | one row per award month | `mes, concesiones, euros, euros_ultimo_dia, euros_ultimos_3_dias` |
| `v_metrica_concentracion_organo` | one row per órgano with current contracts | `nif_organo, contratos, adjudicatarios, euros, euros_top1, hhi` (the masked/NULL awardee keys count as their own recipient each; `adjudicatario_sin_clave` rows are excluded from the recipient count and their euros reported in `euros_sin_clave`) |
| `v_metrica_solapamiento` | one row per NIF present in both ledgers | `nif, contratos, euros_contratos, concesiones, euros_concesiones`; two columns, never summed |

> *2026-09-24, unit P7b: these two views read `nif_adjudicatario` as stored; migration
> `0025` re-creates both with `upper(nif_adjudicatario)`, the awardee identity F1 and P3b
> already use. See [the P7b design](2026-09-24-unidad-p7b-nif-adjudicatario-design.md).*

Shares are served as pairs (`euros_top1`, `euros`), not as percentages, so the
reporter computes the ratio and carries the population name, the same rule `v_cobertura`
follows. `hhi` is the one derived number because it has no pair form.

### 2.1 The enforcement

1. `tests/db/test_metricas_esquema.py` enumerates `information_schema.views` for
   `v_metrica_%` and asserts each has `libro` first and that every distinct `libro` value
   it serves has at least one `v_cobertura` row. A metric view without the column, or with
   a libro that has no companions, fails the suite.
2. `comandos/metricas.py` (fifteenth entry point, read-only, through `db/lectura.leer`)
   prints each view and, immediately after each one, the block
   `compañeras [<libro>]:` with that libro's `v_cobertura` rows (`ventana IS NULL`) in the
   `numerador/denominador = % [poblacion]` form of `comandos/cobertura.py`. A metric block
   without its companions block is a failing test.
3. No metric view defines a coverage figure. A text test asserts `0019` contains no
   `FILTER (WHERE … IS NULL)` over `nif_beneficiario`, no `resuelta_en`, no
   `registros_descartados`, the predicates that belong to `v_cobertura`.
4. The composition block is printed under the fixed caveat
   `AVISO_PRIORIDADES` (`04-metricas.md`: record counts are not euros, grants are not
   spending; health and defence are funded through budgets and contracts). The test asserts
   the caveat precedes the composition rows.

---

## 3. Done when — falsifiable, each with its mutation

| # | Criterion | Mutation that must turn it red |
|---|---|---|
| **P7-C1** | Per convocante, `euros_top1 + …` are consistent: on a seeded convocante with recipients {60, 30, 10}, `euros_top1 = 60`, `euros_top3 = 100`, `hhi = 4,600`; a no-NIF recipient counts by `idPersona`, not merged. | Key recipients by `nif` only → the two `idp:` recipients merge, `beneficiarios` red. Compute HHI on counts instead of euros → 4,600 ≠ red. |
| **P7-C2** | `meses_distintos` counts award months: a pair seeded in two months reads 2. | Count rows → red. |
| **P7-C3** | `v_metrica_composicion` uses `ayuda_equivalente` and its `tipo_entidad` axis sums only joined rows: seed one grant whose NIF has no `entidad` row → absent from the axis, present in `nivel1`. | Use `importe` → red on a PRÉSTAMO row. `LEFT JOIN` with `coalesce(tipo, 'sin_clasificar')` → red (it would redefine the companion). |
| **P7-C4** | Every `v_metrica_*` view has `libro` first and its libro has companions (schema test). | Drop `libro` from one view → red. |
| **P7-C5** | The reporter prints `compañeras [concesiones]:` after every grants view and `[contratos]` after every contracts view, and the caveat before composition. | Delete the companions block → red; move the caveat below → red. |
| **P7-C6** | `0019` defines no coverage predicate (text test). | Add a `no atribuidos` count to a view → red. |
| **P7-C7** | `AGENTS.md` says fifteen; guard observed failing first. | — |
| **P7-C8** | `0001`–`0018` byte-identical. | — |

## 4. Decisions
### Irreversible once `0019` is applied
- **DP7-1** the `v_metrica_` prefix and the leading `libro` column are the contract the
  enforcement reads.
- **DP7-2** money is `ayuda_equivalente` for grants and `importe_adjudicacion` for
  contracts, served as pairs; `hhi` on euros, ×10,000.
- **DP7-3** recipients are keyed as `entidad` is (`nif:` / `idp:`).
### Reversible
- **DP7-4** plain views; materialisation is a later measurement. *(Measured and taken 2026-12-28 for the pages only: O-28, PROGRESS.md §136, `0048`.)*
- **DP7-5** the fifteenth entry point, with no flags added to `cobertura`.
- **DP7-6** month-end is "last 1 and last 3 calendar days".

## 5. What this design cannot prove
- That HHI over one month means anything; the views exist for the backfilled years.
- The award-route share, procedure mix, deserted lots, `finalidad`: absent by construction
  and named so in the reporter (`no computable: …` lines, tested).

## 6. Provenance
`SELECT`s on 5433, 2026-09-23.

> *Addendum 2026-09-23, after the build: the review's finding that a contract with no
> `nif_organo` had no `v_cobertura` companion is closed by `0020_companera_comprador.sql`,
> which redefines `v_cobertura` with the row `contratos / contrato sin comprador`. It is not
> in `0019` because P7-C6 forbids any coverage predicate there.*
