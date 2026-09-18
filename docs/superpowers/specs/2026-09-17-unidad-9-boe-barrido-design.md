# Unit 9 — The BOE backfill. Design, 2026-09-17

A range of BOE publication days, on top of units 7 and 8. What `barrido` (unit 3) is
to `ingesta_de_un_dia` (unit 2), and what unit 6 was to that pair.

**Zero live requests were spent on this document.** Every figure comes from the
committed fixtures in `tests/fixtures/boe/`, from the migrations, from the source, or
from a prior measurement cited with its date. Where a figure can only come from the
network it is left as an open measurement with its cost in requests (§8).

**The owner has authorised ONE MONTH for the first real run, not the year.** Unit 6
took the same shape: the unit closed on a demonstration, and the owner then authorised
January 2025 alone (`PROGRESS.md` §15, §16). Every figure below is sized for a month,
with the year's cost stated separately so nobody quotes the month's total for it.

Implements [`IMPLEMENTATION-ORDER.md`](ingestion/IMPLEMENTATION-ORDER.md) §9. Source
contract: [`03-api-boe.md`](ingestion/03-api-boe.md). Builds on
[unit 7](2026-09-16-unidad-7-boe-design.md) and
[unit 8](2026-09-17-unidad-8-boe-parseo-design.md).

---

## 1. What is already measured about a BOE publication day

### 1.1 The corpus, re-derived 2026-09-17

Re-counted from `tests/fixtures/boe/` rather than quoted, because this repository's
standing rule is that a number from memory is wrong.

| | 2025-03-12 (Wed) | 2025-08-15 (Fri) |
|---|---:|---:|
| summary identifier | `BOE-S-2025-61` | `BOE-S-2025-196` |
| sections present | 1, 2A, 2B, 3, 5A, 5B | 1, 2A, 2B, 3, 5A, 5B |
| 5A departments | 15 | **1** |
| ... `item` as a list | 8 | 0 |
| ... `item` as a bare object | **7** | 0 |
| ... items under `texto` | 0 | **1** |
| **5A announcements** | **46** | **1** |
| 5B announcements | 58 | 2 |

`manifiesto.json` records a third day, **2025-03-09 (Sunday)**, as
`estado: sin_edicion`, `excepcion: AusenciaEsperada` — an observed absence with no
stored bytes at all. It also records what D7-7 fabricated before the capture reached
git: **47 signature lines, 30 awardees, 13 titles**.

**47 announcement XML files are committed** (46 + 1), plus the regression fixture
`BOE-B-2026-29418.xml`. Their sizes on disk: min 2,347 B, max 13,663 B, mean 7,585 B,
total 356,500 B. Unit 8 read the same 47 and found 29 formalizaciones, 16 licitaciones,
2 "Otros".

> **These byte counts are ours, not BOE's, and must not be used as a transfer budget.**
> D7-7 rewrote every natural-person name before the capture was committed, and the
> summary fixtures are re-serialised with `indent=1` — `sumario-20250312.json` is
> 168,658 B on disk where unit 7 measured the live body at **284,248 B**. For anything
> sized in bytes on the wire, §2.4 uses the live measurements only.

### 1.2 How many announcements a day carries — and why there is no distribution

Every 2025 figure this project holds for the size of a 5A section:

| Day | Weekday | 5A announcements | Where measured |
|---|---|---:|---|
| 2025-01-01 | Wed | **0 — no 5A section at all** | live, unit 7 §1.3 |
| 2025-03-12 | Wed | **46** | committed fixture, re-counted today |
| 2025-06-11 | Wed | **58** | live, unit 7 §1 |
| 2025-08-15 | Fri | **1** | committed fixture, re-counted today |
| 2026-01-01 | Thu | 37 | live, unit 7 §1.3 — different year |

**Four 2025 days, three of which were chosen for being unusual.** 2025-01-01 and
2025-08-15 were captured precisely because they are light; 2025-03-12 and 2025-06-11
are ordinary Wednesdays. There is no sample of Saturdays, no sample of Mondays, and no
day at all from the second half of a month. A spread of 0 to 58 over four days is not a
distribution — it is four points, two of them selected for being extremes.

`08-measurements.md` carries the only population-scale figure: **~48.7 announcements
per publication day**, from a 176-announcement corpus whose days are not enumerated
there. §2 uses it as the upper anchor and the in-month measured day as the lower one,
and says plainly that the interval between them is not a confidence interval.

### 1.3 The publication calendar, derived from the summary's own sequence number

**This is a free measurement, and it settles the question that would otherwise have
killed a month's run.** `es_ausencia_de_edicion` excuses a 404 **only on Sunday**
(`fuentes/boe.py`). On any other weekday a 404 propagates. **No Saturday has ever been
fetched by this project** — the four measured 2025 days are three Wednesdays and a
Friday. If BOE does not publish on Saturdays, a month's sweep meets four or five
non-Sunday 404s and every one of them is an anomaly by our own predicate.

