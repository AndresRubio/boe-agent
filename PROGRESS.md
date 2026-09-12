# PROGRESS

Handoff record for `boe-agent`. Written 2026-09-11 for phase 1; §11 added
2026-09-12 for unit 2.

**State:** phase 1 squash-merged into `main` as `5bff33d`; work continues on
branch `construccion/fase-2`, **nothing pushed**. Test suite: **187 passed,
7 deselected** offline, **7 passed** with `-m red`. The figures elsewhere in this file are as-written on their date
and are annotated where later measurement moved them.

The project audits Spanish public spending from two sources — BDNS (grant awards)
and BOE (contract announcements). Its governing property: **every published figure
must be able to state its own coverage.**

---

## 1. What is built

**Units 1 and 2 of 10** in [`docs/superpowers/specs/ingestion/IMPLEMENTATION-ORDER.md`](docs/superpowers/specs/ingestion/IMPLEMENTATION-ORDER.md):
the eight BDNS taxonomy dimensions plus the machinery underneath them (unit 1,
the table below), and fetch + L0 for a single BDNS day (unit 2, §11). Plus
pytest-bdd scenarios for the four design invariants (§10b).

| Module | Lines | Tests | Responsibility |
|---|---:|---:|---|
| [`src/boe_agent/http.py`](src/boe_agent/http.py) | 193 | 23 | HTTP client. Validates content *shape* before status code; retries WAF blocks, malformed envelopes and transport errors; never retries a legitimate 404 |
| [`src/boe_agent/db/taxonomias.py`](src/boe_agent/db/taxonomias.py) | 284 | 22 | Append-only loader: content hashing, `valid_from`/`valid_to` versioning, tombstones |
| [`src/boe_agent/db/migraciones.py`](src/boe_agent/db/migraciones.py) | 135 | 8 | Checksummed migration runner; refuses to run if an applied file changed |
| [`src/boe_agent/fuentes/bdns.py`](src/boe_agent/fuentes/bdns.py) | 120 | 15 | The 8 taxonomy endpoints, NUTS tree flattening, `contar_concesiones` |
| [`src/boe_agent/db/conexion.py`](src/boe_agent/db/conexion.py) | 32 | — | DSN resolution. No pooling, no global connection |
| [`src/boe_agent/errores.py`](src/boe_agent/errores.py) | 23 | 9 | Common `ErrorIngesta` base |
| [`src/boe_agent/db/l0.py`](src/boe_agent/db/l0.py) | — | 40 | **Unit 2** — append-only L0 page store, canonical serialisation, reconciling `cobertura`. See §11 |

Migrations: `0001_migracion.sql` (8 lines), `0002_taxonomias.sql` (127), `0003_coherencia_temporal.sql` (51).

Fixtures: all 8 taxonomies captured under `tests/fixtures/`, so the default suite
runs offline. One live-API test, `tests/test_filtros_diferenciales.py`, is held
behind `-m red` and is the single test that touches the network.

### Unit 1 done-criteria — met

- all 8 taxonomies load — **426 rows** (`finalidades` 21, `instrumentos` 6,
  `actividades` 22, `regiones` 153, `beneficiarios` 5, `objetivos` 186,
  `reglamentos` 9, `sectores` 24)
- `regiones` tree flattened — depth distribution 0→30, 1→45, 2→19, 3→59;
  roots are European countries (`ES - ESPAÑA` id=1, BE id=90, BG id=107, CZ id=118)
- `finalidad=999` differential test passes (returns 0, proving the parameter filters)

---

## 2. What is NOT built

*(Written for phase 1. Unit 2 landed 2026-09-12 — see §11: one BDNS day now
reaches L0 as organisations only. Everything below still stands for L1 and
beyond: nothing is parsed, nothing is queryable per entity, no contract exists.)*

**No spending data is ingested.** The taxonomies are the *labels* — "SUBVENCIÓN",
"GARANTÍA", "CASTILLA Y LEÓN". Not one grant award (`concesiones`) or contract
announcement is stored. You cannot yet ask who received money.

Units 2–10 remain: L0 raw capture, pagination, count ledger, quarantine, entity
dimension (NIF extraction), BDNS backfill, and all of BOE.

Against the owner's original 11 steps: step 1 (sources/format) is settled;
steps 2–3 (storage, ingest) exist for dimensions only; steps 4–11 (post-processing,
search, dashboard, Ollama, observability, chat, cloud, security) are untouched.
**No orchestrator exists — Temporal vs DBOS was never chosen.**

---

## 3. Running it

```bash
docker compose up -d                                          # Postgres on host port 5433
export BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe   # required: the default assumes 5432
uv run python -m boe_agent.db.taxonomias                       # applies migrations, THEN loads the 8 dimensions
uv run pytest -q                                               # offline suite
uv run pytest -m red                                           # the one live-API test
```

There is **no standalone migration command** — `migraciones.py` has no `__main__`
block. `taxonomias._main` calls `aplicar()` before loading, so the loader is the
only way to apply migrations. Running it is safe and cheap to repeat: unchanged
rows issue zero SQL.

`docker-compose.yml` publishes **5433**, but `conexion.py` defaults to **5432**.
The mismatch is deliberate and documented in both files — export the DSN.

**DBeaver / client credentials** (local dev container only): host `localhost`,
port `5433`, database `boe`, user `boe`, password `boe`, driver PostgreSQL.
Docker volume `boe-agent_boe_pgdata`.

---

## 4. Design invariants — do not regress these

Four rules earned from observed BDNS behaviour. All three failure modes below
return **HTTP 200**:

1. **Validate content shape before status code.** A WAF block arrives as latin-1
   HTML with status 200.
2. **Nothing is a filter until a differential test proves it.** BDNS silently drops
   unrecognised query parameters and returns the full unfiltered table. A typo'd
   filter does not fail — it returns everything.
3. **A failed count is never summed as zero.**
4. **A suspiciously empty result is an error, not data.**

Plus: **append-only versioning** — `content_hash` / `valid_from` / `valid_to`,
partial unique index `(id) WHERE valid_to IS NULL`, tombstones never `DELETE`, and
the unchanged path issues **zero SQL** so `ingested_at` cannot silently move.

And a Docker trap: declaring volume `boe_pgdata` under project `boe-agent` resolves
to the existing `boe-agent_boe_pgdata`. Any other name silently yields an empty database.

---

## 5. Measured facts (live BDNS, 2026-09-11)

| Day | `totalElements` | Pages @ 10000 |
|---|---:|---:|
| 2026-09-03 | 527 | 1 |
| 2026-09-08 | 799 | 1 |
| 2026-06-04 | 7,987 | 1 |
| 2025-07-15 | 26,143 | 3 |
| 2026-03-12 | 124,097 | 13 |

**2026-09-03 in detail** — the proposed unit 2 fixture day: 527 records, of which
**252 (47.8%) are individuals** (`beneficiario` starts `*`) and 275 are
organisations; 19 keys per record; `advertencia` present; at `pageSize=200` it
yields `totalPages: 3`. One day exercises pagination, a non-zero discard count and
the envelope shape check in ~200 KB of fixture. The 52.2% organisation share
corroborates the spec's independently measured 48.7% for an ordinary day.

