# Unit S7 — The `organo` payer dimension and `dominio_politica`. Design, 2026-09-22

BOE's payer, keyed on the NIF the source publishes, plus the buyer → policy-area mapping
that `04-taxonomias.md` calls *the common axis*. This is to BOE's payer what S5 is to
BDNS's, with one difference that removes a whole module and one gap that adds a whole task:
**BOE publishes a payer NIF, so there is nothing to normalise; and the L1 this dimension
must derive from does not contain the buyer at all.**

**Zero live requests were spent on this document.** Every figure comes from the 47
announcement XMLs in `tests/fixtures/boe/anuncios/`, from `boe_agent.parseo.anuncios`
applied to them, from `tests/fixtures/finalidades.json`, or from a prior measurement cited
with its date and its denominator. Nothing was written anywhere. No migration was
applied and no database was touched at all, not even read: the dev database on 5433 holds
no BOE data (`0009`–`0012` unapplied, `estado-actual.md` §Built), so a `SELECT` there would
have answered about a population that does not exist.

Implements [`storage/IMPLEMENTATION-ORDER.md`](storage/IMPLEMENTATION-ORDER.md) §S7.
Model: [`storage/01-model.md`](storage/01-model.md) §"Payer dimensions — two, unjoinable".
Mapping: [`storage/04-taxonomias.md`](storage/04-taxonomias.md) §"The common axis:
`dominio_politica` (derived)" and
[`postproceso/01-derivadas.md`](postproceso/01-derivadas.md).

---

## 1. The population, measured 2026-09-22

### 1.0 What the corpus is, and what it is not

`tests/fixtures/boe/manifiesto.json` declares three days: 2025-03-12
(46 announcements, `estado: publicado`), 2025-08-15 (1 announcement, `publicado`) and
2025-03-09 (`estado: sin_edicion`; a Sunday with no edition, which is why it carries
no announcements and is still a fixture). `tests/fixtures/boe/anuncios/` holds 47 XML
files: those 47, plus `regresion/BOE-B-2026-29418.xml`, which is a template-B regression
case held outside the day corpus and excluded from every count below.

**The fabrication is on the sell side, never the buy side.** `tests/fixtures/sustitucion_boe.py`
names its three carriers (the signature line, the awardees and the summary titles), and
its own docstring says what survives verbatim: *"Lo que se conserva verbatim […] convocatoria,
órgano concedente […] describe quién da la ayuda […] y se publica lícitamente."* The
`1. Poder adjudicador` block and `<departamento>` are untouched by any of the three
substitutions. **Every buyer figure in this document is therefore real BOE data**, which is
not true of any awardee figure in unit 8's.

Two populations, kept apart throughout, because their denominators differ by a factor of
1.6 and mixing them would misstate both:

- **Population A: all 47 announcements.** What the dimension *could* see if it were built
  from L0. Includes `Licitación` and `Otros`, which `contrato` never stores.
- **Population B: the 30 `contrato` rows** those 47 produce through
  `boe_agent.parseo.anuncios.parsear`, carrying €8,791,668.15 of
  `importe_adjudicacion`, 0 quarantines. This is the only BOE population that reaches
  L1 today, and it is the dimension's denominator.

### 1.1 The buyer, as the source publishes it

| | population A (47 announcements) | population B (30 `contrato` rows) |
|---|---:|---:|
| carries a `1. Poder adjudicador` block | 43 of 47 (91.49%) | 30 of 30 (100%) |
| `nif_organo` present | 43 of 47 (91.49%) | 30 of 30 (100%) |
| `nuts` present | 43 of 47 (91.49%) | 30 of 30 (100%) |
| distinct `nif_organo` | 26 | 18 |
| distinct `<departamento codigo>` | 15 | 12 |
| `nif_organo` failing the repo's own `dominio.nif.CIF` | 0 of 26 | 0 of 18 |
| `nif_organo` carrying a mask (`*`) | 0 of 26 | 0 of 18 |

The 26 NIFs split 13 `S` / 13 `Q` and nothing else; those are the two prefixes Orden
EHA/451/2008 assigns to state organs and to public bodies. No `A`, no `B`, no natural
person, and no mask. The mask is where the buyer side diverges from the awardee
side: `migraciones/0010_l1_contratos.sql`'s header records that 4 of 30 awardee NIFs
arrive masked (`****6603*`) and that the `*` is therefore legal in `nif_adjudicatario`. On
the buyer side the measured mask count is 0 of 26. The design does not turn that
into a CHECK (§4.3); it records it as the reason the buyer key can be a primary key at all
while the awardee's cannot.

### 1.2 The four announcements with no buyer, and what they are

The 4 of 47 without a `Poder adjudicador` block, named because "8.51%" without them is not
a finding:

| document | modalidad | `<departamento>` |
|---|---|---|
| `BOE-B-2025-29615` | Licitación | Ministerio de Ciencia, Innovación y Universidades |
| `BOE-B-2025-8980` | Otros | Ministerio de Transportes y Movilidad Sostenible |
| `BOE-B-2025-8984` | Otros | Ministerio de Transportes y Movilidad Sostenible |
| `BOE-B-2025-9002` | Licitación | Otros Poderes Adjudicadores |

**None of the four is a `Formalización contrato`.** Cross-tabulated: all 29 formalizaciones
have the block, 14 of 16 licitaciones have it, 0 of 2 `Otros` have it. So on this corpus
the population that reaches `contrato` is 100% covered and the population that does not
reach it is where the gaps are.

**That 29-of-29 gives no licence to make the column NOT NULL** (§4.3). It is two days, one of
which holds a single announcement, and the 4 misses show the block is *optional in the
template* and not absent by chance. A formalización without a buyer must be storable
(*"nothing is ever silently dropped"*) and countable.

`<departamento codigo="9207">Otros Poderes Adjudicadores</departamento>` is a
catch-all, the same shape as `regiones`'s `XXX`
and `XXXX` roots that `04-taxonomias.md` warns must not be aggregated as if they were
geography. A mapping keyed on departamento must never give `9207` a policy area.

### 1.3 The measurement that decides the grain: `nombre` and `nuts` are not functions of the NIF

`01-model.md` draws `organo(nif_organo PK, nombre, nuts, dominio_politica)`: one row per
NIF, with a name and a NUTS on it. The corpus refuses that shape.

| | population A (26 NIFs) | population B (18 NIFs) |
|---|---:|---:|
| NIFs observed under more than one `nombre` | 3 (11.54%) | 1 (5.56%) |
| NIFs observed under more than one `nuts` | 1 (3.85%) | 1 (5.56%) |
| NIFs observed under more than one `<departamento codigo>` | 0 | 0 |
| distinct `<departamento codigo>` under more than one name | 0 of 15 | 0 of 12 |

