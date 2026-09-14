# AGENTS.md

Guidance for coding agents working in this repository.

## What this is

`boe-agent` audits Spanish public spending. It ingests two ledgers that are
never cross-summed:

- **Subvenciones** (grants) from BDNS/SNPSAP — `infosubvenciones.es`, unauthenticated JSON REST
- **Contratos** (contracts) from BOE section 5A — XML per announcement

They have near-opposite coverage: BOE contracts are 99.5% state-level, BDNS
covers all three administrative tiers. Keep them in separate tables and separate
counts.

**Current state:** phase 1 is built — HTTP client, migration runner, BDNS source
module, and the eight taxonomy dimension tables — plus units 2, 3, 4 and 5 of the
ingestion order: fetch + L0 for a single BDNS day (`db/l0.py`, `l0_paginas`), a
count ledger and day sweep (`db/conteos.py`, `conteos_dia`; `barrido.py`),
BDNS parse to L1 (`parseo/concesiones.py`, `db/l1.py`, `boe_agent/proyeccion.py`;
`concesion`/`cuarentena`), and the entity dimension (`boe_agent/nif.py`,
`db/entidades.py`, migration `0008`; `entidad`/`entidad_nombre`). Grant records
now reach disk, as organisations only apart from the bounded exception under
Conventions below, a swept day's coverage is either current
or explicitly flagged unreconciled, a versioned `concesion` row now exists per
grant with an append-only history — anything the parser or the store could not
normalise sits in `cuarentena`, reprocessable from L0 alone with no network
call — and every current `concesion` now rolls up into one `entidad` per NIF
(or per `idPersona` where the source published no NIF) carrying every observed
grafía of its name. Unit 6 (the 2025 backfill) is **in progress**: it has added
range completeness (`barrido.py --completitud`, which answers *which days of a
range were never attempted* rather than counting the invocation) and
`boe_agent/conciliacion.py`, which compares per-entity totals against
`grandesbeneficiarios` summing `ayuda_equivalente` and publishes its coverage
with a denominator. **No year has been backfilled**: `migraciones/0007` and
`0008` have never been applied to a persistent database — only to throwaway
testcontainers — and the 2025 run is the owner's to launch, costed at
~2,400-2,700 requests, ~4 h and ~14 GB against a public service. `entidad` is
the one table that is **derived and
recomputable rather than versioned**: its history is already `concesion`'s, so
versioning it would store it twice. Recomputable does not mean disposable —
nothing is deleted, a grafía that stops appearing is retained with `veces = 0`,
and the projection **never touches the network and never re-extracts a NIF** —
it aggregates current `concesion` and reads `entidad`/`entidad_nombre` back so it
can upsert and retain spellings rather than rewrite them. *(This sentence read
"the projection reads `concesion` alone" until 2026-09-13; that was false as
written — `entidades.py` reads both dimension tables — while what it meant to say,
and what is true, is the no-network, no-re-extraction property.)* No contract has
been touched.

## Commands

```bash
uv sync --extra dev                       # set up (Python 3.12, uv only — never pip)
uv run pytest                             # offline suite; `red` tests deselected by default
uv run pytest tests/test_bdns.py -v       # one file
uv run pytest tests/test_http.py::TestBloqueoWAF::test_html_con_200_no_es_dato   # one test
uv run pytest -m red                      # live API tests — hits a public government service
uv run python -m boe_agent.db.taxonomias  # apply migrations, then load the 8 taxonomies
uv run python -m boe_agent.barrido 2026-09-01 2026-09-12   # apply migrations, then sweep a day range (count ledger)
uv run python -m boe_agent.barrido --completitud 2025-01-01 2025-12-31   # READ-ONLY: which days of a range were never attempted. No network, no writes, NO MIGRATIONS
uv run python -m boe_agent.proyeccion 2026-09-01 2026-09-12   # apply migrations, then project L0 -> L1 for a day range
uv run python -m boe_agent.proyeccion --reprocesar-cuarentena  # apply migrations, then reprocess pending cuarentena rows from L0, no network
uv run python -m boe_agent.db.entidades     # apply migrations, then recompute the entity dimension from current L1 (no window, no network)
uv run python -m boe_agent.conciliacion 2025  # READ-ONLY DB: per-entity totals against `grandesbeneficiarios`, summing `ayuda_equivalente`. NO MIGRATIONS. ~15 requests to BDNS
```

