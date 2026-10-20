# Measurements

All of these were verified against live sources. The original set was measured 2026-09-11.
Entries added or re-measured later carry their own date, and where a figure has moved,
both readings are kept with their dates: a withdrawn figure is annotated, never deleted.
They are recorded here so later work does not re-derive them.

## Entity identity

Cruz Roja Española (`Q2866001G`), 2026 YTD: **372 grants, €33,443,097.41**, of which 74% autonómica, 26% local and 0.02% state. The largest single funder accounts for €7.95M.

Those 372 records carry **42 distinct spellings** of one organisation, so names cannot serve as keys.

**10% of sampled contract awardees also received grants** in the same period.

**Measured 2026-09-13, full history (`nifCif=Q2866001G`, paginated, 2022-01-01 ->
2026-09-10):** 5,867 grants, 133 distinct spellings, **one** `idPersona` and **one** first
token (`Q2866001G` itself) across all 5,867. By year: 2022 1,357 · 2023 1,345 · 2024 1,500
· 2025 1,290 · 2026 375. The 2026-YTD figure above (372 grants, 42 spellings) was correct
for that window and still is (2026-09-13: 375 grants, still exactly 42). `nifCif` is
**not** scoped to the current year: it returns the entire history, and combines correctly
with `fechaDesde`/`fechaHasta` (see `02-api-bdns.md`). **Mojibake comes in five families,
not three:** `ESPA¿OLA` (81, `U+00BF`), `ESPAÃ¿OLA` (49, `U+00C3 U+00BF`), `ESPAÐOLA` (43,
`U+00D0`), `ESPAÃ‘OLA COMITÃ‰ ... VALENCIA` (9, `U+00C3 U+2018`/`U+2030`), `ESPAÃ?OLA` (4,
`U+00C3` + `?`). The spelling `ESPA&XD1OLA`, cited elsewhere in this spec set, **was not
found** in these 5,867 records. That says only that it is not here, not that it never
existed.

> *Corrected 2026-09-23 (unit P3): `ESPA&XD1OLA` **is** in the records. `tests/fixtures/concesiones_nif_Q2866001G.json` holds 1,925 of those 5,867, captured the same 2026-09-13, and contains it **14 times** as one spelling (`Q2866001G CRUZ ROJA ESPA&XD1OLA`), a mutilated HTML entity `&#XD1;`. The 2026-09-13 re-measurement missed it, most likely because it searched for the five UTF-8/latin-1 shapes and not for an entity. Mojibake therefore comes in **six** families, and `normalizar_busqueda` in `migraciones/0018_busqueda.sql` handles all six.*

## Unattributed recipients (BDNS, no extractable NIF)

Measured 2026-09-13 on a 12-day aggregate sample: **205,485 records received** and
**29,413** surviving organisations. **198 of those 29,413 (0.673%)** carry no extractable
NIF. They are **80 distinct `beneficiario` strings**, and **0.096%** of the 205,485
records received. They concentrate by day, from 0% (three of the twelve days) to **5.26%**
(2025-11-20, 144 of 2,739).