The three, in full, because the reading changes with the content:

- `Q2826000H`: *Dirección del Servicio de Gestión Económica de la Agencia Estatal de la
  Administración Tributaria* (NUTS `ES300`) and *Delegación Especial de la Agencia Estatal
  de Administración Tributaria en Cataluña* (NUTS `ES511`).
- `Q2801660H`: *ADIF - Presidencia* and *ADIF -Consejo de Administración*.
- `Q2820002J`: *Dirección General del CIEMAT* and *Secretaría General del CIEMAT*.

These are different internal units of one legal person,
each publishing under that person's single NIF, and one of them sits in a different region.
S5's `convocante_grafia` exists to catch a spelling that drifted; S7's equivalent exists
because the source's own grain is finer than its own key, which is a stronger reason
and produces the same table.

The consequence that matters: **`organo` cannot carry `nombre` or
`nuts` as scalar columns without arbitrating between real published values.** S5's answer
to a field that disagrees within one payer is `ConvocanteIncoherente`: refuse, write
nothing. *(2026-11-12, unit T1b: `ConvocanteIncoherente` no longer exists; the payer is written with
no code and listed in `incoherentes`, design `2026-11-11-unidad-t1-endurecimiento-design.md` §2.11.)*
Apply that here and 3 of 26 payers abort the whole projection on data that is
correct. So the columns move to the child table and `organo` keeps only what the corpus
shows to be single-valued per NIF. §3.2.

### 1.4 Normalising the name merges nothing, and this time it is not even insurance

The same ladder S5 ran, on the 29 distinct raw `nombre` strings of population A:

| normalisation | distinct names |
|---|---:|
| none (raw) | 29 |
| + collapse internal whitespace, strip edges | 29 |
| + case-fold | 29 |

Zero collapse. Of the 29, 1 has a trailing space (`…Instituto de Mayores y Servicios
Sociales `) and **0 contain a control character**. 5 distinct NUTS appear: `ES113`,
`ES243`, `ES300`, `ES511`, `ES618`.

S5 differs here. There, a null result still
left a normaliser to justify, because the payer had no published key and the derived key
*was* the normalised string. Here the key is `nif_organo`, published, validated by an
existing CHECK-shaped regex (`dominio.nif.CIF`), and matched exactly. A name normaliser in
S7 would change nothing about the key; at most it would decide whether two spellings
count as one grafía. On a corpus where whitespace and case merge 0 of 29 that decision has
no population, so **S7 ships no normaliser and no new `dominio/` module**. §3.1.

### 1.5 The mapping's two sides, and what the repository actually holds

`04-taxonomias.md` specifies *"a small, stable, auditable mapping of ~22 state buyers
against 21 policy areas, published as data"*. Measured against what this repository holds:

- The 21 policy areas exist as data and are not invented. `tests/fixtures/finalidades.json`
  is a 21-element array with ids 1–21 and Spanish descriptions, and S1 loads the same
  array into the `finalidades` table. Both readable today. Ids 1–21, contiguous, no
  `0`, which §3.4 uses.
- The ~22 state buyers are listed nowhere. Not in `04-taxonomias.md`, not in
  `00-decisions.md`, not in `postproceso/01-derivadas.md`, not in `IMPLEMENTATION-ORDER.md`
  §P1. The number 22 appears; the 22 names do not. This design does not supply them,
  and §6's DS7-5 says who does.
- The corpus supplies a candidate key and its cardinality instead. 15 distinct
  `<departamento codigo>` over 47 announcements, 12 over the 30 contract rows. That is the
  right order of magnitude for "~22"; 26 órgano NIFs over two days is not, and the NIFs
  are sub-units that will keep arriving (*Intendencia de Madrid*, *Jefatura de la Sección
  Económico-Administrativa 26 - Base Aérea de Zaragoza*). §3.3.

One sentence of `04-taxonomias.md` is an authorised mapping row: *"a
contract let by Ministerio de Sanidad is health spending whatever it purchased"*. Against
`finalidades` that is `4335 → 9 (SANIDAD)`. It is the only row this document is willing
to write, and it is written because the spec wrote it. §3.4.

### 1.6 The buyer money, by departamento — so the mapping's stakes are visible

Population B, 30 rows, €8,791,668.15, 12 departamentos:

| `codigo` | departamento | rows | `importe_adjudicacion` | NIFs |
|---|---|---:|---:|---:|
| 9586 | Transportes y Movilidad Sostenible | 4 | €1,974,573.95 | 3 |
| 4110 | Cultura | 1 | €1,288,142.90 | 1 |
| 5140 | Hacienda | 4 | €1,102,817.58 | 1 |
| 9585 | Presidencia, Justicia y Relaciones con las Cortes | 2 | €942,354.04 | 2 |
| 9590 | Educación, Formación Profesional y Deportes | 5 | €784,926.84 | 1 |
| 6110 | Defensa | 4 | €719,904.21 | 2 |
| 9575 | Transición Ecológica y Reto Demográfico | 2 | €686,251.21 | 1 |
| 9579 | Inclusión, Seguridad Social y Migraciones | 1 | €627,792.00 | 1 |
| 7320 | Interior | 4 | €259,371.82 | 3 |
| 9565 | Ciencia, Innovación y Universidades | 1 | €219,345.00 | 1 |
| 4335 | Sanidad | 1 | €116,188.60 | 1 |
| 9573 | Trabajo y Economía Social | 1 | €70,000.00 | 1 |

Two days, 30 contracts. This table illustrates the shape and is not a distribution:
the single largest row is one contract, and the whole corpus is 0.25% of the ~12,200
announcements `00-decisions.md` §17 estimates for 2025. It appears because it makes the
size of the mapping's decision concrete: one unmapped departamento can be a quarter of the
money on a two-day corpus, which is exactly why the unmapped share must be a published
quota and not a null (§3.4).

### 1.7 The fact that reorganises the unit: L1 has no buyer

**`contrato`, the L1 that decision 16 left standing, carries no buyer field of any kind.**
Not `nif_organo`, not `organo_raw`, not `nuts`, not `cpv`. Verified in
`migraciones/0010_l1_contratos.sql` (columns: `version_id`, `documento_id`, `lote`,
`adjudicatario_raw`, `nif_adjudicatario`, `importe_adjudicacion`, `fila_hash`, plus the six
lineage columns) and in `boe_agent.parseo.anuncios.Contrato`, whose `_fields` are pinned
closed by `tests/parseo/test_anuncios.py::TestL1NoLlevaNadaDeLaPuja` and whose table's
columns are pinned closed by `tests/db/test_contratos_esquema.py::TestLaTablaNoTieneColumnaParaLaPuja`.