> **Superseded by measurement 2026-09-12 — and the way it was superseded is the
> point.** The same day now holds **600** records (309 individuals / 291
> organisations), **+13.9% in 24 hours**, eight days after the award date. Not
> next-day arrivals: all 600 carry `fechaAlta` ≤ 2026-09-11, so 73 rows landed
> later on 2026-09-11 itself, after the measurement above. `fechaAlta` has day
> resolution, so the 527 snapshot cannot be reconstructed. At `pageSize=200` the
> day is now 200/200/200, not 200/200/127. Unit 2's fixture and criteria use the
> 2026-09-12 figures; `tests/fixtures/README.md` records the `fechaAlta`
> distribution. **Consequence for unit 3: a day's count is not stable once
> observed**, and this is a measured instance of how far it can move.

> **A second instance, 2026-09-12: 2025-07-15 moved too.** The differential
> tests' anchor day — picked in
> `tests/features/invariantes/nada-filtra-hasta-probarlo.feature` as one
> "already settled and clear of late-publication truncation" — measured
> **26,144** today against the 26,143 in the table: one record added to a day
> **fourteen months old**. The size is negligible (0.004%, far under the 5%
> drift warning, which correctly stayed silent) and the day remains a sound
> differential anchor. It matters for its shape, not its magnitude: age is not
> a proxy for finality, so **unit 3's watermark cannot close a day on the
> grounds that it is old**. The 26,143 figure stays as written — the drift rule
> reports against a fixed documented measurement, and chasing the number would
> dissolve the thing drift is measured from.

---

## 6. Binding constraints from the owner

- **No individuals persisted anywhere, at any layer, including raw.** GDPR
  minimisation. BDNS `beneficiario` beginning `*` means a natural person —
  verified safe across 2,622 records from six days: zero masked records had an
  organisation-like name.
- **Domain field names stay in Spanish.** Only lineage columns are English.
- **Nothing is pushed** without explicit instruction.
- The BOE rule is the opposite of the BDNS one: **all BOE awardees are kept**.
  `Supeim, S.L.` — a limited company — carries the masked NIF `****6112*`.
  Applying the BDNS mask rule to BOE would delete real contract awards.

---

## 7. Next step — unit 2, "Fetch + L0 for a single BDNS day"

Done when: a known day's `totalElements` matches rows fetched; an injected `<html`
body is rejected; the discard count is recorded.

### Design decisions already taken (this session)

1. **L0 fidelity — filter before L0, store re-serialised.** Parse the page, drop
   `beneficiario` starting `*`, store survivors as canonical JSON. No individual
   ever reaches disk. Consequence: the content hash is over *our* serialisation, so
   the serialiser must be deterministic — and `07-layers.md` must lose the words
   "Exact response bytes" and "Unparsed", which it currently claims.
2. **L0 grain — one row per page fetched**, keyed `(fuente, endpoint, ventana,
   pagina, fetched_at)`. One row = one HTTP request, so provenance is 1:1 with it.
   ~2,000 rows for all of 2025 `concesiones`. Per-record correction detection lives
   in L1 where versioning already is.
3. **Commit unit — per page.** L0 is append-only and content-hash keyed, so a crash
   mid-day leaves a partial day that re-running completes. Avoids holding one
   transaction across 215 requests on a mega-day. Day-completeness is unit 3's
   count-ledger question.
4. **Pagination is in scope** — the done-criterion "totalElements matches rows
   fetched" requires paging a full day. Change detection and re-page stay in unit 3.
5. **`http.py` needs no change.** Because the filter runs before L0, raw bytes are
   never stored; they stay transient inside the existing validation ladder, and
   `get_json_con_url` already returns the parsed envelope plus the effective URL for
   provenance. The feared reach into shared code does not exist.

### Still open — decide before implementing

- **Re-run semantics.** Recommended: skip unchanged pages by content hash, issuing
  zero SQL — matching the invariant `taxonomias.py` already enforces. Alternatives
  were append-every-fetch (triples storage on a re-backfill) and overwrite
  (destroys correction history, makes L0 mutable). **Not yet decided.**
- **Where the discard count lives.** Suggested: a `registros_descartados` column on
  the L0 page row, which sums to the per-day figure the spec requires without a new
  table.
- **Transaction ownership generally.** `cargar` and `aplicar` each commit their own
  work today. Per-page commits keep that workable for unit 2, but the pattern needs
  a decision before unit 4.

---

## 8. Decisions taken — nothing outstanding

**Squash-merge `construccion/fase-1` into `main` after unit 2 lands.** Decided, not yet
done. History is grouped by SDD process — 10 of the first 26 commits are review or fix
rounds — not by functionality, so a squash gives `main` one clean functional commit while
the detail stays on the branch.

**Licence: split, applied 2026-09-12.** `LICENSE` is now MIT and covers everything outside
`docs/`; the CC BY 4.0 text moved to `docs/LICENSE` and covers everything under it.
`NOTICE` states the split and governs, where the MIT text's "associated documentation
files" wording would otherwise overreach. Safe to do unilaterally — `git log --all` shows
a single author. Rationale: the code is a tool and MIT removes every obstacle to reusing
it; the documents are research output with standalone value (measured API behaviour,
recorded figures, the reasoning behind each decision) and CC BY is the licence built for
that. `pyproject.toml` gained `license = "MIT"`, and the suite was re-run afterwards to
confirm the build still installs.

**Stale `chunk` table: keep it.** 73 rows, `vector(384)` embedding, Spanish `tsvector`,
left by an abandoned RAG prototype over legal texts — and the reason the container runs
`pgvector/pgvector:pg16` rather than plain Postgres. It exists **only in the dev
container**: no migration creates it and tests build fresh databases without it, so the
repository is already clean and the confusion it can cause is bounded. Dropping is
irreversible and buys nothing, and phase 2 plans hybrid search and may want to see what
the earlier attempt did. Revisit then. If it is ever dropped, dump it to a file first.

---

## 9. Verification findings

Two auditors ran against the built code and all 27 spec files. **Every finding below
was re-verified against source before being recorded here**; two of the auditor's
framings were wrong and are corrected inline.

### Code does not meet spec

**D1 — Truncated batches are accepted, and silently tombstone the remainder. FIXED
2026-09-12** in `f8ae460` (guard) and `b6eeed7` (float note) — see §9c.
*Was the highest-damage finding.* The invariant "a suspiciously empty result is an error, not data"
is implemented as `len == 0` only — [`fuentes/bdns.py:63`](src/boe_agent/fuentes/bdns.py)
and [`db/taxonomias.py:73`](src/boe_agent/db/taxonomias.py). A response carrying 3 of
21 `finalidades` passes both guards; `cargar` then tombstones the missing 18 and
reports success. The next run reinserts them as new versions, **fabricating correction
events in a store whose entire purpose is to record real ones.** Expected cardinalities
are known — they are asserted in tests — but never enforced at runtime.