**Every command above applies pending migrations before doing its work —
except the two read-only modes, `--completitud` and `conciliacion`, which
apply none.** *(This sentence said `--completitud` was "the only read-only
mode" until unit 6's task 5 added the second one.)* Read-only is about the
**database**: `conciliacion` still paginates the aggregate, so it costs the
public service ~15 requests, paced — unlike `--completitud`, which costs it
nothing.
Applying a migration freezes its checksum (whole file, comments included)
forever, so it is the least reversible thing this project does; a mode whose
whole point is to answer a question must not do it in passing. `--completitud`
instead *checks* that what it reads (`conteos_dia`, `l0_paginas`) is present
and refuses with a non-zero exit if it is not — see
`migraciones.exigir_tablas`; `conciliacion` does the same with **`concesion`,
`cuarentena` and `l0_paginas`** (`TABLAS_EXIGIDAS`). *(This said "with
`concesion`" until 2026-09-14. It became three tables when the reconciliation
learnt to separate what BDNS did not publish from what **we** withheld, and the
euros of the second come from a join against L0. Corrected here because the fix's
own author flagged it and declined to touch a file that was not theirs — which is
how a figure survives a sweep.)*
A command's "no network" is not a claim that it changes nothing.

### Gherkin scenarios

`tests/features/` holds pytest-bdd scenarios in two groups: `invariantes/` for
the four cross-cutting design invariants (step definitions in
`tests/test_bdd_invariantes.py`) and `unidades/` for per-unit acceptance gates —
today `unidad-2-*.feature` (bound in `tests/test_bdd_unidad_2.py`),
`unidad-4-*.feature` (bound in `tests/test_bdd_unidad_4.py`) and
`unidad-5-*.feature` (bound in `tests/test_bdd_unidad_5.py`). One
step-definition module per group, named for it, so scenarios in the same group
share their steps. The register is fixed and deliberate: **English
keywords, Spanish domain nouns, verbatim** (`Given the 'finalidades' taxonomy is
loaded with all 21 records`). Comments and docstrings in the bindings stay
Spanish, like the rest of the suite. Tags become pytest marks automatically, so
`@red` and `@db` behave exactly as they do elsewhere — **tag scenarios, not
features**, or a scenario that needs no database drags a Postgres container
behind it. Absolute figures from the live API are reported as drift (a
`UserWarning` naming documented, measured and gap), never asserted. Design and
rationale: `docs/superpowers/specs/2026-09-12-bdd-gherkin-design.md`.

**Every scenario is mutation-tested before it is committed**: break the
production behaviour it claims to pin, run it, confirm it goes red, restore. A
scenario never observed failing is a promise, not a test — the first cut shipped
one that counted live *rows* where it should have checked *which ids* were live,
and it survived the exact mutation it existed to catch.

**Mutate the sentence the operator reads, not only the number it contains.**
Added 2026-09-14 after two independent reviews of the same guard: its threshold
and both its floors died against their *neighbouring* values, while everything
between *deciding to stop* and *saying why* survived — the partial report could
be deleted whole with the suite green (the run then printed the word `None`), the
population's name could be replaced by one that meant the opposite, and the
message could name a different window from the one the run stopped at. Two rules
fall out, both cheap: **assert on something only the thing you are watching can
produce** (a value that is also a range endpoint, also a line of the per-window
report, or also the threshold itself, proves nothing), and **give every published
population a quantity** — `"for the 2 window(s) of the range that were projected"`
cannot be quietly turned into `"of the whole range requested"`; the count
contradicts it.

There is no linter or formatter configured. Database tests start a real Postgres
via testcontainers (`postgres:16-alpine`, overridable with `BOE_AGENT_TEST_IMAGE`);
they skip cleanly if Docker is unavailable. `BOE_AGENT_DSN` selects the target
database and **defaults silently** to `postgresql://boe:boe@localhost:5432/boe` —
set it explicitly before running the loader, or you may write to the wrong place.

### Bringing up the dev database

```bash
docker compose up -d                                          # starts db on host port 5433
export BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe   # required: default DSN assumes 5432
```

`docker-compose.yml` publishes Postgres on `5433`, not `5432`, so the DSN
default above does not match it — export `BOE_AGENT_DSN` before running the
loader or anything else that talks to this database.

## The thing that shapes everything

**The BDNS API has five known ways of not giving a clean, expected answer:**

1. A WAF block arrives as a latin-1 HTML page titled *"Página Rechazada"* — HTTP 200.
2. An unrecognised query parameter is **silently dropped** and the full
   unfiltered table comes back — HTTP 200. `ZZZbogus=1` returns the same count as no filter.
3. Error bodies are latin-1 where success bodies are UTF-8.
4. A `204 No Content` with an empty body — a success status, so
   `raise_for_status()` never fires; invariant 4 arriving in a success
   costume. `http.py`'s `_get_json_una_vez` has a rung for it, keyed on the
   stripped body, that raises `RespuestaInvalida` naming the status code.
5. **An impossible date does not error.** `fechaDesde=fechaHasta=32/13/2025`
   returns HTTP 200 with 7 records, all dated 2026-02-01: month 13 and day 32
   silently roll forward to a real day. Found by unit 3's spike (2026-09-12,
   `PROGRESS.md` §12) — the first code in this project to build dates by
   arithmetic instead of reading them from a fixture. This is why
   `bdns.contar_dia` takes a `date`, never a string assembled by hand.
