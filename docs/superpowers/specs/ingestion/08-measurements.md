# Measurements

All verified against live sources on **2026-09-11**. Recorded so later work does not re-derive them.

## Entity identity

Cruz Roja Española (`Q2866001G`), 2026 YTD: **372 grants, €33,443,097.41** — 74% autonómica, 26% local, 0.02% state. Largest single funder €7.95M.

Those 372 records carry **42 distinct spellings** of one organisation. Names are unusable as keys.

**10% of sampled contract awardees also received grants** in the same period.

**Measured 2026-09-13, full history (`nifCif=Q2866001G`, paginated, 2022-01-01 ->
2026-09-10):** **5,867 grants**, **133 distinct spellings**, **one** `idPersona`, **one**
first token (`Q2866001G` itself) across all 5,867. By year: 2022 1,357 · 2023 1,345 · 2024
1,500 · 2025 1,290 · 2026 375. The 2026-YTD figure above (372 grants, 42 spellings) was
correct for that window and still is (2026-09-13: 375 grants, still exactly 42) — `nifCif` is
**not** scoped to the current year; it returns the entire history, and combines correctly
with `fechaDesde`/`fechaHasta` (see `02-api-bdns.md`). **Mojibake is five families, not
three:** `ESPA¿OLA` (81, `U+00BF`), `ESPAÃ¿OLA` (49, `U+00C3 U+00BF`), `ESPAÐOLA` (43,
`U+00D0`), `ESPAÃ‘OLA COMITÃ‰ ... VALENCIA` (9, `U+00C3 U+2018`/`U+2030`), `ESPAÃ?OLA` (4,
`U+00C3` + `?`). The spelling `ESPA&XD1OLA`, cited elsewhere in this spec set, **was not
found** in these 5,867 records — not a claim it never existed, only that it is not here.

## Unattributed recipients (BDNS, no extractable NIF)

Measured 2026-09-13, 12-day aggregate sample: **205,485 records received**, **29,413**
surviving organisations. **198 of those 29,413 (0.673%)** carry no extractable NIF — **80
distinct `beneficiario` strings** — which is **0.096%** of the 205,485 records received.
Concentrated by day: from 0% (three of the twelve days) to **5.26%** (2025-11-20, 144 of
2,739).

Composition, by first-token form (not "missing the first token" — all 198 carry one, just
not a Spanish NIF): long foreign numeric ids (development cooperation and international
bodies — a single foreign airline alone accounts for 114 records, the largest single
unattributed group), German fiscal numbers with slashes (emigrant associations, 21 records,
all from 2025-11-20), Spanish consular registry numbers for centres abroad, malformed Spanish
NIFs the regex correctly rejects (hyphenated, or an `I`-prefix the CIF pattern
`[A-HJ-NP-SUVW]` excludes), and the foreign natural persons unmasked (29 records — see below
and `05-scope-rules.md`).

**On 2025-11-20, the 144 no-NIF records are 31 distinct `idPersona`, 1:1** — BDNS already
separates them. See `../storage/03-entidades.md` "Unidentifiable recipients" and
`00-decisions.md` decision 2 (amended 2026-09-13) for the consequence: one entity per
`idPersona`, not one synthetic bucket, for BDNS.

## UTEs are rare in BDNS grants, not just in BOE contracts

Measured 2026-09-13: **5 of 29,413 BDNS grant organisations (0.017%)** carry a `U`-prefix
NIF — 5 distinct NIFs, each with a single record in the 12-day sample, no NIF repeating
across more than one of the 12 days. Total amount €63,278.10 of €1,050,988,328.33 sampled
(0.006%). `nifCif=U02560001` alone returns **180 records across the full history** — a real,
reproducible, non-synthetic population for exercising the UTE flag (`../storage/03-entidades.md`
§UTEs, `PLAN.md` D-7).