**D1's agreed fix (decided 2026-09-12):** reject a batch holding fewer rows than **80%
of the rows currently live** for that dimension — `len(registros) < 0.8 * len(actuales)`.
One constant for all eight tables, no per-table floors, no override. `cargar` already
holds `actuales`, so the guard is free. Full reasoning and the per-table floors are in
[the BDD design doc](docs/superpowers/specs/2026-09-12-bdd-gherkin-design.md).

**D2 — The only CI gate is built to fail. FIXED 2026-09-12** — see §9c.
[`tests/test_filtros_diferenciales.py:40`](tests/test_filtros_diferenciales.py) runs
year-scoped filtered counts at `timeout=60.0`. The project's own measurements say that
cannot work: `04-sync.md:63` and `08-measurements.md:133` both record `finalidad=15`
over full-year 2025 **failing five attempts at a 300-second timeout**, and `04-sync.md:63`
concludes "**Day-scoped only.**" This is the one test that can detect a filter which has
silently stopped filtering — the project's second invariant. A flaky gate gets muted,
and then nothing detects it. Fix: scope the differential test to a day.

**D3 — `regiones` hierarchy has no runtime check. FIXED 2026-09-12** (spec and code) — see §9c.
`storage/04-taxonomias.md` used to claim "the hierarchy is checked in the loader instead".
It is not — `cargar` writes `id_padre` and never reads it. The check exists only at
`tests/test_taxonomias.py:256-257`, which is exactly what `0002_taxonomias.sql:113-114`
says. **So the SQL comment is right and the spec is wrong.** *(The auditor reported the
check as absent; it exists, but only as a test assertion over fixture data, which does
not protect production.)* Tombstoning a parent while its children survive orphans a live
subtree with no error.

**D4 — `vpd=GE` was never differential-tested. RESOLVED 2026-09-12 by measurement.**
It is **neither** silently-ignored **nor** a filter: `vpd=GE` and `vpd=` return
byte-identical bytes (so the value selects nothing), `vpd=ZZZ` returns HTTP 204, and
omitting it returns HTTP 400 on `finalidades` and `beneficiarios` while succeeding on
`instrumentos`. It is a **required gate whose value does not filter**. Consequence:
`06-validation.md` was right to demand the real request be recorded, but wrong about why
— a URL without `vpd` is unreplayable (400), not pointed at a different vertical. Both
specs amended.

**Lower ranked:** no current-state view (decision 4 unimplemented); no L0 for taxonomies,
so no replay path, and `regiones` correction detection covers only four fields;
the `advertencia` assertion is opt-in and defaults off; record shape is unvalidated, so
a source field rename raises `KeyError` — outside the `ErrorIngesta` hierarchy.

### 9c. Code defects fixed 2026-09-12

**D1 — fixed, reviewed, verified.** `UMBRAL_MERMA = 0.8` and `_verificar_lote_no_menguado`
in `db/taxonomias.py`, called immediately after `actuales` is read and before the write
loop, so it raises with nothing written. New `LoteMenguado(ErrorIngesta)` beside
`LoteVacio`. Five tests written first, the important one asserting the **entire row set is
unchanged** after a rejected batch — the defect was silent data loss, so proving the
non-write matters more than proving the raise. Suite 77 → **82 passed, 1 deselected**.

Task review returned **no finding above Minor**. The one Minor — the threshold is a float
comparison and `0.8` is not exactly 4/5 in binary — was checked against every multiple of
5 up to 200,000 and never misrounds; the integer form `5*a < 4*b` would be exact by
construction but fixes nothing. Adjudicated closed, with the reasoning recorded in the
code so nobody repeats the analysis.

**Migration `0003` applied to the dev database.** CHECK constraints went 2 → 10. All eight
taxonomies reported `sin_cambios` with zero writes, so the zero-SQL-when-unchanged
invariant held under a real run.

**D2 — fixed and reviewed** (`b98cafb`, `78e1e59`). Every count rescoped to a single day;
the red suite went from a documented 300-second failure to **1.92s**. Fixture day
2025-07-15, chosen because `08-measurements.md` already treats it as settled, so it is not
exposed to late-arrival drift. A `vpd` regression test was added alongside.

The task review rated one item Minor; **I re-classified it Important and sent it back.**
Both window calls held `fechaDesde` fixed and varied only `fechaHasta`, so if `fechaDesde`
alone stopped filtering, `base` would mean "everything up to 15/07" and `dos_dias`
"everything up to 16/07" — still strictly greater, assertion still green, parameter
silently dead. `fechaDesde` is the workhorse of the whole day-sweep design that units 2-6
rest on, and this file is the only thing watching it. The mirror comparison
(`DIA_ANTERIOR..DIA`, varying `fechaDesde`) now pins both ends independently. Arithmetic
checks: 15,151 + 26,143 = 41,294, exactly the two-day window.

**D3 — fixed and verified** (`010fe3e`). `_verificar_jerarquia` runs the orphan query
against the *resulting* state — not the incoming batch, so it also catches a bug in the
flattener or in tombstoning — inside `cargar`'s transaction, after the tombstoning UPDATE
and before commit, raising `JerarquiaRota` and rolling everything back. Gated on
`"id_padre" in registros[0]`, so the seven flat dimensions never run the query. Live data
verified at 0 orphans before and after.

The brief flagged a trap that would have produced a false pass: an orphan fixture must sit
**above** the 80% shrinkage threshold, or `LoteMenguado` fires first and the test goes
green having never reached the hierarchy check. The fixture is 5 of 6 rows (83.3%) and the
test asserts that explicitly.

**A fourth HTTP failure mode found and documented: 204 with an empty body.** `?vpd=ZZZ`
returns `204 No Content`, `application/json`, zero bytes. 204 is a *success* status, so
`raise_for_status()` never fires and the body is empty rather than malformed — invariant 4
arriving in a success costume. `http.py` handles it safely today only as a side effect
(`json.loads("")` raises, becoming `RespuestaInvalida`) and misreports the cause as
invalid UTF-8 JSON. **Fixed** (`88f49db`, `b1825de`). A new rung 5 in `_get_json_una_vez` raises
`RespuestaInvalida` naming the status code, keying on `contenido.strip()` so a
whitespace-only body is caught too. Retry behaviour deliberately unchanged and now
documented as a decision: the module already treats a truncated envelope as transient, and
an empty body is the limiting case of truncation.

Its placement is load-bearing and was unprotected. The rung sits *below* the 404 rung, so
an empty-bodied 404 stays `AusenciaEsperada`. Had it been moved up — which the project's
own "shape before status" rule would seem to invite — every BOE Sunday would have become a
retryable `RespuestaInvalida`, retried three times against a government API before failing
with the wrong diagnosis. The existing 404 test used a *non-empty* body, so nothing pinned
this. A regression test now does, demonstrated red-green by temporarily moving the rung.

**Suite: 77 → 91 passed, 2 deselected.** All four audit code defects (D1-D4) are closed.

---

