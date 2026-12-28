# Measured facts worth not re-deriving

Every figure here was measured and carries the date it was measured on. Where an
earlier figure was withdrawn, the entry says what was wrong with it and how it
was caught. This file was carved out of `AGENTS.md` unchanged; nothing is
summarised.

**Never reuse a number from memory.** This repository exists to catch exactly
that. A figure without a cut-off date is wrong.


- `regiones` is **not** just the NUTS tree: 153 nodes, **30 top-level roots**,
  depth 3. `ES - ESPAÑA` is one root; the other 29 are country-level roots for
  cross-border grants.
- Taxonomy endpoints return a **bare JSON array**, not the paged envelope.
- 2025 grants: 19.7M records, of which `finalidad=15` (transport) is 63%: ~100%
  individuals at a median of €88.50, excluded by the individual rule.
- **Publication lag is long and widely spread, and the "21–221 days, nothing
  inside 20" figure this file used to give is false.** It was measured and
  withdrawn 2026-09-12 (`04-sync.md`, `08-measurements.md`, `PROGRESS.md`
  §9b/S1). 799 records dated 2026-09-08 were queryable three days later, and
  2026-09-03 shows min 0 / median 1 / max 8 days. For untruncated award months
  the median is ~112 days and 2025-07-15 reaches 416, beyond the old stated
  maximum. The conclusion survives: a forward watermark on award date misses a
  great deal, so sync uses a trailing re-sweep with a per-day count ledger. Do
  not reuse the old numbers; this repository exists to catch exactly that kind
  of reuse.
- **A day's count is not settled once observed, and the series has three points,
  not two.** 2026-09-03 held **527** records on 2026-09-11, **600** on
  2026-09-12 (+13.9% in a day, eight days after the award date) and **668** on
  2026-09-13 (`_medido.md`, unit 5; `migraciones/0008_entidades.sql` records it
  too). Its surviving organisations went from **291 to 354** over the same span,
  so the committed fixture, a 2026-09-12 cut, no longer describes the day. Every
  row carries `fechaAlta` ≤ the observation date: late arrivals are
  indistinguishable from the originals, and `fechaAlta` has day resolution. Any
  criterion written as an absolute count over that day expires by itself.
  *(Until 2026-09-13 this file carried two near-identical bullets, "A day's
  count is not settled once observed" and "A day's record count is not stable
  once observed", both stopping at 600 and neither recording the third point
  measured on this branch. They are merged here. No figure is withdrawn; each
  remains correct as an instant.)*
- **`pageSize=10000` is honoured, and the page size is not a free parameter.**
  The **offset** sets the cost of a request, not how much it returns: past
  ~400,000 of offset a request takes 11-14 s whether it carries 200 rows or
  10,000 (measured 2026-09-13). So the largest day of 2025 takes **~41 minutes
  at `pageSize=10000` and ~35 hours at `pageSize=200`**, two orders of magnitude
  apart. Any future reason to lower it has to pay that. *(This bullet read "cuts
  the worst day from 2,148 pages to 215"; 215 pages is **2025-12-01**, which is
  the **second** largest day. See the next bullet.)*
- **The largest day of 2025 is 2025-11-03 (2,199,126 records, 220 pages), not
  2025-12-01 (2,147,632, 215).** The 2,147,632 is exact and stays. The mistake
  was calling it the maximum, including in unit 6's own done-when criterion,
  which could have been satisfied without ever testing the hardest day. A bound
  proves it: only three months of 2025 can hold a bigger day, and all three were
  swept day by day with each month's days summing exactly to its month total.
- **A closed year is not a settled year: 2025 still moves, and it shrinks.**
  Measured 2026-09-13: an award dated 2025-01-01 was registered **562 days
  later**; 2025-12-02 took 3.25% of its organisations in the preceding six
  weeks; and the year lost **3,956 records net** (19,692,438 → 19,688,482) over
  one or two days. Any figure of the form "L1 for 2025 holds N rows" carries a
  cut-off date or it is wrong. What a withdrawn record means for an append-only
  store is **not decided**; see `04-sync.md` §"The 2025-only seed is not
  settled".
- **A wide-range count answers; a wide-range *filtered* count does not.** 2025
  entire, unfiltered: **19,688,482 in 2.52 s** (re-probed at 5.68 s and 6.55 s).
  2025 entire with `finalidad=15`: fails, 60.2 s per attempt. The old
  "day-scoped only" rule generalised from the second case to every wide range.
  Fetching **rows** over a wide range is still unmeasured and still out of
  bounds.
- **L1 for 2025: the published figure has been wrong three times, and the third
  time was the sampling.** The specs said 3-4M, from assuming "roughly half" the
  non-transport records are individuals; measured, it is **~90%** even away from
  mega-days. The correction was **~0.9M**, from organisations being **14,394 of
  328,266 records sampled (4.38%)**, but that sample is **pages, not days**.
  Paged end to end against the source (2026-09-14), the two mega-days give
  **4,596 received / 4,446 current rows for 2025-11-03** and **4,291 for
  2025-12-01**: **0.20%**, not 4.38%. Treat 0.9M as an **upper bound with a
  page-sampling bias inside it**, never as a centre. The intermediate estimate
  of ~30,000 survivors for a mega-day (1.385%) failed the same way and worse. It
  sampled pages 0 and 100, and **276 of its 277 organisations were on page 0**,
  a bias printed in the table beside it and never carried into the arithmetic.
  **The lesson generalises: on this source, a day is not a page, and a figure
  sampled by page carries page-order bias into every day-scoped claim.**
- **`nifCif` filters `grandesbeneficiarios`** (`Q2866001G` → 5, bogus → 0,
  misspelt parameter name → the whole 148,916), while **`ejercicio` there is
  silently ignored** (verified with two values, including one with no rows at
  all). Investigating one disagreeing entity costs one request per side.
- **The reconciliation against `grandesbeneficiarios` is by
  `ayuda_equivalente`.** 19 of 19 (entity, year) cells match to the cent.
  `importe` matches only 17 of 19, and both misses are small and patternless,
  the size that reads as source rounding for months. Coverage ceiling, measured:
  **32,665 of 32,934 entities of 2025 (99.18%)**, 99.00% of the money; the other
  269 are €387,541,216.28.
- **`fechaDesde`/`fechaHasta` fail silently in the direction that matters.**
  `2026-09-03` (ISO) returns 400; `09/03/2026`, with day and month transposed,
  returns 124,471 records with no error. Pass a `date`, and format it in one
  place.


- **L0 holds more than one fetch of a page, so a sum over `l0_paginas` is not a population.**
  Dev DB 5433, 2026-09-23: 321 rows for 270 distinct pages. Fifty of them are from the queue's
  first real pass (`cola procesar bdns`), which re-stored every page of the six January days
  whose count had moved (a `repaginada` day is written whole: 21 of 22 re-stored pages of
  2025-01-23 kept their `content_hash`). One is page 0 of the fixture day 2026-09-04, stored
  twice on 2026-09-12 with the same hash. `v_cobertura`'s `descartes de L0` summed them all:
  **2,880,491 / 2,931,013**. Counting the latest fetch of each page of the current cut (the
  rule of `paginas_redactadas._recorte_vigente`, `0023`) gives **2,428,117 / 2,469,875**, and
  2,469,875 is also the sum of the latest `total_elements` per ventana. *S8's
  2,428,540 / 2,470,568 (2026-09-22) is withdrawn: it double-counted that fixture page by
  422 / 700, and the right figure on that date was 2,428,118 / 2,469,868. Caught while
  designing F1; fixed by unit S8b.*

## BOE — measured 2026-09-16 (unit 7)

Until this date the file had **zero** BOE entries while unit 7's design already
rested on several BOE facts. Every figure below carries its population. All of
them were obtained with the `Accept` header `application/json`, which
`red/cliente.py` sends for everything even though the announcement endpoint
serves `application/xml` (decision D7-9's sibling: measured as-is and not
tidied, because a changed request is a changed experiment).

- **The same announcement fetched twice is byte-identical.** `BOE-B-2025-8957`,
  two consecutive requests: identical, 9,147 characters both times. The
  criterion *"a re-run writes nothing"* rested on this and had only ever been
  proven against a mock, where identical bytes are true by construction.
  Population: one document, two requests, one day. It is evidence that BOE does
  not reserialise per request, not proof that it never will.
- **A published weekday can carry no `5A` section at all.** 2025-01-01: an
  ordinary edition (`BOE-S-2025-1`) with sections `1`, `2A`, `2B`, `3` and no
  `5A`. It is not a Sunday and not a 404, but a 200 with a valid summary and
  nothing to contract. See design §1.3.
- **The identifier's year matches the window on the one day that could falsify
  it.** 2026-01-01: 37 announcements, all `BOE-B-2026-*`, zero cross-year. 1
  January is the only day on which a previous-year identifier could plausibly
  appear. This is what allowed `l0_documentos_anio_concuerda_con_ventana` to be
  frozen into `0009`.
- **A department hangs its items from `item` *or* from `texto`.** Over four
  days: 2025-03-12 (15 departments, 0 with `texto`, 46 items), 2025-06-11 (14,
  0, 58), 2025-08-15 (1, **1**, 1 item under `texto`), 2025-01-01 (no 5A). The
  two days the design was built on contain **zero** instances, so the fixtures
  could not have found it. A `texto`-shaped department contributed nothing to
  the old walk and raised only because that day had no other kind. See design
  §1.4.
- **`departamento` itself collapses to a bare object on a light day.**
  2025-08-15 carries one 5A department, emitted as a bare dict instead of a
  one-element list, and its `texto` and its `item` are bare too: three collapse
  levels in one department. Normalising all three levels was a bet that §1.1's
  artefact is a property of the serialiser and not of `item`. This is the first
  day that could have settled it, and it settled it in favour.
- **`epigrafe` is a dispositions-section level, not an announcements one.**
  Department key-sets across the four days: sections 1/2A/2B/3 give `epigrafe`
  96 times and `item` 0; sections 5A/5B/5C give `item` 50 times and
  `epigrafe` 0. `texto` appears twice on each side. The walk therefore refuses a 5A
  `epigrafe` instead of descending it. Four days is four days: a sweep of 5A
  department key-sets over a month would settle it, and nobody has run one.

## BOE announcements, parsed — measured 2026-09-17 (unit 8)

Population: the 47 committed announcements of `tests/fixtures/boe/`, of which **29
formalizaciones**, from two publication days (2025-03-12, 2025-08-15). No network.

- **The `Adjudicatarios` heading is present in 29 of 29 formalizaciones (100%)**,
  while its numeric root is `12` in 26 and `5` in 3. In the same corpus `5` is
  *Códigos CPV* in fourteen other announcements: one number, two meanings, one
  day.
- **Depth, not position, says whether there are lots.** `12.1` (27 keys) is
  field-index-within-block and means no lots; `12.1.1` (3 keys, 2 announcements)
  means *lot 1*. A parser reading the second segment as a lot turns a single-lot
  announcement into three lots.