The fixtures answer it without a request. BOE numbers its editions within the year, and
each summary declares its own number:

| Day | day-of-year | Sundays so far | day-of-year − Sundays | declared |
|---|---:|---:|---:|---|
| 2025-01-01 | 1 | 0 | 1 | `BOE-S-2025-1` ✓ |
| 2025-03-12 | 71 | 10 | **61** | `BOE-S-2025-61` ✓ |
| 2025-08-15 | 227 | 32 | 195 | `BOE-S-2025-196` — **+1** |
| 2026-01-01 | 1 | 0 | 1 | `BOE-S-2026-1` ✓ |

**Saturdays publish.** Ten Saturdays fall in the window to 2025-03-12; a Monday-to-Friday
calendar predicts edition 51 and the summary says 61. The hypothesis *"one edition per
non-Sunday"* reproduces three of the four anchors to the digit.

**And it misses the fourth by exactly one.** Somewhere in the 156 days between
2025-03-13 and 2025-08-15, BOE published one edition that this rule does not predict.
Two readings, and this project cannot choose between them offline: an extraordinary
**Sunday** edition — which is exactly the case unit 7 §3.2 refuses to rule out by
calendar, and criterion 5 exists for — or a second, supplementary edition on some other
day, which would mean a day can carry two summaries and `l0_documentos`'s grain
`(fuente, endpoint, ventana, documento_id, fetched_at)` would hold both under one
`ventana` with different `documento_id`s. Both are handled by the code as written. It is
recorded because a reader who assumed "one summary per `ventana`" would be assuming
something the fixtures already contradict once in 227 days.

**So, for a month:** expected editions = days − Sundays; requests issued = days,
because the Sunday request is always issued. **For 2025: 365 days, 52 Sundays, 313
expected editions** — of which at least one is measured to carry no 5A.

### 1.4 The declared set is not a regex over the summary

Unit 7's criterion 1 offers two ways of building the declared side of the set-equality
check: a literal, or *"a `BOE-B-\d{4}-\d+` regex over the raw summary text"*.

**Measured today on `sumario-20250312.json`: that regex returns 104 identifiers, not
46.** 5A carries 46 and **5B carries 58**, and both sections use the `BOE-B-` prefix —
5B is *Otros anuncios oficiales*, not contracting. The regex form of the criterion
over-counts by 126% on the one day it can be run against. The literal form (what
`manifiesto.json` actually stores) is correct.

This matters for unit 9 and not only for unit 7: a range criterion needs a declared side
for **every** day of the range, a literal list is not writable for thirty days, and the
obvious generalisation — "regex the summary" — is the one that is wrong. The declared
set must be scoped to the 5A slice, and if it is derived by scoping it is derived by the
walk, which is the thing unit 7 forbids for exactly this criterion. §3.3 says what is
left.

---

## 2. The request budget for one month, derived

### 2.1 The arithmetic

Per day, unit 7 as built: **1 summary + N announcements**, N being the 5A count. The
summary request is issued on **every** day of the range including Sundays, by the
observed-absence rule — so summary requests equal calendar days, not publication days.

```
peticiones(mes) = dias_del_mes  +  dias_de_publicacion × N
```

Sized on **March 2025**, because it is the only month containing a 2025 day whose 5A
section this project has actually counted (2025-03-12, 46). 31 days, 5 Sundays, 26
publication days.

| N per publication day | source of N | announcements | **total requests** | @ 1.0 s |
|---|---|---:|---:|---:|
| 38.98 | `07-layers.md`'s 12,200/year ÷ 313 publication days | 1,014 | **1,045** | 17.4 min |
| **46** | **2025-03-12, measured, in-month** | **1,196** | **1,227** | **20.4 min** |
| 48.7 | `08-measurements.md`, population-scale | 1,266 | 1,297 | 21.6 min |
| 58 | 2025-06-11, the largest day ever measured | 1,508 | 1,539 | 25.6 min |

**The month costs ~1,227 requests and ~20 minutes of pacing** on the in-month anchor;
**1,045 to 1,539** across every anchor this project holds. The interval is the spread of
four point measurements, **not** a confidence interval, and the top of it is a day
treated as if it were every day.

**Wall clock is network and pacing only.** Unit 6's January overran its network-only
budget by **2.2×** because the local half was never measured (`PROGRESS.md` §16). That
multiplier does not transfer and the reason is worth stating rather than assuming: BDNS's
local half was parsing 2.47M records and filtering 2.43M natural persons per month; BOE's
is storing ~1,200 documents of ~9 kB with no filter at the edge, and unit 8's projection
of a 47-announcement corpus is not measurable against a 20-minute network cost. **What is
honest: the local half of a BOE month has not been measured, and the figure above says
so.** It is not the same claim as "it is small".

### 2.2 Why another month differs

| Month 2025 | days | Sundays | publication days | requests @ N=46 |
|---|---:|---:|---:|---:|
| January | 31 | 4 | 27 | 1,273 |
| March | 31 | 5 | 26 | 1,227 |
| June | 30 | 5 | 25 | 1,180 |
| August | 31 | 5 | 26 | 1,227 |
| November | 30 | 5 | 25 | 1,180 |