This is **32x rarer** than `../storage/03-entidades.md`'s earlier table (4 of 726 = 0.55%).
It is also a **different population** from `05-scope-rules.md`'s "2.4% of sampled awardees"
— that figure is BOE contract awardees (this file, "BOE 5A": `U` 4 among **167** full-NIF
prefixes summed from the awardee breakdown below — B 112 + A 48 + U 4 + Q 1 + F 1 + W 1 —
sampled out of 176 announcements; 176 is the announcement count, not the awardee
denominator), not BDNS grant beneficiaries, and does not transfer between the two.

## `Q`-prefix concentration (BDNS grants)

Measured 2026-09-13, 12-day sample: 297 of 29,215 NIF-bearing organisations (1.02%) carry a
`Q` prefix, 205 distinct NIFs, of which 25 (12.2%) repeat across more than one of the 12
days. Amount: €139,583,357.56, **13.3%** of the €1,050,988,328.33 sampled.

**Concentration that must be read alongside any coverage figure:** 1 NIF covers 50% of `Q`
money, 10 NIFs cover 90%, 25 cover 95%, 69 cover 99%. **A single record — an €85M grant to
IFMIF-DONES — is 60.9% of all `Q` money in the sample**; without it, `Q` is 5.2% of sampled
money (and `Q`+`V` together 9.4%, not 16.7%). 12 days is not enough to call that record
typical. See `../storage/03-entidades.md` §Mapping for what this means for curation.

## `grandesbeneficiarios`: current shape

Measured 2026-09-13 (two 5-record pages plus two `pageSize=1` counts — the full 148,916 rows
were not fetched):

- `totalElements` **148,916** (this file previously recorded 148,763; it has grown).
- Paginated exactly like `concesiones/busqueda` — same envelope (`content`, `totalElements`,
  `totalPages`, `last`, `number`, `size`, plus `empty`, `first`, `numberOfElements`,
  `pageable`, `sort`), `advertencia` present, `page=1` returns different `idPersona`s than
  `page=0`.
- **Record fields: `ayudaETotal`, `beneficiario`, `ejercicio`, `idPersona` — four, and no
  others.**
- `ejercicio` is still silently ignored: `ejercicio=2025` returns the same 148,916 as
  unfiltered.
- **No dedicated `nif` field — but the NIF is there**, as the first token of `beneficiario`,
  exactly as in `concesiones/busqueda`; the same extraction and the same 198/29,413
  exceptions apply. `idPersona` is also present, and is 1:1 with the NIF across the 12-day
  sample (measured on `concesiones/busqueda`, see above) — a second key for unit 6's
  reconciliation, not only one.
- A row is **(entity, `ejercicio`)**, not entity: page 0 shows `idPersona 17709693` twice,
  for `ejercicio` 2023 and 2024.
- The population without a Spanish NIF appears immediately — the first page's top rows are
  `999492366 CEDARE…`, `992281650001 CIIFEN`, `97241280151 FONDAZIONE WEWORLD-GVC ONLUS
  ITALIA`, `972307221 TRAVEL WEEKLY GROUP LTD` — the same unattributed population as above,
  not a margin case.

## Volumes

BDNS `concesiones` by award year: 2022 `1,129,129` · 2023 `1,151,075` · 2024 `1,204,002` · 2025 `19,692,438` · 2026 YTD `6,358,753`. All-time `29,535,397`. Nothing before 2022.

2025 by month: Jan `2,468,561` · Feb `1,584,529` · Mar `1,519,246` · Apr `766,814` · May `744,851` · Jun `830,316` · Jul `422,375` · Aug `514,429` · Sep `699,262` · Oct `861,341` · Nov `3,203,299` · Dec `6,077,415`.

2025 Q4 `10,142,055` vs 2024 Q4 `431,725` — 23x, same quarter.

2025 supporting streams: `convocatorias` 70,210 · `minimis` 690,899.

Other 2026 YTD streams: `convocatorias` 48,323 · `minimis` 227,519 · `partidospoliticos` 592 · `grandesbeneficiarios` 148,763 (all-time, as measured 2026-09-11; **148,916** measured 2026-09-13 — see "`grandesbeneficiarios`: current shape" above; the count grows, `ejercicio` still does not filter it).

