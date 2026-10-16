# A2 + A3 — CPV (what was bought) and `es_pyme` stored on `contrato`. Design, 2026-10-16

`pendientes.md` §2, A2 and A3. The owner asked for the app to be finished on January–February
2025 before more months load (PROGRESS §55). One migration, `0034`; a parser bump; no live
request, no re-fetch: L0 already holds every byte. Every figure below is a read-only `SELECT`
on 5433 (`0001`–`0033`), 2026-10-16, over the **1,238 formalizaciones that have a current
`contrato` row (1,648 rows)**; each has exactly one L0 copy (1,764 announcements, 1,764 distinct
ids).

## 1. What the spec says

- Storage decision 12: *"CPV stored as published"*; `storage/04-taxonomias.md` §Contracts:
  *"100% coverage via `<materias_cpv>`. Stored verbatim, never mapped to `finalidad`."*
- Decision 16: *"`es_pyme` survives — it describes the **winner**, not the bidders."*
- `storage/01-model.md` lists `cpv` and `es_pyme` among the fields with **no column on
  `contrato`**; `0010`'s header (frozen) says the same.

## 2. Measured

### CPV (A2)

- **`<analisis>/<materias_cpv>`**, sibling of `<procedimiento>` and `<tipo>` (S6b's block):
  present and non-empty in **1,238 of 1,238** formalizaciones (and in 1,764 of 1,764
  announcements). One line per code, `NNNNNNNN label`; **every line** of every announcement
  parses as eight digits, a space and a label; no leading or trailing whitespace on the element.
  Lines per formalización: 1 → 1,086; 2 → 116; 3 → 21; 4 → 9; 5 → 4; 7 → 2.
- The codes there are **coarse**: division level (`45000000 Trabajos de construcción`) in every
  announcement but a few group-level codes (11 distinct, e.g. `50700000`, `50300000`), across
  all 1,764 announcements.
- The detailed 8-digit codes are elsewhere, in the free text: a block `N. Códigos CPV` in
  **1,122 of 1,238** (90.6%) — 865 a plain list, 257 a `CPV principal` plus one `CPV` line per
  lot (`Lote k: …`). The other **116** (template B, the one whose awardee block has root 5)
  publish none. Where both exist, the set of divisions agrees in 1,088 of 1,122 and differs
  in 34.

### `es_pyme` (A3)

- **Never a labelled field.** The `Adjudicatarios` block carries, inside an awardee's own
  group, an unlabelled pair `<dt>N.M) </dt><dd>El adjudicatario es una PYME.</dd>`. Every one of
  the 882 unlabelled pairs in those blocks is this sentence; no negative sentence exists
  anywhere in L0 (a case-insensitive search for `pyme`, `pequeña y mediana`, `mediana empresa`
  over all 1,764 announcements finds only this sentence, the bidders' count, two programme
  names in free text and one awardee called `… SA SME`).
- **882 of 1,648 rows** carry it; **766** do not. 683 announcements have at least one; 29 mix
  rows with and without it. Both templates print it (root 12: 613 announcements with, 509
  without; root 5: 70 with, 46 without). No sentence sits in a group without a `Nombre`.
- By NIF: 1,001 distinct NIFs; 584 always with it, 391 never, **26 both ways** across
  announcements.
- `Número de ofertas recibidas de PYMEs` (the bidders' SME count, 1,502 pairs in the 1,238) is bid
  data: decision 16 drops it, and this unit does not store it.

## 3. Decisions

**DA2-1 — the source is `<materias_cpv>`, as the spec names it.** It is the only CPV every
formalización publishes (100% against 90.6%), it sits in the structured `<analisis>` block the
parser already reads from the tree (S6b), and the spec chose it. The detailed codes of the text
block, and their per-lot split, are **not stored**: L0 keeps them, and storing them later is
another parser bump, not a fetch. Recorded in `pendientes.md` as A2b.

**DA2-2 — two columns, the published text and its codes.** `cpv_raw text` is the element's text
verbatim (the house's `*_raw`); `cpv_codigos text[]` is the eight-digit code of each line, in
published order, duplicates kept. The codes are what a `GROUP BY` needs; the text is what was
published. If any non-empty line does not start with eight digits and a space, `cpv_codigos` is
`NULL` and `cpv_raw` is kept: a partial list never passes as the whole one (0 such lines
measured). An absent or empty element — blanks only count as empty — is `NULL` in both; the text is the element's whole text, children included (*amended 2026-10-16 by the unit's review*). CHECKs: `cpv_raw` `NULL` or non-empty
(the I1 rule of `0007` in `0013`'s form); `cpv_codigos` `NULL` or `cardinality > 0`. No CHECK on
which codes exist or on their shape, as `0026` (c) decided for the procedure: a frozen file is
the wrong place to close a vocabulary seen for two months.

**DA2-3 — the grain.** CPV is the announcement's and repeats on each lot row, like the
procedure (`0026` (d)). Whoever aggregates by code counts `anuncios` and `lotes`, never
"contracts", and never sums money across the codes of one announcement: an announcement with
two codes would count twice.

**DA3-1 — `es_pyme` is `true` or `NULL`, never `false` (the owner, 2026-10-16).** `true` when
the awardee's group prints the sentence; `NULL` when it does not, meaning *the announcement does
not say*. The source prints no "no", so reading absence as `false` would assert what was not
published; a view can still read `NULL` as "no" later, and the opposite would not be
recoverable. The column is `boolean` with `CHECK (es_pyme)` (true or `NULL`). The parser
recognises the sentence by its text — an unlabelled pair whose value, without the trailing
full stop, is `El adjudicatario es una PYME` — in the same pass and the same group key
(`_grupo`) that pairs a `Nombre` with its NIF, so it lands on that awardee's row and on no
other. Any other unlabelled value is ignored (none measured).

**DA-4 — `contrato` only; `v_adjudicacion` is not touched.** The chat's schema text is read
from the catalog (`pregunta/esquema.texto_del_esquema`), so any column added to
`v_adjudicacion` changes the prompt fingerprint `3ef39f777eb8`; and `despliegue/roles_demo.sql`
refuses an array column in a chat relation. Serving the three columns (in `v_adjudicacion`,
`ficha`, a CPV mix metric, an SME share) therefore goes with C8's re-bake, the owner's call, as
B8 and B10 did. Recorded as A2b/A3b. Because nothing serves them yet, no `v_cobertura` companion
is added now; whoever serves them adds the companions (`lote sin CPV legible`, `adjudicatario
sin marca PYME`) in the same change.

**DA-5 — decision 16's two closed sets grow by exactly these three names**:
`Contrato._fields` (`tests/parseo/test_anuncios.py::TestL1NoLlevaNadaDeLaPuja`) and
`contrato`'s columns (`tests/db/test_contratos_esquema.py::TestLaTablaNoTieneColumnaParaLaPuja`),
with a dated note in `storage/00-decisions.md`, as S6b did. `es_pyme` describes the winner;
CPV, the object bought. Neither is bid data.

**DA-6 — the cost.** `PARSER_VERSION` becomes `anuncios_l1/7` and `fila_hash` covers the three
fields, so the next `proyeccion_boe` re-versions **every** current row (1,648 on 5433) as
`reparseados`: L0's bytes have not changed. Rows written before `/7` keep the three columns
`NULL` until their day is re-projected, and until then those `NULL`s say nothing about the
source. Applying `0034` on 5433 and re-projecting 2025-01-01..2025-02-28 is the owner's step
(O-7).

## 4. Expected on a clone of 5433

`0034` applied, then `proyeccion_boe 2025-01-01 2025-02-28`: exit 0, 1,648 rows re-versioned
(`reparseados`), 0 failures, 11 days empty by the source. Afterwards, over current rows:
`cpv_raw` and `cpv_codigos` non-`NULL` in 1,648 of 1,648; `es_pyme` true in 882, `NULL` in 766,
false in 0; `metricas` prints the same lines before and after (money and keys unchanged).

## 5. Not done here

A2b (the detailed text CPV), A2b/A3b serving and their companions, any metric by CPV or by SME,
the chat. `0010`'s header is frozen and keeps its sentence; `01-model.md` gets a dated note.