The calendar spread is ±4%. **The spread that matters is not in the calendar.** Two of
the four measured days are not near 46 at all: 2025-08-15 carries **one** announcement
and 2025-01-01 carries **none**. Both are public holidays. August is a month of them,
January opens with one, and the two lightest days this project has ever seen are both
holidays — so a month containing several may cost far less than its calendar suggests,
and this design has no way to predict how much less. The budget is a calendar figure
with a per-day anchor, and the anchor was measured on a March Wednesday.

### 2.3 The year, and the figure on record that is too low

`07-layers.md` §Sizing and `IMPLEMENTATION-ORDER.md` §9 both carry **~12,200
announcements / ~12,450 requests**. Re-derived today, both halves are questionable and
the arithmetic that shows it costs nothing:

- **12,450 − 12,200 = 250 summary requests.** A sweep as built issues one per calendar
  day: **365**, because the Sunday request is always issued. The recorded figure is
  short by 115 requests on its cheapest term.
- **12,200 ÷ 48.7 = 250.5 publication days.** 2025 has **313** non-Sundays, and §1.3
  shows Saturdays publish. 250 is close to a Monday-to-Friday calendar minus holidays
  (261 weekdays in 2025). The two figures in `08-measurements.md` §"BOE 5A" are
  therefore **mutually inconsistent with the publication calendar**: at 48.7 per day
  over 313 days the year is **15,243** announcements, not 12,200; at 12,200 announcements
  over 313 days the per-day mean is **39.0**, not 48.7.

**The honest year figure is a range, and it is wider than the one on record:**

| | announcements | + 365 summaries | @ 1.0 s |
|---|---:|---:|---:|
| at 39.0/day (the year total, taken as given) | 12,201 | **12,566** | **3.49 h** |
| at 48.7/day (the per-day mean, taken as given) | 15,243 | **15,608** | **4.34 h** |

**Which of the two is wrong is an open measurement, not a judgement** (§8). Recording
it here because unit 6's §6 criterion named the wrong mega-day for months while being
arithmetically exact, and this is the same shape: two numbers, each defensible alone,
that cannot both describe the same year.

### 2.4 Disk, for a month