- **The three `Valor de las ofertas` fields are not commensurable.** In **4 of 29
  (13.8%)** the selected offer exceeds the "highest-cost" offer, twice by orders
  of magnitude: 627.792,00 € against 32,45 € (19,346×) and 96.000,00 € against
  125,83 € (763×). Those are unit-price contracts: the bids are rates, and the
  selected figure is the award. Adding or comparing `mayor coste`/`menor coste`
  across announcements adds euros-per-hour to euros-per-contract. Two further
  cases sit at 1,12×, which is not a Spanish VAT rate and is **unexplained**.
- **10 of 30 lots declare only the selected offer**, with no highest/lowest at
  all.
- **28 of 29 formalizaciones have exactly one awardee.** The lot-pairing defect
  that `03-api-boe.md` warns about cannot be demonstrated against this corpus;
  only `BOE-B-2025-8986` has two awardees.
- **Offers received: 0 nulls and a minimum of 1, over 30 contracts.** Recorded
  here *because it is no longer anywhere else*. It was measured to calibrate a
  `contrato_ofertas_positivas` CHECK; storage decision 16 excludes offer counts,
  so both the column and the CHECK came out on 2026-09-17 and the figure went with
  them. A measurement that cost a corpus pass should not have to be re-derived if
  the owner ever reopens that decision, and this file exists for exactly that.

## BOE award procedure and contract type — measured 2026-09-25 (unit S6b)

Read from each announcement's `<analisis>` block: `<procedimiento codigo>` and `<tipo codigo>`.
A missing procedure is published as `<procedimiento codigo=""/>` and stored as `NULL`.

- **The test fixture: 30 rows from 29 formalizaciones.**
  - Procedure: `1` 24/30, `3` 3/30, empty 3/30.
  - Contract type: `2` 23/30, `1` 6/30, `3` 1/30.
- **5433, the 18 announcements of 2025-01-15.** This is the design's read-only measurement
  (§1 of [the design](2026-09-25-unidad-s6b-procedimiento-propuesta.md)), taken before
  `0026` existed; nothing was re-measured on 5433 for it.
  - Procedure: `1 Abierto` 15/18, `3 Negociado sin publicidad` 1/18, empty 2/18.
  - Contract type: `2 Servicios` 11/18, `1 Suministros` 6/18, `3 Obras` 1/18.
- **The one *negociado sin publicidad* contract on 5433** is BOE-B-2025-949 lot 2,
  €2,157,000.00: 86.6 % of that day's €2,491,588.51 over the 7 current `contrato` rows (the
  design's measurement). One day is an anecdote, not a rate.

## BOE announcement modalities on 5433, measured 2026-11-16 (PROGRESS §106)

Read-only on 5433 from a Python script with the code of PROGRESS §106 (`anuncios.PATRON_MODALIDAD`
and `anuncios.parsear`). Population: each BOE announcement's latest L0 observation, `SELECT
DISTINCT ON (ventana, documento_id) documento_id, contenido FROM l0_documentos WHERE fuente =
'boe' AND endpoint = 'anuncio' ORDER BY ventana, documento_id, fetched_at DESC`, 25,894
announcements.

- Modality, the stripped text of `PATRON_MODALIDAD`'s first match: `Formalización contrato`
  17,968, `Licitación` 7,308, `Otros` 609, `Adjudicación` 5, empty 4. None lacks the tag.
- `anuncios.parsear` raises `NoEsUnaFormalizacion` for 7,926, all but the 17,968. For those,
  `SELECT documento_id, count(*) FROM contrato WHERE valid_to IS NULL AND documento_id = ANY(…)
  GROUP BY documento_id` returns no row: none has a current contract.
- `SELECT DISTINCT ventana, documento_id FROM contrato_cuarentena WHERE resuelta_en IS NULL`
  gives 31 announcements, and none of their latest observations raises `NoEsUnaFormalizacion`.
- What `Licitación` and `Otros` announcements say, measured the same day in `psql` (read-only
  session) over the same population, with the modality as `btrim(substring(contenido from
  '<modalidad[^>]*>([^<]*)<'))`, the title as `substring(contenido from '<titulo>([^<]*)<')`,
  and a body counted when `contenido ~ 'Adjudicatarios'`:

  | modality | announcements | title `~* 'formaliza'` | title `~* 'adjudicatari'` | body with `Adjudicatarios` |
  |---|---|---|---|---|
  | `Licitación` | 7,308 | 35 | 4 | 0 |
  | `Otros` | 609 | 11 | 1 | 2 |

  The 35 `Licitación` titles were read: each gives the contract's term "from the date of
  formalisation" (BOE-B-2025-10306, for example), and the 4 that match `adjudicatari` describe
  the future awardee (BOE-B-2026-24952). The 37 `Otros` titles that match `adjudica|formaliza`
  were read too, by their full titles. One is a formalisation ("Anuncio de formalización de
  contratos…", BOE-B-2026-32655) and one corrects an awardee's details (BOE-B-2025-20663); these
  two are the `Otros` bodies with an `Adjudicatarios` block. Six correct or rectify an earlier
  formalisation announcement ("Corrección de errores del anuncio de formalización…",
  BOE-B-2025-18296, -19624, -20798, -44656, BOE-B-2026-12759, -30809), each published as a new
  document with its own id. The other 29 are withdrawals, decisions not to award, new dates or
  criteria for a procedure, a correction to a design contest, and notices about FEDER funding
  of contracts already formalised. So `Licitación` states that an announcement awards nothing
  and `Otros` does not (`PROGRESS.md` §106).

## The dev database's loads — measured 2026-09-28 to 2026-10-05 (PROGRESS §38, §40–§44)

*(2026-10-25: March–June were added; the next section has the six-month figures, §76.)*

What 5433 holds, as `AGENTS.md`'s current-state block states it. Added 2026-10-15 by the
code review of branch `revision-correcciones`, which found `AGENTS.md` quoting these with
no measurement behind them here; nothing was re-measured for it.

- **BDNS, January and February 2025: 91,236 current grants.** `convocantes` on 2026-09-28
  found 91,236/91,236 with a payer (`PROGRESS.md` §38). February alone: 28/28 days, 50,058
  grants, 0 quarantined.
- **BOE, January and February 2025: 1,815 documents and 1,648 current contracts in 1,541
  lots, 21 of them shared**, after S9d's re-projection of 2026-10-01 (`PROGRESS.md` §40,
  §41). S9e's and S9f's re-projections of 2026-10-02 left the 1,648 unchanged (§42, §43),
  and the demo's 5434 copy held the same 1,648 contracts and 91,236 grants on 2026-10-05
  (§44).
- **BDNS's foreign natural persons without a mask: 29 of 29,413 surviving organisations
  (0.099%)**, 29 of 205,485 records received, over 12 days measured live on 2026-09-13
  ([`05-scope-rules.md`](ingestion/05-scope-rules.md), `08-measurements.md`).

## The chat's failed answers — measured 2026-10-25 (review of 2026-10-25, PROGRESS §77)

Source: the recorded runs of `27f0f04ff1fd` in `2026-10-18-c9-segunda-ronda/` (desarrollo,
reservado, inedito, inedito2, inedito3) and `2026-10-19-inedito4/eval-27f0f04ff1fd-inedito4.txt`.
Each failed answer's SQL was replayed read-only on the demo copy (5434) on 2026-10-25, while it
held January–February, before §76 rebuilt it with January–June.

- Failed answers with SQL: 48. Ended `[filas]` 40, `[error]` 7, `[tiempo]` 1, `[sin_sql]` 0.
- Of the 40 with rows: 4 returned no row; 26 returned one row, and 9 of those only zeros and
  NULLs (for example `(0, None)`). So 13 of the 40 had found nothing.
- Of the 48: 6 compare a closed-list column with a value that does not exist (`nivel1 =
  'MINISTERIO'`, `'AUTONOMA'`, `'COMUNIDAD AUTONOMA'`; `tipo_contrato_raw = 'Negociado sin
  publicidad'` and `'Abierto'`, procedure values in the contract-type column), and 1 uses a
  NIF the question never gave (`A08435356`, the prompt's third example, in i41).
- Closed lists on 5434 with January–June (2026-10-25): `nivel1` on `concesion`,
  `v_concesion_rollup`, `v_ruta_convocatoria` and `v_metrica_ruta` is AUTONOMICA 204,266,
  ESTADO 148,082, LOCAL 79,983, OTROS 1,528 (rows of `v_concesion_rollup`); on `convocante`
  the same four in lowercase. `procedimiento_raw` on `v_adjudicacion`: Abierto 3,615, NULL
  932, Negociado sin publicidad 496, Negociado con publicidad 111, Restringido 93.
  `tipo_contrato_raw`: Servicios 2,817, Suministros 1,968, Obras 423, Mixto - Suministros 27,
  Mixto - Servicios 8, Mixto - Obras 3, NULL 1. `SELECT DISTINCT` of each: 0.40 s on
  `v_concesion_rollup`, 0.21 s on `concesion`, 0.27 s on `v_ruta_convocatoria`, 0.84 s on
  `v_metrica_ruta`, under 10 ms on the rest.
- Live on the worktree's demo (2026-10-25, 5434 with January–June): i41's question answered
  `(0, NULL)` on attempt 2 in 18.9 s; i33's question answered five rows on attempt 2 in 21.4 s
  after the list check sent `nivel1 = 'MINISTERIO'` back.

## The coverage read before and after `0040` — measured 2026-10-26 (PROGRESS §79)

On a clone of 5433 holding the whole of 2025, read-only, one run each.

- **The chat's grants coverage read** (`ejecucion.CONSULTA_COBERTURA`, `concesiones`): 16.4–20.2 s with `0036`
  and JIT on, 11.3 s with JIT off; 7.3–8.4 s with `0040` and JIT on, 3.2–3.7 s with JIT off.
- **JIT alone** compiled 1,016 functions in 5.0 s for that read with `0036`, and 870 in 4.2–4.3 s with `0040`.
- **`concesion` is 893 MB** (973 MB with indexes) for 1,007,567 rows; `0036` read 1,451,278 blocks for one grants
  read. `concesion_por_codigo_idx` is 74 MB and built in 2.1 s.
- **Commands** (seconds, `0036` JIT on / off, `0040` JIT on / off): `cobertura` 20.95 / 15.03 / 9.49 / 4.09,
  `metricas` 38.35 / 38.95 / 29.49 / 20.59, `ficha Q2866001G` 27.44 / 21.03 / 15.79 / 8.07.
- **After applying `0040` on 5434** (JIT off, load about 5): the grants read as `boe_demo_chat` 5.24 s cold,
  3.13 s warm; a grants chat answer 7.15 s; pages `/` 7.4 s, `/cobertura` 5.9 s, `/retrasos` 8.0 s, `/ficha` 11.6 s,
  `/metricas` 27.6 s.

## The `/metricas` page on the demo copy, measured 2026-12-27 (after PROGRESS §132)

Measured on 5434 as rebuilt in §132, read-only throughout. The loaded run was at about 09:20 Madrid time, with the
web of `849c840`; the quiet one at about 19:20, with the web restarted at 11:07 for §133. Page times are `curl`'s
`time_total`; query times are psql's `\timing` on the exact statements `metricas.leer_metricas` sends (one per view
of `metricas.VISTAS`, the two companion reads and the period read), each run alone; load averages are `uptime`'s;
memory and disk figures come from `docker stats` and the container's cgroup `memory.stat`.

