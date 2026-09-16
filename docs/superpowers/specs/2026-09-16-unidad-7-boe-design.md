# Unit 7 — BOE discovery and fetch. Design, 2026-09-16

One BOE publication day: summary -> 5A identifiers -> one XML per announcement ->
L0. Sundays are an expected absence. Nothing is parsed — that is unit 8.

This is the first BOE work the project has done. Everything built so far is BDNS,
and **three of BDNS's defining properties do not hold here**; the design is mostly
about naming them rather than inheriting them by accident.

Source contract: [`03-api-boe.md`](ingestion/03-api-boe.md). Build order:
[`IMPLEMENTATION-ORDER.md`](ingestion/IMPLEMENTATION-ORDER.md) §7.

---

## 1. The source, measured 2026-09-16

Five requests, paced at 1.0 s. `03-api-boe.md` was measured 2026-09-11 against a
2025-09-11 summary; this re-measures the shape the code will be written against,
because the repository's standing rule is that a figure without a cut-off date is
wrong.

| | 2025-03-12 (Wed) | 2025-06-11 (Wed) |
|---|---:|---:|
| HTTP | 200 | 200 |
| summary size | 284,248 B | 302,889 B |
| sections present | 1, 2A, 2B, 3, 5A, 5B | 1, 2A, 2B, 3, 5A, 5B, 5C |
| **5A announcements** | **46** | **58** |
| 5A departments | 15 | 14 |

Access path, confirmed: `data.sumario.diario[0].seccion[]`, `codigo == "5A"`,
then `departamento[] -> item[] -> identificador`. `diario` **is** a list (checked
explicitly — the obvious guess, that it was a bare object, is wrong).

The summary carries its own identifier: `diario[0].sumario_diario.identificador`
= `BOE-S-2025-61`. Each 5A item carries `identificador`, `titulo`, `url_html`,
`url_pdf`, `url_xml`.

Announcement fetch, `BOE-B-2025-8957`: HTTP 200, `application/xml; charset=utf-8`,
**9,250 B**, decodes as UTF-8, root `documento` with children
`metadatos` / `analisis` / `texto`.

Sunday 2025-03-09: **HTTP 404**, `application/xml`, 170 B, body
`<response><status><code>404</code><text>La información solicitada no existe`
— returned as XML **even under `Accept: application/json`**, exactly as
`03-api-boe.md` records.

### 1.1 The finding that shapes the unit: `item` is a list *or* a bare object

**`departamento[].item` is a JSON array when the department published several
announcements and a bare object when it published exactly one.** Measured:

| day | departments | `item` is a list | `item` is a bare object | lost by a list-assuming walk |
|---|---:|---:|---:|---:|
| 2025-03-12 | 15 | 8 | **7** | **7 of 46 = 15.2%** |
| 2025-06-11 | 14 | 8 | **6** | **6 of 58 = 10.3%** |

Population: the 5A section of those two days, every department, counted by
`isinstance`.

**Which walk fails, and how, is not what you would guess.** Iterating a bare
object yields its *keys* — strings — so the outcome depends entirely on what the
loop body does with them. Measured against 2025-03-12, whose true answer is 46:

| walk over `dep["item"]` | result |
|---|---|
| `it["identificador"]` | raises `TypeError: string indices must be integers` |
| `it.get("identificador")` | raises `AttributeError: 'str' object has no attribute 'get'` |
| `it["identificador"] if isinstance(it, dict)` | **39 ids — silent, 15.2% lost** |
| normalised list-or-object | 46 ids — correct |

**The naive walk crashes; the defensive one is the one that loses data.** The
`isinstance` guard — what a careful programmer adds to make the loop robust — is
exactly what converts a loud `TypeError` into a silent short count. A reviewer
reading that line sees defensiveness, not a defect.

This is the same signature as the defect `03-api-boe.md` already records: the
number-based parser that dropped 11.4% of announcements, including a €4.9M award
to CLECE SEGURIDAD S.A., **raising no error and logging nothing**. Same shape, one
layer earlier. It is called out here so the unit is built against it rather than
discovering it in unit 9.

### 1.2 BOE publishes a modification timestamp

The announcement root is `<documento fecha_actualizacion="20250312071556">`.