Using live byte measurements only (§1.1's warning):

| | per item | × month (March, N=46) |
|---|---:|---:|
| summary | 284,248 B (2025-03-12) — 302,889 B (2025-06-11) | 26 × ≈ 284 kB = **7.4 MB** |
| announcement | 9,250 B (`BOE-B-2025-8957`, **n = 1**) | 1,196 × 9.25 kB = **11.1 MB** |
| | | **≈ 18.5 MB of `contenido` text** |

Population of the announcement figure is **one document**. The committed corpus, whose
byte counts are ours, has a mean of 7,585 B and a max of 13,663 B, so 9,250 is not
obviously off — but announcement length varies with the number of lots and nobody has
measured that distribution.

**Postgres storage is not 18.5 MB and this design does not claim to know what it is.**
The one compression figure this project holds — *"roughly a tenth of the JSON text"* —
is `l0_paginas`, which is `jsonb`. `l0_documentos.contenido` is **`text`**, deliberately
(`0009`: the `xml` type normalises and the stored bytes must be the hashed bytes), and
TOAST's behaviour on a 9 kB XML document is not the same experiment. For scale: unit 6's
January took the persistent database from 9.4 MB to 62 MB.

---

## 3. What `barrido` transfers, and the coverage answer

### 3.1 What transfers, and must be copied rather than re-invented

Unit 3's `barrido` got four things right that unit 9 needs verbatim:

1. **`dias_del_rango` raises on an inverted range.** A sweep of zero days would print
   "0 days, 0 failures" — a clean bill of health over a range nobody looked at.
   Date arithmetic, never string arithmetic.
2. **A day that fails does not abort the sweep**, but the set of what may be swallowed
   is *named* and narrow: `_FALLOS_DE_UN_DIA = (ErrorIngesta, httpx.TransportError)`,
   with `_BUGS_QUE_NO_SE_ANOTAN` climbing out of it. A `KeyError` swallowed by an
   orchestrator's `except` is a skipped day with a health certificate.
3. **The exit code is a function of the range, not of the loop.** `_motivos_de_salida`
   has six branches and each motive carries its denominator: *"200 of 365"*, not *"200"*.
   Clause 4 of unit 6's criteria exists because without it the other three are
   unfalsifiable.
4. **`_tramos`** — the never-attempted days are reported as contiguous ranges the
   operator can hand straight back to the command. A truncated list of what is missing is
   a lie about what is missing.

One thing transfers with a twist: **`_BUGS_QUE_NO_SE_ANOTAN` has to be re-decided for
BOE, and its membership is not obvious.** `barrido`'s two members are BDNS-specific
(`PersonaFisicaEnL0`, `ContenidoAlterado`) and neither has a BOE form — no filter runs at
BOE's edge, so there is no un-applied filter to catch. What BOE has instead is
`fuentes/boe.SumarioIlegible`, and it sits awkwardly: by its contract it says *the source
emitted a shape we do not know*, which is a source anomaly and belongs in the
note-it-and-continue set; but it is also the exception whose entire purpose is to be
loud, and a month that meets it on twenty days has found a schema change, not twenty bad
days. **D9-5.**

### 3.2 What does not transfer: BOE has no count ledger, and it cannot have one

**Short answer: no. BOE has nothing equivalent to `conteos_dia`, and the reason is not
that nobody built it.**

`conteos_dia` works because BDNS answers a `pageSize=1` probe with `totalElements` — the
size of the day's universe, **declared by the source, for one request, independently of
anything we stored**. That is what makes `barrido`'s central comparison possible: probe
the source, ask `paginas_redactadas.cobertura()` what L0 actually holds, and re-page on
disagreement. Two independent witnesses to the same day.

BOE gives one witness. The summary **is** the declared universe and it **is** the
document; there is no cheap probe that returns "this day has 46 announcements" without
returning the 46 identifiers, and there is no endpoint at all that declares how many
editions a year has or which days carry a 5A. Concretely, three of `barrido`'s pillars
have no BOE form:

| `barrido` | BOE |
|---|---|
| `bdns.contar_dia` — 1 request, a number | **does not exist.** The count comes with the summary or not at all |
| `total_elements` vs `cobertura()` — two independent witnesses | **one witness.** The declared set and our copy of it are the same fetch |
| `ACCION_VACIA` — the source declares a day empty | **has a partial analogue**, see §3.4 |

And `conteos_dia` cannot simply be reused with `fuente = 'boe'`, although it has a
`fuente` column. `0006`'s CHECKs encode BDNS's semantics and are frozen:
`conteos_dia_total_elements_positivo` forbids a zero, and
`conteos_dia_accion_coherente` requires every success action to carry a `total_elements`
via the xor. **A published day with no 5A section — measured, on 2025-01-01, and not
rare — is a successful observation whose count is zero.** It is unwritable in that
table. Writing it as `vacia` would require an `error` string by the same CHECK, which
says a legitimate day failed. `0006` is applied and its checksum is frozen: this cannot
be fixed by editing it.

### 3.3 What coverage can honestly mean for BOE

The project's governing property is invariant 6: *a figure is never published without its
denominator and the name of its population*. So "we fetched what we fetched" is not
available. What **is** available, and it is more than it first looks:

**Level 1 — within a day, coverage is exact and costs no network.** D7-2: the summary is
itself stored in `l0_documentos` under `endpoint = 'sumario'`, so *"the summary declared
these N identifiers; which does the store hold?"* is a set difference computable from L0
alone. It names the missing identifiers rather than returning a count. This is a
**stronger** coverage claim than BDNS's, which compares two numbers and can be satisfied
by holding the right count of the wrong records.

**Level 2 — across a range, coverage is a claim about the calendar and nothing else.**
Every day of `[desde, hasta]` is in exactly one of:

| state | how it is known | network |
|---|---|---|
| `completo` | a summary is stored for the `ventana`, and the 5A set difference is empty | none |
| `incompleto` | a summary is stored, and the set difference names what is missing | none |
| `sin_5a` | a summary is stored and declares no 5A section | none |
| `sin_edicion` | the day was asked and answered 404, and it is a Sunday | **nothing on disk — see §3.4** |
| `nunca_intentado` | nothing on disk for the `ventana` | none |

**What this can never say is whether the summary told the truth.** There is no second
witness. If BOE's serialiser omits a department — the `texto` shape of §1.4 of unit 7,
which silently contributed zero for as long as the old walk existed — the summary
declares fewer identifiers, our store matches it exactly, and coverage reports 100%.
**This must be written on the face of every coverage figure unit 9 publishes**, in the
population's name: *"complete against the summary the source served"*, never *"complete"*.
That is the honest form of the claim, and it is the only one available. The BDNS
reconciliation against `grandesbeneficiarios` has no BOE counterpart either; unit 10 is
where that is owed.

**The one cheap second witness that does exist is §1.3's edition counter.** A month's
summaries carry a contiguous sequence of `BOE-S-YYYY-N`, and a gap in it is evidence of
a day we never saw — independent of our walk, free, and already on disk. It does not
witness the 5A section, only the edition. It is worth building and is not built:
**D9-2.**

### 3.4 The hole: a day with no edition leaves no trace

A Sunday 404 stores **nothing**. `manifiesto.json` records 2025-03-09 with no files, and
the code path returns `Resultado(0, 0, [], sin_edicion=True, sin_5a=False)` before any
write. So in `l0_documentos`:

> **`sin_edicion` and `nunca_intentado` are indistinguishable.**

This is precisely the gap `ACCION_VACIA` exists to close for BDNS, and `0006`'s own
comment says why in the only sentence that matters: *"esta fila del libro es el ÚNICO
sitio de todo el sistema donde un día confirmado vacío puede quedar registrado"*. BOE has
no such row. For a month that is **4 or 5 days of 31 (13–16%)** that cannot state their
own status, and over 2025 it is **52 of 365 (14.2%)**.

A range-completeness report built on L0 alone therefore has two choices and both are
wrong: call every Sunday complete (which is a calendar shortcut — precisely what unit 7
criterion 3 forbids, one layer up, and it would report a genuine outage on a Sunday as a
normal day), or call every Sunday never-attempted (which makes `completo` unreachable
for any range longer than six days).

**So unit 9 must write an observation ledger of its own, and it is the unit's real
schema decision.** `0006` cannot be reused (§3.2) and cannot be edited. The shape it
needs is a row per day attempted, carrying the day's outcome from a closed set —
`completo`, `incompleto`, `sin_5a`, `sin_edicion`, `fallo` — the declared and stored
counts, and the edition number when there was one. Everything else is derivable from
`l0_documentos` without it. **D9-3**, and it carries a new migration, which makes it
irreversible in the sense of §6.

---

## 4. Resumability and the unchanged path

### 4.1 The resume key

`(fuente='boe', ventana)`. A day whose summary is in `l0_documentos` was attempted; the
5A set difference against the stored announcements says whether it finished. No new key
is needed for the write side — `guardar_documento` is already keyed on
`(fuente, endpoint, ventana, documento_id)` and compares `content_hash` before writing.

### 4.2 The unchanged path is zero writes — and full price in requests

**Unit 7's criterion 7 is about SQL, and a re-run of a finished day still costs N+1 HTTP
requests.** Read `comandos/recogida_boe.py`:

```python
    for identificador in declarados:
        try:
            cuerpo, url_doc = cliente.get_texto_con_url(boe.url_anuncio(identificador))
        except AusenciaEsperada:
            continue
        boe.exigir_documento(cuerpo, identificador)
        docs.guardar_documento(...)
```

The loop is over `declarados`. Nothing consults `docs.documentos_de(conn, ventana)`
before fetching; the set difference is taken **after** the loop, to build the report.
`guardar_documento` then returns `"sin_cambios"` and emits no SQL — so the criterion
passes, honestly, while the source is asked 47 times for documents already on disk.

**Unit 7's own design says otherwise.** §3.3, *Write order and commit granularity*: *"A
re-run re-fetches the summary, takes the set difference, and fetches only what is
absent."* The property was designed and is not built. It is a seam defect of the exact
kind the phase-1 post-mortem describes: the design named it, the acceptance criterion
tested writes, and no scenario counts requests on a second run —
`unidad-7-el-conjunto-declarado-se-almacena-entero.feature:74` asserts *"not one INSERT
was issued"* and nothing about the transport, although the very next criterion in the
same file counts calls on the mock transport for the Sunday case.

**At one day this is invisible. At a month it is the unit's dominant operational cost.**
A run that dies on day 20 of March and is relaunched over the whole month re-asks BOE for
~800 documents it already holds — roughly 13 minutes of pacing against a public
administration's service, for nothing. Restarting twice costs more than the original run.

**Unit 9 must close it, and it belongs in `recogida_boe`, not in the sweep.** Putting the
skip in the range conductor would leave the single-day command paying full price, and the
sweep would then own a rule about what is already stored — which is `documentos_integros`'s
knowledge, one layer down. The consequence is that unit 9 amends a unit-7 file; that is
stated here rather than discovered, as unit 7 §2.4 had to enumerate what it falsified.

**And the skip must not be allowed to hide drift.** A skipped document is never re-hashed,
so a correction by BOE to an announcement we already hold becomes invisible. BDNS's
equivalent question is D6-3/D7-5 and is open for both sources. A skip is the right default
for a backfill of a closed historical range; it is the wrong default for a re-sweep of a
recent one. **D9-4.**

### 4.3 Interrupted mid-month

Unit 7's write order makes this safe and the property is worth restating because unit 9
is where it is finally load-bearing: the summary is written **before** the walk, and
there is **one commit per document**. A crash leaves days that describe themselves — the
declared universe is on disk, the set difference names exactly what is missing — rather
than announcements with no declared universe.

So resumption is: for each day of the range, if the summary is absent, do the day; if it
is present, take the set difference and fetch only what it names (§4.2). With `sin_edicion`
recorded (§3.4) the Sundays do not get re-asked either, which is the other reason that
ledger is not optional.

**What is not safe, and is unit 6's D6-5 in a new coat:** a range re-run after the
source has moved. `l0_documentos` appends rather than replaces, so a changed announcement
produces a second observation and both are valid — but unit 8's `anuncios_de` projects
only the latest, and nothing tells the operator that a day's L1 was built from an
observation that has since been superseded. Out of scope here; named because unit 9's
range is the first thing large enough to meet it.

---

## 5. The quarantine threshold §9 names

### 5.1 What was measured, exactly

Unit 8, against the 47 committed announcements of two days: **29 formalizaciones, 0
quarantined, 30 contracts written.** `PROGRESS.md` §16 records the BDNS analogue —
January 2025 projected 41,170 rows and quarantined **zero**, so every threshold argued
over for two days was never reached by the run that was supposed to exercise it.

### 5.2 It is not a basis for a threshold, and the arithmetic says how badly

A zero gives no lower bound on the rate and only a weak upper one. The exact one-sided
binomial bound for 0 events in n trials is `1 − α^(1/n)`:

| population | 95% upper bound | 99% upper bound |
|---|---:|---:|
| 29 formalizaciones | **9.81%** | 14.68% |
| 47 announcements | 6.18% | 9.33% |
| 30 contracts | 9.50% | 14.23% |

**The corpus is consistent with a true quarantine rate of up to 9.8%.** Any threshold
below that — and BDNS's `UMBRAL_CUARENTENA_RANGO` is **0.05** — is a number the evidence
cannot support. It can be *refuted* by this corpus (a 0.5% threshold, say, is compatible
with it too, and so is 9%); it cannot be *derived* from it. Contrast BDNS's, which had
5 projected windows, 15,949 organisations and 150 quarantined to reason from, and whose
own derivation still records that the 150 are concentrated in one day and therefore
violate the independence its 3σ bound assumes.

**Two further reasons the number cannot be borrowed from unit 6.** The denominators are
not the same kind of thing: BDNS's is rows of a day, BOE's would be formalizaciones of a
day, and a light BOE day has **one announcement and zero formalizaciones**
(2025-08-15 — corrected 2026-09-18: its single announcement `BOE-B-2025-29615` is an
*Anuncio de licitación*, a tender notice, so it never reaches this guard at all; this
line previously said one formalización, which was wrong. The argument is unharmed and
the denominator is smaller than it claimed). A per-day rate over a denominator of 1
is 0% or 100%. And unit 6's guards carry a
`MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2` and a denominator floor of 20 precisely
because of this, with a measured 33% band between the two floors that neither guard sees.
Copying 0.05 without copying the floors — or copying the floors calibrated for
thousands-per-day onto a source with tens-per-day — reproduces the hole at a different
scale.

### 5.3 So the month **is** the measurement, and the design says so

The honest position: **§9's "quarantine rate below threshold" cannot be closed by
choosing a number today.** What unit 9 can do is make the first month produce the
number, under a guard whose job is to stop a runaway rather than to certify a good one.

The six invariants decide the behaviour on breach — and they are **six**, not four; the
list in `PROGRESS.md` §4 records that its own count said "four" for two units after it
stopped being four, which is why it is worth counting rather than quoting:

- **Invariant 4 — a suspiciously empty result is an error, not data** — and its
  generalisation in C-42: four individually correct guards composed a silence over 365
  days, three processes exiting 0 and an empty table. A run whose quarantine rate goes
  vertical is producing exactly that: many "successful" days and no contracts. **It must
  stop.**
- **Invariant 6 — every figure carries its denominator and its population's name.** The
  stop message must read *"X of Y formalizaciones of the Z windows projected"*, never a
  bare percentage, and unit 6's lesson 7 is that the population's name must carry a
  quantity or it survives mutation.
- **Invariant 3 — a failed count is never folded in as zero.** Days that failed to
  collect are outside the quarantine denominator, and unit 6 already found the trap in
  that: 364 failures and one clean window gives a quota of 0%, and what speaks there is
  the failure count and the exit code, not the rate.

**Abort, and finish, and report, are not three options — they are three different
guards and unit 9 needs all three:**

1. **Per-day**: a day whose formalizaciones are *entirely* quarantined stops the range.
   No denominator floor can excuse it and it is the C-42 signature at a scale a BOE day
   actually reaches.
2. **Per-range**: an accumulated rate over a floor of windows and of formalizaciones,
   which stops the run, names which windows were projected and which were never
   attempted, and exits non-zero. Unit 6's shape, with **the threshold and both floors
   as declared intent, not derived figures**, and the spec saying so where they are
   defined.
3. **Always, whatever happens**: every quarantined record is reported with its
   `documento_id` and the invariant it broke — §9's *"every quarantined record
   explained"* — reprocessable from L0 with no network, as unit 4's
   `--reprocesar-cuarentena` already is. **This is the half of §9 that is closeable
   today**, and it is closeable because L0 holds the exact bytes.

What the threshold is, and whether the first month runs under a stopping guard or a
reporting one, is **D9-6** and the owner's.

---

## 6. Decisions needed

### Irreversible — take these before the run, not during it

> **D9-0 is not a decision, it is a consequence, and it is the reason this section
> exists.** `PROGRESS.md` §17 and §18 both record it: **migrations `0009_l0_documentos.sql`
> and `0010_l1_contratos.sql` have never been applied to a persistent database.** Every
> CHECK in both is still editable today. Every command in this project applies pending
> migrations first, so **the first real run of unit 9 freezes both files forever** —
> checksums cover the whole file, comments included, and editing an applied migration
> raises `MigracionAlterada`. That is **fourteen named constraints across the two files**
> — thirteen CHECKs and `0009`'s named grain, counted today with `grep -o 'CONSTRAINT
> [a-z_0-9]*'`, seven in each file — including
>
> > **Superseded on 2026-09-18, before the run, and the correction is the point.** The
> > pre-freeze audit this paragraph asked for found that `0010` was missing eleven guards
> > its sibling `0007` already had, so the file went from 7 named constraints to **18**,
> > and the three files together from 23 to **34**. The largest was
> > `contrato_importe_positivo`, which read `CHECK (importe_adjudicacion > 0)` and
> > therefore **accepted `'NaN'` and `'Infinity'`** — in `numeric` ordering NaN compares
> > greater than every finite value, and one such row turns `sum()` and `max()` over the
> > whole table into NaN. `0007` had guarded its two money columns against exactly this
> > since review C1; `0010` was written without it. Also added: the quarantine's grain
> > (re-projecting a broken window duplicated its row, which would have inflated the very
> > rate D9-6 thresholds on), its foreign key to `l0_documentos` (this file's header
> > promised reprocessability from exact bytes and nothing enforced the anchor),
> > `valid_to >= valid_from`, and six non-empty text guards. Count before quoting.
>
> Including
> `0009`'s window CHECK with the hole D7-9 deliberately left in it (it accepts
> `2025-13-45`), `0009`'s year-agreement CHECK resting on one measured 1 January, and
> `0010`'s permission of the `*` mask calibrated on 4 of 30 contracts. This is the single
> most irreversible consequence of unit 9 running, it happens before the first HTTP
> request, and unit 6 has the precedent: `0007` and `0008` were correctable for two days
> and then permanently fixed at 21:32:43, twenty minutes after the last correction went
> in (lesson 9).

