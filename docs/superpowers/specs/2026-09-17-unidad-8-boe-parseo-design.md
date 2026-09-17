# Unit 8 — BOE parse to L1. Design

Measured 2026-09-17 against the committed fixture (`tests/fixtures/boe/`): 47
announcements, **29 formalizaciones**, 16 licitaciones, 2 "Otros", from 2025-03-12
and 2025-08-15. **Zero live requests were spent on this document.**

Implements [`IMPLEMENTATION-ORDER.md`](ingestion/IMPLEMENTATION-ORDER.md) §8 and
[`03-api-boe.md`](ingestion/03-api-boe.md). Reads `l0_documentos`, writes L1. Does not
fetch: unit 7 owns the socket.

---

## 1. What the fixture confirms about the parsing rule

`03-api-boe.md` says to anchor on the block heading label and inherit its numeric
root. Both halves re-measured here, and both hold.

| Heading | Times | Numeric roots observed |
|---|---:|---|
| `Adjudicatarios` | **29** | `12` ×26, `5` ×3 |
| `Valor de las ofertas` | 29 | `13` ×26, `6` ×3 |
| `Ofertas recibidas` | 29 | `11` ×26, `4` ×3 |
| `Poder adjudicador` | 43 | `1` ×43 |
| `Códigos CPV` | 40 | `5` ×14, `4` ×26 |

**29 of 29 formalizaciones carry an `Adjudicatarios` block — 100%.** The root is `12`
in 26 and `5` in 3, so the two template families of `03-api-boe.md` are both present
and a number-anchored parser would lose one of them. Note also that `5` is
*Adjudicatarios* in three announcements and *Códigos CPV* in fourteen: the same
number means different things in the same corpus, which is the sharpest form of
"field numbers are not a schema" measured so far.

### 1.1 Depth decides what the middle segment means

| Shape | Announcements | Reading |
|---|---:|---|
| `12.1` → Nombre | 27 keys | **no lots.** The second segment is the field index inside the block |
| `12.1.1`, `12.2.1` | 3 keys, 2 announcements | **lots.** The *middle* segment is the lot number |

Same for values: `13.1`/`13.2`/`13.3` are the three *value kinds* of a single-lot
announcement, while `13.1.2` is *lot 1, kind 2*. **A parser that reads the second
segment as a lot number turns one single-lot announcement into three lots.** The
depth is the discriminator, not the position.

## 2. The finding that shapes the unit: the three values are not commensurable

The `Valor de las ofertas` block carries up to three labelled fields. Measured over
29 formalizaciones: `seleccionada` ×30, `mayor coste` ×20, `menor coste` ×20 — so
**10 lots declare only the selected offer**.

And in **4 of 29 (13.8%)** the selected offer exceeds the "highest-cost" offer:

| Announcement | selected | highest cost | ratio |
|---|---:|---:|---:|
| `BOE-B-2025-9001` | 627.792,00 € | **32,45 €** | 19,346× |
| `BOE-B-2025-8972` | 96.000,00 € | **125,83 €** | 763× |
| `BOE-B-2025-8986` lot 1 | 222.401,01 € | 198.000,00 € | 1,12× |
| `BOE-B-2025-8986` lot 2 | 201.343,23 € | 180.000,00 € | 1,12× |

The two extreme rows are not errors. `627.792,00 €` is a contract total and
`32,45 €` is a **unit or hourly rate**: in a unit-price contract the bids are rates,
while the selected figure is the award. The three fields sit under one heading and
mean different things.

**Consequence, stated before anyone sums them.** Any figure built by adding or
comparing `mayor coste`/`menor coste` across announcements adds euros-per-hour to
euros-per-contract. This is the fourth invariant wearing a new coat: the number is
not wrong, its **population** is undeclared. Unit 8 therefore stores each value with
its **label**, never as a generic `importe`, and publishes no aggregate over them.
Only `seleccionada` is a contract amount, and even it is a claim about one lot.

The 1,12× pair is different and probably VAT (21% would be 1,21; 12% is not a Spanish
VAT rate, so this is *not* explained and is recorded as unexplained).

### 2.1 Amended the same day: the measurement was the weaker of two reasons