BDNS exposes **no** modification timestamp, and that absence is the stated reason
content hashing exists at all ([`07-layers.md`](ingestion/07-layers.md)
§Versioning). BOE is not the same case. Unit 7 still hashes — a timestamp is the
source's claim, a hash is our evidence, and the project does not replace evidence
with a claim — and it does **not** store `fecha_actualizacion` as a column,
because reading inside the document is parsing and parsing is unit 8. Recorded
here because it changes what unit 8/9 can do for change detection, and that is a
decision someone will otherwise take by not noticing.

---

## 2. What differs from BDNS, stated rather than inherited

### D7-1. BOE's L0 *is* the raw bytes

BDNS's L0 is a redaction layer: the natural-person filter runs at the boundary, so
what is stored is our re-serialisation of the survivors and the hash is over our
own bytes. The consequence is declared in `0004_l0_paginas.sql` — replaying a
row's `source_url` returns **more** records than the row holds, 600 against 291.

**No filter runs at BOE's boundary.** All BOE awardees are kept
([`05-scope-rules.md`](ingestion/05-scope-rules.md)): the state publishes the
awardee of a public contract by statutory obligation, and the deliberate, bounded
consequence — that some BOE awardees are sole traders, i.e. natural persons — is
already an owner-accepted exception.

So for BOE, `contenido` is the exact XML text received and `content_hash` is over
what BOE actually sent. **Replaying `source_url` returns exactly what is stored.**

This makes the sentence `AGENTS.md` and
[`arquitectura.md`](arquitectura.md) both carry — *"L0 is a redaction layer, not
raw bytes"* — **source-dependent**. It is true of `l0_paginas` and false of
`l0_documentos`, and both files plus
[`07-layers.md`](ingestion/07-layers.md) must say which they mean. Amending them
is in scope for this unit; leaving the sentence unqualified would make the
project's own architecture note wrong the moment the table exists.

### D7-2. Coverage is a set difference, not arithmetic

BDNS coverage balances `registros + descartados == totalElements` over pages.
BOE has no pages, no `pageSize` and no `totalElements`. The question is
*"the summary declared these N identifiers — which of them does the store hold?"*,
answered by set difference, and the answer names the missing identifiers rather
than returning a count.

**The summary is itself stored as an L0 document** (`endpoint = "sumario"`,
`documento_id = BOE-S-2025-61`), so coverage is computable **from L0 alone with no
network call** — the same property that earns the raw layer its keep for BDNS
([`07-layers.md`](ingestion/07-layers.md)).

### D7-3. There is nothing to discard, so there is no discard column

`registros_descartados` is structurally 0 for every BOE row. The column is
omitted rather than stored as a zero: a zero in an audit store reads as a
measurement, and this one would be a definition.

`registros` goes with it, for the mirror reason: one row is one document, so the
count would be 1 on every row of the table. A column with one possible value
states nothing and invites a sum that means nothing.

---

## 3. Components

| Piece | Responsibility | Layer rule it obeys |
|---|---|---|
| `red/http.py` — `Cliente.get_texto` | Source-agnostic text door: same retry ladder, same 1.0 s pacing, same `<html` shape-before-status check, 404 -> `AusenciaEsperada`. Returns text + effective URL. | `red/` must not learn about BDNS or BOE |
| `fuentes/boe.py` | The two URLs, the 5A walk (list-or-object normalised), and the judgement *"this day has no edition"*. | `fuentes/` must not do HTTP handling, retries or status branching |
| `db/documentos_integros.py` | Append-only document store. Sibling to `paginas_redactadas.py`; the name states the property, as that rename established — these documents are stored **whole**, those pages are stored **redacted**. | |
| `migraciones/0009_l0_documentos.sql` | New table. Keeps the `l0_` prefix: tables did not move in the module rename, and L0 stays the vocabulary of the *layer*. | |
| `comandos/recogida_boe.py` | `python -m boe_agent.comandos.recogida_boe 2025-03-12`. Opens the connection, applies migrations, prints coverage. | `comandos/` — nothing imports it |

### 3.1 Table `l0_documentos`

Grain `(fuente, endpoint, ventana, documento_id, fetched_at)` — one row per HTTP
request, so provenance stays 1:1 with it, as `l0_paginas` has it.