- **D9-1. Which month.** Irreversible only in that it spends ~1,200 requests against a
  public service. The case for **January 2025**: it is the month unit 6 loaded, so both
  ledgers would cover the same window — which is the whole point of two ledgers that are
  never cross-summed but are both reportable for a period — and it contains 2025-01-01,
  the only day measured to publish an edition with no 5A section, so the `sin_5a` branch
  meets real data. The case for **March 2025**: it contains 2025-03-12, whose 46
  identifiers are in `manifiesto.json`, so re-collecting it is a free set-equality check
  against a capture made 2026-09-16 and would detect source drift at no extra cost.
  Budgets: January 1,273 requests, March 1,227 (§2.2).
- **D9-3. The BOE observation ledger** (§3.4). A new migration, and therefore frozen by
  the same run. Its closed set of outcomes and its CHECKs are the decision; getting them
  wrong is not editable afterwards. Reusing `conteos_dia` is not available (§3.2).
- **D9-6. The quarantine threshold, the floors, and what a breach does** (§5.3).
  Irreversible in the sense that matters operationally: a run that stops at window 2 of
  31 and a run that finishes and reports need different things from the operator, and
  unit 6's C-50 is a measured instance of the two being fused into one message.

### Reversible

- **D9-2. Whether the edition-sequence check is built** (§3.3) — the one free second
  witness BOE offers. It witnesses the edition, not the 5A section.
