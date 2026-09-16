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

Four requests, paced at 1.0 s. `03-api-boe.md` was measured 2026-09-11 against a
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

### 1.4 The department hangs its items from `item` **or** from `texto` — measured 2026-09-16

Found by Task 6's own measurement, not by review. The walk did
`departamento → item`; BOE also emits `departamento → texto → item`.

| Day | 5A departments | with `texto` | items direct | items under `texto` |
|---|---|---:|---:|---:|---:|
| 2025-03-12 | 15 | 0 | 46 | 0 |
| 2025-06-11 | 14 | 0 | 58 | 0 |
| 2025-08-15 | 1 | **1** | 0 | **1** |
| 2025-01-01 | 0 | 0 | 0 | 0 (no 5A) |

**The two days this whole spec was built on contain zero instances of the
shape.** No amount of care with those two fixtures could have found it; it took
a light day, and it surfaced while measuring something else entirely. §1.1 is
about a shape the serialiser collapses; this is a shape it *nests*, and the same
sentence covers both: a sample of two cannot enumerate a source's shapes.

**It was silent, and it raised only by luck.** `departamento.get("item")` returns
`None` for a `texto`-shaped department, so that department contributes nothing.
On 2025-08-15 *every* department was `texto`-shaped, the total came out empty,
and the empty-5A guard fired. **On a mixed day the total is non-empty, nothing
raises, and the `texto` announcements are dropped without a trace** — §1.1's
defensive-walk failure exactly, one level up. The mixed day is the case that is
fixed and *not* the case that is observed: it is reasoned from the two
single-shape days, and the test for it is synthetic.

**An unknown third shape is now refused, not zeroed.** A department carrying
neither `item` nor `texto` raises `SumarioIlegible` naming the keys it did carry.
The lesson of this defect is precisely that `get("item") or nothing` turns a shape
we do not know into a number we believe.

#### 1.4b `epigrafe` exists, and refusing it in 5A is a decision

Department key-sets across all four cached days, by section:

| Section | `item` | `texto` | `epigrafe` |
|---|---:|---:|---:|
| 1, 2A, 2B, 3 — *dispositions* | 0 | 2 | **96** |
| 5A, 5B, 5C — *announcements* | **50** | 2 | **0** |

`epigrafe` is a real and common level (96 instances, always a list, twice nested
under `texto` for a five-level path). It appears **only** in the dispositions
sections, and `item` appears **only** in the announcements sections. The split is
clean across four days.

So the walk does **not** descend `epigrafe`: a 5A department carrying one raises
`SumarioIlegible`. That is a decision with a cost — such a day fails whole rather
than short-counting — taken because loud refusal of an unknown shape is what this
defect just taught, and because 50 announcement departments with zero `epigrafe`
is a pattern rather than an absence of evidence. Four days is still four days; a
sweep counting 5A department key-sets over a month would settle it, and has not
been spent.

`texto` is a bare object in all five instances observed and is normalised as
list-or-bare anyway, on §1.1's rule. The list form is predicted, not seen.

---

### 1.3 A published day can have no 5A at all — measured 2026-09-16

Three requests, spent to settle whether
`l0_documentos_anio_concuerda_con_ventana` could freeze a wrong premise into
`0009`. The premise held. Something else did not.

| Window | Result | 5A announcements | Years inside the identifiers |
|---|---|---:|---|
| 2026-01-01 | 200, summary `BOE-S-2026-1` | 37 | `{2026: 37}` — **no cross-year identifier** |
| 2025-01-01 | 200, summary `BOE-S-2025-1` | **none: the section does not exist** | — |

**The year premise is settled for the case that could have broken it.** 1 January
is the only day on which an identifier from the previous year could plausibly
appear, and on the one measurable 1 January every one of the 37 identifiers
carried the window's own year. `0009` may freeze.

**But 2025-01-01 falsifies an assumption nobody had written down.** It is an
ordinary Wednesday, it publishes an ordinary edition, and its summary carries
sections `1`, `2A`, `2B` and `3` — and no `5A`. So:

- `es_ausencia_de_edicion(2025-01-01)` is `False`, correctly: it is not a Sunday
  and there is no 404 to excuse. §3.2 is unaffected.