### Spec is wrong, code is right

**S1 — "zero published within 20 days" is false. FIXED 2026-09-12.** Live data refutes it: **799 records with `fechaConcesion`
2026-09-08 were queryable on 2026-09-11** — a three-day lag — and 527 records dated
2026-09-03 likewise. The wider conclusion (publication lag is material and must be
measured) survives, but **unit 3 must not reuse this figure.**

**S2 — root composition is misstated. FIXED 2026-09-12.** There are 30 `regiones` roots: **28 countries**
(ES…UK) plus two catch-alls, `XXX - Regiones o países no europeos, no contemplados en
NUTS` and `XXXX - TODO EL MUNDO`. Not "29 country-level roots".

**S3 — retracted "NUTS tree" phrasing survives. FIXED 2026-09-12.** in `08-measurements.md` and in the
frozen comment of `0002_taxonomias.sql`, having been corrected elsewhere.

**S4 — the L0 contradiction. FIXED 2026-09-12** (known): `07-layers.md` calls L0 "Exact response bytes …
Organisations only … Unparsed" while `05-scope-rules.md` applies the individual filter
"before L0". Resolved by decision 1 in §7; `07-layers.md` must be amended to match.

### Spec internal contradictions

A second audit read all 27 spec files. Findings I verified myself are marked
**[verified]**; the rest are the auditor's, recorded unverified and needing a check
before anyone acts on them.

**C1 — The BOE design persists natural persons, against the standing constraint.** **[verified]**
`storage/00-decisions.md:16` states, in the very example justifying multi-lot handling:
"Two awardees are **autónomos** with masked NIFs." `05-scope-rules.md` rules for BOE:
"**All awardees kept.**" An autónomo is a self-employed natural person, so the BOE path
as specified writes natural persons to disk.
**RESOLVED 2026-09-12** — by replacing the reasoning, not the rule. The old justification
(BOE awardees are economic operators, BDNS individuals are welfare recipients) was
unusable: applying it meant deciding whether each masked awardee was a sole trader or a
company, and the mask hides the NIF prefix letter that would say. `Supeim, S.L.` and an
autónomo look identical. No rule may depend on a distinction that cannot be made.

The principle now in `05-scope-rules.md` needs no such judgement: **mirror the source's
own disclosure decision.** BDNS masks the beneficiary's name, so the source has decided
that person is not to be identified — drop the record, never re-identify. BOE publishes
the awardee's name in full under a statutory transparency duty — keep it; a masked NIF
means no usable key, not a signal to withhold.

Consequence, stated rather than hidden: some BOE awardees are natural persons, retained
because the state publishes them by law and their contracts are public spending. A
bounded exception to "no individuals anywhere", which remains absolute for BDNS. Guard:
store the name exactly as published — no enrichment, no inference, no cross-source
linking of a natural person, NIF-only keys.

**C2 — The BDNS "verified safe" proof runs one way only.** **[verified by reasoning]**
The evidence shows *masked ⇒ individual* (zero of 2,622 masked records had an
organisation-like name). The constraint needs the converse — *unmasked ⇒ not an
individual* — which nothing tests. The sample is six days averaging roughly a tenth of a
median day.

**C3 — Unit 2's own done-when criteria cannot fail.** **[verified]**
"a known day's `totalElements` matches rows fetched" is satisfied whether or not the
individual filter runs, since it compares the envelope against the *fetch*, not the store.
"discard count recorded" is satisfied by recording 0. A completely no-op filter passes
both. **The next session must strengthen these before implementing** — see §10.

**C4 — the Nov+Dec 2025 figure was wrong by 2.1M. FIXED 2026-09-12.** **[verified by measurement]**
It claims "Nov+Dec 2025 together 7.15M". Measured live 2026-09-12: Nov 3,203,308 +
Dec 6,077,416 = **9,280,724**. (The auditor's hypothesis that 7.15M is the `finalidad=15`
subtotal is plausible but unverified.) The neighbouring claim "2025-12-01 alone carries
2,147,632 awards" measured **exactly correct**. Note both figures count records that
the no-individuals rule discards — the store would hold roughly 134k for 2025-12-01.

**C5 — the L0 contradiction is wider than §9/S4 records.** Two further specs side with
`07-layers`: `02-api-bdns` orders "store raw bytes before decoding", and `07`'s 1–2 GB
L0 sizing is computed over all 19.7M records, not the filtered subset. A third
requirement collides outright: `06-validation`'s "a `source_url` that cannot be replayed
is worse than no column at all" fails *by design* once L0 is filtered — replaying the
2026-09-03 URL returns 527 records where the store holds 275 (re-measured 2026-09-12:
600 against 291 — see §5). **Consequence for the
design in §7: L0 must be documented as an explicit redaction layer with a stated
replay-divergence rule, not as a raw layer.**

**Unverified, from the auditor — check before acting:**
- `grandesbeneficiarios` reconciliation may be unsatisfiable: `ejercicio` is silently
  ignored (all-time 148,763) against a 2025-only, organisations-only ledger. It is
  simultaneously an invariant, the unit-6 gate, and a published metric.
- BOE awardee statistics may be the discredited parser's output (82.4% + 6.2% = 88.6%
  = exactly 156/176, the template-A share); ministry counts sum to 427, not 176 or 456.
- `dominio_politica`, decision 12's "common axis", may exist only on BOE (keyed on
  `nif_organo`, which BDNS lacks) while `04-metricas` claims both.
- Award-route classification may target storage that does not exist — no `convocatoria`
  table, no `descripcion` column (19 live keys confirmed).
- ~34% of BOE (licitación) may have no parsing spec, with units 8–9 passing while it is
  silently dropped; corrección (~2%) unhandled.
- Deserted-lot metric may be unbuildable from the ingestion spec (needs 22 lots, spec
  yields 13); `02-importes` 0.7% divergence vs GARANTÍA at 0.126%; BOE volume implies
  250 publication days against the spec's own 313; an unnumbered "flagged for review"
  amendment overrides ingestion decision 3.

### Scope creep
Small and defensible: migration `0003`'s eight CHECK constraints (no spec or plan asks
for them, and they are inert in the live database regardless), and BOE-Sunday 404
semantics living inside the HTTP client that `AGENTS.md` says must not know about BOE.

### Environment

- **Migration `0003_coherencia_temporal.sql` is not applied to the live database.**
  `migracion` holds only `0001` and `0002`, both applied 2026-09-11 17:27 UTC — before
  `0003` was written. Its 8 `CHECK (valid_to IS NULL OR valid_to >= valid_from)`
  constraints are absent from the running container. Tests pass because they build a
  fresh database from all three files. Fix: `uv run python -m boe_agent.db.taxonomias`
  against the dev DSN — it applies pending migrations first.
- **No standalone migration entry point.** `migraciones.py` has no `__main__` block, so
  applying a migration requires running the taxonomy loader, which also performs network
  fetches. These are separate concerns, and the coupling is why `0003` sat unapplied.

---

## 10b. BDD with Gherkin — approved 2026-09-12