- **D9-4. Whether a stored announcement is re-fetched on a re-run** (§4.2). Skip is right
  for a closed historical range and wrong for a recent one; the two need different
  defaults and this design does not choose.
- **D9-5. Whether `SumarioIlegible` is a day-failure or a range-abort** (§3.1). A month
  that meets it on twenty days has found a schema change, not twenty bad days.
- **D9-7. Whether collection and projection are one command or two.** BDNS keeps them
  separate (`barrido` then `proyeccion`), and unit 6's §16 shows why that was right: the
  sweep took 22 minutes and the projection 7 seconds, so re-projecting is free and
  re-collecting is not. The same asymmetry holds here and harder — L0 holds the exact
  bytes, so a parser fix costs zero requests. Recommended: two commands, as BDNS has.
  Named because fusing them is the tempting simplification and it silently couples a
  cheap operation to an expensive one.
- **D9-8. Whether `--completitud` gets a BOE form.** Unit 6 left this open for the
  *projection* as well: `barrido --completitud` asks L0, so after a stopped projection it
  reports a swept year complete while L1 holds two days of 365. Unit 9 inherits the hole
  on the BOE side unless the ledger of D9-3 covers both layers.

---

## 7. What this design cannot prove

Said now rather than discovered later, as unit 8 §3 does.