6. **An expensive query answers HTTP 200 with valid JSON saying the database is
   down.** Measured 2026-09-13: the 2025 year count with `finalidad=15` returns,
   after 60.2 s, `{"codigo":"ERR_MANTENIMIENTO_BBDD","error":"Aplicación en
   Mantenimiento…"}` — 200, UTF-8, a `dict`. It walks past every rung of
   `http.py` **except `exige_advertencia`, which is an optional parameter**, and
   costs ~180 s because `RespuestaInvalida` is retryable. `total_elements` and
   `recorrer_dia` pass `exige_advertencia=True`, so the project is covered; a
   future caller using `get_json` at its default would eat it as data.
   (`02-api-bdns.md` calls this the *fifth* failure mode — it numbers only the
   ones arriving over HTTP and does not count number 5 above.)

Two rules follow, and most of the code exists to enforce them:

- **Validate content shape before status code.** A body starting `<html` is a
  block, whatever the status says. The ladder in `src/boe_agent/http.py` is
  numbered and ordered deliberately — do not reorder it.
- **Nothing is a filter until a differential test proves it.** A bogus value must
  return 0 and a valid one strictly fewer than unfiltered. See
  `tests/test_filtros_diferenciales.py`. Never add a query parameter to a request
  without proving it filters.

Two sibling invariants, both learned from real incidents:

- **A failed count is never folded into a sum.** An unanswered request is an
  error that aborts the aggregate, never a zero. Summing over `finalidad` once
  produced "62.99% uncoded" because the largest slice had timed out; the true
  figure is 0.000%.
- **A suspiciously empty result is an error state, not data.** An empty batch is
  refused, never applied — otherwise it tombstones an entire dimension and
  reports success.

## Architecture

Layered, and the layering is load-bearing:

```
boe_agent/errores.py     ErrorIngesta — the one base every expected failure derives from
boe_agent/http.py        Cliente: fetch + validate. Knows no source.
boe_agent/fuentes/       BDNS-specific knowledge: URLs, endpoints, response shapes
boe_agent/db/            conexion · migraciones · taxonomias · l0 · conteos · l1 · entidades
migraciones/NNNN_*.sql   applied in filename order, checksum-verified
```

Entry points (`python -m`) sit above that stack, one per unit of the ingestion
order: `barrido` (unit 3, plus `--completitud`), `proyeccion` (unit 4),
`db.entidades` (unit 5), `conciliacion` (unit 6), `db.taxonomias` (unit 1).