Sampled award-day range: **1 to 2,147,632** records. Median ~4,472.

## Publication lag (2,000 January-2026 grants)

> **Withdrawn 2026-09-12. Do not reuse these figures.** They were: *min 21 d · max
> 221 d · zero published within 20 days. 31.8% at 8-30 d, 51.8% at 31-90 d, 12.5% at
> 91-180 d, 4.0% beyond 180 d.* They fail three ways. (a) A minimum of 21 days is
> incompatible with a bucket labelled 8-30 d. (b) The truncation table immediately
> below records median lags of 3 and 1 day for 2026-08 and 2026-09 — its own
> refutation of "zero within 20 days". (c) Measured 2026-09-12 (`fechaAlta` − `fechaConcesion`, page-0 sample of up to 1,000 records per day): 2026-09-03 gives
> min 0 · median 1 · max 8, reproducing the truncation table's 2026-09 row exactly.
> The bucket percentages also disagree with the table's 2026-01 median of 112 days.

Use the truncation table below as the measured source. Two mature 2025 days,
measured the same way: **2025-07-15** min 87 · median 206 · **max 416**; **2025-12-01**
min 147 · median 152 · max 280. The max of 416 exceeds the withdrawn figure of 221.

**What survives:** for months old enough not to be truncated, lag is long and widely
spread — median 111-112 days for 2026-01 and 2026-04. A forward watermark on award
date still misses a great deal. What does not survive is any specific min, max or
bucket share.

### 2026 truncation

| award month | records | median lag | days since month end |
|---|---|---|---|
| 2026-01 | 767,080 | 112 | 223 |
| 2026-04 | 708,132 | 111 | 134 |
| 2026-07 | 880,272 | 33 | 42 |
| 2026-08 | **43,931** | 3 | 11 |
| 2026-09 | 6,920 | 1 | 0 |

August shows 43,931 where preceding months average ~800,000 — **95% not yet published**. The median lag shrinking toward the present is the truncation signature.

## BOE 5A

~48.7 announcements per publication day -> **~12,200/year**. Mix: 63% formalización, 34% licitación, 2% corrección.

**99.5% state-level** — 436/438 sampled from ministries, zero regional, zero local. Top publishers: Defensa 155, Transportes 57, Transición Ecológica 34.

Templates: awardee root `12` in 156/176, root `5` in 20/176. Heading `Adjudicatarios:` stable in **176/176**.

Awardee NIFs: **96.0% full, 4.0% masked**. Full-NIF prefixes: B 112, A 48, U 4, Q 1, F 1, W 1. Awardees per announcement: 82.4% single, 6.2% multiple (max 13).

## Competition (label-anchored parser, 176 announcements, 456 offer records)

Single-bidder **33.1%** · 2-3 offers 33.3% · 4-9 26.1% · 10+ 7.5%.

By ministry: Sanidad 64.7% (n=17) · Hacienda 56.4% (n=39) · Defensa 49.6% (n=141) · Presidencia 45.5% (n=11) · Ciencia 28.3% (n=46) · Transportes 20.8% (n=53) · Transición Ecológica 13.6% (n=22) · Inclusión 6.2% (n=32) · Interior 6.1% (n=66).

A **10x spread**. Defensa's share is largely legitimate sole-sourcing; small-n figures are indicative only.

> The number-anchored parser gave 45% on the same data. The 12-point error came from silently dropping template B.

## Award route (3,000 2026 convocatorias, regex heuristic)

Direct/nominative share: **ESTADO 34.5% · AUTONOMICA 21.6% · LOCAL 7.8%**. State grants are 4.4x more likely to be direct awards than local ones.

> **Not publishable as-is.** Precision and recall are unmeasured, and the claim is a *difference across `nivel1`* — if the classifier errs differently by stratum, the finding is an artifact. Gated on the labelled evaluation set in [../postproceso/03-clasificacion.md](../postproceso/03-clasificacion.md).

## Taxonomy

`finalidades` — 21 policy areas matching PGE spending categories.