Columns: `fuente`, `endpoint`, `ventana`, `documento_id`, `fetched_at`,
`contenido` (`text`, **not** `xml` or `jsonb` — the stored bytes must be the bytes
that were hashed), `content_hash`, `source_url`, `parser_version`.

No `valid_from`/`valid_to`/`ingested_at`, for the reason `l0_paginas` gives: an L0
row is never superseded, so there is no validity interval to close. A document
whose content changes appends a row with a later `fetched_at`, and both are valid
observations of two instants.

No `page_size`, no `total_elements`, no `registros_descartados` (D7-2, D7-3).

### 3.2 Sunday, and the guard on the guard

`red/http.py` already raises `AusenciaEsperada` on any 404 and already excludes it
from the retry tuple — *"a Sunday does not improve on the second ask"*. That
carries no BOE knowledge and needs no change.

The BOE-specific judgement lives in `fuentes/boe.py`: **a day with no edition is
an expected absence; a 404 on a day that should have one is not.** Without that
distinction the criterion "Sundays produce no error" is satisfiable by swallowing
every 404, which would turn a BOE outage into a silently empty day — the house
defect exactly.

---

## 4. Done when

Seven criteria. Each can fail; that is the point, after finding C3 (criteria that
could not fail) and the unit 6 criterion that named the wrong mega-day.

1. **The stored identifier set equals the declared set** for the fixture day —
   set equality, not a count. A count is satisfiable by storing the right number
   of wrong things, which is the mutation §10b caught once already.
2. **A bare-object department's announcement is stored, asserted by identifier.**
   The fixture must contain at least one, and the test states how many it has, so
   a fixture that drifts to all-lists cannot quietly retire the check.
3. **A Sunday is reported as a day with no edition; the command exits 0** and
   raises nothing.
4. **A 404 on a publication day propagates** and the command exits non-zero.
   Without this, 3 is satisfiable by swallowing all 404s.
5. **Re-running the same day issues zero INSERTs** — the unchanged path writes no
   SQL, so `fetched_at` cannot silently move.
6. **An injected `<html` body is rejected on the XML door too** — `get_texto` runs
   the same ladder, shape before status.
7. **`contenido` round-trips**: the stored text, encoded UTF-8, hashes to the
   stored `content_hash`.

Every scenario is mutation-tested before commit, and mutated on the sentence the
operator reads, not only on the number inside it
([`pruebas.md`](pruebas.md)).

---

## 5. Fixture

Owner-authorised 2026-09-16: **one full weekday plus one Sunday**, ~51 requests at
1.0 s pacing, under two minutes. A 2025 weekday — inside the 2018-present numbered
template regime, and inside the range unit 9 will sweep.

At ~9 kB per announcement a 46-announcement day is ~425 kB of XML plus a 284 kB
summary. Committable.

**No natural-person substitution applies.** The BDNS fixtures fabricate every
natural person before anything reaches git; BOE awardees are public record by
statute and are committed as published. This is the one place the two sources'
fixture rules diverge, and it follows from `05-scope-rules.md`, not from
convenience.

---

## 6. Cost, and what it is not

One day is 1 + N requests, ~50 for a typical weekday. The 2025 BOE backfill is
~12,200 announcements and ~12,450 requests
([`07-layers.md`](ingestion/07-layers.md) §Sizing) — **~3.5 h at 1.0 s pacing,
network only**.

That figure is unit 9's and is **not** a budget for this unit. It also counts
network and pacing only; unit 6's January run overran a network-only budget by
2.2x because local work was not in it, and a budget that names the half it did not
measure is honest only if the reader does not quote its total.

---

## 7. Open — not taken here

- **D7-4. Which weekday.** Chosen at capture from the two probed candidates, and
  the reason recorded with it. Not fixed in advance: picking a fixture day from
  inside a measurement is how unit 6's D6-7 went wrong.
- **D7-5. What a *withdrawn* announcement means.** BOE can supersede an
  announcement. This is D6-3 wearing a different hat, is open for BDNS, and is the
  owner's. Unit 7 stores observations and decides nothing.
- **D7-6. Whether the summary's non-5A sections are worth storing.** Unit 7 stores
  the whole summary document, so the bytes are kept either way; what is open is
  whether anything ever reads them. No code depends on the answer.