`http.py` must not learn about BDNS or BOE; `fuentes/` must not do HTTP handling,
retries, or status branching. (One known violation, deliberately parked: the
`advertencia`/`totalElements` envelope vocabulary lives in `http.py`. Resolve it
when a second source arrives, not piecemeal.)

**Migrations** are plain SQL applied in filename order. Each file's DDL and its
`migracion` bookkeeping row commit together or not at all, and `aplicar` requires
`conn.autocommit is False`. Editing an already-applied migration raises
`MigracionAlterada` — that is the runner working; add a new numbered file instead.

**The store is append-only.** BDNS says its data is *"sometidos a correcciones"*
and exposes no modification timestamp, so content hashing is the only way to
detect a correction. Every **versioned** table carries `content_hash`,
`valid_from`, `valid_to`, `ingested_at`, `source_url`, `parser_version`. Current
state is `WHERE valid_to IS NULL`, enforced by a partial unique index.
There are **two** classes of exception, and both are deliberate:

- `l0_paginas` carries `content_hash`, `fetched_at`, `source_url`,
  `parser_version` only: an L0 row is never superseded by another, so there is no
  validity interval to close — a changed page appends an observation and
  "current" is the highest `fetched_at`.
- **`entidad` and `entidad_nombre` carry no lineage columns at all** (added here
  2026-09-13; the rule above listed only `l0_paginas` until then). They are
  **derived and recomputable** — a `GROUP BY` over current `concesion`
  (`PLAN.md` decision D1, `migraciones/0008_entidades.sql`) — so their history is
  already held in full by `concesion`, which *is* versioned. Versioning them
  again would store it twice, with two copies free to diverge. They are still not
  rebuilt by deletion: the recompute is an upsert, never `TRUNCATE`/`DELETE`, and
  a spelling that stops appearing is retained with `veces = 0`.

A record that disappears gets a tombstone; **nothing is ever `DELETE`d**. An unchanged record
must issue *zero* SQL, so its `ingested_at` cannot move.

`source_url` must reproduce the fetch — record the URL actually requested,
query parameters included, never one reassembled afterwards.

**L0 is a redaction layer, not raw bytes.** The individual filter runs *before*
it, so what is stored are the surviving organisations re-serialised by us, and
the content hash is over *our* serialisation. Two consequences: the canonical
serialiser must stay deterministic, and `contenido` is `text` rather than `jsonb`
— jsonb reorders keys and drops insignificant whitespace, so the bytes it returns
would not be the bytes that were hashed. Replaying a row's `source_url` therefore
returns more records than the row holds (600 against 291 for 2026-09-03); the
divergence is declared, not a corruption.

## Conventions

- **Domain names are Spanish and never translated**: `finalidad`, `descripcion`,
  `importe`, `ayuda_equivalente`, `beneficiario`, `concesion`, `anuncio`, `lote`,
  and — added with unit 5's entity dimension, 2026-09-13 — `entidad`,
  `entidad_nombre`, `nif`, `forma_juridica`, `tipo_entidad`, `nombre_preferido`,
  `es_ute`, `nombre_raw`, `fuente`, `veces`.
  English is for the lineage columns above, plus the envelope and request fields
  that keep the source's own names (`page_size`, `total_elements` on
  `l0_paginas`, snake_cased from BDNS's `pageSize` / `totalElements`) — the same
  "store what the source said" rule applied to field names. Comments and docstrings in the
  Spanish-domain modules are in Spanish; match the file you are editing.