`anuncio` and `lote`, the two tables `01-model.md` draws with `nif_organo` on them and the
two `estado-actual.md` still credits unit 8 with building, do not exist. Decision 16's
reaffirmation collapsed them into `contrato`, and the buyer fell out with the bid fields
that decision was about. Nothing recorded the loss, because nothing tested for it.

So S5's sentence *"a `GROUP BY` over current `concesion`"* has no counterpart here until
something puts the buyer into L1. **S7 is therefore two units of work wearing one name**,
and §3 says which half is which.

---

## 2. Derived and recomputable, not versioned — unchanged from S5

**Decision: `organo` follows `convocante` exactly**: a `GROUP BY` over current `contrato`,
maintained by upsert, never `DELETE`d, never `TRUNCATE`d, no network, not versioned, no
`content_hash`, no `valid_from`/`valid_to`, no tombstone.

The argument is S5's §2, and every clause of it transfers without alteration: the history
of a buyer is already the history of the `contrato` rows it appears on; a tombstone would
record something that does not happen (a buyer does not disappear from BOE, it stops
appearing among current rows, which is visible as its count falling to zero); and a second
dated copy of the same facts is a second thing that can drift.

Taken from `db/convocantes.py` rather than re-invented, for S5's stated reason that a
second projection reasoning about them again is a second chance to get them wrong: the
`pg_advisory_xact_lock` that serialises projections, the shrink guard counting
`min(before, after)` survivors, the empty-result-is-an-error with no flag to skip it, money
summed in `Decimal` and never `float`, the coverage denominator measured by its own
query rather than as the sum of the numerator, the `ON CONFLICT DO UPDATE` that names its
columns rather than trusting `EXCLUDED`, and every tie broken in Python by code-point order
and never by `ORDER BY`. Those six are review findings already paid for on the sibling
(`9277ecd`); repeating the review is cheaper than repeating the findings.

Where it differs from S5: `convocante` had no published key, so §3 of that
design was a normaliser. `organo` has one. That removes the normaliser, removes the
`dominio/` module, removes the generated `clave` column on the parent table, and removes
the entire class of question *"did the key merge two things it should not have?"*, because
the key is the string BOE published, compared for equality. The child table stays, for the
reason §1.3 measures: the finer grain is in the source and not in the spelling.

---

## 3. What S7 builds

### 3.1 Half one: the buyer reaches L1

**Decision: extend `parseo/anuncios.py` to extract the buyer, add nullable buyer columns to
`contrato` in `0013`, and let `db/contratos.py` persist them.** Recommended over the two
alternatives.

The buyer is in the XML, in two places, both stable across the corpus:

```
<departamento codigo="9586">Ministerio de Transportes y Movilidad Sostenible</departamento>
…
<dt>1. Poder adjudicador: </dt>
  <dt>1.1) Nombre: </dt>                          <dd>Dirección General de Carreteras.</dd>
  <dt>1.2) Número de identificación fiscal: </dt> <dd>S2817015G.</dd>
  <dt>1.8) Código NUTS: </dt>                     <dd>ES300.</dd>
```

The `1.x` block is read by the label and never by the root `1`. That anchoring rule is
already stated in `parseo/anuncios.py`'s docstring and implemented by `_bloque`/`_PAR`, so
the extraction is four more calls to functions that exist and adds no second parser.

Five columns on `contrato`, all nullable, all added by `ALTER TABLE` in `0013`:
`nif_organo`, `organo_raw`, `nuts_organo`, `departamento_codigo`, `departamento_raw`.
The column is `nuts_organo` because `01-model.md`'s `lote.nuts` is the *place of performance*, a
different fact, and a bare `nuts` on the contract row would be read as that one.

Two consequences:

1. `PARSER_VERSION` moves (`anuncios_l1/2` → `/3`) and every `fila_hash` changes, so a
   re-projection re-versions every row. That is `fila_hash` doing its job, and today the
   cost is exactly zero rows, because `0010` is applied to no
   persistent database and no BOE day has ever been projected. Unit 6 measured 7 seconds to
   re-project a month. `l0_documentos` holds the exact bytes; no re-fetch.
2. A re-projection is required before the dimension means anything. It is a
   prerequisite of the first real `comandos.organos` run and not of this unit's tests.

The two rejected alternatives:

| | verdict |
|---|---|
| Build `organo` from **L0**: S7 re-reads `l0_documentos` and parses the buyer itself | **Rejected.** It writes the buyer extraction a second time, in a second layer, with nothing forcing the two to agree, the defect that `db/contratos.py`'s own `RESTRICCION_GRANO_CUARENTENA` comment records this project already paying for once. It would also make `organo` the only dimension derived from L0, so the coverage question changes from *"is every current L1 row covered?"* to *"is every L0 document covered?"*, which is a different and weaker claim about a population `contrato` does not hold. Its one genuine advantage is recorded: it would see the 14 licitaciones' buyers too. |
| **Edit `0010` in place** to add the columns, since it is applied nowhere | **Rejected**, as a policy call. `0010` was legally edited once (2026-09-17, the `ofertas_recibidas` removal) and `estado-actual.md`'s justification for that rested on a claim about `0007`/`0008` that PROGRESS §20 later found to be **wrong since 2026-09-14**. An `ALTER TABLE` in a new numbered file leaves an auditable record of when the buyer arrived; an in-place edit leaves none, and the licence to do it depends on a fact about the world that this repository has already misremembered once. |

### 3.2 Half two: the grain

```
organo                            -- one row per published buyer NIF
  nif_organo          text PRIMARY KEY      -- the source's own key. No normaliser.
  departamento_codigo text                  -- nullable; refused, never arbitrated (§4.2)
  dominio_politica    integer NOT NULL      -- DERIVED. 0 = not mapped (§3.4)
  contratos_vigentes  integer NOT NULL      -- DERIVED, recomputed whole
  importe_adjudicacion_vigente numeric NOT NULL
  grafias             integer NOT NULL

organo_grafia                     -- every observed (nombre, nuts, departamento) of that NIF
  nif_organo              text -> organo(nif_organo)   -- a real FK; both tables are ours
  organo_raw              text NOT NULL   verbatim
  nuts_raw                text            verbatim; NULL = not published
  departamento_codigo_raw text            verbatim; NULL = not published
  departamento_raw        text            verbatim; NULL = not published
  clave_grafia            text GENERATED  the four raw values, \x1F-joined, \x1E for absent
  veces                   integer NOT NULL   current `contrato` rows; 0 when retained
  PRIMARY KEY (nif_organo, clave_grafia)
```