The owner approved adopting BDD to validate the specs. Design:
[`docs/superpowers/specs/2026-09-12-bdd-gherkin-design.md`](docs/superpowers/specs/2026-09-12-bdd-gherkin-design.md).

In short: `pytest-bdd`; untagged scenarios prove code conformance offline, `@red`
scenarios probe whether the specs' factual claims still hold live; the existing
pytest tests stay (77 when this was written, 165 now); English keywords with Spanish domain nouns. Absolute figures are
reported as drift, never asserted — BDNS data legitimately changes.

**First cut is the four invariants only**, in a session of its own. Known defects get
scenarios tagged `@defecto-conocido` bound to `xfail(strict=True)`, so the suite stays
green while a defect stands and goes red the moment it is fixed, forcing the marker out.

**Coordination:** the BDD session writes scenarios; it does not fix D1 or D2. The unit 2
session owns those fixes. The two must not both edit `fuentes/bdns.py` or
`db/taxonomias.py`.

---

### 9b. Spec corrections applied 2026-09-12 (commit `84c3fc4`)

Fourteen edits across ten spec files, made in this session rather than deferred, because
the verified measurements were already in hand. Findings S1–S4, C4 and D3's *spec* half
are closed. **No code defect was touched** — D1, D2, D4 and D3's runtime gap all stand.

The lag claim turned out worse than first recorded. `08-measurements.md` refuted itself:
the headline said "zero published within 20 days" while its own truncation table three
lines below recorded median lags of 3 and 1 day for 2026-08 and 2026-09. Measuring
`fechaAlta` − `fechaConcesion` directly on 2026-09-12 reproduced that table exactly
(2026-09-03: min 0, median 1, max 8) and also found **max 416 days** on 2025-07-15,
exceeding the stated maximum of 221. A minimum of 21 days is in any case incompatible
with the file's own bucket labelled "8-30 d".

It mattered beyond one file. The figures had propagated into `postproceso/01-derivadas.md`
and `04-metricas.md` as an **LGS statutory compliance metric**, and into
`postproceso/IMPLEMENTATION-ORDER.md` as the acceptance criterion "reproduces min 21 /
max 221" — which could never have passed. Publishing a compliance figure on an
unreproducible population is precisely the failure this project exists to prevent.

The block is withdrawn in place with the reasoning kept beside it, rather than deleted.
What survives: lag is long and widely spread for untruncated award months (median ~112
days), so a forward watermark on award date still misses a great deal.

`ingestion/IMPLEMENTATION-ORDER.md` unit 2 now carries the six falsifiable done-criteria
from §10 in place of the three that could not fail.

---

### 9d. Whole-branch review, and two Criticals it caught

After the four defect fixes landed, an adversarial whole-set review ran on the strongest
model, briefed to hunt **interactions** between the fixes rather than re-check each one.
It earned its keep: four per-task reviews had passed the code, and this one found two
Criticals. Both were defects *in the guards added this session* — guards that could be
satisfied while the property they protect was violated, which is this project's signature
failure mode, reproduced by the very work meant to end it.

**C-1 — the shrinkage guard measured arrivals, not survivors.** It compared
`len(registros)` against `len(actuales)` without asking whether the incoming ids were the
*same* ids. A batch of 21 records with ids 101-121, against a table holding 1-21, passed:
21 inserted as `nuevos`, all 21 previously-live rows tombstoned, committed, returning
`{nuevos: 21, tombstones: 21}` — verbatim the healthy-looking counter dict over a wiped
dimension that D1 existed to prevent. Fixed in `0f62088`: the guard now measures
`len(ids_entrantes & set(actuales))`, and the message distinguishes "too few rows" from
"enough rows, wrong ids", because an operator seeing a rejection beside "21 registros
frente a 21 vigentes" would otherwise be baffled.

**C-2 — the hierarchy gate switched itself off in the case that breaks the hierarchy.**
`if "id_padre" in registros[0]` worked only because `aplanar_regiones` happens to emit
null keys. A flattener that stopped emitting nulls would leave `registros[0]` — always a
root — without the key, turning the check off silently while children with dangling
parents walked through. Fixed in `0f62088`, then improved in `7892b87`.

**The implementer corrected me twice, and was right both times.**

First, my "worst case" was overstated: I claimed total disappearance of `id_padre` would
silently flatten the hierarchy. It would not — `nivel` is `NOT NULL`, so that shape change
dies on the constraint. The variant that actually bites is narrower and likelier, and that
is what the test now demonstrates. An exaggerated argument makes a reader distrust the
accurate ones around it.

Second, and more seriously, my prescribed fix for C-2 left a smaller version of the same
hole. I asked for `information_schema.columns`; filtered on `current_schema()`, it can
disagree with where `sql.Identifier(tabla)` actually writes, since the write path resolves
by `search_path`. The implementer **demonstrated the divergence empirically** in a
rolled-back transaction: a hierarchical table in a `search_path` schema outside
`current_schema()` gave `information_schema → False`, `to_regclass → True`, writes
resolving fine. `7892b87` uses `to_regclass` on the already-quoted identifier, so the gate
resolves the identical relation the writes do and cannot diverge by construction. An
unresolvable table now raises rather than answering "no hierarchy".

**The check was also widened past orphans.** It now verifies `nivel` consistency — roots
at 0, children at parent + 1 — which subsumes cycles (a cycle cannot have strictly
increasing `nivel`) and makes `nivel` load-bearing rather than decorative. Verified
against live data before mandating it: 0 roots wrong, 0 children wrong, distribution
0→30, 1→45, 2→19, 3→59. The spec now states exactly what is checked instead of claiming
"the hierarchy".

### Findings deliberately not acted on

**Blast radius in `cargar_todas`.** `regiones` is 4th of 8, so a `JerarquiaRota` aborts
the four dimensions after it. Rated Important by the review. Not fixed: the loader already
commits per table, so earlier dimensions survive, and failing loudly on a hierarchy
violation is the correct instinct. Continuing past a failure and reporting at the end
would be a genuine improvement and is worth doing — it is simply not a correctness bug,
and it was not worth churning the file for while other fixes were in flight.

**Retrying a deterministic 204.** The review argued, better than my original reasoning
did, that 204 is the server *explicitly asserting* emptiness — unlike a truncated 200, it
is the one case where "empty is the limiting case of truncation" does not hold — and that
retrying against a rate-based WAF can convert a clean diagnosis into `BloqueoWAF`, the
wrong-diagnosis failure the 404 ordering was pinned to prevent. Accepted as a better
argument; still not implemented. Making one `RespuestaInvalida` non-retryable needs a
sibling exception outside `_REINTENTABLES`, which breaks every caller that catches
`RespuestaInvalida` today, including the `vpd` red test. That is a design change, not a
one-line condition, and it earns its own task.

**Suite: 77 → 99 passed, 2 deselected.** Red suite 2 passed against the live API.

---

## 10. Brief for the next session

**Task: implement unit 2 — "Fetch + L0 for a single BDNS day".**

