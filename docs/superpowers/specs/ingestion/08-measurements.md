# Measurements

All verified against live sources on **2026-09-11**. Recorded so later work does not re-derive them.

## Entity identity

Cruz Roja Española (`Q2866001G`), 2026 YTD: **372 grants, €33,443,097.41** — 74% autonómica, 26% local, 0.02% state. Largest single funder €7.95M.

Those 372 records carry **42 distinct spellings** of one organisation. Names are unusable as keys.

**10% of sampled contract awardees also received grants** in the same period.

## Volumes

BDNS `concesiones` by award year: 2022 `1,129,129` · 2023 `1,151,075` · 2024 `1,204,002` · 2025 `19,692,438` · 2026 YTD `6,358,753`. All-time `29,535,397`. Nothing before 2022.

2025 by month: Jan `2,468,561` · Feb `1,584,529` · Mar `1,519,246` · Apr `766,814` · May `744,851` · Jun `830,316` · Jul `422,375` · Aug `514,429` · Sep `699,262` · Oct `861,341` · Nov `3,203,299` · Dec `6,077,415`.

2025 Q4 `10,142,055` vs 2024 Q4 `431,725` — 23x, same quarter.

2025 supporting streams: `convocatorias` 70,210 · `minimis` 690,899.

Other 2026 YTD streams: `convocatorias` 48,323 · `minimis` 227,519 · `partidospoliticos` 592 · `grandesbeneficiarios` 148,763 (all-time).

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

Masking check: 2,622 records over six days, **zero** masked records with organisation-like names in BDNS. In BOE, `Supeim, S.L.` carries `****6112*`.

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