Three notes, each on something a reader would otherwise propose:

- No generated `clave` on `organo`. `nif_organo` is a single non-null text column and is
  the primary key directly. S5 needed a generated column because two of its three key
  columns were nullable and Postgres treats nulls as distinct; that problem does not exist
  here, and importing the machinery anyway would be cargo.
- `organo_grafia` keeps the generated `clave_grafia`, with S5's `\x1F`/`\x1E` encoding,
  for S5's reason: the grain is a tuple with nullable members and a four-column `PRIMARY
  KEY` would constrain nothing on exactly the rows that are already fragile (4 of 47
  announcements publish neither name nor NUTS). The two separator constants are
  imported from `dominio/convocante.py` rather than re-declared; §6 R2 records that
  they have outgrown that module's name.
- `organo_grafia` carries the control-character CHECK that `0012` gave only to
  `convocante`'s normalised columns (see §4.5). *(Added 2026-12-27, PROGRESS.md §134: `0047`
  narrows the four CHECKs to `\x1F` and `\x1E` and renames them `…_sin_marcas`.)*

### 3.3 `dominio_politica` is keyed on the departamento, not on the NIF

**Decision: the published mapping's left-hand side is `<departamento codigo>`; `organo`
still carries the resulting `dominio_politica` per NIF, derived through its departamento.**

Three measurements decide it, all in §1.1 and §1.3:

1. Cardinality. 15 departamentos against 26 NIFs on the same 47 announcements, and the
   NIFs are sub-units that proliferate while the departamentos are ministries. `04-taxonomias.md`
   promises *"~22 state buyers"* and bounds its own error on that basis: *"For a 99.5%
   state-level corpus with ~22 buyers the error is bounded and inspectable."* A mapping
   keyed on órgano NIFs would be an open-ended list that goes stale the
   month a new *Jefatura de Sección Económico-Administrativa* lets a contract.
2. It is a function. 0 of 26 NIFs appear under two departamento codes, and 0 of 15
   codes appear under two names. So the NIF → departamento → domain composition is
   well-defined on the corpus, and where it stops being one the projection refuses (§4.2).
3. It is the layer the mapping's own stated limitation is written at. *"Hacienda
   procures IT for the whole administration; Defensa builds housing"*: that sentence is
   about ministries. An órgano-keyed mapping would repeat the same ministry's decision 3
   times for Interior and 4 for Defensa, with three and four chances to disagree with
   itself.

`dominio_politica` therefore **does not go on `contrato`**, although `01-model.md` draws it
on `anuncio`. A derived, mapping-dependent value denormalised onto an append-only versioned
row would make `fila_hash` a function of the mapping: editing one CSV line would
re-version every contract of that ministry, and `01-derivadas.md`'s promise that *"a
mapping change is a re-run, not a re-ingest"* would become false in the one place it is
most expensive. The contract reaches its domain by joining `nif_organo` to `organo`. §7
records what that join cannot do.

### 3.4 The mapping as data: file, format, codomain, and the explicit unknown

**Format and location: `src/boe_agent/datos/dominio_politica.csv`, loaded by
`src/boe_agent/dominio/dominio_politica.py` with stdlib `csv`.**

```csv
departamento_codigo,departamento_nombre,finalidad,nota
4335,Ministerio de Sanidad,9,"04-taxonomias.md: «un contrato de Sanidad es gasto sanitario»"
```

- CSV over a Python dict literal, which was the other candidate. `01-derivadas.md`
  requires both mappings be *"published as data alongside the code, not logic buried in a
  function"*. A `dict` in a `.py` file is data a programmer can edit; a CSV is data the
  owner can edit, diff line-by-line in a review, and hand to somebody who will never run
  `uv`. The cost is a file-read at import and a parse the `dict` would not need. `csv` is
  stdlib, so it is not a dependency, and 22 rows is not a performance question.
- `src/boe_agent/datos/` is new and is a package data directory, which
  `03-entidades.md` §Mapping notes does not exist today (*"there is no data directory
  anywhere in this repository"*). Hatchling's `packages = ["src/boe_agent"]` ships
  non-Python files under the package, so no `pyproject.toml` change is needed, a claim
  that Task 3 verifies. P1's `tipo_entidad` curated list gets the same
  directory when it is built, which is the second reason to create it deliberately now
  rather than incidentally.
- `departamento_nombre` and `nota` are documentation columns. The loader keys on
  `departamento_codigo` alone and must never match on the name, per `00-decisions.md`
  decision 2's ban on name matching. They exist so a human reviewing a mapping diff can see
  what they are approving.
- The codomain is `finalidad`'s integer id, not free text. This is the unit's second
  contrary-to-spec call (`01-model.md` says `dominio_politica text`). The whole purpose of
  the column is a common axis with `concesion.finalidad`, which is an `int` referencing
  `finalidades`. If one side is `9` and the other is `'SANIDAD'`, every cross-ledger query
  needs a translation step, which is the failure `storage/README.md`'s naming rule
  exists to prevent (*"needs a translation step someone can get wrong"*). Storing the id
  also means the 21 labels have exactly one home, the one S1 already loads.
- Unmapped is `0`, an explicit value, and it is counted. `finalidades`'s ids are 1–21
  (measured, `tests/fixtures/finalidades.json`), so `0` is outside the taxonomy and cannot
  collide. `dominio_politica` is `NOT NULL` with `CHECK (dominio_politica >= 0)` and
  no `BETWEEN 0 AND 21`: closing the set inside a frozen migration is DS5-4's mistake, and
  what replaces it is the command publishing the distinct-value count. P1's *"an explicit
  unknown, not a null that disappears"* is satisfied by the sentinel together with the quota.
  `finalidades` already holds `21 INFORMACIÓN NO DISPONIBLE` and `19 SIN INFORMACION
  ESPECIFICA`; reusing either would conflate *"BDNS published no code"* with *"our mapping
  has no row"*, which are different facts with different owners.
- No FK to `finalidades`. That table is versioned with several rows per id, so there is
  no single row to reference; `04-taxonomias.md` records the same reason for
  `regiones.id_padre`.

**What S7 ships in that file: the mechanism, and one row.** `4335 → 9`, because
`04-taxonomias.md` writes that mapping out in prose. **The remaining departamentos are not
written from the model's memory**, and the file is not padded to look complete. An
11-of-12-unmapped first run printing `1/12 [órganos vigentes]` is the honest state of a
mapping nobody has filled, and it is visible. DS7-5 hands the filling to the owner.

### 3.5 Where the recompute lives

**Decision: an eleventh entry point, `python -m boe_agent.comandos.organos`**, with
`AGENTS.md` and `arquitectura.md` updated in the same commit, for S5 §4.4's three reasons
unchanged (one entry point per unit; a command named for one dimension must not silently
maintain another; two dimensions' guards must not share a failure domain).

**One mechanical difference from S5, and missing it makes the task untestable.**
`tests/apoyo/test_puntos_de_entrada.py`'s `NUMEROS` map is
`{"five": 5 … "nine": 9, "ten": 10}`, which stops at ten. S5's plan could say "no test
change is needed" because `ten` was already there. Here the map must gain `"eleven": 11`,
so the test file is edited *and* `AGENTS.md` is edited, and the order matters: the guard
must be observed failing with `ten` against eleven entry points before either edit, or
neither is tested. §5 C9.

---

## 4. The guards, and what each refuses

### 4.1 Coverage: two denominators, not one

The coverage claim mirrors S5's C1 and inherits its correction: after a recompute, **every
current `contrato` row with a non-null `nif_organo` has a row in `organo`**, and the
command prints `numerator/denominator [population]` with the denominator measured by its
own query.

But `nif_organo` is nullable (§1.2), so there are two quotas and they must not be one:

- buyers covered: current `contrato` rows with a non-null `nif_organo` that resolve to
  an `organo` row / current `contrato` rows with a non-null `nif_organo`. Expected 100% by
  construction. Its mutation is C1's.
- rows with a buyer at all: current `contrato` rows with a non-null `nif_organo` /
  all current `contrato` rows. Expected `30/30` on the fixture corpus and not
  expected to stay there. This is the quota that makes the 4-of-47 population visible the
  day a formalización arrives without a block.

Collapsing them into one line would publish 100% on a table where a tenth of the rows had
no buyer, because the rows without one would have left both numerator and denominator
together, the exact defect that review finding `9277ecd` fixed on `convocante`'s coverage.

### 4.2 `departamento_codigo` is refused, never arbitrated

S5's `ConvocanteIncoherente`, one field over: two current `contrato` rows sharing a
`nif_organo` and carrying two different non-null `departamento_codigo` raise
`OrganoIncoherente` and **write nothing**. Measured 0 of 26 and 0 of 18. *(2026-11-12, unit
T1b: no longer refused. The buyer is written unmapped and listed in `incoherentes`; design
`2026-11-11-unidad-t1-endurecimiento-design.md` §2.11.)*

The threshold is *any* disagreement, for S5's stated reason: there is no distribution to
calibrate on, and picking one in silence would publish a policy-domain attribution (money
attributed to a ministry) that nobody checked. It is exactly the kind of quantity that is
0 until the month it is 1, and when it is 1 the right answer is a person looking at it.

*(2026-10-25, `PROGRESS.md` §76: it was 1 when March–June 2025 went in. `S2800568D` carries
`9589` (Ministerio de Economía, 2 contracts) and `9595` (Transformación Digital, 1 contract),
and neither code has a CSV row, so both give `dominio_politica = 0`. The owner narrowed the
rule: `OrganoIncoherente` fires only when the codes lead to **different domains**. When they
lead to one, the buyer is written with `departamento_codigo` NULL and that domain (taken from
the codes, never `dominio_de(None)`), its codes stay in `organo_grafia`, and the command
prints `con varios departamentos del mismo dominio: n/m [órganos vigentes]` with one line per
NIF. No view reads `organo.departamento_codigo`; they read `dominio_politica`.)*

*(2026-11-12, unit T1b: no longer refused. The buyer is written unmapped (domain 0, no
department) and listed in `incoherentes`, with its own quota; design
`2026-11-11-unidad-t1-endurecimiento-design.md` §2.11.)*

**`organo_raw` and `nuts_raw` are explicitly *not* under this rule** (§1.3): they disagree
on 3 of 26 and 1 of 26 respectively, legitimately, and refusing there would abort the
projection on correct data. They live in `organo_grafia`, one row per observed combination,
and `grafias > 1` is the instrument that reports it.

### 4.3 Nothing is dropped, and the NOT NULLs are chosen against the corpus

- `contrato.nif_organo` is nullable. 29 of 29 formalizaciones have one, and 4 of 47
  announcements prove the block is optional in the template. A formalización without a
  buyer is stored with a null buyer and counted by §4.1's second quota, and it is not
  quarantined. Adding a `sin_organo` invariant would mean editing `0010`'s closed
  `contrato_cuarentena_invariante_conocido` set, and the house rule for a *hard* invariant
  is "no awardee, count mismatch, unknown heading": a missing buyer is none of those, and
  the award is still fully usable without it.
- `contrato.nif_organo` gets no CHECK against `dominio.nif.CIF`, although 26 of 26
  match it. The buyer side is not masked today; the awardee side is, 4 of 30, and
  `0010`'s header says at length why copying `0007`'s mask CHECK there would have rejected
  real rows. A format CHECK frozen into `0013` on the strength of two days would be the
  same bet in the same place. What it gets instead is `nif_organo <> ''` (the house's
  "an empty value is not a datum" rule) and a published count of rows whose buyer NIF does
  not match `CIF`, so a malformed one is reported on the first run that sees it.
- `organo.dominio_politica` is `NOT NULL`, because its unknown is a value (§3.4).
- Never `DELETE`, never `TRUNCATE`. A buyer that stops appearing keeps its row with
  `contratos_vigentes = 0`, `importe_adjudicacion_vigente = 0` and its grafías intact.

### 4.4 Money is `Decimal`, and the CHECK says "this is a number"

`importe_adjudicacion_vigente numeric NOT NULL` with `0012`'s three-part CHECK copied
literally: `>= 0 AND <> 'NaN' AND < 'Infinity'`. `0010`'s header records
measuring `'NaN'::numeric > 0` as `true` on this project's own Postgres 16, one NaN row
NaN-ing the table's `sum()`, and `x = x` failing as a guard because `NaN = NaN` is `true`
in `numeric`. The sum is accumulated in Python as `Decimal`, never `float`, per review
finding `9277ecd`.

### 4.5 S5's open finding F6, folded into `0013`

**Recommendation: fold it in. One migration, `0013_organos.sql`, not two.**

The finding is real and verifiable in the file: `0012` gives `convocante` a
`convocante_niveles_sin_control` CHECK over its three normalised level columns, and gives
`convocante_grafia`'s four raw columns **no equivalent**: `grep CONSTRAINT
migraciones/0012_convocantes.sql` shows `convocante_grafia_nivel{1,2,3}_no_vacio` and
`convocante_grafia_veces_no_negativas` and nothing about control characters. A `\x1F` or
`\x1E` inside a raw level would be absorbed by `clave_grafia`'s generated encoding and two
different raw triples could produce one key, silently, in the table whose entire job is to
retain what the source published.

Why one file and not two, given that two looks tidier:

- A migration is the unit of freezing, not the unit of topic. `0013` and `0014` applied
  in the same first run freeze at the same instant and are never separable afterwards, so
  splitting buys an ordering nobody can exercise.
- It is one `ALTER TABLE … ADD CONSTRAINT` on a table nothing has ever written to. The
  fix is smaller than the header explaining why it is in a separate file.
- A finding in its own file is a finding that can be deferred. It has been open since
  the S5 review; folding it into the migration this unit must ship anyway is what closes it.

*(Added 2026-12-27, PROGRESS.md §134.)* The CHECK written here refused all of `\x00`-`\x1F`, wider
than the finding, which is about the two marks. XML allows a tab and both line breaks inside a
name, so a BOE announcement with one would have stopped the buyer dimension on every run. `0047`
keeps the guard for the two marks and lets the rest in.

`0012` is not edited, and must not be. The CHECK is added by `0013`.

---

## 5. Done when — falsifiable, each with its mutation

Every criterion is a query or a test that can go red, and each names the mutation that must
make it go red. **A criterion whose mutation has not been run is not a criterion**, and
S5's execution found three of its own mutations failing to bite (PROGRESS §20).

| # | Criterion | Mutation that must turn it red |
|---|---|---|
| **C1** | Buyer coverage is 100% and carries its denominator. After a recompute, `SELECT count(*) FROM contrato c WHERE c.valid_to IS NULL AND c.nif_organo IS NOT NULL AND NOT EXISTS (SELECT 1 FROM organo o WHERE o.nif_organo = c.nif_organo)` returns **0**, and the command prints `30/30 [contratos vigentes con órgano]`. The denominator comes from its own `SELECT`, never from the numerator's sum. | Add `AND nif_organo <> 'S2817015G'` to the projection's aggregate `WHERE`: 1 of 30 rows is orphaned and C1 fails. Second mutation: make the denominator `sum(veces)` over the aggregate: the excluded row leaves numerator and denominator together, the quota reads 29/29 = 100%, and a test asserting the denominator equals an independent `count(*)` must fail. |
| **C2** | The two coverage quotas are two. The command prints buyer-coverage **and** rows-with-a-buyer separately, each with its own denominator and population name. On a corpus seeded with one buyer-less row: `29/29` and `29/30`. | Merge the two lines into one → the second quota's test fails. Delete the buyer-less row from the seed → both read 30/30 and the test asserting they *differ* on that fixture fails, which is why the fixture carries the row. |
| **C3** | The key is the published NIF and nothing is folded. Two `contrato` rows whose buyer names differ (`ADIF - Presidencia`, `ADIF -Consejo de Administración`) under one NIF produce **one** `organo` row with `grafias = 2`; two rows with different NIFs produce two `organo` rows however similar their names. | Key `organo` on `organo_raw` instead of `nif_organo` → the first assertion fails (2 rows where 1 is expected). Add any name normalisation that folds two distinct NIFs → the second fails. |
| **C4** | `nombre` and `nuts` are not on `organo`. `information_schema.columns` for `organo` contains neither, and `Q2826000H`'s two names and two NUTS (`ES300`, `ES511`) are both retained, in `organo_grafia`, under one `organo` row. | Add `nombre text` to `organo` and populate it with any single observed value → the `information_schema` test fails. Keep only the first-seen grafía → the retention test fails and `grafias` reads 1 where the corpus shows 2. |
| **C5** | `departamento_codigo` is refused, never arbitrated. Two current `contrato` rows with one `nif_organo` and two different non-null `departamento_codigo` raise `OrganoIncoherente` and **write nothing**. | Replace the raise with `max(...)` → the test fails *and* its sibling asserting the row count is unchanged fails. Assert on the database, not only on the exception. S5's Task 4 mutation 5 survived exactly that weakness. *(2026-10-25, §76: refused only when the codes lead to different `dominio_politica`; codes of one domain write a NULL department, §4.2.)* *(2026-11-12, unit T1b: no longer refused. The buyer is written unmapped and listed in `incoherentes`; design `2026-11-11-unidad-t1-endurecimiento-design.md` §2.11.)* |
| **C6** | An unmapped buyer yields an explicit unknown that is counted. A departamento with no CSV row gives `dominio_politica = 0`, the row exists, and the command prints the mapped share as `1/12 [órganos vigentes]`. | Make the loader return `None` for a missing key and the column nullable → the NOT NULL test fails. Delete the mapped-share line from the report → its test fails (a deleted report survives every numeric mutation). Swap `[órganos vigentes]` for `[contratos vigentes]` on that line → the population test fails: 1/12 and 1/30 are different claims. |
| **C7** | The mapping is data, and the loader keys on the code. `dominio_politica.csv` parses, its `finalidad` values are ids the `finalidades` array holds, and a row whose `departamento_nombre` is changed to nonsense still maps; the name is documentation. | Make the loader match on `departamento_nombre` → the renamed-row test fails. Put `finalidad = 99` in the CSV → the "every codomain value is a real `finalidad` id" test fails. |
| **C8** | Never `DELETE`, never `TRUNCATE`; a shrunken or empty dimension is refused. A buyer whose rows leave the current set keeps its row with both counters at zero and its grafías; below `UMBRAL_MERMA_ORGANOS`, `DimensionMenguada`; on an empty aggregate, `DimensionVacia`; neither has a flag to skip it. | Delete rows absent from the new aggregate → the retain-at-zero test fails. Set the threshold to `0.0` → the shrink test fails. Change the refusal message to drop `[órganos vigentes]` → the message test fails, per `pruebas.md`'s rule that the sentence the operator reads is mutated. |
| **C9** | `AGENTS.md`'s entry-point count is the real one. `tests/apoyo/test_puntos_de_entrada.py` passes with **eleven**, and its `NUMEROS` map holds `eleven`. | With `comandos/organos.py` written and before either edit, the guard must be **observed failing**: first with `KeyError`/mismatch because `NUMEROS` stops at `ten`, then with `AGENTS.md` still saying `Ten`. Reverting either afterwards must fail it again. |
| **C10** | The buyer survives the round trip into L1. After projecting `2025-03-12` from the fixtures, `contrato` holds 30 current rows and their `nif_organo` values are the 18 the XML publishes; re-projecting the same bytes with the same `PARSER_VERSION` writes **zero** rows. | Drop `nif_organo` from `guardar_contrato`'s `INSERT` → the round-trip test fails. Leave `PARSER_VERSION` at `anuncios_l1/2` while adding fields to `Contrato` → the test asserting the version moved fails, and with it the claim that a re-parse is detectable. |
| **C11** | `0012`'s gap is closed and `0012` is untouched. A `convocante_grafia` row with `\x1F` in a raw level is rejected by name; `git diff` shows `0012_convocantes.sql` unchanged and `tests/db/test_migraciones.py -m db` stays green. | Drop the new CHECK from `0013` → the rejection test fails. Edit `0012` instead → the checksum runner raises `MigracionAlterada`, which is the guard proving the fix had to go in `0013`. |

**Every figure in this table is the fixture corpus's and will move.** 30, 18, 12 and 1/12
appear in this document and in the plan's expected output; the assertions compare against
the projection's own input counts, never against the literals.

---

## 6. Decisions

### Irreversible — take these before `0013` is first applied

Every command applies pending migrations first, so **the first run of
`python -m boe_agent.comandos.organos` freezes `0013` forever**, and because `0009`–`0012`
are still unapplied, it freezes those four with it. The checksum covers the whole file,
comments included.

- **DS7-1. The buyer reaches L1 through the parser and `0013`'s `ALTER TABLE`** (§3.1),
  rather than S7 parsing L0 itself or `0010` being edited in place.
  **Cost of the chosen side:** `PARSER_VERSION` moves and every `contrato` row re-versions
  on the next projection (zero rows today); five nullable columns on a table `0010`'s tests
  pin closed, so those tests move in the same commit.
  **Cost of the L0 side:** a second, unsynchronised definition of the buyer extraction, and
  a dimension whose coverage is measured against a population L1 does not hold.
  **Cost of editing `0010`:** no audit record of when the buyer arrived, on a licence that
  depends on a fact this repository has already misremembered once.
  **Recommendation: as chosen.**
- **DS7-2. `organo` carries neither `nombre` nor `nuts`** (§1.3, §3.2), against
  `01-model.md`'s sketch. **Cost of the chosen side:** `01-model.md` must be amended, and
  "the buyer's name" becomes a query over `organo_grafia` instead of a column.
  **Cost of the other side:** 3 of 26 NIFs have two names and 1 has two NUTS, so the
  scalar column either arbitrates silently or aborts the projection on correct data.
  **This is an owner decision only in that it edits the spec**; the measurement makes it
  one-sided. **Recommendation: two tables, amend `01-model.md` in the same unit.**
- **DS7-3. `dominio_politica` is keyed on `<departamento codigo>`, not on `nif_organo`**
  (§3.3). **Owner decision.** **Cost of the chosen side:** the mapping is one level coarser
  than the dimension, so a ministry whose órganos genuinely differ in domain cannot be
  split without re-keying; and it depends on the NIF → departamento function holding, which
  is measured on 47 announcements over two days.
  **Cost of the NIF side:** a mapping list with no natural bound, 26 rows after two days,
  stale the month a new sub-unit lets a contract, and `04-taxonomias.md`'s bounded-error
  argument no longer applies, because it is stated for ~22 buyers.
  **Recommendation: departamento**, with the refusal of §4.2 as the tripwire for the day
  the function breaks.
- **DS7-4. `dominio_politica` is `integer NOT NULL`, the `finalidad` id, `0` for
  unmapped** (§3.4), against `01-model.md`'s `text`. **Owner decision.**
  **Cost of the chosen side:** a magic `0` in a frozen schema, which is a sentinel-as-value
  and the shape `0007` taught against for `nivel3`; a reader needs the CHECK's comment to
  know what `0` means.
  **Cost of `text`:** the common axis stops being a join and becomes a translation between
  `9` and `'SANIDAD'`, which is the failure `storage/README.md`'s naming rule names; and
  the 21 labels get a second home.
  **Cost of nullable instead of `0`:** P1 asks for *"an explicit unknown, not a null that
  disappears"*, and a null disappears from every `GROUP BY` that does not ask for it.
  **Recommendation: `integer NOT NULL`, `0` = unmapped, `CHECK (>= 0)` and no upper
  bound**, with the distinct-value count published so a 22nd area is reported rather than
  fatal.
- **DS7-5. S7 ships the mechanism and one mapping row; the owner fills the rest.** §3.4.
  **Owner decision, and the only one here that is about content rather than shape.** The
  ~22 buyers are named in no spec in this repository, so writing them would mean writing
  them from the model's memory of Spanish ministries, which is the failure mode
  `AGENTS.md` forbids in its own words (*"Never reuse a measured number from memory"*),
  applied to a mapping instead of a number. **Cost of the chosen side:** the first run
  reports `1/12` mapped and the common axis is not usable until the file is filled.
  **Cost of filling it here:** an unaudited mapping that looks authoritative, attributing
  real money to policy areas nobody approved, in a file whose whole justification is that
  it is *auditable*. **Recommendation: ship the mechanism and `4335 → 9`; the owner writes
  the rest, or P1 does with the owner's sign-off, one CSV line per approval.**
- **DS7-6. The eleventh entry point** (§3.5). Irreversible only in that `AGENTS.md`'s
  architecture claim changes and a command name is a public surface.
  **Recommendation: take it.**
- **DS7-7. S5's F6 goes into `0013`, not its own file** (§4.5).
  **Recommendation: fold it in.** **Cost:** `0013`'s header has to explain a constraint on
  a table this unit otherwise does not touch. **Cost of a separate `0014`:** an ordering
  nobody can exercise, and one more file that can be deferred again.

### Reversible

- **R1. Whether `organo` carries money and counts at all.** `importe_adjudicacion_vigente`
  and `contratos_vigentes` are denormalised and recomputed whole. `entidad` and
  `convocante` both carry counts, so the precedent is for it; dropping them is an
  `ALTER TABLE` in a new migration.
- **R2. `SEPARADOR`/`AUSENTE` live in `dominio/convocante.py` and S7 imports them.** They
  are the house's key encoding now, used by two dimensions, and the module is named for
  one of them. Moving them to their own `dominio/` leaf is a small change with its own
  mutation and is not this unit's; re-declaring them here instead would be a second
  definition, which is worse than a misleading import.
- **R3. `UMBRAL_MERMA_ORGANOS`.** `db/convocantes.py` uses 0.8 and says in its own comment
  that agreement with other modules' thresholds is coincidence, not policy. 18 buyers is a
  far smaller population than 421 payers, so the same proportion is a much smaller absolute
  floor. Recommended: start at 0.8 and record the first real run's number.
- **R4. Whether `organo_grafia` keeps `veces`.** Kept for symmetry with `entidad_nombre`
  and `convocante_grafia`; nothing in this unit reads it, and it is the input a
  "preferred spelling" rule would need.
- **R5. Whether the mapping is also loaded into a table.** Today it is read from CSV in
  Python at projection time and written onto `organo`. A `dominio_politica_mapa` table
  would let SQL join it and would need a loader, a shrink guard and a migration, for ~22
  rows recomputed on every run. YAGNI: not now, cheap later.
- **R6. Reading the aggregate in SQL versus the rows in Python.** Recommended: `GROUP BY
  nif_organo, organo_raw, nuts_organo, departamento_codigo, departamento_raw` in SQL and
  fold in Python, mirroring `db/convocantes.py::_agregado_de_l1`.

---

## 7. What this design cannot prove

- Two days, 47 announcements, 30 contracts: 0.25% of one year. `00-decisions.md` §17
  estimates ~12,200 BOE 5A records for 2025. Every cardinality here (26 NIFs, 18, 15
  departamentos, 12) is what two days held. The claim that departamentos are ~22 and órgano
  NIFs are unbounded is an *argument from the shape of the names*, corroborated by a
  ratio measured on two days, not a projection anybody can check.
- The NIF → departamento function has 47 observations. 0 of 26 NIFs under two
  departamentos is the measurement DS7-3 rests on. It is exactly the kind of quantity that
  is 0 until it is 1, which is why §4.2 refuses rather than arbitrates. The
  refusal is a designed outcome.
- The buyer has never been in L1, so the round trip has never happened. C10 is a
  specification of a test, on a table that no BOE day has ever been projected into on any
  persistent database. Unit 8's own figures came from throwaway containers, and so will
  these.
- `dominio_politica` will be almost entirely unmapped when this unit closes, by
  decision (DS7-5). The mechanism can be tested; the *mapping* cannot be evaluated at all
  until somebody writes it, and its quality is not a property of any code this unit ships.
  A green C6 says the unknown is explicit and counted. It says nothing about whether
  Hacienda's IT procurement belongs in Hacienda's domain, which `04-taxonomias.md` already
  says it does not, and which no test can catch.
- The `Licitación` buyers are visible and are deliberately not collected. 14 of the 16
  licitaciones carry a full `Poder adjudicador` block, and S7 will not store them, because
  `contrato` holds formalizaciones only. That is a real loss of an audit signal (which
  ministries *announce* against which they *award*), and it is bounded: `l0_documentos`
  keeps the exact bytes, so recovering it is a new projection, not a re-fetch.
- Nothing here has been mutation-tested, because nothing here is code. The mutations in
  §5 are specifications of mutations. S5 shipped three that did not bite and one that could
  not (PROGRESS §20); the rule stands that a mutation which does not bite is not a step
  that passed.
- No `organo` row has ever existed, and no `dominio_politica` value has ever been
  computed. Every figure about the dimension is what the projection *would* produce, derived
  by running the parser and an aggregation over its output in a scratch script.

---

## 8. Provenance

Everything below was measured on 2026-09-22, with zero live requests, zero
writes, and no database connection of any kind.

- §1.0: `tests/fixtures/boe/manifiesto.json` (three declared days, `_sustituciones`
  counts `firma: 47`, `adjudicatario: 30`, `titulo: 13`), `tests/fixtures/sustitucion_boe.py`'s
  module docstring for the three carriers, and `ls tests/fixtures/boe/anuncios/` for the 47.
- §1.1–§1.4, §1.6: three throwaway Python scripts in the session scratchpad, run with
  `uv run python`, over `tests/fixtures/boe/anuncios/*.xml`. They extract `<departamento>`
  and the `1. Poder adjudicador` block with the same `_bloque`/`_PAR` depth-counting logic
  `parseo/anuncios.py` uses (copied rather than imported, because those names are private),
  and derive population B by calling `boe_agent.parseo.anuncios.parsear` on each file and
  keeping the `list[Contrato]` results: 29 formalizaciones → 30 contracts, 0 quarantines,
  16 `Licitación` and 2 `Otros` raising `NoEsUnaFormalizacion`. The CIF check uses the same
  pattern as `boe_agent.dominio.nif.CIF`.
- §1.5: `tests/fixtures/finalidades.json` read with stdlib `json`: 21 objects, ids
  1–21. The absence of a 22-buyer list is a negative result from
  `grep -rn '22' docs/superpowers/specs/storage/04-taxonomias.md` and a full read of
  `04-taxonomias.md`, `00-decisions.md`, `postproceso/01-derivadas.md` and
  `postproceso/IMPLEMENTATION-ORDER.md` §P1.
- §1.7: `migraciones/0010_l1_contratos.sql` and `src/boe_agent/parseo/anuncios.py`
  read in full; the two closed-set tests named by `00-decisions.md` §16's reaffirmation.
- §3.4's packaging claim: `pyproject.toml`, `[tool.hatch.build.targets.wheel]
  packages = ["src/boe_agent"]`. Task 3 verifies it rather than trusting this line.
- §3.5's `NUMEROS` map: `tests/apoyo/test_puntos_de_entrada.py` line 21, read today:
  it ends at `"ten": 10`.
- §4.4 and §4.5: `migraciones/0012_convocantes.sql` read in full; the absence of a
  control-character CHECK on `convocante_grafia` is a negative result from that file, not a
  quotation of the review that found it.
- §6's "0009–0012 unapplied": `docs/superpowers/specs/estado-actual.md` line 61 and
  `PROGRESS.md` §20, which also records that the *previous* version of that caveat named
  the wrong migrations from 2026-09-13 to 2026-09-22.
- Unit 8's 4-of-30 masked awardees and the 7-seconds-per-month re-projection: quoted
  from `migraciones/0010_l1_contratos.sql`'s header and `PROGRESS.md` §18/§15 respectively,
  each stated there with its own provenance. Not re-measured.

**One instrument of mine was wrong, and the corrected reading is the one §1.1 rests on.**
The first pass counted "announcements carrying a buyer NIF" over all 47 and reported
43 of 47 (91.49%), and it would have been published as *the* coverage figure. It is a
coverage figure for a population `contrato` does not hold: 16 of those 47 are licitaciones
and 2 are `Otros`, and none of the 18 ever becomes a row. Cross-tabulating modalidad
against the block's presence is what produced the two numbers that matter (30 of 30 on the
population the dimension is built from, 43 of 47 on the population L0 holds) and what
turned §4.1 from one quota into two. The failure mode would have been this repository's
usual one, a reassuring number with the wrong denominator under it.