**100% coverage, verified on both entities:**
- 2026 *convocatorias*: coded sum equals total exactly; both "unknown" buckets (19, 21) empty.
- 2025 *concesiones*: 19,692,438 coded vs 19,692,438 total — **0 uncoded (0.000%)**. Coverage holds even for concessions under calls published years earlier (a 2025 concession under `conv.2008` is coded).

Topic classification is a join against an official taxonomy, not a model output.

**`finalidad=15` (SUBVENCIONES AL TRANSPORTE) is 12,403,428 records — 63.0% of all 2025 grants.** Nov (2,655,279) + Dec (4,498,982) alone account for the Q4 anomaly. The slice sampled 100% individual beneficiaries at median EUR 88.50, so decision 9 discards essentially all of it.

Other large 2025 slices: agricultura/pesca 2,555,645 (PAC) · educación 1,668,750 · comercio/turismo/PYMEs 598,511 · cultura 461,317 · servicios sociales 331,614 · defensa 1,287.

**L1 volume estimate:** ~7.3M records survive the transport exclusion; roughly half the remainder are individuals in other categories, so L1 lands near **3-4M rows** (to be confirmed at backfill).

Also `actividades` (22 CNAE sections) · `instrumentos` (6) · `regiones` (a **list** of 30 roots, not a single NUTS tree — see `storage/04-taxonomias.md`) · `beneficiarios` (5) · `objetivos` (186) · `reglamentos` (9) · `sectores` (24).

2026 convocatorias by policy area: Cultura 24.1% · Servicios Sociales 18.2% · Educación 13.2% · Otras Prestaciones 10.6% · Otras Económicas 9.4% · Comercio/Turismo/PYMEs 5.4%.

**Counts are not euros.** Sampling Sept 1-11 by amount: Cultura 736 grants/€33.7M · Servicios Sociales 820/€12.8M · Educación 238/€9.0M · **Sanidad 25/€672k · Defensa 0**. Health and defence are funded through budgets and contracts, not subsidies.

## Individual vs organisation

Ordinary day, 1,891 records: **48.7% organisations, 51.3% individuals**. Org NIF prefixes: B 330, G 264, P 241, A 37, F 18, Q 14.

Mega-day 2025-12-01: `finalidad=15` = 2,013,406 records, **100% individuals**, median **€88.50** — the Canarias/Baleares/Ceuta/Melilla resident air-travel discount.

Masking check: 2,622 records over six days, **zero** masked records with organisation-like names in BDNS. In BOE, `Supeim, S.L.` carries `****6112*`. This proves "masked implies natural person"; it does not prove the converse, which is false — see `05-scope-rules.md` and "Unattributed recipients (BDNS, no extractable NIF)" above (29 unmasked foreign natural persons, measured 2026-09-13).

## Data quality

`BOE-B-2026-29376` declares a selected offer of €28,126.00 against a "highest-cost offer" of €188.51. Internal contradictions exist in the source; per-body error rate is itself a publishable metric.

## Text volume

| Source | Text per unit | |
|---|---|---|
| BDNS `descripcion` | 116 chars median, p90 233, **hard-truncated at 255** | a title |
| BOE 5A `<texto>` | ~2,900 chars median | `<dt>/<dd>` form fields, already columnised |
| BOE-A via `urlBR` | ~150,000 chars | real prose |

`urlBR` resolves to a BOE id in only **9.7%** of records (582 of 6,000 across 12 days of 2025) and yields **10 distinct dispositions**, two accounting for 505 of 582 references.

**There is no free-text corpus.** See [../postproceso/00-decisions.md](../postproceso/00-decisions.md) decision 19.

## API query limits

`finalidad=15` over the full 2025 year **failed five attempts at a 300-second timeout** — not slow, unanswerable. The same count succeeds month by month.

Year-scope aggregates are unreliable. Day-scoped queries are not. Every aggregate must be computed from our own store, never asked of the API at query time.

## Payer identity

BDNS `codigoInvente` NULL in **67.8%** of records; no payer NIF field exists. BOE órgano carries a NIF.