- **Organisations only — with one small, bounded, measured, owner-accepted
  exception.** This is a data-minimisation rule, not a filter to apply later.
  **This file said "No private individuals anywhere, including raw storage" with
  no exception until 2026-09-13; that absolute is false and was measured false on
  this branch** (12 days, 205,485 records received, 29,413 surviving
  organisations): **29 of those 29,413 organisations (0.099%)**, **29 of the
  205,485 records received (0.014%)**, are foreign natural persons that BDNS
  publishes with full name and surname and **without** the `*` mask. None begins
  with `*`, so the boundary filter passes every one of them as an organisation —
  they reach L0 and L1 with the person's full name, today, in production. The
  owner decided (`PLAN.md` §O1) to **keep them, with the name**: the money has to
  be traceable to whoever received it, and the source published these names
  itself. Kept **in the database, never in git** — a committed fixture still
  substitutes fabricated records for every natural person.
  **What remains absolute:** never unmask, never re-identify, never store what
  the source chose to withhold. A masked `beneficiario` never reaches L1 and
  `PersonaFisicaEnL1` is a raw abort, never a quarantine row. Figures and
  reasoning: [`05-scope-rules.md`](docs/superpowers/specs/ingestion/05-scope-rules.md)
  ("Individual vs organisation"), decision 9 in
  [`00-decisions.md`](docs/superpowers/specs/ingestion/00-decisions.md).
- **`ayuda_equivalente` is authoritative for money, not `importe`.** For
  GARANTÍA instruments `importe` overstates by up to 16.7×.
- Store what the source said. Server artefacts are preserved verbatim, including
  the trailing space in `"ES - ESPAÑA "`.
- Runtime dependencies are `httpx` and `psycopg[binary]`. Ask before adding one.
- YAGNI is enforced in review: no ORM, no CLI framework, no async, no caching
  layer, no config system.

## Facts worth not re-deriving

- `regiones` is **not** just the NUTS tree: 153 nodes, **30 top-level roots**,
  depth 3. `ES - ESPAÑA` is one root; the other 29 are country-level roots for
  cross-border grants.
- Taxonomy endpoints return a **bare JSON array**, not the paged envelope.
- 2025 grants: 19.7M records, of which `finalidad=15` (transport) is 63% —
  ~100% individuals at a median of €88.50, excluded by the individual rule.
- **Publication lag is long and widely spread, and the "21–221 days, nothing
  inside 20" figure this file used to give is false** — measured and withdrawn
  2026-09-12 (`04-sync.md`, `08-measurements.md`, `PROGRESS.md` §9b/S1). 799
  records dated 2026-09-08 were queryable three days later, and 2026-09-03 shows
  min 0 / median 1 / max 8 days. For untruncated award months the median is ~112
  days and 2025-07-15 reaches 416, beyond the old stated maximum. What survives
  is the conclusion: a forward watermark on award date misses a great deal, so
  sync uses a trailing re-sweep with a per-day count ledger. Do not reuse the old
  numbers; this repository exists to catch exactly that kind of reuse.
- **A day's count is not settled once observed, and the series has three points,
  not two.** 2026-09-03 held **527** records on 2026-09-11, **600** on
  2026-09-12 (+13.9% in a day, eight days after the award date) and **668** on
  2026-09-13 (`_medido.md`, unit 5; `migraciones/0008_entidades.sql` records it
  too). Its surviving organisations went from **291 to 354** over the same span,
  so the committed fixture — a 2026-09-12 cut — no longer describes the day.
  Every row carries `fechaAlta` ≤ the observation date: late arrivals are
  indistinguishable from the originals, and `fechaAlta` has day resolution. Any
  criterion written as an absolute count over that day expires by itself.
  *(Until 2026-09-13 this file carried two near-identical bullets — "A day's
  count is not settled once observed" and "A day's record count is not stable
  once observed" — both stopping at 600, and neither recording the third point
  measured on this branch. Merged here; no figure is withdrawn, each remains
  correct as an instant.)*
- **`pageSize=10000` is honoured, and the page size is not a free parameter.** The
  cost of a request is set by the **offset**, not by how much it returns: past
  ~400,000 of offset a request takes 11-14 s whether it carries 200 rows or
  10,000 (measured 2026-09-13). So the largest day of 2025 is **~41 minutes at
  `pageSize=10000` and ~35 hours at `pageSize=200`** — two orders of magnitude.
  Any future reason to lower it has to pay that. *(This bullet read "cuts the
  worst day from 2,148 pages to 215"; 215 pages is **2025-12-01**, which is the
  **second** largest day — see the next bullet.)*