- The request succeeds. The body is a valid summary.
- `identificadores_5a` raises `Seccion5AAusente`, also correctly by its own
  contract: the fourth invariant says an empty result is an error, not a datum.

**The two meanings collapse into one exception.** "This day genuinely had no
contracting announcements" and "the summary changed shape and our walk found
nothing" both arrive as `Seccion5AAusente`, and the conductor cannot tell them
apart. A measured, legitimate, recurring day is currently indistinguishable from
the defect the exception exists to catch. Owned by §3 (the conductor), not by
the walk — `identificadores_5a` is right to refuse to return `[]`.

The capture is **not** committed. 2025-01-01's summary has a `2A`
(*Nombramientos*) section, which carries natural-person names, and D7-7 says none
reaches git unfabricated. The shape is pinned synthetically instead, by
`tests/fuentes/test_boe.py::TestSoloLa5A::test_el_1_de_enero_de_2025_publica_sin_5a_y_no_es_un_sumario_ilegible`,
whose summary carries sections `1`, `2A`, `2B` and `3` and no `5A`.

*(This sentence first named `test_sin_seccion_5a_es_un_error_no_una_lista_vacia`,
whose summary carries only a section `1`. That test pins the rule; it does not
reproduce the measured day. Caught in review of the amendment below, by the agent
that had to make the reference resolve.)*

**Resolved 2026-09-16, in the walk rather than the conductor** (owner's decision,
both halves). `Seccion5AAusente` is split in two, both siblings under
`ErrorIngesta` and neither a subclass of the other:

- **`SinSeccion5A`** — a well-formed summary carrying no `5A`. The measured,
  legitimate, recurring case.
- **`SumarioIlegible`** — a shape this project does not know: no usable
  `data.sumario.diario`, an item without `identificador`, a summary that does not
  declare its own identifier, **or a `5A` that exists and yields nothing** — a
  present-but-empty section is not a quiet day.

The old name is gone entirely. It described the legitimate case while behaving as
the defect one, which is exactly the conflation being removed.
`identificadores_5a` still never returns `[]`: the distinction is carried by which
exception, not by a return value, so the fourth invariant is untouched.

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

This makes the sentence *"L0 is a redaction layer, not raw bytes"*
**source-dependent** — true of `l0_paginas`, false of `l0_documentos` — and that
sentence has more carriers than it looks. See §2.4.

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

**`fuente` stays, and the distinction is not a quibble.** `registros` would be 1
**by definition** — no future source can change that. `fuente` is single-valued
**today**, contingently, and a whole-document store is not intrinsically BOE-only;
`09-orquestacion.md` already keys work on `fuente ∈ {bdns_concesiones,
bdns_convocatorias, boe}`. A column that is constant by definition is noise; one
that is constant by current population is a denominator waiting for its second
value.

### D7-3b. The existing store says the two sources *share* the L0 table

`db/paginas_redactadas.py:58-61` states it outright: *"Las dos fuentes del
proyecto (subvenciones de BDNS, contratos del BOE) **comparten tabla de L0** y no
se suman nunca; la columna es lo que las mantiene separadas."*

That was written before anyone had looked at a BOE response, and this unit
falsifies it: the grains differ irreconcilably (a page is a slice of a declared
universe and carries `page_size`/`total_elements`; a document is a whole thing
with its own identifier and carries neither), so BOE does **not** share
`l0_paginas`. The docstring is in the amend list of §2.4. Recording it here
because a sibling table that leaves that sentence standing would leave the
codebase asserting two incompatible things about where BOE's L0 lives.

## 2.4 What this unit falsifies elsewhere

Every file below states something that stops being true when `l0_documentos`
exists or when a seventh entry point appears. Amending them is **in scope for this
unit**, and the list is enumerated rather than summarised because the phase-1
post-mortem's finding was that seam defects live in the gap between instructions.

**The redaction sentence** — must be scoped to BDNS, or to `l0_paginas`, wherever
it appears unqualified:

| File | What it says |
|---|---|
| `AGENTS.md` | "L0 is a redaction layer, not raw bytes" (Architecture bullets) |
| `arquitectura.md` | the same, at length, under *L0 is a redaction layer* |
| `ingestion/07-layers.md` | the L0 row of the layer table |
| `ingestion/IMPLEMENTATION-ORDER.md` | unit 2's line |
| `db/paginas_redactadas.py` | module docstring, plus the shared-table claim (D7-3b) |
| `fuentes/bdns.py`, `parseo/concesiones.py` | in-line restatements |
| `tests/fixtures/README.md` | three places |
| `tests/fixtures/guarda_persona_fisica.py` | header |
| `tests/bdd/.../unidad-2-ninguna-persona-fisica-llega-a-disco.feature` | preamble: *"in any layer, not even the raw one"* — an acceptance gate whose title becomes false as written |
| `PROGRESS.md` §6 | owner's binding constraints — **not** §4, which this table said until 2026-09-16; §4 is the invariant list and never carried the sentence |

**`migraciones/0004_l0_paginas.sql` carries it too and CANNOT be edited** — its
checksum is frozen and applied. `0009`'s own header is therefore the one place
inside `migraciones/` where the two tables' divergence gets stated, and it must
state it, because `0004` will go on saying the other thing forever.

**The entry-point count.** `AGENTS.md` and `arquitectura.md` both say **six**, and
`AGENTS.md` makes it checkable: *"`grep -rn 'if __name__' src/` must return exactly
these six and nothing under `db/`."* Verified 2026-09-16 — it returns exactly six.
`comandos/recogida_boe.py` makes seven. No test enforces the number, so nothing
goes red; both files must be amended by hand or the repo's one self-checking
assertion about its own shape becomes false.

**The "one exception" sentence.** `AGENTS.md` Conventions reads *"Organisations
only — with **one** bounded, measured, owner-accepted exception"*, and indexes
only the BDNS foreign-natural-person case (29 of 29,413), as does decision 9 in
`ingestion/00-decisions.md`. BOE's retention of sole traders is a **second**
exception, and it lives only in a detail page today. Both must name it — and note
that unlike the BDNS one it is **not measured**: `05-scope-rules.md` says the
sole-trader/company distinction is unmakeable from a masked NIF, so the BOE
exception is bounded by statute, not by a percentage.