- **The per-day announcement count rests on four days, two chosen for being extremes**
  (§1.2). The month budget's interval is the spread of point measurements, not a
  confidence interval, and no Saturday and no Monday has ever been fetched.
- **The year total and the per-day mean on record contradict each other** (§2.3) and this
  document does not resolve them — it only shows they cannot both be right.
- **No BOE day has ever been collected into a persistent database.** Every figure about
  collection comes from a mock transport or from the four days unit 7 fetched. The
  incomplete-day path has been exercised only by an injected 404 (`PROGRESS.md` §17); no
  real announcement that a real summary declared has ever failed to arrive.
- **The 5A walk has seen four days.** Two of them hid the `texto` shape completely. A
  month is the first thing large enough to enumerate the department level, and it will
  do so by succeeding or by raising `SumarioIlegible` — not by reporting.
- **Coverage cannot witness the summary** (§3.3). If BOE under-declares, our store
  matches the under-declaration exactly and reports 100%.
- **The quarantine corpus is 29 formalizaciones with 0 events** (§5.2). It admits rates
  up to 9.8%.
- **The local half of the wall clock is unmeasured** (§2.1), and the argument that it is
  small is an argument, not a measurement.
- **The disk figure rests on n = 1 for announcements** (§2.4), and the only compression
  figure this project holds is for a `jsonb` column, not a `text` one.