Composition, by the form of the first token (all 198 carry one, so this is not "missing
the first token"; the token is just not a Spanish NIF): long foreign numeric ids from
development cooperation and international bodies, where a single foreign airline alone
accounts for 114 records, the largest single unattributed group; German fiscal numbers
with slashes (emigrant associations, 21 records, all from 2025-11-20); Spanish consular
registry numbers for centres abroad; malformed Spanish NIFs the regex correctly rejects
(hyphenated, or an `I`-prefix the CIF pattern `[A-HJ-NP-SUVW]` excludes); and the foreign
natural persons unmasked (29 records; see below and `05-scope-rules.md`).

**On 2025-11-20, the 144 no-NIF records are 31 distinct `idPersona`, 1:1**, so BDNS
already separates them. For the consequence, see `../storage/03-entidades.md`
"Unidentifiable recipients" and `00-decisions.md` decision 2 (amended 2026-09-13): for
BDNS, one entity per `idPersona`, not one synthetic bucket.

## UTEs are rare in BDNS grants, not just in BOE contracts

Measured 2026-09-13: **5 of 29,413 BDNS grant organisations (0.017%)** carry a `U`-prefix
NIF. They are 5 distinct NIFs, each with a single record in the 12-day sample, and no NIF
repeats across more than one of the 12 days. Their total amount is €63,278.10 of
€1,050,988,328.33 sampled (0.006%). `nifCif=U02560001` alone returns **180 records across
the full history**, a real, reproducible, non-synthetic population for exercising the UTE
flag (`../storage/03-entidades.md` §UTEs, `PLAN.md` D-7).

This is **32x rarer** than the earlier table in `../storage/03-entidades.md` (4 of 726 =
0.55%). It is also a **different population** from the "2.4% of sampled awardees" in
`05-scope-rules.md`. That figure counts BOE contract awardees, not BDNS grant
beneficiaries, and it does not transfer between the two. In this file it is "BOE 5A": `U`
4 among **167** full-NIF prefixes summed from the awardee breakdown below (B 112 + A 48 +
U 4 + Q 1 + F 1 + W 1), sampled out of 176 announcements. 176 is the announcement count,
not the awardee denominator.

## `Q`-prefix concentration (BDNS grants)

Measured 2026-09-13, 12-day sample: 297 of 29,215 NIF-bearing organisations (1.02%) carry a
`Q` prefix, 205 distinct NIFs, of which 25 (12.2%) repeat across more than one of the 12
days. Amount: €139,583,357.56, **13.3%** of the €1,050,988,328.33 sampled.

**Read this concentration alongside any coverage figure:** 1 NIF covers 50% of `Q` money,
10 NIFs cover 90%, 25 cover 95%, 69 cover 99%. **A single record, an €85M grant to
IFMIF-DONES, is 60.9% of all `Q` money in the sample.** Without it, `Q` is 5.2% of sampled
money (and `Q`+`V` together 9.4%, not 16.7%). 12 days are not enough to call that record
typical. See `../storage/03-entidades.md` §Mapping for what this means for curation.

## `grandesbeneficiarios`: current shape

Measured 2026-09-13 from two 5-record pages plus two `pageSize=1` counts. The full 148,916
rows were not fetched *at that point*; they were paginated in full later the same day (see
"Paginated in full" below):

- `totalElements` **148,916** (this file previously recorded 148,763; it has grown).
- Paginated exactly like `concesiones/busqueda`, with the same envelope (`content`,
  `totalElements`, `totalPages`, `last`, `number`, `size`, plus `empty`, `first`,
  `numberOfElements`, `pageable`, `sort`). `advertencia` is present, and `page=1` returns
  different `idPersona`s than `page=0`.
- **Record fields: `ayudaETotal`, `beneficiario`, `ejercicio`, `idPersona`. Those four and
  no others.**
- `ejercicio` is still silently ignored: `ejercicio=2025` returns the same 148,916 as
  unfiltered.
- **There is no dedicated `nif` field, but the NIF is there**, as the first token of
  `beneficiario`, exactly as in `concesiones/busqueda`, and the same extraction and the same
  198/29,413 exceptions apply. `idPersona` is also present, and is 1:1 with the NIF across
  the 12-day sample (measured on `concesiones/busqueda`, see above). That gives unit 6's
  reconciliation a second key.
- A row is **(entity, `ejercicio`)**, not entity: page 0 shows `idPersona 17709693` twice,
  for `ejercicio` 2023 and 2024.
- The population without a Spanish NIF appears immediately. The first page's top rows are
  `999492366 CEDARE…`, `992281650001 CIIFEN`, `97241280151 FONDAZIONE WEWORLD-GVC ONLUS
  ITALIA`, `972307221 TRAVEL WEEKLY GROUP LTD`. They are the same unattributed population
  as above, and not a margin case.

### Paginated in full, 2026-09-13 — and what the whole table contains

The 148,916 rows **were** fetched this time: 15 pages at `pageSize=10000`, **148,916
received of 148,916 declared**, no page repeating (checked on each page's first
`idPersona|ejercicio`), ~1 s per page. It is an annual aggregate by design with no day
parameter, so the day-scoping rule does not apply to it.

| `ejercicio` | rows |
|---|---|
| 2022 | 30,822 |
| 2023 | 37,313 |
| 2024 | 33,892 |
| **2025** | **32,934** |
| 2026 | 13,955 |
| **total** | **148,916** |

Within `ejercicio=2025` the 32,934 rows carry **32,934 distinct `idPersona`, 1:1**, so
there a row is an entity. (Across all exercises there are 69,698 distinct `idPersona` for
148,916 rows, which is the (entity, exercise) grain stated above.)

**`nifCif` filters this endpoint**, proven differentially; the table and the caveat are in
[02-api-bdns.md](02-api-bdns.md). Unit 5 recorded it as untested, which is not a claim it
did not work.

#### How much of it can be crossed by NIF — the number the reconciliation rests on

Using `boe_agent.dominio.nif.extraer_nif`, the same code the parser uses:

| population | rows | NIF extractable | share |
|---|---|---|---|
| **`grandesbeneficiarios`, `ejercicio=2025`** | **32,934** | **32,665** | **99.183%** |
| `grandesbeneficiarios`, all exercises | 148,916 | 147,701 | 99.184% |

And by money, which decides whether reconciling means anything:

| population | `ayudaETotal` | of the NIF-bearing rows | share |
|---|---|---|---|
| **`grandesbeneficiarios` 2025** | **€38,638,483,597.36** | **€38,250,942,381.08** | **98.997%** |

**The ceiling on coverage is 99.18% of entities and 99.00% of the money.** The 269 rows of
2025 with no extractable NIF carry **€387,541,216.28**, too much to call noise or to round
into "they all reconcile". By the shape of their first token (descriptors only, never the
token): 12 digits ×162 · 2 letters + 2 digits ×17 · 2 letters ×14 · 2 digits + 9 letters
×10 · 11 digits + 1 letter ×6 · 2 letters + 1 digit ×6 · 54 more across 27 further shapes.
It is the same unattributed population as "Unattributed recipients" above, reached through
the second source instead of the first.

Legal-form prefixes of the 32,665 NIF-bearing 2025 rows: `B` 11,670 · `G` 6,806 · `P`
6,309 · `A` 2,499 · `H` 1,591 · `F` 1,325 · `Q` 829 · `R` 582 · `E` 513 · `J` 363 · `S`
128 · `N` 19 · `U` 15 · `W` 13 · `D` 2 · `C` 1. **`D`, `C`, `N` and `W`, the four prefixes
decision D-6 left unmapped in `../storage/03-entidades.md`, are 35 of 32,665 (0.107%) and
arrive through this source too.**

**Tripwire on this population: 0 of 32,665 NIFs of 2025 have the shape of a natural
person** (DNI, NIE, K, L or M). Across all 147,701 NIF-bearing rows of every exercise
there is **one**. It is stated as found-one-in-147,701, and neither the row nor the NIF is
recorded anywhere, because recording them would publish a natural person's NIF.

**Also observed, and not in `_medido.md` §4:** `grandesbeneficiarios` publishes at least
one **masked** `beneficiario` (interior `*`). It does not go into any fixture.

#### The reconciliation works, and its unit is `ayudaEquivalente`

Method: for four entities chosen by size, compare their `grandesbeneficiarios` rows via
`nifCif` against **all** their concessions via `nifCif` with no date filter, grouped by
the year of `fechaConcesion`, summing `importe` and `ayudaEquivalente` separately.
Grouping year by year, instead of taking 2025 alone, is what separates "the amount is a
different concept" from "the year is a different year".

| entity | concessions in history | `grandesbeneficiarios` rows |
|---|---|---|
| `Q2866001G` CRUZ ROJA ESPAÑOLA | 5,867 | 5 |
| `A85309219` RED ELECTRICA DE ESPAÑA SA | 9 | 4 |
| `Q1800796C` CONSORCIO IFMIF-DONES ESPAÑA | 12 | 5 |
| `Q2818002D` AGENCIA ESTATAL CSIC | 7,999 | 5 |

Over **19 (entity, year) cells**:

| claim | cells satisfying it |
|---|---|
| `ayudaETotal` == Σ `ayudaEquivalente` for the year | **19 of 19** |
| `ayudaETotal` == Σ `importe` for the year | **17 of 19** |

The matches are exact to the cent. Both misses lean the same way:

| entity | year | `ayudaETotal` | Σ `ayudaEquivalente` | Σ `importe` | difference |
|---|---|---|---|---|---|
| `Q2866001G` | 2023 | 154,292,520.05 | **154,292,520.05** | 154,293,935.05 | **€1,415.00** |
| `A85309219` | 2025 | 761,946,962.65 | **761,946,962.65** | 762,211,427.56 | **€264,464.91** |

Three conclusions follow. `ejercicio` **is** the year of `fechaConcesion`. The concept is
**committed, not paid**, with no separate minorations to reconcile away (and no negative
`importe` or `ayudaEquivalente` among the 13,887 records). And **the unit is
`ayudaEquivalente`**, which confirms decision 15 and what
`migraciones/0007_l1_concesiones.sql` already encodes, this time from outside, in the
administration's own aggregate.

**Denominator, stated:** four entities of 32,934, 13,887 records of ~29.6M, a tiny sample
skewed to the large. It proves the mechanism, not the coverage: a different concept would
have failed in all four.

## Volumes

BDNS `concesiones` by award year, **as of 2026-09-11**: 2022 `1,129,129` · 2023 `1,151,075` · 2024 `1,204,002` · 2025 `19,692,438` · 2026 YTD `6,358,753`. All-time `29,535,397`. Nothing before 2022. **2025 was 19,688,482 on 2026-09-13 (see "2025 re-measured" below); none of these is a constant.**

2025 by month, **as of 2026-09-11/12**: Jan `2,468,561` · Feb `1,584,529` · Mar `1,519,246` · Apr `766,814` · May `744,851` · Jun `830,316` · Jul `422,375` · Aug `514,429` · Sep `699,262` · Oct `861,341` · Nov `3,203,299` · Dec `6,077,415`. Re-measured 2026-09-13 below.

2025 Q4 `10,142,055` vs 2024 Q4 `431,725`: 23x, same quarter.

2025 supporting streams: `convocatorias` 70,210 · `minimis` 690,899.

Other 2026 YTD streams: `convocatorias` 48,323 · `minimis` 227,519 · `partidospoliticos` 592 · `grandesbeneficiarios` 148,763 (all-time, as measured 2026-09-11; **148,916** measured 2026-09-13, see "`grandesbeneficiarios`: current shape" above; the count grows, and `ejercicio` still does not filter it).

Sampled award-day range: **1 to 2,199,126** records, median ~4,472.

*(The top of this range read **2,147,632**, for 2025-12-01, until 2026-09-13. That figure
is exact and stays; the mistake was treating it as the maximum. The largest day of 2025 is
**2025-11-03, 2,199,126**. Two checks prove it: bounding over the twelve month totals, and
sweeping day by day the only three months that could contain a larger day, with each
month's days summing exactly to its month total (see `04-sync.md` §Pagination). Median
over the 119 days of 2025 probed on 2026-09-13: **19,603**, min 10, and **the ten largest
days are 69.2% of the sampled records**. That is also why a day sample cannot estimate
this year: days 1 and 15 of each month extrapolate to 39,243,751 against a real
19,688,482, an error of **+99.3%**.)*

### 2025 re-measured 2026-09-13 — the year moved, and net downwards

| month | 2026-09-13 | above (2026-09-11/12) | delta |
|---|---|---|---|
| 2025-01 | 2,468,555 | 2,468,561 | −6 |
| 2025-02 | 1,584,532 | 1,584,529 | +3 |
| 2025-03 | 1,519,250 | 1,519,246 | +4 |
| 2025-04 | 766,823 | 766,814 | +9 |
| 2025-05 | 744,859 | 744,851 | +8 |
| 2025-06 | 830,331 | 830,316 | +15 |
| 2025-07 | 422,430 | 422,375 | +55 |
| 2025-08 | 514,444 | 514,429 | +15 |
| 2025-09 | 699,286 | 699,262 | +24 |
| 2025-10 | 861,236 | 861,341 | **−105** |
| 2025-11 | 3,203,426 | 3,203,299 | +127 |
| 2025-12 | 6,073,310 | 6,077,415 | **−4,105** |
| **year** | **19,688,482** | 19,692,438 | **−3,956** |

Ten months went up and two went down, a **net 3,956 records lost in one or two days** on a
year that closed nine months ago. Neither column is withdrawn. Each is correct as an
instant, and the 2026-09-13 twelve sum **exactly** to the 2026-09-13 year total, so that
column is at least internally consistent. The honest limit is that the two columns come
from different sessions, so this is strong evidence of movement but no proof of these
particular deltas. See `04-sync.md` §"The 2025-only seed is not settled" for the
`fechaAlta` evidence, which does not depend on comparing two sessions.

## Projection L0 → L1: every window ever projected, and its quarantine rate

Measured during unit 6 (2026-09-13/14). **This table is the derivation record of
`proyeccion.UMBRAL_CUARENTENA_RANGO = 0.05`.** It lives here, versioned, because the run
records it was extracted from were written to a session working directory that will be
deleted, and a guard that runs over a whole year cannot have its provenance in `/tmp`.
Only aggregates were carried across. The raw run files were read in full first and hold no
personal data, but they do not belong in git either.

The denominator's population is **organisation records L0 held for that window**, not "the
day's records". Masked natural persons are filtered at the ingestion boundary and never
reach L0; the `discarded` column counts them.

| window | L0 pages | received (`total_elements`) | discarded before L0 | **read** | **quarantined** | rate | provenance |
|---|---:|---:|---:|---:|---:|---:|---|
| 2026-09-03 | 3 @ 200 | 600 | 309 | **291** | 0 | 0.0000% | committed fixture `tests/fixtures/concesiones_2026-09-03.json` (2026-09-12 cut, 309 natural persons fabricated); reprojected by the suite on every run |
| 2025-01-01 | 1 @ 10,000 | 4,076 | 2,491 | **1,585** | 0 | 0.0000% | unit 6, end-to-end run of a small day, 2026-09-13 |
| 2025-06-30 | 6 @ 10,000 | 57,519 | 52,333 | **5,186** | 0 | 0.0000% | unit 6, paged end to end, 2026-09-13 |
| **2025-11-03** | 220 @ 10,000 | 2,199,126 | 2,194,530 | **4,596** | **150** | **3.2637%** | unit 6, mega-day paged end to end, 2026-09-14 |
| 2025-12-01 | 215 @ 10,000 | 2,147,632 | 2,143,341 | **4,291** | 0 | 0.0000% | unit 6, mega-day paged end to end, 2026-09-14 |
| **aggregate** | | | | **15,949** | **150** | **0.9405%** | sum of the five |

The table is evidence for two things, and not for a third:

- **The lower bound of the range quota is the worst day, not the aggregate**: 3.2637%,
  because the quota is evaluated on every prefix of a range and a prefix can be that day
  alone. A bound derived from 0.9405% would stop a run on the only day this repository has
  ever seen quarantine on.
- **L1 volume is ~0.20% of what the source publishes on a mega-day** (4,596 of 2,199,126;
  4,291 of 2,147,632). That figure replaced the page-sampled 1.385%; see "Individual vs
  organisation".
- **It is not a rate for the year.** There are five windows, one of which carries every
  quarantined row, and the 150 are concentrated, not spread (see below). The 3σ binomial
  bound around 150/4,596 is **4.0500%**, and that bound assumes an independence this
  population does not show.

**The 150 of 2025-11-03, characterised** (same runs): 150 of 150 carry an extractable NIF,
**0 of 150 are natural-person-shaped**, and the mask that rejects them is interior. 147
have their first `*` at the end of the name and 3 in the middle. In money they are
**€195,964.71 of €115,056,660.20 (0.1703%)**, against 3.264% of the rows, because the
quota counts rows, not euros. They are the population of the owner's open decision
**D6-9** (`PROGRESS.md` §14b), and nothing here decides it.

**A sixth complete window exists and is deliberately left out of the derivation**:
`tests/fixtures/organizaciones_2025-11-20.json`, 2,739 organisations of 23,246 received,
which projects **0 of 2,739** with the full taxonomy in the suite. It was captured to
characterise D6-9, not as a projection measurement, and round C's derivation did not
include it. Adding it would move the aggregate to 150/18,688 = **0.8027%** and would not
move the lower bound, which is the worst day. It does show that the 150 are
**concentrated**: 0 of 2,739 on one day against 150 of 4,596 on another. Under a uniform
3.264% that is p ≈ e⁻⁸⁹.

## Publication lag (2,000 January-2026 grants)

> **Withdrawn 2026-09-12. Do not reuse these figures.** They were: *min 21 d · max 221 d ·
> zero published within 20 days. 31.8% at 8-30 d, 51.8% at 31-90 d, 12.5% at 91-180 d,
> 4.0% beyond 180 d.* They fail three ways. (a) A minimum of 21 days is incompatible with
> a bucket labelled 8-30 d. (b) The truncation table immediately below records median lags
> of 3 and 1 day for 2026-08 and 2026-09, which on its own refutes "zero within 20 days".
> (c) Measured 2026-09-12 (`fechaAlta` − `fechaConcesion`, page-0 sample of up to 1,000
> records per day), 2026-09-03 gives min 0 · median 1 · max 8, reproducing the truncation
> table's 2026-09 row exactly. The bucket percentages also disagree with the table's
> 2026-01 median of 112 days.

Use the truncation table below as the measured source. Two mature 2025 days,
measured the same way: **2025-07-15** min 87 · median 206 · **max 416**; **2025-12-01**
min 147 · median 152 · max 280. The max of 416 exceeds the withdrawn figure of 221.

**416 is not the maximum either. Measured 2026-09-13** over the surviving organisations of
five 2025 days swept end to end (13,770 organisations): the **max lag is 562 days**, for
an award dated 2025-01-01 registered on 2026-07-17. 2025-12-02 took **160 of its 4,917
organisations (3.25%) in the preceding six weeks**, eighteen of them in the month of the
measurement. Per-day maxima: 2025-08-15 249 · **2025-01-01 562** · 2025-07-15 423 ·
2025-06-30 424 · 2025-12-02 279. Read this as a lower bound on the tail, not as its end:
each of these is the largest lag *found* in one day's organisations. The consequence is in
`04-sync.md` §"The 2025-only seed is not settled".

**What survives:** for months old enough not to be truncated, lag is long and widely
spread, with a median of 111-112 days for 2026-01 and 2026-04. A forward watermark on
award date still misses a great deal. No specific min, max or bucket share survives.

### 2026 truncation

| award month | records | median lag | days since month end |
|---|---|---|---|
| 2026-01 | 767,080 | 112 | 223 |
| 2026-04 | 708,132 | 111 | 134 |
| 2026-07 | 880,272 | 33 | 42 |
| 2026-08 | **43,931** | 3 | 11 |
| 2026-09 | 6,920 | 1 | 0 |

August shows 43,931 where preceding months average ~800,000, so **95% is not yet published**. The median lag shrinking toward the present is the signature of truncation.

> *Note 2026-09-23: from now on the reproducible source is the view `v_retraso_publicacion`
> (migration `0017`, P2), one row per award month with its truncation horizon in the row.
> January 2025's row, read-only on 5433 over 41,170 current rows: min 0 · p50 54 · p90 151 ·
> max 616, horizon 591 days, 31/31 windows swept. Its 2025-01-01 day still reads the max of
> **562** recorded above on 2026-09-13, which it reproduces.*

## BOE 5A

~48.7 announcements per publication day -> **~12,200/year**. Mix: 63% formalización, 34% licitación, 2% corrección.

**99.5% state-level**: 436/438 sampled from ministries, zero regional, zero local. Top publishers: Defensa 155, Transportes 57, Transición Ecológica 34.

Templates: awardee root `12` in 156/176, root `5` in 20/176. Heading `Adjudicatarios:` stable in **176/176**.

Awardee NIFs: **96.0% full, 4.0% masked**. Full-NIF prefixes: B 112, A 48, U 4, Q 1, F 1, W 1. Awardees per announcement: 82.4% single, 6.2% multiple (max 13).

## Competition (label-anchored parser, 176 announcements, 456 offer records)

Single-bidder **33.1%** · 2-3 offers 33.3% · 4-9 26.1% · 10+ 7.5%.

By ministry: Sanidad 64.7% (n=17) · Hacienda 56.4% (n=39) · Defensa 49.6% (n=141) · Presidencia 45.5% (n=11) · Ciencia 28.3% (n=46) · Transportes 20.8% (n=53) · Transición Ecológica 13.6% (n=22) · Inclusión 6.2% (n=32) · Interior 6.1% (n=66).

The spread is **10x**. Defensa's share is largely legitimate sole-sourcing, and small-n figures are indicative only.

> The number-anchored parser gave 45% on the same data. The 12-point error came from silently dropping template B.

## Award route (3,000 2026 convocatorias, regex heuristic)

Direct/nominative share: **ESTADO 34.5% · AUTONOMICA 21.6% · LOCAL 7.8%**. State grants are 4.4x more likely to be direct awards than local ones.

> **Not publishable as-is.** Precision and recall are unmeasured, and the claim is a *difference across `nivel1`*: if the classifier errs differently by stratum, the finding is an artifact. It waits on the labelled evaluation set in [../postproceso/03-clasificacion.md](../postproceso/03-clasificacion.md).

## Taxonomy

`finalidades`: 21 policy areas matching PGE spending categories.

**100% coverage, verified on both entities:**
- 2026 *convocatorias*: coded sum equals total exactly; both "unknown" buckets (19, 21) empty.
- 2025 *concesiones*: 19,692,438 coded vs 19,692,438 total, so **0 uncoded (0.000%)**. Coverage holds even for concessions under calls published years earlier (a 2025 concession under `conv.2008` is coded).

Topic classification is a join against an official taxonomy, not a model output.

**`finalidad=15` (SUBVENCIONES AL TRANSPORTE) is 12,403,428 records, 63.0% of all 2025 grants.** Nov (2,655,279) + Dec (4,498,982) alone account for the Q4 anomaly. The slice sampled 100% individual beneficiaries at median EUR 88.50, so decision 9 discards essentially all of it.

Other large 2025 slices: agricultura/pesca 2,555,645 (PAC) · educación 1,668,750 · comercio/turismo/PYMEs 598,511 · cultura 461,317 · servicios sociales 331,614 · defensa 1,287.

**L1 volume estimate, withdrawn 2026-09-13 because its premise was measured false.** It
read: *"~7.3M records survive the transport exclusion; roughly half the remainder are
individuals in other categories, so L1 lands near **3-4M rows** (to be confirmed at
backfill)."* The arithmetic was fine; **"roughly half" is not**. Measured outside the
mega-days and outside `finalidad=15`, masked individuals are **2025-07-15 92.3% ·
2025-06-30 90.1% · 2025-01-01 61.1%**, around 90%, not 50%. Its own path with the measured
share gives 7.3M × ~10% ≈ 730k. Measured over 328,266 records of 2025 (five full days plus
four mega-day pages), organisations, which are what reaches L1, are **14,394 of 328,266 =
4.38%**. That extrapolates to **≈863,000** by share and **≈1,005,000** by
organisations-per-day. **The order is ~0.9M rows, not 3-4M**, three to four times smaller.
It is still an estimate, with sample and caveats in [07-layers.md](07-layers.md)
§"Post-filter L1 volume"; measuring it for real is unit 6's third done-when clause.

Also `actividades` (22 CNAE sections) · `instrumentos` (6) · `regiones` (a **list** of 30 roots, not a single NUTS tree; see `storage/04-taxonomias.md`) · `beneficiarios` (5) · `objetivos` (186) · `reglamentos` (9) · `sectores` (24).

2026 convocatorias by policy area: Cultura 24.1% · Servicios Sociales 18.2% · Educación 13.2% · Otras Prestaciones 10.6% · Otras Económicas 9.4% · Comercio/Turismo/PYMEs 5.4%.

**Counts are not euros.** Sampling Sept 1-11 by amount: Cultura 736 grants/€33.7M · Servicios Sociales 820/€12.8M · Educación 238/€9.0M · **Sanidad 25/€672k · Defensa 0**. Health and defence are funded through budgets and contracts, not subsidies.

## Individual vs organisation

Ordinary day, 1,891 records: **48.7% organisations, 51.3% individuals**. Org NIF prefixes: B 330, G 264, P 241, A 37, F 18, Q 14.

Mega-day 2025-12-01 is **the second largest day of 2025, not the largest** (2025-11-03 is
2,199,126; see Volumes above): `finalidad=15` = 2,013,406 records, **100% individuals**,
median **€88.50**. It is the Canarias/Baleares/Ceuta/Melilla resident air-travel discount.

**A mega-day is almost entirely masked individuals, and the share rises with page depth.**
Measured 2026-09-13 over 40,000 records, four pages of 10,000:

| day | page | masked individuals | organisations |
|---|---|---|---|
| 2025-11-03 | 0 | 9,663 (96.63%) | **337** |
| 2025-11-03 | 100 | 9,990 (99.90%) | **10** |
| 2025-12-01 | 0 | 9,724 (97.24%) | **276** |
| 2025-12-01 | 100 | 9,999 (99.99%) | **1** |

**39,376 of 40,000 (98.44%) are masked individuals.** That has two consequences. Any
statement of the form "the store would hold roughly N rows for this day" cannot be derived
from the non-`finalidad=15` remainder: for 2025-12-01 that remainder is 134,226 records,
~31x the truth. But **it cannot be derived from this sample either**, and the table above
shows why: 276 of the 277 organisations in those 20,000 records are on page 0. Averaging
page 0 with page 100 gave **1.385%** and "the store nearer ~30,000", and that is still ~7x
long.

> **Measured end to end, 2026-09-14** (unit 6 task 6, both days swept whole, balanced by
> `paginas_redactadas.cobertura`): **2025-12-01 → 4,291 organisations of 2,147,632
> (0.1998%)**; **2025-11-03 → 4,596 of 2,199,126 (0.209%)**. A mega-day's organisation
> share cannot be sampled by page, because the share falls with offset depth, as the 337 →
> 10 and 276 → 1 columns above already showed.

And a fixture cut from a mega-day is 96.6% to 99.99% natural persons by construction, so
"substitute fabricated records for the individuals" means fabricating almost the whole
file. A page-0 cut also over-represents organisations by about 34x against a page from the
middle, so a cut has to declare whether it exists to exercise the load or the scope
filter.

Masking check: 2,622 records over six days, **zero** masked records with organisation-like names in BDNS. In BOE, `Supeim, S.L.` carries `****6112*`. This proves "masked implies natural person". It does not prove the converse, which is false: see `05-scope-rules.md` and "Unattributed recipients (BDNS, no extractable NIF)" above (29 unmasked foreign natural persons, measured 2026-09-13).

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

`finalidad=15` over the full 2025 year **failed five attempts at a 300-second timeout**: it was unanswerable, not slow. The same count succeeds month by month. **That sentence stands as measured; what needs correcting is the meaning it was given.**

Re-measured 2026-09-13 with the project's own client, and re-probed twice by the
coordinator:

| count | result |
|---|---|
| each of the 12 months of 2025, unfiltered | **all 12 answer**, 0.08 – 1.51 s |
| **2025 entire, unfiltered** | **answers: 19,688,482**, 2.52 s (coordinator: 5.68 s, 6.55 s) |
| **2025 entire, `finalidad=15`** | **fails**: 60.2 s per attempt, ReadTimeout at 181.7 s over three retries |

So an **unfiltered** wide-range count answers, and quickly. What is unanswerable is the
**filtered** year-scope aggregate. And it does not fail as a timeout: it comes back HTTP
200 with valid JSON `{"codigo":"ERR_MANTENIMIENTO_BBDD",...}`, a fifth failure mode
described in [02-api-bdns.md](02-api-bdns.md).

Fetching **rows** over a wide range remains unmeasured and out of bounds; these are
counts, not paginations. What changes is that the year total and each month total cost one
cheap request each, so a backfill has a measured baseline to reconcile against instead of
an estimate. That baseline is the one thing that stops a broken sweep's zero from reading
as clean.

Year-scope **filtered** aggregates are unreliable. Day-scoped queries are not. Every aggregate must be computed from our own store, never asked of the API at query time.

## Payer identity

BDNS `codigoInvente` NULL in **67.8%** of records; no payer NIF field exists. BOE órgano carries a NIF.