**Two more, minor but load-bearing:** `ingestion/IMPLEMENTATION-ORDER.md` §7 still
carries the criterion this spec replaces ("a sampled day yields the expected
announcement count"), and units 2 and 6 rewrote their own §-entries in place — so
this unit rewrites §7 rather than leaving two criteria standing. And
`estado-actual.md` says *"No contract has been touched"*, which stops being true
the moment the first announcement is stored.

---

## 3. Components

| Piece | Responsibility | Layer rule it obeys |
|---|---|---|
| `red/cliente.py` — `Cliente.get_texto` | Source-agnostic text door: same retry ladder, same 1.0 s pacing, same `<html` shape-before-status check, 404 -> `AusenciaEsperada`. Returns text + effective URL. | `red/` must not learn about BDNS or BOE |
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

**The constraints are part of the design, not of the implementation.** `0004` and
`0005` carry eight CHECKs between them, and `0006` explicitly regrets that
`ventana` was left unconstrained in `0004` — prose does not survive a refactor and
a CHECK does. `0009` specifies at least:

| Constraint | Why |
|---|---|
| grain `UNIQUE (fuente, endpoint, ventana, documento_id, fetched_at)`, **named** | the grain declared in the schema, not only in this file |
| `content_hash ~ '^[0-9a-f]{64}$'` | a truncated or different-algorithm hash makes "unchanged" compare different things |
| `length(contenido) > 0` | the empty-result invariant, and the analogue of `l0_paginas_pagina_no_vacia`. Unlike L0 pages, **zero length is never legitimate here**: there is no filter that could empty a document |
| `endpoint IN ('sumario','anuncio')` | two endpoints exist; a third means someone changed the grain |
| `documento_id` prefix agrees with `endpoint` — `BOE-S-` / `BOE-B-` | the pair is the key; a summary filed as an announcement corrupts the coverage set difference silently |
| year inside `documento_id` equals the year of `ventana` | catches a day fetched into the wrong window, which set-difference coverage would otherwise report as complete |
| `ventana` is an ISO date | `0006`'s stated regret, not repeated |

Each CHECK is classified into `_CHECKS_DE_LA_FUENTE` or `_CHECKS_DE_ESTE_CODIGO`,
as the unit-2 gate requires of every CHECK — the distinction being whether the
source could violate it or only our own code could.

`parser_version` needs a meaning in a store that parses nothing. It versions **the
5A walk and the storage convention** — the thing that would change what gets
stored from identical bytes. Said explicitly, because otherwise it is D7-3's
column-with-one-value wearing a lineage column's name.

### 3.2 Sunday, and the guard on the guard

`red/cliente.py` already raises `AusenciaEsperada` on any 404 and already excludes it
from the retry tuple — *"a Sunday does not improve on the second ask"*. That
carries no BOE knowledge and needs no change.

The BOE-specific judgement lives in `fuentes/boe.py`, and the predicate is stated
here rather than left to the implementer, because every loose reading of it
defeats one of the acceptance criteria:

> **The request is always issued.** A 404 is an expected absence **only** when the
> requested day is a Sunday. On any other weekday a 404 is an anomaly and
> propagates. A Sunday that answers 200 is stored like any other day.

Three things follow, and each one is a criterion below:

- **Never skip the fetch on a calendar rule.** "Sunday → don't ask" would satisfy
  "Sundays produce no error" with zero HTTP requests, and would silently never
  fetch an extraordinary Sunday edition. The absence must be *observed*, not
  assumed — this is the project's own "a suspiciously empty result is an error
  state, not data" applied to a day.
- **Never widen it to "any 404 is fine."** That turns a BOE outage, or a
  mis-built URL, into a silently empty day.
- **Holidays are not Sundays.** `03-api-boe.md` records that holidays publish
  normally (1 January returned 200), so no holiday calendar is needed and none is
  built.

**The same predicate does not extend to announcements.** `red/cliente.py` raises
`AusenciaEsperada` for *any* 404, so a handler written for the summary will
swallow a 404 on an announcement the summary itself declared. That is a missing
document, never an expected absence, and it is the failure criterion 6 exists to
catch.

### 3.3 Two seams this spec names an owner for

**Who decides the text is an announcement.** `get_texto` reuses the ladder, but
rungs 6–8 of `red/cliente.py` are JSON-specific, so after the `<html` check a text
response has no shape rung at all. BOE's own error envelope — the
`<response><status><code>404` body measured in §1 — is well-formed XML, and BDNS's
sixth failure mode is precisely a 200 carrying an error body. Delivered with a
200, it would be stored as an announcement.

Checking that the root tag is `documento` is **source knowledge**, so it belongs in
`fuentes/boe.py`, not in `red/`. That is a root-tag check, not parsing: it reads
the document element and nothing inside it, which keeps unit 8's boundary intact.

**Write order and commit granularity.** The summary row is written **first**, then
each announcement, **one commit per document**. A crash then leaves a day that
describes itself — the declared universe is on disk and the set difference names
exactly what is missing — rather than announcements with no declared universe,
which is `CoberturaIrreconciliable`'s first case. A re-run re-fetches the summary,
takes the set difference, and fetches only what is absent.

---

## 4. Done when

**Nine** criteria. Each can fail; that is the point, after finding C3 (criteria
that could not fail) and the unit 6 criterion that named the wrong mega-day.

*(This line said **seven** above a list of nine, from the first draft until
2026-09-16. Two criteria were added during review — the incomplete-day one that
Fable's review found missing, and the three-way byte identity — and the count
above them was not. It is the exact shape the plan's Task 9 note warns about: a
closed set is falsified by an addition that no sentence mentions, and the warning
was written three days after this line stopped being true. Found by the agent
executing Task 9, which flagged it rather than fixing it, because a spec is the
record of what was decided and its author has to correct it.)*

1. **The stored identifier set equals the declared set** for the fixture day —
   set equality, not a count. A count is satisfiable by storing the right number
   of wrong things, which is the mutation §10b caught once already.
   **The declared set in the test is a literal**, or a `BOE-B-\d{4}-\d+` regex over
   the raw summary text — *never* the production 5A walk. Deriving both sides from
   the walk makes a walk defect invisible to the criterion that exists to catch it
   (the same-predicate limit `paginas_redactadas.py` documents for
   `PersonaFisicaEnL0`).
2. **A bare-object department's announcement is stored, asserted by identifier.**
   The fixture must contain at least one, and the test states how many it has, so
   a fixture that drifts to all-lists cannot quietly retire the check.
3. **A Sunday is reported as a day with no edition; the command exits 0** — *and
   the request was actually issued*, asserted by counting calls on the mock
   transport. Without the call assertion this passes on a calendar shortcut that
   never asks (§3.2).
4. **A 404 on the summary of a non-Sunday propagates** and the command exits
   non-zero. Without this, 3 is satisfiable by swallowing all 404s.
5. **A Sunday that answers 200 is stored like any other day** — the absence is
   observed, never assumed.
6. **An incomplete day exits non-zero and names what is missing, with its
   denominator**: `45 de 46 almacenados; falta BOE-B-2025-8957`. A 404 or a
   transport failure on an announcement the summary declared is a **missing
   document, not an expected absence**, and must not be swallowed by the Sunday
   handler.

   *This is the criterion unit 6 had to add as its clause 4, in the same shape and
   for the same reason: without it, criteria 1–5 are all satisfiable by a run that
   drops announcements and reports success. The fixture must therefore include a
   failing fetch, not only successful ones.*
7. **Re-running the same day issues zero INSERTs** — the unchanged path writes no
   SQL, so `fetched_at` cannot silently move.
8. **An injected `<html` body is rejected on the XML door too** — `get_texto` runs
   the same ladder, shape before status.
9. **`contenido` round-trips three ways**: `sha256(bytes received)` ==
   stored `content_hash` == `sha256(stored text encoded UTF-8)`. Two-way is not
   enough — D7-1 claims the hash is over *what BOE sent*, and only the three-way
   form actually pins that to the bytes on the wire rather than to our decode.

Every scenario is mutation-tested before commit, and mutated on the sentence the
operator reads, not only on the number inside it
([`pruebas.md`](pruebas.md)).

---

## 4.1 Three measurements to spend before the DDL is written

Each is cheap, and each pins a claim this spec currently rests on rather than has.

1. **Byte-stability across fetches** (2 requests). Criterion 7 — a re-run issues
   zero INSERTs — assumes the same document fetched twice is byte-identical.
   **Nothing measured that**: no document was fetched twice, and against a mock
   transport the bytes are stable by construction, so the test would pass while the
   live property failed. `0004`'s own comment names the consequence — *"cada
   re-ejecución parecería un cambio"*. Fetch one summary and one announcement twice,
   ≥1 s apart, compare bytes, record with the date in `hechos-medidos.md`.
2. **A light day** (1 request). §1.1 measures the list-or-object artefact for
   `item` only, on two ordinary Wednesdays with 14–15 departments. The same
   serialiser behaviour must be expected to collapse `departamento` on a day whose
   5A has exactly one department, and `seccion` on a day with one section. **The
   normalisation is therefore specified at every level of the walk**, and a light
   day is what can falsify it — the light-day analogue of unit 6's hardest-day
   argument, and neither fixture candidate contains it.
3. **The `Accept` header** (0 extra). `red/cliente.py` sets `application/json`
   client-wide. `03-api-boe.md` characterised the Sunday 404 under that header; §1's
   200 measurement did not record which header it sent. Pick the header the
   announcement door will use, and measure the Sunday under **that** one.

**Also undecided and cheap to settle: what a publication day with no 5A section, or
a 5A section yielding zero identifiers, means.** Stored fact or error state?
`AGENTS.md`'s *"a suspiciously empty result is an error state, not data"* points one
way; a genuinely quiet day points the other. Not decided here.

## 4.2 What a verbatim announcement actually contains

Measured 2026-09-16 on `BOE-B-2025-8957`, the one announcement fetched, because
D7-1 stores the document whole and "verbatim" cannot be final until someone has
looked at what that includes beyond the awardee:

- **A named natural person**: the closing `<p>` is a signature line — *"Madrid, 6 de
  marzo de 2025.- Secretario general del Consejo General del Poder Judicial,
  M…"*. A public official signing in an official capacity, but a personal name
  nonetheless, and **not** an awardee.
- **A contact mailbox**: `unidad.contratacion@servicios.cgpj.es` — a role address,
  not an individual's.
- **No DNI or NIE**: zero matches for the natural-person NIF shape. One
  organisation NIF (`S2804008G`, the contracting body).
- 68 `dt` field labels; `<texto>` is `dl` + `p`.

*A pattern search also flagged six "phone numbers" — `64000000`, `64200000`,
`64210000` and neighbours. They are **CPV codes**, not telephone numbers. Recorded
because the figure would otherwise travel, and this file's own rule is that a
number without its population is wrong.*

**n = 1.** One announcement from one contracting body is not the population, and
the signature line is the kind of field whose shape varies by department. What it
establishes is that the question is real, not that it is answered.

## 5. Fixture

Owner-authorised 2026-09-16: **one full weekday plus one Sunday**, ~51 requests at
1.0 s pacing, under two minutes. A 2025 weekday — inside the 2018-present numbered
template regime, and inside the range unit 9 will sweep.

Size, stated with its population: **one** announcement measured, at 9,250 B. A
46-announcement day extrapolates to ~425 kB plus a 284 kB summary — an
extrapolation from n=1, not a measurement, and announcement length varies with the
number of lots. `08-measurements.md` holds a 176-announcement distribution for
`<texto>` that should anchor it instead.

### D7-7 — TAKEN by the owner 2026-09-16: **option A, substitute as BDNS does**

Every name of a natural person is fabricated before the fixture reaches git —
awardees **and** the signature line §4.2 measured — with the count of substituted
documents stated in `tests/fixtures/README.md`, as the BDNS fixture does for its
309 records. No rule is amended, because none needed to be: the rule already said
this, and the draft had read a database-boundary document as if it governed git.

**The cost is real and is paid here, not hidden.** A fabricated fixture cannot
prove we store what BOE actually sent: criterion 9's three-way byte-identity
would be proved against our own fabrication, which is exactly the shape of test
`pruebas.md` calls a promise rather than a test.

**Mitigation, and it costs one request.** Criterion 9 is additionally asserted by
a `@red` test that fetches one announcement live and checks
`sha256(bytes received) == sha256(stored text UTF-8)` **without storing the
document** — the same seam the project already uses for the one live BDNS test.
The fabricated fixture proves the pipeline; the live test proves the pipeline
handles what the source really sends. Neither alone does both.

The reasoning that produced the decision is kept below, because a decision
recorded without the alternatives it beat is one nobody can revisit.

#### The question as it was put

**An earlier draft of this spec decided this, and decided it wrong.** It said "no
natural-person substitution applies … committed as published", citing
`05-scope-rules.md`. That citation does not support it: `05-scope-rules.md`
governs **the database boundary**, and says nothing about git.

The git rule is separate, and as written it is unconditional:

> `AGENTS.md`, Conventions: *"Kept **in the database, never in git**; a committed
> fixture still substitutes fabricated records for every natural person."*
>
> `tests/fixtures/README.md`: *"un fichero versionado en git es persistencia, y
> este repositorio **puede hacerse público**"*, citing `PROGRESS.md` §6 — *"No
> individuals persisted anywhere, at any layer, including raw."*

What is genuinely settled is that BOE awardees are kept **in the ledger**
(`PROGRESS.md` §6: *"The BOE rule is the opposite of the BDNS one"*). What has
**never** been decided is whether they may be committed to a repository that may
become public. No `PLAN.md` §O, no `PROGRESS.md` §14b entry, and no owner decision
records a waiver.

And it is not only awardees: §4.2 measured a **named public official** in the
signature line of the one announcement examined.

Publishing is the one irreversible act in this unit — git history outlives a
`git rm`, and a public push cannot be recalled. So it is escalated, not taken:

| Option | What the fixture holds |
|---|---|
| **A — substitute, as BDNS does** | awardee names, and the signature line, replaced by fabricated values of the same shape; the count of substituted documents stated in `tests/fixtures/README.md`. Consistent with every rule as currently written. Costs: the fixture no longer proves we store what BOE actually sent, so criterion 9's byte-identity is proved against our own fabrication. |
| **B — commit verbatim, and amend the rules** | the fixture is what BOE published. Requires the owner to record the waiver explicitly, and `AGENTS.md`'s "never in git" to be scoped to BDNS. |
| **C — capture but do not commit** | fixture kept out of git, tests that need it marked and skipped without it. Costs: the offline suite stops being self-contained, which is the property that makes it runnable at all. |

*(Resolved as A, above. The measurements in §1, §1.1 and §4.2 are aggregates and
field names, which is why they are in this file and the documents are not — that
was true while the question was open and stays true now.)*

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

- **D7-4. Which weekday.** Chosen at capture from the probed candidates, and the
  reason recorded with it. Deliberately not fixed here, following what unit 6's
  D6-7 did right: that task declined to pick its fixture cut from inside a
  measurement, because choosing there takes the decision silently.
- **D7-5. What a *withdrawn* announcement means.** BOE can supersede an
  announcement. This is D6-3 wearing a different hat, is open for BDNS, and is the
  owner's. Unit 7 stores observations and decides nothing.
- **D7-6. Whether the summary's non-5A sections are worth storing.** Unit 7 stores
  the whole summary document, so the bytes are kept either way; what is open is
  whether anything ever reads them. No code depends on the answer.
- ~~**D7-7. May BOE names be committed to git?**~~ **Taken 2026-09-16: option A,
  substitute as the BDNS fixtures do.** See §5.
- ~~**D7-9. Should `0009`'s window CHECK validate a date or only its shape?**~~
  **Taken by the owner 2026-09-16: it stays as written,
  `'^\d{4}-\d{2}-\d{2}$'`.** Raised during Task 4 because the CHECK accepts
  `2025-13-45` and `2025-00-00`, and `AGENTS.md` records BDNS failure mode 5 as
  precisely *"an impossible date does not error"*. The stricter immutable form —
  `'^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$'` — was offered and declined.
  The reasoning that supports the decision: `ventana` is produced by
  `date.isoformat()`, never by the source, which is also why the CHECK is
  classified in `_CHECKS_DE_ESTE_CODIGO` rather than `_CHECKS_DE_LA_FUENTE`; and
  no CHECK can reject `2025-02-30` in any case, since `text::date` is `stable`,
  not `immutable`. Recorded because `0009`'s checksum freezes this the first time
  it is applied, and a later reader finding the hole must be able to see it was
  seen.
- **D7-8. Who owns the BOE count ledger.** `conteos_dia` and `barrido
  --completitud` answer *"which days of a range were never attempted"* for BDNS
  only. Unit 9 needs the BOE analogue, and unit 7 is where it would be cheapest to
  design and most tempting to leave implicit. Named here because `AGENTS.md` ends
  on exactly this instruction — *name the owner of every shared value* — and an
  unowned ledger is how unit 6 got a reconciliation that blamed the source for our
  own omission.

---

## 8. Provenance of this document

Drafted 2026-09-16 from four live measurements. Reviewed the same day by a second
model reading the repository's own standards; that review found **thirteen
confirmed defects**, of which the three that changed the design are recorded where
they land rather than in a list here:

- the git/natural-person decision this spec had taken and should not have (§5,
  D7-7) — the finding that matters, because the draft would have committed
  personal data to a repository that may be made public;
- the missing incomplete-day criterion (§4.6), which is unit 6's clause 4 in a new
  coat: without it, every other criterion passes on a run that silently drops
  announcements;
- the amend list, which named three carriers of a sentence that has eleven (§2.4),
  one of them a checksum-frozen migration that can never be edited.

It also caught this document misreporting its own repository's history: the draft
said unit 6's D6-7 *went wrong* by picking a fixture from inside a measurement,
where `PROGRESS.md` records that D6-7 **deliberately declined** to pick, for that
exact reason. Corrected in §7. A spec that misquotes the post-mortem it claims to
learn from is the failure mode this project is built to catch, and it was caught
by review rather than by the author.