- Quiet machine (load average 2.5 to 3.5, 5433 stopped): `/metricas` 200 in 27.7, 27.1 and 27.3 s. Its 17
  queries, timed one by one as `boe_demo_paginas` with JIT off, add up to about the same, in two runs: the coverage
  read without `ventana` (both ledgers in one query) 6.8 and 7.1 s; `v_metrica_solapamiento` 3.5 and 3.1 s,
  `v_metrica_dependencia_beneficiario` 3.4 and 3.3 s, `v_metrica_pares_repetidos` 3.2 and 3.3 s,
  `v_metrica_concentracion_convocante` 3.0 and 2.8 s, `v_metrica_composicion` 3.0 and 3.2 s; the other eleven 0.08
  to 0.73 s each.
- `EXPLAIN (ANALYZE, BUFFERS)` of that coverage read: 9.9 s, shared hit 333,509 and read 630,259 blocks (about 5.2 GB
  from outside Postgres's own memory). Inside it, the nodes over `concesion` (1,684,100 current rows) take 2.3 s for
  the current grants, 1.9 s for the tombstoned ones, 1.6 s for the routes and 0.9 s for an index scan whose estimate
  was 8,429 rows.
- `shared_buffers` is 128 MB, the default. The container's limit is 2 GiB and its file cache held 1.98 GB of it; the
  database is 2,512 MB, `concesion` 1,511 MB and 1,834 MB with its indexes. A warm page load read about 0.1 GB from
  disk (the container's block I/O, 56.9 to 57.0 GB).
- At load average 57 (other sessions' test suites, the Docker VM at 161% CPU) the same page answered 503 after 36 s
  with `QueryCanceled`, the pages role's 30 s limit. Under that load the coverage read without `ventana` passed 120 s,
  the grants one alone passed 200 s, and the contracts one took 18.9 s.

## Amounts, stored pages and long texts in the demo's dump, measured 2026-12-27 (PROGRESS §133)

Read from the dump of 2026-12-24 (`boe_demo-antes-de-132.dump` since §132) with `pg_restore -a` to a pipe and a Python
script, with no database. The scripts were temporary and printed only counts and shapes.

- BOE award amounts: 28,445 stored documents, 19,391 of them with an award amount, 23,850 amounts in all. With every run of
  digits written as one 9 they have four shapes: `9.9,9 euros.` 19,053, `9.9.9,9 euros.` 2,970, `9,9 euros.` 1,821 and
  `9.9.9.9,9 euros.` 6. The rule before §133 read all of them, and the one of §133 reads the same numbers.
- BDNS pages: 3,688 rows of `l0_paginas`. None holds an escaped NUL, a bare `NaN` or `Infinity`, or half of a UTF-16
  pair. `cuarentena` has 882 rows, open and closed.
- Distinct texts over 100 characters, the cut of `/ficha`: 46,862 call titles, 11 second and 3 third levels of the
  granting body, and 716 entity names. Masking before or after the cut gives the same page for every one. BOE body names
  and CPV labels were not measured.

## Control characters in the stored names, measured 2026-12-27 (PROGRESS §134)

Read from the demo copy on 5434, read only, with `~ '[\x01-\x1f]'` over every row, current or not.

- BOE: 25,747 rows of `contrato` (23,820 current). None has a control character in the buyer's NIF, name, NUTS,
  department code or department. The longest buyer name takes 151 bytes.
- BDNS: 1,702,004 rows of `concesion` (1,684,100 current). None has one in its three levels. 69 have one in the
  beneficiary's name and 17,379 in the call's title. In the current rows they are tabs, line feeds and carriage returns.
- BOE documents: none of the 28,445 rows of `l0_documentos` has a CDATA section, an XML comment or a numeric reference.
- Payer dimensions: `organo` 471 rows, `organo_grafia` 600, `convocante` 2,135 and `convocante_grafia` 2,136.

## The BDNS retry and load of 2026-12-27 (PROGRESS §132)

- `cola.procesar`, one range at a time, newest first, 00:15:10 to 00:40:38 Madrid time: 2026-10-15..2026-10-31
  54 requests, September 215, August 95, July 138, 2026-06-27..2026-06-30 20. All 522 came back with status 200,
  0.09 to 8.84 s apart, and none was a WAF page. 113 days `hecho` on their first attempt (106 repaginated, 6
  unchanged, 1 ingested); 719 of 719 BDNS days of 2025-01-01..2026-12-20 are `hecho`.
- `proyeccion 2026-06-27 2026-10-31`, exit 0: 127 windows, 262,447 read, 73,491 new, 183,285 unchanged, 5,380
  corrected, 949 tombstones, 291 quarantined, 126 substituted, 0 failures. By month: June 1,082 new and 187
  corrected, July 7,342 and 2,078, August 3,755 and 1,694, September 40,743 and 1,180, October 20,569 and 241.
  927 quarantine rows stay open, all `valor_fuera_de_rango` on `beneficiario`.
- Re-dated on 2026-12-27 out of windows older than 180 days: 21 grants from 18 windows (2025-02-18 to 2026-05-04), into
  2026-07-02..2026-10-30. With §131's seventeen left over, `ventanas de L0 sin reflejo en L1` reads 35/716.
- `entidades`: 1,684,100 current grants, 8,657 new entities, counts conserved 1,611,051/1,611,558
  (1,684,100/1,684,100 on the second pass); money without an entity type 1.581%, then 1.575%
  (€1,106,153,293.25 of €70,221,086,472.19) once three `Q` bodies were typed. `convocantes`: 2,135 payers,
  conserved 1,610,329/1,611,558. `rutas`: 86,908 calls, 2,596 new. 5433 is 2,667 MB.
- The demo copy, rebuilt 2026-12-27 from a 416,696,005-byte dump with 5433 stopped: healthy after 271 s, 2,511 MB,
  the same current rows by month as 5433. Pages at load average 7: `/` 0.6 s, `/buscar?q=agricultura` 1.9 s,
  `/cobertura` 18.8 and 22.2 s, `/retrasos` 23.2 s, `/ficha?q=Q2866001G` 38.9 s, `/metricas` 53.4 and 61.8 s. The
  chat's grants coverage read as `boe_demo_chat`, limit lifted, JIT off: 19.1 s, then 14.6 s; contracts 2.7 s. A
  contracts answer took 7.4 s and a one-day grants answer 18.5 s.
- The day that left the empty count (4 to 3) is 2026-10-24: in `conteos_dia`, `vacia` on 2026-10-27 18:33 UTC
  (the source declared 0 records), then `ingerida` with `total_elements` 5 on 2026-12-26 23:16 UTC. The three still
  empty are 2025-08-16, 2026-01-03 and 2026-01-11; the two failed ones that cleared, 2026-06-27 and 2026-10-15, are
  `repaginada`.

## The BDNS retry and load of 2026-12-23 (PROGRESS §131)

- `cola.procesar`, one range at a time, newest first, 23:27:48 to 23:34:31 Madrid time: 2026-12-06..2026-12-20
  34 requests, 2026-11-01..2026-11-29 87, 2026-10-01..2026-10-31 65, the last of them the WAF page for 2026-10-15
  (`http.parada`, `bloqueo`, 65 requests). All 186 came back with status 200, the WAF page included, 0.1 to 7.63 s
  apart. 58 days `hecho`.
- `proyeccion 2026-10-01 2026-12-20`: 158,398 read, 72,532 new, 77,509 unchanged, 8,313 corrected, 146 tombstones,
  44 quarantined, 3 substituted, 1 failure (2026-10-15, `CoberturaIrreconciliable`: its pages declare 52,899 to
  56,963 records). By month: October 9,245 new and 7,245 corrected, November 42,988 and 1,068, December 20,299 and 0.
  Of the 44 quarantined, 41 are new rows, all `valor_fuera_de_rango` on `beneficiario`, and 3 were already open on
  2026-10-29; 762 stay open.
- Re-dated tonight, by old date: 2026-08-17 24 grants (to 2026-10-02), 2025-07-31 two, and one each from 2025-06-02,
  2025-07-10, 2025-07-29, 2025-08-05, 2025-08-12, 2025-09-15, 2025-10-20, 2025-10-29, 2025-11-18, 2026-01-29,
  2026-03-31 and 2026-10-13 (re-swept itself, so it matches). With §129's seven left over and 2026-10-15's cut,
  `ventanas de L0 sin reflejo en L1` reads 19/715.
- `entidades`: 1,611,558 current grants, 4,889 new entities, counts conserved 1,539,120/1,539,172
  (1,611,558/1,611,558 on the second pass); money without an entity type 1.570%, then 1.557%
  (€1,067,843,016.93 of €68,587,387,068.85) once six `Q` bodies were typed. 5433 is 2,541 MB.
- The demo copy, rebuilt 2026-12-24 from a 392,090,546-byte dump: healthy after 305 s, 2,404 MB, the same current rows
  by month as 5433. The chat's grants coverage read as `boe_demo_chat`, limit lifted, JIT off: 14.6 to 26.8 s with
  5433 running, 49.4 s right after the same read on 5433 (77 to 89 s there), then 24.0, 14.6 and 8.4 s with 5433
  stopped; contracts 3.3 to 5.6 s. Pages at load average 7.6: `/` 0.6 s, `/buscar?q=agricultura` 0.6 s, `/retrasos`
  13.0 s, `/cobertura` 15.7 s, `/ficha?q=Q2866001G` 22.2 s, `/metricas` 68.1 s (48.8 and 62.1 s earlier). A contracts
  answer took 7.4 s and a one-day grants answer 26.1 s.

## The BDNS load of 2026-12-01..2026-12-05, measured 2026-12-22 (PROGRESS §129)

- `cola.procesar` over 2026-12-01..2026-12-20, 23:39:35 to 23:40:22 Madrid time: 18 requests, all 200, 0.9 to
  5.06 s between responses, then the WAF page (`http.parada`, `bloqueo`, 18 requests). Five days `hecho`.
- `proyeccion 2026-12-01 2026-12-05`: 17,849 read, 17,840 new, 9 corrected, 0 tombstones, 0 failures, 0 quarantined.
  The 9 corrected grants were re-dated from 2025-01-30, 2025-02-20, 2025-03-28, 2025-07-31, 2025-08-12, 2025-10-21,
  2026-05-25 and 2026-11-18 (two), and those 8 windows are the 8 in `ventanas de L0 sin reflejo en L1` (8/699).
- `entidades`: 1,539,172 current grants, 1,511 new entities; money without an entity type 1.574%, then 1.570%
  (€1,030,464,436.72 of €65,632,148,949.44) once `Q1073001H` and `Q4367035E` were typed. 5433 is 2,426 MB.
- The demo copy rebuilt from a 373,746,915-byte dump: healthy after 234 s, 2,303 MB. The chat's coverage read for
  `concesiones` 7.1 s, then 5.6 s; `contratos` 1.7 s; load average 6 to 15.
- The web on that copy, 2026-12-23 (PROGRESS §128), load average 6 to 9: `/` 12.2 s, then 12.7 s at the same
  time as `/cobertura` (13.1 s). One at a time, `/retrasos` 17.1 s, `/metricas` 38.2 s, `/buscar?q=cruz roja` 0.13 s
  and `/ficha?q=Q2866001G` 26.7 s, then 19.3 and 21.4 s. A grants answer took 14.3 s and a contracts answer 4.8 s.
- `/` on that web under load, the same evening, from its own log (UTC, when each answer ended): 503 after 30.5 s at
  22:01:12, during a full run of the suite; 200 in 13.7 s at 22:05:28; 503 after 30.6 s at 22:06:18, 200 in 30.2 s at
  22:06:53 and 503 after 30.1 s at 22:07:23, with the load average at 28 to 31; 200 in 20.8 s at 22:08:30 and in 16.1 s
  at 22:08:46, with it at 18 to 23. The 503s are `QueryCanceled`. The Mac has 10 cores. The next six, from 22:09:49 to
  22:19:42, answered 200 in 17.2, 9.6, 28.0, 15.0, 10.6 and 10.8 s.
- What `/` reads, the same evening on 5434 as the pages role with `jit = off` (PROGRESS §130), load average 12 to 13:
  `SELECT * FROM v_cobertura` 12.91 s, then 8.49 s (1,375 rows); only `ventanas del mes barridas` and `completitud del
  sumario` 0.10 s, then 0.10 s (642 rows, the same as in the full read). The app with only that read answered `/` in
  0.29, 0.16 and 0.14 s at load average 29 to 31.
- The web rebuilt with §130 the same night, on a Mac short of memory (16 GB of RAM; Docker's machine 8 GB; Ollama
  holding `qwen2.5-coder:7b`, 5.5 GB, for another program; about 14 GB of swap used and about 160 MB/s of swap-ins).
  From 23:45 to 23:53 Madrid time `/cobertura`, `/ficha?q=Q2866001G`, `/retrasos` and `/metricas` passed the 30 s limit
  each time, also one at a time, and `/` took 0.3 to 2.9 s, with one of 24.4 s. While `/cobertura` ran, 13 of 15
  samples of `pg_stat_activity` showed `DataFileRead`. At 23:58, with that model unloaded, 38 MB/s of swap-ins and
  about 10 GB of swap used: `/` 0.8 s, `/cobertura` 22.7 s, `/ficha?q=Q2866001G` 18.8 s, `/retrasos` 9.5 s, `/metricas`
  28.1 s, all 200.

## The dev database's loads, 2026-11-30..2026-12-20, measured 2026-12-22 (PROGRESS §126)

Read-only queries on 5433 after the load, which BDNS's WAF cut short.

- BDNS's WAF stopped the client twice: on 2026-12-21 after 15 requests, on 2026-12-22 after 7. 176 of the 180
  re-armed days are still `pendiente`, with 0 attempts.
- 2026-11-30: 20,699 records declared, 7,725 organisations (37.321%), all new grants dated that day, with
  €774,250,046.81 `ayuda_equivalente`.
- Three June days grew between ages 123–125 and 178–180 days. Declared counts: 2026-06-24 from 9,447 to 10,585,
  2026-06-25 from 65,134 to 74,852, 2026-06-26 from 5,813 to 6,004. They gave 1,614 new grants, 181 corrected (none
  changed its NIF, `id_persona` or date; 20 changed the payer levels) and 28 tombstones (€814,719.57).
- With everything: 1,521,332 current grants, €65,668,373,893.33 `ayuda_equivalente`; 11,974 without a NIF, with
  €646,739,663.25. November 2026: 35,028 grants, €2,526,618,426.09. 724 open quarantine rows, all D6-9's case.
- `ventanas de L0 sin reflejo en L1`: **1/695**, 2026-12-01, whose pages stopped at the block (4,530 organisations
  and 5,470 discarded records, a cut that does not add up).
- Money without an entity type **999,267,969.41/65,021,634,230.08 = 1.537%** with the curated list at 260 rows and
  6 `Q` NIFs left out (1.542% before the 3 typed in §126, 1.554% after O-22's 2).
- BOE: 966 announcements over 21 days, 13 with section 5A, 3 without an edition, 5 with an edition and no
  section 5A; **901 current contracts** in 721 announcements, 2 announcements quarantined (`sin_adjudicatarios`;
  35 open, 66 rows). Once per lot: November 2026 €689,810,026.45 (12.481% without an awardee key), December 1–20
  €838,389,385.20 (2.651%). With everything: 23,820 current contracts, €27,146,410,178.73 once per lot, 10.170% without
  an awardee key, 471 buyers.
- The BOE queue took 16 min 32 s for 21 days. The database is **2,403 MB** (2,519,309,335 bytes).
- How long BDNS days keep growing, for O-2 (read-only on `l0_paginas`, 2026-12-21). For each day swept before
  2026-12-02 and again that day: its age when first fetched (the first `date(fetched_at)` minus the day), and the
  growth of its declared total from that first fetch to the 2026-12-02 one.

  | Age when first fetched | Days | Growth |
  |---|---|---|
  | 3–6 days | 4 | +82.52% |
  | 7–13 days | 7 | +73.22% |
  | 14–20 days | 6 | +6.91% |
  | 36–40 days | 3 | +239.76% |
  | 47 days | 1 | +8.73% |
  | 281–349 days | 6 | +0.25% |
  | 370–614 days | 34 | +0.02% |

  Ages 48 to 280 were not swept twice, so they are unmeasured. The 36–40 row rests mostly on one day, which went from
  2,997 to 186,000 records declared; the other two went from 93,118 to 180,537 and from 23,515 to 39,915. The query,
  grouped by age (sum `antes` and `despues` over each row's ages for the table):

  ```sql
  WITH por_fecha AS (
    SELECT ventana, date(fetched_at) AS dia, max(total_elements) AS total
    FROM l0_paginas WHERE fuente = 'bdns' GROUP BY 1, 2
  ), primera AS (
    SELECT DISTINCT ON (ventana) ventana, dia, total FROM por_fecha ORDER BY ventana, dia
  ), rebarrido AS (
    SELECT ventana, total FROM por_fecha WHERE dia = '2026-12-02'
  )
  SELECT p.dia - p.ventana::date AS edad, count(*) AS dias, sum(p.total) AS antes, sum(r.total) AS despues
  FROM primera p JOIN rebarrido r USING (ventana)
  WHERE p.dia < '2026-12-02'
  GROUP BY 1 ORDER BY 1;
  ```

- The demo copy on 5434, rebuilt 2026-12-22 from a 370 MB dump, is 2,281 MB and was healthy after about 310 s. The
  chat's coverage read for `concesiones` took 10.9 s, then 15.1 s; `contratos` 1.8 s, then 1.7 s. The first two
  requests to `/` answered 503 after 30.6 and 30.9 s (CH-3), then 6.5–7.0 s. `/cobertura` 21.4 s, `/retrasos` 9.5 s,
  `/ficha?q=Q2866001G` 13.4 s, `/metricas` 24.7 s. A grants answer took 26.3 s and a contracts answer 5.7 s.

## A restored copy after `ANALYZE` and after `VACUUM (ANALYZE)`, measured 2026-12-22 (PROGRESS §127)

Each copy restored from the 370 MB `boe_demo.dump` into a throwaway `pgvector/pgvector:pg16` container with 2 GB of
memory, read with `SELECT * FROM v_cobertura` and `jit = off`.

- `EXPLAIN (ANALYZE, BUFFERS)` at load average 6 to 8, on one copy: after `ANALYZE` 13.9 s and 13.5 s, 1,023,757 blocks
  read, 1,521,332 heap fetches; after a `VACUUM (ANALYZE)` of the same copy 9.3 s and 8.4 s, 558,494 blocks read, 0 heap
  fetches.
- Three reads in a row, each variant on its own fresh copy. First run: after `ANALYZE` 71.1, 87.7 and 52.6 s at load
  average 54; after `VACUUM (ANALYZE)` 6.4, 6.2 and 6.2 s at 10. Second run: 12.2, 12.1 and 11.9 s at 8.3; 7.0, 6.3 and
  7.0 s at 4.6. `ANALYZE` took 4 to 9 s, `VACUUM (ANALYZE)` with `max_parallel_maintenance_workers = 0` 8 to 9 s.
- The `metricas` command at load average 31 to 42: 94.0 and 67.9 s after `ANALYZE`, 69.3 and 42.8 s after a
  `VACUUM (ANALYZE)` of the same copy.
- 5434 rebuilt with `VACUUM (ANALYZE)`, load average 10 to 14: healthy after 222 s. The chat's coverage read for
  `concesiones` 9.0 s, then 8.5 s; `contratos` 1.9 s. Web boot (`arranque_s`) 20.3 s. The first two requests to `/`
  200 in 11.1 and 11.9 s, then 8.2–9.6 s. `/cobertura` 9.1 s, `/retrasos` 10.4 s, `/metricas` 29.6, 29.0 and 28.5 s.
  The `metricas` command on it, at load average 15 to 19, 36.9 s and 30.0 s.

## The BDNS re-sweep of 2026-12-02 (PROGRESS §122)

Read-only queries on 5433 right after re-sweeping 2026-11-10..2026-11-29 and the 45 days that held a stale copy of a
re-dated grant, and on 2026-12-03 and 2026-12-04 for the tombstones and the new grants.

- **9,456 new grants, 2,171 corrected, 619 tombstones**, 4 copies displaced. The projection's 9,457 `nuevas` include
  grant 88584911, which BDNS moved from 2025-02-03 to 2026-10-29. The tombstones are that grant and 618 grants left
  without a current version (€15,439,434.50 `ayuda_equivalente`), none of them in any page fetched on 2026-12-02;
  whether BDNS withdrew them or moved them to a day the run did not touch is unmeasured. 65 days swept, 1 attempt each,
  351 requests to BDNS. 58 of the first 60 days declared a different count than before.
- **Days 5 to 10 weeks old were still gaining records.** Declared counts: 2026-09-21 from 93,118 to 180,537, 2026-10-29
  from 6,759 to 25,307, 2026-11-25 from 5,167 to 10,091, 2026-11-27 from 603 to 3,741. 2026-09-17 and 2026-09-18 gave
  842 and 1,984 new grants.
- **With everything: 1,512,021 current grants**, €64,878,660,486.24 `ayuda_equivalente`; 11,974 without a NIF, with
  €646,739,663.25. November 2026: 27,303 grants, €1,752,368,379.28. 724 open quarantine rows, all D6-9's case.
- `ventanas de L0 sin reflejo en L1`: **0/693** (40/691 before).
- Money without an entity type **1,004,308,390.56/64,231,920,822.99 = 1.564%** with the curated list at 255 rows and
  8 `Q` NIFs left out. The database is **2,384 MB** (2,500,017,175 bytes).
- The demo copy on 5434, rebuilt the same day from a 366 MB dump, is 2,264 MB and was healthy after about 330 s. The
  chat's coverage read for `concesiones` took 15.3 s cold, then 11.8 s; `contratos` 2.6 s, then 1.6 s. Pages: `/`
  17.9 s, `/metricas` 30.1 s, `/cobertura` 8.0 s, `/retrasos` 12.6 s, `/ficha?q=Q2866001G` 19.7 s. A grants answer
  took 28.0 s as the first question after the start and 10.9 s warm; a contracts answer 6.5 s.

## The dev database's loads, 2026-11-10..2026-11-29, measured 2026-11-30 (PROGRESS §121)

Read-only queries on 5433 right after the load of 2026-11-10..2026-11-29, before any re-sweep.

- **BDNS: 19,121 new grants**, 42 corrected and 3 quarantined (D6-9's asterisk case; 711 open in all). 20/20
  days, 75,755 records received, equal to the declared counts summed, **19,166 organisations (25.300%)**.
  Awards dated in the range, all in November: 19,163 (the new grants and the 42 corrected ones, which BDNS re-dated
  into November from days between 2025-01-13 and 2026-10-29), €1,094,740,814.52. Saturday 2026-11-28 and Sunday
  2026-11-29 were declared empty by the source.
- **With everything loaded: 1,503,183 current grants**, €64,314,363,849.85 `ayuda_equivalente`; 11,939 (0.794%)
  without a NIF, with €633,204,259.59 (0.985%).
- Money without an entity type is **986,213,890.03/63,681,159,590.26 = 1.549%** after `Q2673001J` and `Q2867009I`
  were typed (1.552% before them), and 9,809 of 381,703 entities with a NIF have no type.
- `ventanas de L0 sin reflejo en L1` reads **40/691** (27/673 before): the 17 old days of the 42 re-dated grants
  are all among the 40.
- **BOE: 967 announcements and 17 summaries, 773 current contracts** in 724 announcements, €585,361,796.83 once
  per lot; 2 announcements quarantined (`sin_adjudicatarios`, 33 open in all). 14 publishing days with section 5A,
  3 without an edition, 3 with an edition and no section 5A. With everything: 22,919 current contracts,
  €26,289,589,530.70 once per lot, 10.393% without an awardee key, 468 buyers.
- The BDNS queue took 44 s for 20 days and the BOE queue 16 min 45 s after it. The database is now **2,354 MB**
  (2,468,133,911 bytes), against 2,306 MB before.
- The demo copy on 5434, rebuilt 2026-11-30 from a 356 MB dump, is 2,238 MB and was healthy after about 245 s. The
  chat's coverage read for `concesiones` took 11.9 s, then 11.7 s; `contratos` 1.7 s twice. Pages: `/` 10.6 s,
  `/metricas` 32.3 s, `/cobertura` 8.7 s, `/retrasos` 13.8 s, `/ficha?q=Q2866001G` 22.8 s. A grants answer took
  10.2 s and a contracts answer 5.6 s.

## The dev database's loads, 2026-10-27..2026-11-09, measured 2026-11-10 (PROGRESS §95)

Read-only queries on 5433 right after the load of 2026-10-27..2026-11-09, before any re-sweep.

- **BDNS: 7,517 new grants**, 15 corrected and 2 quarantined (D6-9's asterisk case; 708 open in all). 14/14
  days, 31,410 records received, equal to the declared counts summed, **7,534 organisations (23.986%)**.
  Awards dated in the range: 4,515 in October (27–31), €170,326,899.25, and 3,017 in November (1–9),
  €217,344,558.05. Saturday 2026-11-07 was declared empty by the source.
- **With everything loaded: 1,484,062 current grants**, €63,228,486,171.92 `ayuda_equivalente`; 11,916 (0.803%)
  without a NIF, with €629,549,383.78 (0.996%).
- Money without an entity type is **972,905,045.36/62,598,936,788.14 = 1.554%** after `Q9350012B` was typed
  (1.556% before it), and 9,781 of 379,661 entities with a NIF have no type.
- **BOE: 461 announcements and 12 summaries, 378 current contracts** in 326 announcements, €190,736,724.04 once
  per lot (October 27–31 €104,719,757.25, November 1–9 €86,016,966.79); 1 announcement quarantined
  (`sin_adjudicatarios`, 31 open in all). 8 publishing days, 2 without an edition, 4 with an edition and no
  section 5A. With everything: 22,146 current contracts, €25,704,227,733.87 once per lot, 10.340% without an
  awardee key, 465 buyers.
- The BDNS queue took 30 s for 14 days and the BOE queue 486 s, in parallel. The database is now **2,306 MB**
  (2,418,064,407 bytes), against 2,293 MB before.
- The demo copy on 5434, rebuilt 2026-11-11 from a 351 MB dump, is 2,192 MB and was healthy after 231 s. The chat's
  coverage read for `concesiones` took 10.0 s, then 9.7 s; `contratos` 1.6 s, then 1.4 s. Pages: `/` 13.7 s,
  `/metricas` 33.1 s, `/cobertura` 9.0 s, `/retrasos` 15.4 s, `/ficha?q=Q2866001G` 19.3 s. A grants answer took
  9.42 s and a contracts answer 5.77 s.

## The dev database's loads, January–October 2026, measured 2026-10-27 (PROGRESS §81)

Read-only queries on 5433 right after the load of 2026-01-01..2026-10-26, before any re-sweep.

- **BDNS, January–October 2026: 469,029 current grants**, €19,842,134,562.14 `ayuda_equivalente`.
  299/299 days, 7,630,981 records received, equal to the declared counts summed, **469,158
  organisations (6.148%)**, 469,013 new grants, 16 corrected and 129 quarantined. Per award month:
  January 16,454, February 35,280, March 59,928, April 43,713, May 50,360, June 97,225, July 59,237,
  August 25,271, September 47,644, October 33,917. Largest day: 2026-07-28, 516,886 records.
  2026-01-03, 2026-01-11 and 2026-10-24 were declared empty by the source.
- **No NIF in 2026: 3,772 of 469,029 (0.804%), €222,659,465.49 of the money (1.122%).** With 2025:
  11,909 of 1,476,545 (0.807%), €626,280,569.97 of €62,862,026,473.68 (0.996%).
- **Money without an entity type: 1,254,011,050.62/62,235,745,903.71 = 2.015%** after the load, with
  44 untyped `Q` NIFs at ≥ €1M. After 40 of them were typed the same day:
  **971,704,196.41/62,235,745,903.71 = 1.561%**, and 9,761 of 378,821 entities with a NIF without a type.
  2026 alone: 287,595,817.31/19,619,475,096.65 = 1.466%.
- **BOE, January–October 2026: 10,438 announcements and 258 summaries, 8,929 current contracts** in
  7,085 announcements, €6,222,054,973.09 once per lot; 15 announcements quarantined (`sin_adjudicatarios`).
  215 publishing days, 41 without an edition, 43 with an edition and no section 5A. With 2025: 21,768
  current contracts, €25,513,491,009.83 once per lot, 462 buyers.
- **Time:** the BDNS queue took 2,346 s for 299 days and the BOE queue about 3 h 1 min, in parallel.
- **Size: 2,293 MB** (2,404,744,215 bytes) with 2025 and January–October 2026, 1,620 MB just before.
  `concesion` is 1,586 MB.
- **The demo copy on 5434 with 2026:** a 348 MB dump, 2,180 MB restored, healthy after about 220 s. The chat's
  coverage read for `concesiones` took 26.9 s before autovacuum analysed `concesion` and 7.0 s, then 5.9 s,
  after; `contratos` 1.5–1.7 s. Pages: `/` 13.8 s, `/metricas` 49.0 s, `/cobertura` 9.6 s, `/retrasos` 14.5 s,
  `/ficha?q=Q2866001G` 28.3 s. A grants answer 13.3 s, a contracts answer 5.44 s.

## The dev database's loads, July–December 2025 — measured 2026-10-26 (PROGRESS §78)

Read-only queries on 5433 right after the load, before any re-sweep.

- **BDNS, the whole of 2025: 1,007,532 current grants**, €43,027,101,507.67 `ayuda_equivalente`;
  `convocantes` found 1,007,532/1,007,532 with a payer. July–December alone: 184/184 days,
  11,769,699 records received and stored equals declared on every day, **574,161 organisations
  (4.878%)**, 573,673 grants and 488 quarantined. Per award month: July 83,555, August 47,177,
  September 81,599, October 98,334, November 105,637, December 157,371. Largest day: 2025-11-03,
  2,199,112 records. 2025-08-16 was declared empty by the source.
- **No NIF: 8,137 of 1,007,532 current grants (0.808%), €403,621,104.48 of the money (0.938%).**
- **Money without an entity type: 1,556,478,645.44/42,623,480,403.19 = 3.652%** after the load, with
  111 untyped `Q` NIFs at ≥ €1M. After 108 of them were typed the same day:
  **704,889,575.09/42,623,480,403.19 = 1.654%**, and 9,056 of 328,195 entities with a NIF without a type.
- **BOE, the whole of 2025: 15,308 documents and 12,839 current contracts**, 417 buyers,
  €19,291,436,036.74 once per lot. July–December alone: 8,596 announcements and 158 summaries, 7,592
  contracts, 7 announcements quarantined (`sin_adjudicatarios`). Money once per lot by publication month:
  July €718,615,346.74, August €4,567,824,589.08 (one lot, `BOE-B-2025-29863` lot 1, is €3,400,000,000.00
  of it), September €672,567,359.68, October €1,249,433,860.53, November €852,428,940.42, December
  €1,183,030,479.44.
- **The coverage read with the year (CH-2):** `v_cobertura`'s `concesiones` rows take 16.3–17.0 s as
  `boe_demo_chat` on 5434 and 17.0–17.3 s as `boe` on 5433; `contratos` 1.1 s.
- **Size: 1,546 MB** for the whole database with the year of both ledgers.

## The dev database's loads, March–June 2025 — measured 2026-10-25 (PROGRESS §76)

Read-only queries on 5433 right after the load, before any re-sweep.

- **BDNS, January–June 2025: 433,859 current grants**, €14,926,210,730.76 `ayuda_equivalente`;
  `convocantes` found 433,859/433,859 with a payer. March–June alone: 122/122 days, 3,856,268
  records received and stored equals declared on every day, **342,712 organisations (8.887%)**,
  342,623 grants and 89 quarantined. Per award month: March 65,466, April 67,856, May 106,568,
  June 102,733. Largest day: 2025-03-18, 431,602 records.
- **No NIF: 5,486 of 433,859 current grants (1.264%), €224,849,456.64 of the money (1.506%).**
- **Money without an entity type: 788,893,405.43/14,701,361,274.12 = 5.366%**, with 73 untyped `Q`
  NIFs at ≥ €1M holding €573,067,439 of the `Q` gap's €655,865,963. After 70 of them were typed the same day
  (TQ-2): **222,374,682.83/14,701,361,274.12 = 1.513%**, and 4,866 of 182,257 entities with a NIF
  without a type.
- **BOE, January–June 2025: 6,554 documents and 5,247 current contracts**, 327 buyers. March–June
  alone: 4,739 documents, 3,599 contracts, 8 announcements quarantined (`sin_adjudicatarios`).
  Money once per lot by publication month: March €564,923,696.36, April €1,150,030,107.69, May
  €5,185,246,236.20 (two MUFACE lots are €4,302,029,205.93 of it), June €1,117,579,112.54.
- **One buyer NIF, two ministries: `S2800568D`** publishes `9589` (2 contracts) and `9595` (1); both
  unmapped, so domain 0. The only such NIF among 327.
- **Size: 666 MB** for the whole database with six months of both ledgers.

## CPV and the winner's SME flag in BOE's L0 — measured 2026-10-16 (A2 + A3, PROGRESS §58)

5433, read-only, `0001`–`0033`, over the **1,238 formalizaciones with a current `contrato`
row (1,648 rows)**; each has one L0 copy (1,764 announcements stored). Design:
[`2026-10-16-unidad-a2-a3-cpv-pyme-design.md`](2026-10-16-unidad-a2-a3-cpv-pyme-design.md) §2.

- **`<analisis>/<materias_cpv>`: 1,238 of 1,238** (1,764 of 1,764 announcements), one
  `NNNNNNNN label` line per code, every line readable. Lines per formalización: 1 → 1,086,
  2 → 116, 3 → 21, 4 → 9, 5 → 4, 7 → 2. Division-level codes except 11 distinct group-level
  ones across the 1,764.
- **The free-text `Códigos CPV` block: 1,122 of 1,238 (90.6%)**, 865 a plain list, 257 a
  `CPV principal` plus per-lot lines; the 116 without it are template B (awardees under root
  5). Its divisions match `<materias_cpv>`'s in 1,088 of the 1,122.
- **«El adjudicatario es una PYME.»: 882 of 1,648 rows**, an unlabelled pair in the awardee's
  own group; 766 rows without it. No negative sentence exists in L0. 683 announcements carry
  at least one, 29 mix. By NIF (1,001): 584 always with it, 391 never, 26 both ways.
- **After `0034` and a re-projection, on a clone of 5433** (2026-10-16): 1,648 rows
  `reparseados`, exit 0; `cpv_raw` and `cpv_codigos` in 1,648 of 1,648; `es_pyme` true 882,
  `NULL` 766, false 0; `metricas` and `cobertura` printed the same bytes before and after.

## Contract concentration, dependency and repeat pairs — measured 2026-10-17 (A5, PROGRESS §60)

5433, read-only, `0001`–`0033`, over `v_adjudicacion` (1,648 current contract rows, 185 buyers).
Design: [`2026-10-17-unidad-a5-metricas-contratos-design.md`](2026-10-17-unidad-a5-metricas-contratos-design.md) §1.

- **Keyed awardees: 942** distinct upper-cased NIFs over 1,483 of 1,648 rows; the other 165 rows
  have no usable key. By number of buyers: 1 → 827, 2 → 85, 3 → 19, 4 → 6, 5 → 3, 6 → 1, 8 → 1.
  52 win only shared lots, so their own money is 0. 7 have a natural person's NIF shape.
- **Buyers by keyed awardees:** 1 → 59, 2 → 29, 3 → 19, 4 or more → 70; 8 have none.
- **Pairs (buyer, keyed awardee): 1,107**; 118 span more than one announcement, 31 both months,
  and 89 have several lots in one announcement. Their own money adds to €1,018,640,301.07.
- **After `0034` and `0035` on a clone of 5433** (2026-10-17): `metricas` exits 0, the nine
  older blocks print the same bytes, and the three new blocks have 185, 942 and 1,107 rows;
  `metricas 2025-02` gives 124, 497 and 541.

## The coverage companions per month — measured 2026-10-17 (A8b, PROGRESS §61)

A clone of 5433 with `0034`–`0036` applied, `cobertura 2025-01` and `cobertura 2025-02`; the same
figures came from `0036`'s body run on 5433 inside a rolled-back transaction. Design:
[`2026-10-17-unidad-a8b-cobertura-periodo-design.md`](2026-10-17-unidad-a8b-cobertura-periodo-design.md) §1.3.

- Contracts: current rows 825 in January and 823 in February (1,648 together), lots 784 and 757
  (1,541), announcements attempted 635 and 603 (1,238). `adjudicatario sin clave` 71/825 and
  94/823 (165/1,648).
- **`dinero sin clave` differs by month: €232,869,062.66 of €1,059,115,831.20 (22.0%) in January,
  €73,014,770.33 of €970,640,476.86 (7.5%) in February**, against 15.1% over both. Lots with
  several winners: 15/784 and 6/757.
- Grants: current grants 41,178 and 50,058 (91,236). `convocatoria sin ruta clasificada` counts
  1,135 and 2,240 convocatorias, which add to more than the 3,163 of both months together because
  212 award in both; it is the one figure whose months do not add.
- With no period, `v_cobertura` returns 0032's 149 rows unchanged and one more,
  `contrato sin fecha de publicación`, 0/1,648. A full read takes 1.50–1.57 s on 5433 (1.42–1.64 s
  before `0036`).


## Publication delay per granting body — measured 2026-10-19 (A6, PROGRESS §68)

5433, read-only, `0001`–`0037`; the per-body figures come from `0038`'s body run on 5433 inside a
rolled-back transaction. Design:
[`2026-10-19-unidad-a6-retraso-por-convocante-design.md`](2026-10-19-unidad-a6-retraso-por-convocante-design.md) §1.
These describe two award months observed 19–20 months late, not a population, and nothing here is
compared with a legal deadline (no file cites one).

- `v_retraso_publicacion`: 2025-01, 41,178 grants, min 0 · p50 54 · p90 151 · max 624 days,
  horizon 592, 31/31 windows; 2025-02, 50,058 grants, min 0 · p50 34 · p90 292 · max 590,
  horizon 577, 28/28. Neither month's p90 is censored.
- Every current grant has a granting body (`sin convocante en la dimension` 0/91,236). Bodies
  with grants: **422 in January, 612 in February**. Of them, 119 and 159 have one grant, 174 and
  251 have 2–9, and 5 and 9 have 1,000 or more (24,729 and 32,314 grants).
- The 20 largest bodies hold **33,921 of 41,178** grants in January and **38,064 of 50,058** in
  February. Three bodies have a censored p90 (it reaches the month's horizon): two in January
  (9 grants and 1 grant) and one in February (1 grant), all `local`.
- Joining `v_concesion_rollup` to `concesion` on `id` alone gives 41,211 January rows where there
  are 41,178: `concesion.id` is unique only among current rows.
- The per-body aggregate takes 152 ms over the 91,236 rows.


## CPV and the SME mark on the pages — measured 2026-10-19 and 2026-10-20 (A2b + A3b, PROGRESS §71)

5433, `0001`–`0038`, read-only `SELECT`s each inside `BEGIN READ ONLY; … ROLLBACK;` on
2026-10-19. "Current" means `valid_to IS NULL`; euros are `importe_lote` on `representa_al_lote`
rows of `v_adjudicacion`. Design:
[`2026-10-19-unidad-a2b-a3b-paginas-design.md`](2026-10-19-unidad-a2b-a3b-paginas-design.md) §1.

CPV:

- 1,648 current `contrato` rows (1,655 with history). `cpv_codigos` is non-empty on all 1,648 and
  `cpv_raw` is never `NULL`; the line count of `cpv_raw` equals `cardinality(cpv_codigos)` on every
  row, and no row repeats a code.
- Codes per row: 1 in 1,359 rows, 2 in 205, 3 in 25, 4 in 22, 5 in 19, 7 in 18. All 2,153
  occurrences match `^\d{8}$`; none has a check digit or a `-N` suffix.
- 49 distinct codes in 40 divisions. 1,779 occurrences are division-level (`NN000000`), 374
  group-level (`NNN00000`), none finer.
- CPV belongs to the announcement: no announcement has two different lists, in `cpv_codigos` or in
  `cpv_raw`. Codes per announcement: 1 in 1,086, 2 in 116, 3 in 21, 4 in 9, 5 in 4, 7 in 2: 1,451
  distinct (announcement, code) pairs over 1,238 announcements.
- Grain: 1,238 announcements, 1,541 lots, 1,648 rows. 1,123 announcements have one lot and 115
  have more (the largest has 28). A lot is `(documento_id, coalesce(lote, '-'))`.
- Lots without a readable CPV list: 0 of 1,541.
- No CPV taxonomy table is loaded. The only labels are BOE's own, one per line of `cpv_raw`, and
  each of the 49 codes has exactly one. Nothing in the data names the 40 divisions.
- 272 rows touch 2 to 7 divisions, so euros per division add up to more than the real total of
  €2,029,756,308.06 over 1,541 lots. By division (lots / announcements / euros): 50 is 270 / 217 /
  €264.8M; 45 is 126 / 106 / €439.2M; 30 has the most money, €467.3M over 49 lots.

The SME mark (`es_pyme`):

- Rows: `true` 882, `NULL` 766, `false` 0 (the CHECK forbids it). Every row has an awardee.
- Announcements: 683 have at least one marked awardee, 555 have none, 29 mix both. Lots: 11 mix
  marked and unmarked awardees.
- Awardees by `clave_adjudicatario(nif, raw)`: 1,065; 616 always marked, 423 never, 26 marked in
  one announcement and not in another.
- Money by lot: every awardee marked, 845 lots and €349.8M; mixed, 11 lots and €488.3M; none
  marked, 685 lots and €1,191.7M. Summing `importe_adjudicacion` over rows counts a shared lot once
  per awardee: one lot with 26 awardees gives €4.94bn on rows against €190M for the lot.
- The source wording is `12.13) El adjudicatario es una PYME.` inside each awardee's group. 683 of
  the 1,238 current contract announcements in `l0_documentos` contain it, exactly the 683 with a
  `true` row, and a case-insensitive `es una pyme` finds no other wording. Of the 555 without a
  mark, 509 contain "pyme", and every hit is the label `Número de ofertas recibidas de PYMEs:`
  (bid data that storage decision 16 drops). With that label removed, 0 of the 555 mention PYME,
  and "pequeña y mediana" appears in none.

Clone check, 2026-10-20: a `pg_dump` of 5433 restored into a throwaway container, `0039` applied
there, `main` `449ebe8` against the branch:

- `metricas`, `metricas 2025-01` and `ficha` for `A28512598`, `B06215057` (only marked),
  `B74024472` (only unmarked) and `B85489276` (both) exit 0 in both trees. In the six outputs,
  0 old lines changed and only lines were added (91 in `metricas`, 93 in `metricas 2025-01`).
- `v_metrica_cpv`: 49 rows, `anuncios` adding to 1,451.
- `v_metrica_pyme`: 185 buyers; summed over rows, `contratos` 1,648, `contratos_pyme` 882, `lotes`
  1,541, `lotes_pyme` 845, `euros` €2,029,756,308.06, `euros_lotes_pyme` €349,819,448.54 and
  `euros_lotes_mixtos` €488,272,174.00. The euros equal `v_adjudicacion`'s lot total exactly.
- Companions: `lote sin CPV legible` 0/1,541 and `adjudicatario sin marca PYME` 766/1,648.

## The chat model on the AWS instance, measured 2026-10-25 (AWS demo design §6)

`m7i-flex.large` in eu-west-1 (2 vCPU, no GPU), Ollama in Docker, model
`boe-demo-qwen25coder3b:27f0f04ff1fd` (qwen2.5-coder 3b with the prompt baked in; the fixed prompt
takes 4,847 of 8,192 tokens), the demo copy of 5433 at `0039` dumped 2026-10-24, branch `aws-demo`
at `8d8002e`. `evaluar_preguntas … desarrollo`, with `ollama stop` first so the load is cold. Raw
output: [`2026-10-13-demo-aws/medicion-desarrollo-2026-10-25.txt`](2026-10-13-demo-aws/medicion-desarrollo-2026-10-25.txt).

- Development slice, 22 questions: **8/22 on the first attempt, 10/22 with the retry**. This is the
  first score for prompt `27f0f04ff1fd`. The 6/20 in the web demo design is prompt `3ef39f777eb8`
  on 20 questions, and the two do not compare.
- Warm latency: median **44.2 s**, maximum 90.9 s. One-attempt answers took 14.34–48.5 s and
  two-attempt ones 62.04–90.94 s. The median is under the 60 s the AWS `LEEME.md` sets for showing
  the demo on this instance.
- Cold load and warm-up: 224.9 s. The whole run: 1,308 s.
- Abstention: of the 3 questions with no answer in the data, 1 got no SQL; p31 (employees) and p32
  (next year's grants) got SQL. All 19 questions with a reference got SQL.
- The 12 misses: placeholder identifiers instead of the `buscar_*` functions (p20, p28, p31);
  columns that do not exist or the wrong one (p08, p11, p22, p29); a wrong filter (p05, p23); a
  statement the pre-check rejected because it did not start with `SELECT` (p13); no abstention
  (p32); and p10, which puts grants and contracts in one column with `UNION`. The `suma prohibida`
  check does not flag p10, since it looks for the two ledgers summed.

## RDS sin superusuario (2026-10-29)

The role script `roles_demo.sql`, unchanged, on two databases whose admin is not a superuser: a
local `pgvector/pgvector:pg16` whose admin has `CREATEROLE` and `CREATEDB`, and a real RDS instance
(PostgreSQL 16.15, `db.t4g.micro`, master `boe_admin`, member of `rds_superuser`), each with the
schema of `boe_demo.dump` and no data ([AWS RDS design](2026-10-29-demo-aws-rds-design.md) §1.3).
Script and raw outputs: [`2026-10-29-demo-aws-rds/`](2026-10-29-demo-aws-rds/).

| What | Local stand-in | Real RDS |
|---|---|---|
| The 40 `pg_catalog` revokes | warn, change nothing; the chat role can run all 40 | the same |
| `ALTER ROLE boe_demo_chat SET temp_file_limit` | refused | works (RDS gives the parameter the context `rds_superuser`) |
| `demo_chat` objects handed to `boe_demo_definidor` | fails until the admin is granted that role and the definer gets `CREATE` on the schema | works with the script unchanged |
| `REVOKE CONNECT, TEMPORARY` on `postgres` and `template1` (`roles_demo.sh`) | warns, changes nothing | works: the chat role cannot connect to `postgres`, `template1` or `rdsadmin` |
| Revokes on pgvector's functions in `public` | warn | work |

On RDS the only gap is the 40 revokes, 40 signatures under 29 names. What the chat's SQL can do
through it, measured on the local stand-in through `guarda.comprobar` and `ejecucion.ejecutar`, one
connection per query (`sondas.py`), before `guarda.comprobar` refused the names:

- `set_config` runs, and it cannot lift the 10 s limit of the query that calls it: both forms tried
  were cancelled at 10.0 s.
- It can raise `work_mem` mid-query: a sort that spilled 41,128 kB to disk at the role's 16 MB ran in
  192,055 kB of memory after `set_config('work_mem', '900MB', true)` in an outer row.
- `pg_logical_emit_message` wrote about 46 MB of WAL in 0.5 s inside the read-only transaction.
- `query_to_xml` and `ts_stat` run SQL written inside a string; `ts_stat` ran `set_config` that way.
- `pg_advisory_lock` takes a session lock, which dies with the per-request connection.

Server defaults on the RDS instance: `max_connections` 79, `shared_buffers` 230,818 kB, `work_mem`
4 MB, `maintenance_work_mem` 64 MB, `temp_file_limit` none.

`pg_catalog` on a plain PostgreSQL 16.15 (`pgvector/pgvector:pg16`, 2026-10-30) holds 3,286
functions. A minor release never changes the catalog, so another count on RDS means RDS adds
functions there (LEEME, first-deploy check 2).

### One query can restart a 1 GiB PostgreSQL (2026-10-30)

Found by the code review of unit aws-rds, measured on local `postgres:16` containers as a plain
role with the chat's `statement_timeout` 10 s and `work_mem` 16 MB. Each query below passes
`guarda.comprobar`.

| Container | Query | Result |
|---|---|---|
| 1 GiB, no swap, `shared_buffers` 230 MB (as the micro) | `SELECT length(repeat('<50 x>', 20000000))`, a 1 GB string | backend killed (signal 9); the server resets every connection and runs crash recovery |
| the same | `SELECT length(format('%1000000000s', 'x'))` | the same |
| the same | `SELECT length(string_agg('<50 x>', '')) FROM generate_series(1, 20000000)` | the same |
| the same | `SELECT length(lpad('', 250000000, '<50 x>'))` | 250,000,000 in 1.4 s. In a UTF8 database `lpad` accepts at most 268,435,454 characters and answers `requested length too large` from 268,435,455 (bisected on an uncapped `postgres:16`) |
| the same | `SELECT length(repeat('x', 1000000000))` | cancelled at 10 s |
| 1 GiB plus 1 GiB of swap (Docker's default with `--memory=1g` alone: `MemorySwap` 2 GiB, `memory.swap.max` 1 GiB, and the Docker VM has 1 GiB of swap) | the 1 GB `repeat` | 1,000,000,000 in 7.7 s |
| 2 GiB, no swap, default `shared_buffers` (the old Docker database) | the 1 GB `repeat`, then two in one query | the first finishes in 3.1 s; the two together crash it |

## The web's boot reads on a cold cache, measured 2026-11-03 (PROGRESS §89)

`esquema.listas_cerradas` and the period read, one by one, as their roles, on the demo copy of
January 2025 to October 2026 (`concesion` heap 1,314 MB, database 2,180 MB). Before each run the
server was restarted, which clears its shared buffers, and each of the database's files was dropped
from the Docker VM's page cache with `dd iflag=nocache count=0`; `fincore` then showed 0 B of
`concesion` resident. The throttled rows are a copy of the volume in a container with
`--device-read-bps /dev/vda:…`, `--memory=1g` and `--cpus=2`, and "no swap" adds `--memory-swap=1g`.
Each cell is the range over the runs. Load is the Mac's one-minute average, with other sessions at
work. All seconds. The commands: [`copia-lenta.md`](../../../.claude/skills/verify/copia-lenta.md).

| Where | Runs | `concesion.nivel1` | `v_concesion_rollup.nivel1` | `convocante` and the contract lists | Period | Whole |
|---|---|---|---|---|---|---|
| 5434 unthrottled (2 GiB), warm | 1 | 1.46 | 0.88 | 0.12 | 0.07 | 2.64 |
| 5434 unthrottled (2 GiB), cold | 1 | 5.34 | 2.38 | 0.38 | 0.58 | 8.87 |
| 125 MiB/s, 1 GiB, no swap, cold, load 6 | 3 | 10.49–10.50 | 4.26–4.54 | 0.13–0.16 | 0.07–0.17 | 15.12–15.35 |
| 125 MiB/s, 1 GiB, no swap, cold, load 10 to 17 | 3 | 11.46–13.45 | 8.87–12.70 | 0.50–0.87 | 0.46–1.88 | 23.60–26.52 |
| 125 MiB/s, 1 GiB plus 1 GiB of swap, cold, load 8 to 9 | 2 | 10.46–10.83 | 5.60–6.40 | 0.16–0.28 | 0.20–0.28 | 16.69–17.99 |
| 11 MiB/s, 1 GiB, no swap, cold, load 6 to 9 | 2 | 119.53–119.60 | 45.60–52.05 | 1.36–1.51 | 0.08–0.89 | 166.83–174.44 |

The read of `concesion.nivel1` is the heap divided by the disk speed: 1,314 MiB at 125 MiB/s is 10.51 s
and at 11 MiB/s is 119.45 s. Swap made no visible difference. The first runs of 2026-11-03, one per
speed with swap available, gave 10.48 s and 119.66 s for that read, and the fastest whole runs at
125 MiB/s had no swap. A busy machine does matter at that speed: the same no-swap runs reached 13.45 s
for that read and 26.52 s whole at load 10 to 17.

The speeds stand for a `db.t4g.micro` on 20 GiB of gp3: AWS publishes 125 MiB/s for that volume and,
for a `t4g.micro`, 260.62 MB/s for at least 30 minutes every 24 hours and 10.88 MB/s after that.
`11mb` is 11.53 MB/s, so the published baseline is about 6% slower, and the same division gives 127 s
there (calculated, not run). No row is RDS. On the Mac, the cold row does not reach the chat role's
10 s, so a boot after this eviction also passes on the code before the fix; the real failures of
2026-11-03 needed a slower read than this eviction gives. At 125 MiB/s with swap available the code
before the fix did fail: `QueryCanceled`, exit 1, after 10.47 s. An immediate second start with no new
eviction passed in 13.93 s, with 786 MB of `concesion` in the page cache by its end. So at this speed
a retry passes on what the first attempt read; that it would at 11 MiB/s was not tried.

With `LIMITE_LISTAS`, each from a cold cache and on the first try, one run per speed with no swap,
`comando.inicio` to `web.listo` took 174.3 s at 11 MiB/s and 21.4 s at 125 MiB/s (load 6 to 7 both),
model warm-up included. With swap available the same boots took 178.1 s and 17.9 s. 5434 answered its
first request 9.5 s after `comando.inicio`.

The pages have their own limit, 30 s on the pages role, and this change does not touch it. These are
`/` right after those boots, with no swap, one request after another. At each speed the first request
overlapped the preview tab's own.

| Speed, load | `/`, in order | Afterwards |
|---|---|---|
| 125 MiB/s, load 7 to 9 | 503, 503, 503, 200 in 26.4 s, 503, 503, 503, 200 in 28.5 s | 719 MiB of the database cached |
| 11 MiB/s, load 6 to 7 | 503 on all 13 tries over six minutes, each at 30 to 31 s; stopped there | 914 MiB of the database cached |

`concesion` does not fit in the cache under the 1 GiB ceiling, and one scan of it takes about 120 s at
11 MiB/s against the pages role's 30 s. That would explain the 13 failures; it was not tested further.
With swap available at 125 MiB/s, `/` answered 503 twice, then 200 in 26.8 s and 23.9 s. On 5434 at
full speed, right after its boot, `/` took 14.4 s, `/metricas` 41.2 s (several reads, each under the
limit), `/cobertura` 13.4 s and `/retrasos` 15.6 s.

## LFM2.5-1.2B-Instruct as the chat model, measured 2026-10-27 (Liquid AI research note)

The owner's Mac (M1 Pro), Ollama 0.40.11, model `boe-demo-lfm2512binstructq4km:27f0f04ff1fd`:
`hf.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF:Q4_K_M` copied to `lfm2.5-1.2b-instruct:q4_K_M` and
baked with `comandos.modelfile` (the fixed prompt takes 5,184 of 8,192 tokens). The demo copy on
5434 held 2025 and January–October 2026, 1,476,545 current grants. Raw output:
[`2026-10-27-liquid-ai/eval-27f0f04ff1fd-lfm25-1.2b-instruct-desarrollo.txt`](2026-10-27-liquid-ai/eval-27f0f04ff1fd-lfm25-1.2b-instruct-desarrollo.txt).

- Development slice, 22 questions: **0/22 on the first attempt, 0/22 with the retry**. gemma4
  scored 14/22 and 15/22 on the same prompt, on the January–February copy (2026-10-18).
- Of the 22 last answers, 18 ended `[error]` (tables and columns that do not exist, such as
  `buscar_entidades` used as a table or `nif` on `v_adjudicacion`, and one unterminated string), 2
  were rejected (two statements in one) and 2 returned rows that did not match.
- Abstention: it wrote SQL for all 3 questions with no answer in the data.
- Warm latency: median 2.6 s, maximum 11.6 s. Load and warm-up: 11.5 s.
- The first two runs stopped before the model: the reference reads of p28, and then of p10's
  forbidden sum, p13 and p28, passed the chat role's 10 s limit while another session's tests and a
  restore loaded the Mac (load average 25). On the idle Mac, p28's reference took 8.6 s, then 6.1 s warm.

## The full projection and the demo rebuild, measured 2026-11-18 (PROGRESS §116)

- Backup first: `pg_dump -Fc` of 5433 to `despliegue/datos/boe-5433-antes-de-o18.dump`, 350,685,792 bytes, 34 s,
  read whole with `pg_restore -f /dev/null`.
- `barrido --completitud 2025-01-01 2026-11-17`: 673 covered, 5 confirmed empty, 0 failed, and 8 never attempted
  (2026-11-10..2026-11-17, not loaded).
- `proyeccion 2025-01-01 2026-11-09` on 5433: 139 s, exit 0. 678 ventanas, 1,484,801 leidos, 0 nuevas, 1,484,062
  sin_cambios, 0 corregidas, 0 reparseadas, 31 desplazadas, 0 lapidas, 708 cuarentenados, 0 fallos. These
  equal the clone run in `PROGRESS.md` §103 figure for figure.
- Afterwards `concesion` holds 1,484,128 rows (1,484,062 current), `recorte_proyectado` 673 rows (0 before), open
  `cuarentena` 708 (all `concesiones_l1/1`, `valor_fuera_de_rango`), and `cobertura` is identical before and after
  (`ventanas de L0 sin reflejo en L1` still 27/673). `metricas 2026-10` exits 0.
- The demo copy: the old dump kept as `despliegue/datos/boe_demo-2026-11-11.dump` (350,618,337 bytes); the new
  `boe_demo.dump` (`-Fc --exclude-table=chunk --no-privileges`) is 350,670,992 bytes, 62 s, read whole. After
  `down -v` and `up -d db` the copy was healthy in about 236 s. 5434 and 5433, read-only, equal on `migracion` 46,
  `recorte_proyectado` 673, `concesion` 1,484,128 rows and 1,484,062 current, current `contrato` 22,146, current
  contracts with `&amp;` 0, open `cuarentena` 708, and current grants per award month and current contracts per
  publication month over 23 months each. Before this rebuild 5434 was at `0041`.
- The web (`demo-web`, model `boe-demo-gemma4:27f0f04ff1fd`) right after the copy came up, load average 10.71,
  16.33, 14.88: for about five minutes `/` answered 503 `QueryCanceled` after 30 to 35 s on every request (the
  pages role's 30 s `statement_timeout`, hit by `leer_cobertura` reading `v_cobertura` whole), with two clients
  asking. `SELECT * FROM v_cobertura` with `jit = off`: 64.9 s the first time on 5434, 11.0 s the second, 20.6 s on
  5433. For comparison §108 timed it on a quiet clone at `0045`: 7.8–9.3 s, and the chat's grants coverage read 5.6 s.
- Warm: `/` 200 in 14.2 s, `/cobertura` 13.8 s, `/metricas` 39.5 s, `/retrasos` 12.1 s; `/buscar?q=cruz roja` and
  `/ficha?q=cruz roja` 200 with rows. Chat: a grants question answered with rows in 63.5 s but without the
  data-quality figures (`MENSAJE_COBERTURA_LENTA`); a contracts question 12.6 s with its companions; a second grants
  question at load average 7.66 took 33.6 s and showed the companions. The view is not slower; a freshly
  restored copy on a loaded machine is cold (CH-3).

## Re-projecting the escaped BOE names, measured 2026-11-18 (PROGRESS §114)

- `proyeccion_boe 2025-01-08 2026-11-06` on 5433 (and on a clone restored from the backup, 55.5 s):
  496 ventanas, 25,748 documentos, 17,864 formalizaciones, 22,003 contratos (21,731 sin cambios, 220
  reparseados), 52 retirados (52 sustituidos), 0 fallos and 31 cuarentenados. It exits 1 because 31
  announcements stay in quarantine, all `sin_adjudicatarios`.
- Afterwards 0 current contracts hold `&amp;` in `adjudicatario_raw`, 272 hold `&`, and 22,146 are current.
- `v_cobertura` `contratos / registros retirados` went from 0/22146 = 0.000% to 52/22198 = 0.234%. The 52
  are name-only awardees whose key changed with the unescaping; no award was withdrawn, and `dinero retirado`
  stays 0.
- Open quarantine holds 31 rows at `anuncios_l1/7` and the same 31 announcements at `anuncios_l1/8`, because
  the quarantine key includes the parser version. Coverage counts each announcement once.

## A new executable's first run on the Mac, measured 2026-11-30 (PROGRESS §124)

- macOS's XProtect scans a newly written executable the first time it runs. A fresh two-line shell script took
  0.18–0.21 s on its first run and 0.00 s on its second, on the 10-core Mac.
- Inferred, not measured: XProtect is one service for the whole machine, so under `pytest -n auto` the scans of
  every worker likely queue. A wrapper with a 1 s grace cut the fake `osascript` in `tests/despliegue/test_mac.py`
  before it recorded anything, so that start took longer than the grace; its length was never timed.
- 40 runs of that test alone under 30 `yes` processes passed: CPU load alone did not reproduce it.

## Stored figures for `/metricas` and `/cobertura`, measured 2026-12-28 (PROGRESS §136)

All on throwaway containers. 5433 was only read, with `pg_dump`.

- A clone of 5433 on `postgres:16` took `0048` in 35.9 s, at load average 8.5 to 11.3 and with no `VACUUM (ANALYZE)`
  before. For each of the 16 relations, `EXCEPT ALL` against its live view gave 0 and 0.
- Rows: `v_cobertura` 1,392; `v_cobertura_paginas` 2; and of the `v_metrica_*` views, `concentracion_convocante`
  2,135, `dependencia_beneficiario` 399,925, `pares_repetidos` 659,030, `composicion` 22, `fin_de_mes` 24,
  `concentracion_organo` 471, `concentracion_organo_top3` 471, `dependencia_adjudicatario` 5,913,
  `pares_organo_adjudicatario` 11,583, `solapamiento` 2,441, `procedimiento` 5, `cpv` 56, `pyme` 471 and `ruta` 4.
- Without a period, `lineas_informe` gave the same 632 lines live and stored, read in 26.1 s and 2.26 s.
  `lineas_cobertura` gave the same 1,392 lines, read in 6.9 s and 0.01 s.
- A dump of that clone (`--exclude-table=chunk --no-privileges`) is 417,240,757 bytes, took 36 s and lists 16
  `MATERIALIZED VIEW DATA` entries. Restored with this branch's `initdb/` on `pgvector/pgvector:pg16` capped at 2 GiB,
  the boot took 287 s: `pg_restore` with the 16 refreshes 3 min 40 s, the unfilled-view check and `VACUUM (ANALYZE)`
  about 4 s, and `20-roles.sh` 76 s (63 s of it the existing `concesion_busqueda_tapada_idx`). 16 of 16 came out
  populated.
- Pages of that copy, in process (`TestClient`), load average about 3: `/metricas` 200 in 2.69 and 2.34 s (345,962
  bytes), `/cobertura` 200 in 0.11 and 0.11 s (758,818 bytes). With `?desde=2025-01&hasta=2025-03`, which reads the
  live views, `/metricas` took 12.03 s and `/cobertura` 4.51 s. Before, on a quiet machine, `/metricas` took 27.1 to
  27.7 s (the section of 2026-12-27).
- Stand-in for the AWS `db.t4g.micro` (1 GiB, no swap, 2 CPUs, disk reads and writes capped at 125 MB/s), one run
  each at load average 4 to 5. With the stored views the boot took 494 s: `pg_restore` 410 s, check and `VACUUM` 7 s,
  `20-roles.sh` 78 s. From the demo dump of 2026-12-27, without them (416,696,005 bytes), it took 318 s: `pg_restore`
  219 s, check and `VACUUM` 21 s, `20-roles.sh` 79 s. The stored views add about 191 s to `pg_restore` and about
  176 s (55%) to the boot.
- On that stand-in, a `REFRESH` of all 16 after the `VACUUM` took about 126 s: `v_cobertura` 32.7 s,
  `pares_repetidos` 28.1 s, five others 9.4 to 11.4 s each and the rest under 0.4 s.
- Unmeasured: the real RDS (a restore over the network from EC2, gp3, burst credits) and a `db.t4g.micro` with its
  burst spent (the 11 MB/s cap of `copia-lenta.md`). The time and disk the views take on 5433 are unmeasured too. *(The time was measured later the same day, below; the disk on 5433 is still unmeasured.)*
- *(Later the same day, on the real databases, O-30.)* `escritura.abrir` applied `0048` on 5433 in 30.1 s, 16 of 16
  populated. The demo dump of 5433 is 416,708,121 bytes with 16 `MATERIALIZED VIEW DATA` entries. Its restore on 5434
  (`down -v`, `up -d db`, 5433 stopped) took about 350 s to `healthy`, and the healthcheck (5 s × 60, no
  `start_period`) said `unhealthy` from about 305 s to 350 s. On 5434 the 16 views take 102 MB of a 2,613 MB database.