**This section reasoned from a measurement it made itself, and never checked whether
the question was already decided.** It was. [`storage/00-decisions.md`](storage/00-decisions.md)
**decision 16** — *"winners and final amounts only"* — drops four fields by name:
`valor_oferta_mayor_coste`, `valor_oferta_menor_coste`, `numero_ofertas_recibidas`
and `numero_ofertas_pymes`. The owner reaffirmed it on 2026-09-17: *know how much is
assigned and to whom, not how the bidding evolved.*

The two reasons do not cover the same ground, and the gap is where the defect landed:

| | `mayor coste` / `menor coste` | offer **count** |
|---|---|---|
| Incommensurable (the measurement) | yes — rates vs totals | **no.** A plain comparable integer |
| Out of scope (decision 16) | yes | **yes** |

So the measurement argued the two value fields out and — reasoning only from itself —
argued the count *in*. Unit 8 shipped `ofertas_recibidas` on `Contrato` and in `0010`,
with a CHECK calibrated from the corpus. It was removed the same day, before `0010`
reached any persistent database.

The corroboration that made it feel safe was
[`ingestion/05-scope-rules.md`](ingestion/05-scope-rules.md), which still listed
"single-bidder by ministry (BOE)" among the headline metrics — a sentence decision 16
had invalidated and nobody had amended. It is amended now. Two sources agreeing is
worth nothing when both are downstream of the same unamended premise.

**The rule is now a closed set, in the parser and in the schema, verified by mutation.**
The previous guard was a blacklist over field names (`mayor`, `menor`, `importe`); it
passes `ofertas_pymes`, which is the fourth field decision 16 names.

## 3. What the fixture cannot prove, said now rather than discovered later

- **Lot pairing is barely exercised.** 28 of 29 formalizaciones have exactly **one**
  awardee, where positional and lot-anchored pairing give the same answer. Only
  `BOE-B-2025-8986` has two. The defect `03-api-boe.md` warns about — a single
  omission on one side silently attaching an awardee to another lot's amount — cannot
  be demonstrated against this corpus. It must be pinned **synthetically**, and the
  spec must say so rather than let a green suite imply coverage.
- **The named regression fixture does not exist here.** §8's done-criteria name
  `BOE-B-2026-29418` (template B, €4.9M). It is a 2026 announcement and unit 7
  captured 2025. Capturing it costs **1 request**.
- **No regression test can assert an awardee's name.** Decision D7-7 fabricates every
  awardee name before a fixture reaches git, and the substitution does not classify —
  `05-scope-rules.md` says sole trader and company are indistinguishable from what
  the source publishes. So the historical *"a number-based parser dropped a €4.9M
  award to CLECE SEGURIDAD S.A."* cannot be re-asserted by name. It can be asserted by
  **amount and identifier**, which is what the defect actually was.
- **Two days.** Every figure above has a population of 29 formalizaciones from two
  publication days. `03-api-boe.md`'s own template split (156/176 vs 20/176) came from
  a larger, older sample and is not re-derived here.

## 4. Decisions needed

- **D8-1. What L1 for a contract looks like.** `concesion` is a grant award and does
  not fit; a contract has a lot, a procedure type, a CPV and up to three
  differently-meaning values. A sibling table, as `l0_documentos` was to `l0_paginas`.
- **D8-2. What a lot is, as a key.** `(documento_id, lote)` where `lote` is the middle
  segment, and `lote IS NULL` for the 27 single-lot announcements — or a synthetic
  lot `0`. A `NULL` says "the source declared no lots"; a `0` invents one.
- **D8-3. Whether `mayor coste`/`menor coste` are stored at all.** They are
  measurably not comparable with each other across announcements. Storing them with
  their label is honest; storing them is also an invitation to sum them.
  ***Superseded the same day (see §2.1): this was not a decision unit 8 had to take.
  Decision 16 had already taken it, and had taken it wider — the offer count goes too.
  Framing a settled question as open is how the wider half got lost.***
- **D8-4. What an unseen heading does.** §8's criterion says *quarantine rather than
  drop*. Unit 4's `RegistroEnCuarentena` is the precedent.

## 5. Provenance

Every figure measured 2026-09-17 by reading `tests/fixtures/boe/anuncios/*.xml`, no
network. One detector was wrong first: the anomaly scan truncated the field label to
22 characters, so `'seleccionada' in etiqueta` never matched and it reported **0
anomalies**. The real number is 4. It is recorded here because a measurement
instrument that silently answers zero is the same defect this project keeps finding
in the code it measures.