Read §7 for the five design decisions already taken, and settle the one open question
(re-run semantics) before writing code. Follow the repo's TDD and subagent-review
workflow; commit locally, **push nothing**.

### Replace unit 2's done-criteria

*(Written 2026-09-12 before the fixture was captured. **The three absolute figures below
are the 2026-09-11 measurement and were superseded the next day** — the day grew from 527
to 600 records; see §5 and §11. The criteria as built read 600 / 291 / 309 and pages of
200/200/200. Kept here as written because the structure of each criterion is what
mattered, and because a set of criteria going stale in 24 hours is itself the finding.)*

The criteria in `IMPLEMENTATION-ORDER.md` cannot fail (finding C3). Use these instead —
each one is falsifiable, and the fixture day is **2026-09-03**:

1. **Pagination is complete** — summed `content` lengths across all pages equal
   `totalElements` for the day. At `pageSize=200` that is 3 pages of 200/200/127.
2. **The filter actually filters** — for 2026-09-03 the store holds **275** records and
   **no stored record has `beneficiario` beginning `*`**. This is the assertion that
   proves the filter ran; the old criteria did not.
3. **The discard count is right, not merely present** — 252 for the day, recorded
   per page and summing correctly. A recorded 0 must fail the test.
4. **A WAF block is rejected** — an injected `<html` body raises rather than storing.
5. **Re-running is free** — a second run of the same day issues zero INSERTs
   (subject to the open re-run decision).
6. **The serialiser is deterministic** — same input, byte-identical output. The content
   hash is over *our* serialisation now, so this is load-bearing; it was not before.

### Already done — do not redo

All of these were completed on 2026-09-12 in this branch:

1. ~~Apply migration `0003` to the dev database.~~ Applied; CHECK constraints 2 → 10.
2. ~~Fix D1.~~ Fixed, reviewed, and then fixed again when the whole-branch review found the
   guard measured arrivals instead of survivors (§9d).
3. ~~Fix D2.~~ Fixed and reviewed; the red suite went from a documented 300-second failure
   to under two seconds. The `fechaDesde` blind spot was closed in a fix round.
4. ~~Amend the specs the audit falsified.~~ 14 edits across 10 files in `84c3fc4`, plus the
   `vpd` and 204 corrections in `32e4bce` and `c499486`.
5. ~~Fix D3 and D4.~~ D3 now checks orphans and `nivel` consistency at runtime; D4 was
   resolved by measurement — `vpd` is a gate, not a filter.

**All four audit code defects are closed.** Suite 77 → 99 passed, 2 deselected; red suite
2 passed. Two findings were deliberately left open with reasons recorded in §9d: the
`cargar_todas` blast radius, and retrying a deterministic 204.

### Then

Squash-merge `construccion/fase-1` into `main` — already decided, not yet done.

### Raise with the owner, do not decide alone

Nothing. C1 (autónomos), the licence and the `chunk` table were all decided 2026-09-12 —
see §8 and §9. Do not re-open them; implement what they say.

---

## 11. Unit 2 — "Fetch + L0 for a single BDNS day". Built 2026-09-12

**The first code that puts spending data on disk.** One BDNS day is fetched,
paged to completion, filtered at the ingest boundary, and stored per page in L0,
content-hashed and append-only.

| Module | Responsibility |
|---|---|
| [`src/boe_agent/fuentes/bdns.py`](src/boe_agent/fuentes/bdns.py) | `recorrer_dia`, `es_persona_fisica`, `filtrar_personas_fisicas` — paging and the scope rule |
| [`src/boe_agent/db/l0.py`](src/boe_agent/db/l0.py) | `serializar_canonico`, `guardar_pagina`, `ingerir_dia`, `cobertura` — the append-only page store |
| `migraciones/0004_l0_paginas.sql`, `0005_l0_page_size.sql` | the `l0_paginas` table, and `page_size` / `total_elements` in its grain |

Run it: `uv run python -m boe_agent.db.l0 2026-09-03` (applies pending
migrations first, like the taxonomy loader).

**Suite 99 → 160 passed, 2 deselected.** Verified live against the dev database
on 2026-09-12: 600 received, 291 stored, 309 discarded, Postgres' own
`sha256(contenido)` equal to the stored `content_hash`, zero masked
beneficiaries on disk, and a second run reporting `sin_cambios` with no write.

### The three open questions from §7, as implemented

1. **Re-run semantics: skip unchanged pages by content hash.** If the latest
   observation of that page hashes the same, the SELECT is rolled back and
   nothing is written — `fetched_at` is part of the grain, so a redundant INSERT
   would violate no constraint and would silently triple the store on a
   re-backfill.
2. **The discard count lives on the page row**, `registros_descartados`; no
   second table. Day coverage is **`l0.cobertura(conn, ventana=...)`**, never a
   bare `sum(registros), sum(registros_descartados)` over the window — that
   query double-counts a page with several observations and mixes two page
   sizes, and it either returns a wrong number or none at all. `cobertura`
   reconciles against the recorded `total_elements` and raises rather than
   publish a figure it cannot stand behind.
3. **The loader owns the transaction, one commit per page.** A failure mid-day
   leaves a partial day that re-running completes. The test asserts exactly that
   and asserts the blocked page is *not* stored.

### Guards added, and what each one would let through if removed

Every one was verified by disabling it and watching its test go red.

- **`PaginacionIncompleta`, repeated-page arm.** The sum-equals-`totalElements`
  criterion is satisfiable while two thirds of the day are missing: BDNS drops
  unrecognised parameters silently, so a `page` that stopped being recognised
  would return page 0 three times and the lengths would still sum to 600. The
  check is that no page begins with the same record `id` as an earlier one.
- **`FiltroDeFechaIgnorado`.** The same failure mode aimed at
  `fechaDesde`/`fechaHasta` would store the whole historical table under one
  day's `ventana` label with a valid envelope and status 200. Every record
  carries its own `fechaConcesion`; it must equal the day requested.
- **`BeneficiarioAusente`.** `get("beneficiario", "")` would mean that a renamed
  field makes *no* record look like an individual — the whole day written to
  disk with a discard count of 0, which is precisely the "recorded 0" that
  criterion 3 exists to reject. Fails closed instead.
- **`PersonaFisicaEnL0`.** Last line at the persistence boundary, checked over
  the serialised text rather than the input list, because the property is "this
  does not reach disk". It caught a real error immediately: a round-trip test of
  mine sliced the first 50 fixture records without filtering. The test was
  wrong, not the guard.
- **`ContenidoAlterado`.** The one that surprised me. Switching `contenido` to
  `jsonb` breaks **nothing** at write time — the INSERT succeeds, `content_hash`
  is stored, and criterion 5 stays green, because the unchanged-check compares
  against the stored *hash*, never against the stored *text*. The damage would
  surface in unit 4, replaying L0 against a hash that no longer describes it.
  So the row is re-read inside the same transaction and its hash recomputed,
  the same shape as `taxonomias._verificar_jerarquia` checking resulting state.

### Two design notes worth not re-deriving