- **Nothing here has been mutation-tested**, because nothing here is code. Unit 6's
  lesson 6 is that a guard's teeth stop where its arithmetic stops and that everything
  between *deciding to stop* and *saying why* survived every mutation its author ran.
  The guards of §5.3 must be mutated on the sentence the operator reads.

---

## 8. Open measurements, with their cost in requests

Each is left open because it can only come from the network, and none was spent.

| Question | Cost | Why it matters |
|---|---:|---|
| Which of 12,200/year and 48.7/day is wrong (§2.3) | **~30** — one month of summaries, no announcements | The year's budget is 12,566 or 15,608 requests, a 24% difference |
| The 5A count distribution across a month (§1.2) | **0 extra** — it falls out of the same 30 summaries | The month budget's anchor is one March Wednesday |
| Where the extra edition of §1.3 falls | **≤ 8** — binary search over 156 days | Distinguishes an extraordinary Sunday edition from a two-summary day |
| 5A department key-sets over a month (unit 7 §1.4b) | **0 extra** — same 30 summaries | Four days is not enough to enumerate the department level; `epigrafe` is refused in 5A on a four-day pattern |
| Does a Saturday's summary answer 200 | **1** | §1.3 derives it from the edition counter and does not observe it |

**The first four are the same thirty requests.** A summaries-only pass over the
candidate month — one request per calendar day, no announcements, ~30 requests and ~30
seconds of pacing — answers the per-day distribution, the year's true size, the
department key-sets and the Saturday question at once, and it can be run **before** the
month is authorised because it writes nothing. It is the cheapest thing in this document
and it is recommended.

---

## 9. Provenance

Everything below was obtained on **2026-09-17**, with **zero live requests**.

- **§1.1, §1.4** — a script reading `tests/fixtures/boe/sumario-20250312.json`,
  `sumario-20250815.json`, `manifiesto.json` and the 47 files of `anuncios/`, walking
  `data.sumario.diario[] → seccion[] → departamento[] → item|texto` with list-or-bare
  normalisation at every level, counting `isinstance` at the `item` level, and running
  `BOE-B-\d{4}-\d+` over the raw summary text separately from the walk.
- **§1.3** — `date` arithmetic over the four summary identifiers this project holds (two
  from the fixtures, two from unit 7's live measurements). No request.
- **§2** — arithmetic over `calendar.monthrange`, the per-day anchors of §1.2, and the
  figures in `07-layers.md` §Sizing and `08-measurements.md` §"BOE 5A".
- **§4.2** — reading `src/boe_agent/comandos/recogida_boe.py` and
  `tests/bdd/features/unidades/unidad-7-el-conjunto-declarado-se-almacena-entero.feature`.
- **§5.2** — exact one-sided binomial bounds, `1 − α^(1/n)`.
- **§6 D9-0** — `PROGRESS.md` §17 and §18, and the migration files themselves.
- Cited prior measurements carry their own dates: unit 7's live day characterisations
  (2026-09-16), unit 8's corpus pass (2026-09-17), unit 6's January run (2026-09-15).

**One instrument of mine was wrong first, and it is recorded because unit 8 §5 records
the same class of thing.** The first pass of the fixture walk counted announcements by
`departamento → item` only — the shape unit 7 §1.4 already documents as incomplete. It
returned **46 and 0** for the two days: correct for 2025-03-12 and **silently zero** for
2025-08-15, whose single department hangs its item from `texto`. The corrected walk
returns 46 and 1. The failure mode is the one this repository keeps finding: not a crash,
a zero. It was caught because 2025-08-15's true answer was already written down in
`manifiesto.json` — which is an argument for the manifest, not for my care.

**And one figure I nearly took from the wrong place.** §2.4's byte budget was first drawn
from the committed fixtures' own sizes, which are 168,658 B for a summary unit 7 measured
live at 284,248 B — a 41% under-statement, because the fixture is our re-serialisation
after D7-7's substitution, not the source's bytes. The fixtures are the right source for
*shapes and counts* and the wrong one for *bytes*, and the two uses look identical in a
directory listing.