- **The largest day of 2025 is 2025-11-03 (2,199,126 records, 220 pages), not
  2025-12-01 (2,147,632, 215).** The 2,147,632 is exact and stays; what was wrong
  was calling it the maximum — including in unit 6's own done-when criterion,
  which would have been satisfiable without ever testing the hardest day. Proved
  by bounding: only three months of 2025 can hold a bigger day, and all three were
  swept day by day with each month's days summing exactly to its month total.
- **A closed year is not a settled year — 2025 still moves, and it shrinks.**
  Measured 2026-09-13: an award dated 2025-01-01 was registered **562 days
  later**; 2025-12-02 took 3.25% of its organisations in the preceding six weeks;
  and the year lost **3,956 records net** (19,692,438 → 19,688,482) over one or
  two days. Any figure of the form "L1 for 2025 holds N rows" carries a cut-off
  date or it is wrong. What a withdrawn record means for an append-only store is
  **not decided** — see `04-sync.md` §"The 2025-only seed is not settled".
- **A wide-range count answers; a wide-range *filtered* count does not.** 2025
  entire, unfiltered: **19,688,482 in 2.52 s** (re-probed at 5.68 s and 6.55 s).
  2025 entire with `finalidad=15`: fails, 60.2 s per attempt. The old "day-scoped
  only" rule generalised from the second to every wide range. Fetching **rows**
  over a wide range is still unmeasured and still out of bounds.
- **L1 for 2025: the published figure has been wrong three times, and the third
  time was the sampling.** The specs said 3-4M, from assuming "roughly half" the
  non-transport records are individuals; measured, it is **~90%** even away from
  mega-days. The correction was **~0.9M**, from organisations being **14,394 of
  328,266 records sampled (4.38%)** — but that sample is **pages, not days**.
  Paged end to end against the source (2026-09-14), the two mega-days give
  **4,596 received / 4,446 current rows for 2025-11-03** and **4,291 for
  2025-12-01**: **0.20%**, not 4.38%. Treat 0.9M as an **upper bound with a
  page-sampling bias inside it**, never as a centre. The intermediate estimate of
  ~30,000 survivors for a mega-day (1.385%) failed the same way and worse: it
  sampled pages 0 and 100, and **276 of its 277 organisations were on page 0** —
  a bias printed in the table beside it and never carried into the arithmetic.
  **The lesson generalises: on this source, a day is not a page, and a figure
  sampled by page carries page-order bias into every day-scoped claim.**
- **`nifCif` filters `grandesbeneficiarios`** (`Q2866001G` → 5, bogus → 0,
  misspelt parameter name → the whole 148,916), while **`ejercicio` there is
  silently ignored** (verified with two values, including one with no rows at
  all). Investigating one disagreeing entity costs one request per side.
- **The reconciliation against `grandesbeneficiarios` is by `ayuda_equivalente`.**
  19 of 19 (entity, year) cells match to the cent; `importe` matches only 17 of
  19, and both misses are small and patternless — the size that reads as source
  rounding for months. Coverage ceiling, measured: **32,665 of 32,934 entities of
  2025 (99.18%)**, 99.00% of the money; the other 269 are €387,541,216.28.
- **`fechaDesde`/`fechaHasta` fail silently in the direction that matters.**
  `2026-09-03` (ISO) returns 400; `09/03/2026` — day and month transposed —
  returns 124,471 records with no error. Pass a `date`, format in one place.

## Specs

`docs/superpowers/specs/` is the source of truth, organised as
`ingestion/`, `storage/`, `postproceso/`, each with a `README`, numbered topic
files, and an `IMPLEMENTATION-ORDER.md` giving the build sequence and the
done-when criteria. Read the relevant `00-decisions.md` before changing
behaviour — decisions are numbered and reasoned there.

Plans live in `docs/superpowers/plans/`. The phase-1 plan ends with a post-mortem
of its own defects; most were **seam defects**, where each unit did what it was
told and the gap was between the instructions. When writing a plan, name the
owner of every shared value — a lineage column, a URL, an envelope.