- **`recorrer_dia` takes a callback, not a generator.** The completeness checks
  can only run at the end of the traversal, and in a generator they run only if
  the consumer exhausts it — a `break` would switch them off silently. Same
  reason, same shape as `cargar_todas(al_completar=)`.
- **A page with zero survivors is stored**, with its discard count. On
  2025-12-01 (~94% individuals) whole pages will be empty after filtering, and
  dropping them would lose the very figure that lets coverage be stated. This
  does not contradict "a suspiciously empty result is an error": there the
  emptiness arrives from the source, here we produce it and it comes with its
  explanation.

### Known limits, stated rather than discovered later

- ~~**`registros_descartados` is not part of the content hash.**~~ **Was a
  correctness defect, fixed in fix round 1 (`dd0dc40`)** — see below.
- **`PersonaFisicaEnL0` shares its predicate with the filter it checks.** It
  catches a filter that did not run, not a wrong definition of "individual".
  The definition is pinned by its own tests.
- **The whole-day duplicate check is per-page, not per-record.** Two pages that
  start with different records but overlap in the middle would pass. A set of
  every id in a day would cost ~130 MB on a mega-day; unit 4's per-record
  versioning is where that belongs.
- **Replaying a row's `source_url` returns more records than the row holds**
  (600 against 291). Declared consequence of L0 being a redaction layer —
  finding C5 in §9 anticipated exactly this.

### Fix round 1 (2026-09-12) — a stale coverage figure

**The defect.** `guardar_pagina` read only `content_hash` from the last
observation and returned `sin_cambios` when it matched. `content_hash` covers the
survivors' canonical text and nothing else, so `registros_descartados` sat outside
the comparison that decides whether anything is written. A page whose
organisations do not move but which gains newly-arrived individuals was recorded
as unchanged, and the coverage figure on disk stayed stale.

The signature failure again, in a new place: the hash comparison is satisfied
while the property it protects — *this page's recorded coverage is current* — is
violated. And the corrupted number is a published one. `05-scope-rules.md` wants
per-day discard counts exactly so a headline can state its own coverage; a stale
`registros_descartados` makes that sentence false while every guard reports
health. Reachable and measured: of the 73 records that appeared on 2026-09-03
between the two observations, **57 were individuals**.

**The fix.** `content_hash` is untouched — it must stay the sha256 of `contenido`,
which is what `_verificar_ida_y_vuelta` asserts, what
`l0_paginas_hash_es_sha256_hex` constrains, and what unit 4's replay depends on.
What widened is the *comparison*: both the hash and the discard count are read,
and only when both match is nothing written.

**New state `recontada`,** rather than reusing `modificada`. They are different
facts — "the source corrected this page's content" and "the same survivors with a
different discard count" — and an operator reading `{'modificadas': 3}` would
conclude there had been three corrections to grant data when there were none.
When both change, `modificada` wins: it is the stronger claim.

**`cobertura()` came with it.** Once a page can legitimately hold several
observations, the obvious coverage query is wrong: summing the whole table
double-counts. Measured by disabling the `DISTINCT ON`: **582 organisations and
619 individuals for a day that holds 291 and 310**. Fixing the write path and
leaving the read path silently wrong would have been the seam defect this project
keeps producing, so `cobertura(conn, ventana=...)` sums the latest observation per
page and is what any published coverage figure should call. **That first version of
`cobertura` was itself defective — see fix round 2.**

### Fix round 2 (2026-09-12) — `cobertura` was the fifth instance

The adversarial whole-diff review passed spec compliance (it mutation-tested all
six criteria and confirmed the fixture is GDPR-clean by direct inspection), then
found a Critical **inside the function added in fix round 1 to prevent exactly
this class of error**. Worth sitting with: the fix for a wrong published number
shipped a new way to produce a wrong published number.

`DISTINCT ON (pagina)` took the latest observation of *every page ever seen for
the window*, with no notion of which pages belong to the current traversal.
Reproduced against a real Postgres before anything was changed:

| scenario | `cobertura` returned | the truth |
|---|---|---|
| day shrinks 600 → 380, same `pageSize` | 281 / 299 / 580 | 210 / 170 / 380 |
| same day re-ingested at `pageSize` 10000 after 200 | 477 / 523 / 1000 | 291 / 309 / 600 |

Neither raised. The second also returned page 0 as `modificada` for a correction
that never happened.

**The root cause was the data model, not the query.** `pagina` identifies nothing
on its own — page 3 at `pageSize=200` and page 3 at `pageSize=10000` are different
slices of the source — and the table stored neither `page_size` nor
`total_elements`, so no guard *could* have caught it.

`0005_l0_page_size.sql` adds both columns and puts `page_size` in the grain. It is
`0005` and not an edit to `0004` because **`0004` is applied** to the dev database
(`migracion` records it at 2026-09-12 06:35:57 — the bookkeeping table is
`migracion`, which is why a check for `migraciones_aplicadas` came back empty).
The backfill is exact rather than estimated: `page_size` is recovered from
`source_url`, which carries the literal parameter, and `total_elements` is derived
only for single-page windows, where it equals `registros + registros_descartados`
by definition. Where neither applies, `SET NOT NULL` aborts the migration — a
migration that cannot interpret existing data must stop, not fill in a plausible
number.

**`cobertura` now reconciles or refuses.** It takes the most recent `page_size`
for the window, the latest observation of each of that slice's pages, and compares
the sum against the recorded `total_elements`. Disagreement raises
`CoberturaIrreconciliable`; no number is returned. A window whose pages do not
reconcile is precisely a window whose coverage cannot be stated, and the governing
property of this project is that every published figure can state its own
coverage. Re-paging a shrunken day is unit 3's.

Three more from the same review: `_verificar_ida_y_vuelta` now also checks
`registros` against the real length of `contenido` (a row could claim 291 while
holding 290, and that column is what the published coverage sums); `cobertura` no
longer calls `conn.rollback()`, which would silently have discarded a caller's
pending work; and the fixture's 309 synthetic masks now use four shapes with
varied digits and amounts spread from €49.84 to €11,599.84, so the end-to-end
totals can no longer be satisfied by a filter keying on the old shared literal or
on a small amount.

### Fix round 3 (2026-09-12) — invariant 4 at window grain

The whole-branch review, briefed to hunt interactions between this unit and the
BDD scenarios written in parallel, found the seventh instance of the signature
defect — and it is the **inverse** of round 2's.

`recorrer_dia` accepted `totalElements: 0` as a complete traversal. `recibidos >=
total` fires on `0 >= 0` and breaks *before* the empty-page guard can run, so
that guard was unreachable for the only page that exists; the final check was
then `0 != 0`. `ingerir_dia` returned an all-zeros counter dict, wrote nothing,
and raised nothing. Invariant 4 — *a suspiciously empty result is an error, not
data* — violated at window grain.

**The interaction is what made it bad, and it indicts reasoning of mine.** §11
above carves an exception out of invariant 4 for the row grain: `registros = 0`
is legitimate on an L0 page, because the emptiness is *ours* (the filter dropped
everything) and arrives explained by `registros_descartados`. That distinction is
sound and the review confirmed the row-grain case works. But the other half of
it — empty because *the source* failed — was the case nothing checked, and the
traversal is the only place it could be checked. Having drawn the distinction, I
implemented one side of it.

It reached the read path too. `cobertura` reports an unknown window as *"no se ha
ingerido, que no es lo mismo que no tener registros"* — which was false for such
a day: it **was** ingested and the traversal declared success. The write path had
made the distinction the read path exists to draw impossible to draw.

`VentanaVacia(ErrorIngesta)` now rejects a declared total of zero, **before** the
`recibidos >= total` break — placement is load-bearing, and a guard put after it
would never run while its test passed. A BDNS day with genuinely zero awards may
exist; the settled stance is that refusing loudly beats accepting a suspicious
emptiness silently, and an operator confirms it in a minute.

Round 2's lesson was that a read path can be wrong while the write path is fine.
This is the same seam from the other side: **the read-path guard was correct and
the write path made the truth unreachable.** Neither is safe to check alone.

Two more from the same review: `l0_paginas`' CHECK constraints escaped the
`ErrorIngesta` hierarchy (a page bigger than its `pageSize` surfaced as a raw
`psycopg.errors.CheckViolation`), now wrapped as `PaginaIncoherente` — only
`CheckViolation`, since a unique or NOT NULL violation really would be a bug in
this code rather than an expected source failure. And the window-grain case now
has the Gherkin scenario it should have had, in
`vacio-sospechoso-es-error.feature`; `@db` moved from feature level to the
scenarios that need it, so a scenario needing no database no longer drags a
Postgres container behind it. Mutation-checked: reverting the fix turns it red,
and the failure output prints the all-zeros summary itself.

### Fix round 4 (2026-09-12) — which failures are *expected*

Round 3 wrapped `l0_paginas`' CHECK violations into `PaginaIncoherente` so the
orchestrator could catch them. Right boundary, wrong granularity: those
constraints are not all the same kind of thing. A page that does not fit its
`page_size` describes something the **source** did; a `content_hash` that is not
a sha256 describes that **our own hashing** is broken.

Putting the second kind into `ErrorIngesta` contradicts that class's own
docstring, which says bugs must not reach the orchestrator's `except`. And the
orchestrator is unit 3, the next one: built on this, it would have treated a
broken hash function as an expected source anomaly, skipped the page and carried
on. Eighth instance of the shape — a guard satisfied while the property it
protects (bugs surface loudly) is violated — dormant rather than live.

`_CHECKS_DE_LA_FUENTE` is wrapped; `_CHECKS_DE_ESTE_CODIGO` propagates raw, and
so does any constraint nobody has classified — the safe direction.

**The classification is enforced against the database, not against goodwill.**
`test_toda_restriccion_check_de_la_tabla_esta_clasificada` asks `pg_constraint`
what CHECKs the table actually has and requires each one to appear in exactly one
list, so adding a constraint in a future migration without deciding turns the
suite red. Same device as `taxonomias._tabla_tiene_jerarquia`: ask the table
rather than keep a second copy of the truth. It paid for itself on its first run,
catching two constraints from `0005` that I had not classified — and they fall on
opposite sides.

### The acceptance gate, in Gherkin (2026-09-12)

The BDD first cut was scoped to the four cross-cutting invariants
(`tests/features/invariantes/`), correctly for its moment: it was written while
this unit was still landing. With the unit finished, three of its guards were
invariant-shaped and had no scenario watching them — and the fourth of that kind,
invariant 4 at window grain, is what fix round 3 above found hiding a Critical.

`tests/features/unidades/unidad-2-*.feature` closes the rest, 17 scenarios bound
in `tests/test_bdd_unidad_2.py`:

| feature | pins | needs |
|---|---|---|
| `el-dia-pedido-es-el-dia-recibido` | `FiltroDeFechaIgnorado` and the `page` twin of it (`PaginacionIncompleta` arm 4) | nothing; 1 scenario is `@red` |
| `cobertura-o-ninguna-cifra` | `CoberturaIrreconciliable`, all three of its situations plus the reconciling case | `@db` |
| `un-bug-no-es-una-anomalia-de-la-fuente` | `_CHECKS_DE_LA_FUENTE` / `_CHECKS_DE_ESTE_CODIGO` / neither | `@db` |
| `ninguna-persona-fisica-llega-a-disco` | `filtrar_personas_fisicas`, `BeneficiarioAusente`, `PersonaFisicaEnL0` | `@db` on 2 of 4 |

**Suite 187 → 203 passed, 8 deselected; `-m red` 7 → 8 passed.** No production
file was touched: the design doc's coordination rule says this work writes
scenarios and does not change code, and `git diff -- src migraciones` is empty.

Three things are worth not re-deriving:

- **The `@red` scenario re-measured the docstring.** `FiltroDeFechaIgnorado`
  records that `09/03/2026` — 2026-09-03 with day and month swapped — answers
  124,471 records without error. Live on 2026-09-12 it answers exactly 124,471
  against the correct format's 600. The scenario asserts only that the two
  counts differ and are non-negative integers; the figure is reported as drift.
  If BDNS ever starts rejecting that format, the scenario goes red, which is
  right: the trap the guard exists for would have changed.
- **The unclassified-CHECK scenario reaches a branch nothing else does.**
  Classifying by "is it in `_CHECKS_DE_ESTE_CODIGO`?" rather than "is it absent
  from `_CHECKS_DE_LA_FUENTE`?" leaves every other BDD scenario *and* all of
  `TestQueSeEnvuelveYQueNo` green while wrapping an unclassified constraint as a
  source anomaly — verified by running that mutation against all of them. The
  completeness test against `pg_constraint` is deliberately not duplicated:
  it answers "is anything unclassified?", these answer "what happens while
  something is".
- **A step that only Postgres could fail was rewritten to say what it pins.**
  "Nothing is written" after a CHECK violation is the database's guarantee, not
  this code's, and alone it could not fail. What this code owes is that the
  connection comes back usable — unit 3 catches the wrapped failure and carries
  on, and a connection in an aborted transaction would take the next page down
  with it. The step now says both, and removing `guardar_pagina`'s
  `conn.rollback()` turns all three of that feature's scenarios red.
- **Two scenarios exist to stop the others being vacuous.** A `cobertura` that
  refused every window, and a scope filter that discarded every record, would
  satisfy all the refusal scenarios. `A window ingested whole and coherent does
  state its coverage` and `Masked beneficiaries are discarded and counted` are
  what make the refusals mean something.

Every one of the 17 was observed failing under a mutation of the behaviour it
pins, per the rule the first cut established after shipping a step that counted
live rows instead of checking which ids were live.

### Next: unit 3 — count ledger and day sweep

Read §11 before starting. The one thing this unit measured that unit 3 depends
on: **a day's count moves after it is first observed**, by 13.9% in 24 hours in
the only case measured. A ledger that treats the first observation as settled
would report a false "zero changes".
