# Entity dimension

The entity dimension is the only thing joining the two ledgers. **NIF is the sole key for
entities that have one** ([ingestion decision 2](../ingestion/00-decisions.md), amended
2026-09-13; see "Unidentifiable recipients" below).

```
entidad
  clave              text PK    GENERATED - 'nif:' || nif when nif IS NOT NULL,
                                else 'idp:' || id_persona. Deterministic, fabricates
                                nothing, and no name enters it
  nif                text       nullable - the published NIF, when there is one
  id_persona         bigint     nullable - BDNS's own identifier; UNIQUE
  forma_juridica     char(1)    OBJECTIVE - the published NIF prefix, but only the
                                seventeen letters of Orden EHA/451/2008 arts. 2-5;
                                NULL otherwise (amended 2026-09-13, see below)
  tipo_entidad       text       DERIVED   - NOT NULL DEFAULT 'sin_clasificar', CHECK on five
                                literals; written by P1 (migration 0016, 2026-09-22),
                                see "Mapping" below. Read "NOT populated in unit 5"
                                until 2026-09-22
  nombre_preferido   text       most frequent observed variant, display only
  nombre_preferido_fuente text  which ledger that spelling came from
  es_ute             boolean    left(nif, 1) = 'U' - NOT forma_juridica = 'U'; the two
                                diverge on natural-person NIFs (amended 2026-09-13)

entidad_nombre                  every observed spelling
  entidad_clave text -> entidad(clave)
  nombre_raw  text
  fuente      text              bdns | boe
  veces       int
```

> **Amended and implemented 2026-09-13** (`migraciones/0008_entidades.sql`). Decision 2 was
> amended that day (`PLAN.md` §O2, `ingestion/00-decisions.md`): BDNS's no-NIF bucket is one
> entity per `idPersona`, not a synthetic row per source. The schema task has since
> delivered, and the block above is now what `0008` actually creates: `clave` as the
> generated primary key, `nif` and `id_persona` both nullable on the row,
> `nombre_preferido_fuente` beside the preferred spelling, and `entidad_nombre` referencing
> `entidad(clave)`.
>
> **This block said `nif text PK` and `entidad_nombre.nif`, under a note reading "This
> schema is pending the amendment below … the exact column design is the schema task's job",
> until 2026-09-13** (branch review, M-11). Both are withdrawn: no table has a `nif` primary
> key. `AGENTS.md` names `docs/superpowers/specs/` as the source of truth, and until this
> correction the dimension's real key existed only inside a migration comment (`0008`,
> "Diferencia con `03-entidades.md`"), while the source of truth described a key nothing
> had.
>
> Two things have not changed. `forma_juridica` is `NULL` when there is no NIF, and
> **nothing synthesises a NIF that was never published**: the `idp:` prefix is a key, not a
> NIF, and it is never written into the `nif` column.

> **`forma_juridica` and `es_ute` amended 2026-09-13** (unit 5's integration task, see
> [postproceso/01-derivadas.md](../postproceso/01-derivadas.md) §"`forma_juridica` and
> `es_ute`, amended"). `forma_juridica` is `NULL` whenever the initial is outside the
> seventeen letters Orden EHA/451/2008 arts. 2-5 assigns to legal persons, and not only when
> there is no NIF. A DNI used to give the digit `'1'`, and `K`/`L`/`M` (RGAT arts. 19-20,
> natural persons) used to give a natural-person marker dressed as a legal form. That is
> what makes `nif IS NOT NULL AND forma_juridica IS NULL` the population owner decision O1.3
> requires to be counted. And `es_ute` is `left(nif, 1) = 'U'`: it stays `false`, not
> `NULL`, for a natural person's NIF, because a natural person **is not** a UTE, and that is
> knowledge, not absence of evidence.

`entidad_nombre` exists because Cruz Roja carries **133 distinct spellings** across its full
history (5,867 records, 2022-01-01 -> 2026-09-10, one `idPersona`, measured 2026-09-13 via
`nifCif=Q2866001G`; see `../ingestion/08-measurements.md`), across four languages plus
**five** mojibake corruptions of `ESPAÑOLA`. The earlier count, 42 spellings in 372 records,
was correct as a 2026-YTD snapshot and still is today (375 records, still exactly 42). It
was never wrong: it described a moving window, not a property of the entity. One spelling
cited here previously, `ESPA&XD1OLA`, was **not found** in the 5,867-record re-measurement,
which says only that it is not there now, not that it never existed. Names are display-only
and never a key. Retaining the variants lets a candidate-match table be built later without
re-fetching.

> *Corrected 2026-09-23 (unit P3): `ESPA&XD1OLA` **is** in the records. `tests/fixtures/concesiones_nif_Q2866001G.json` holds 1,925 of those 5,867, captured the same 2026-09-13, and contains it **14 times** as one spelling (`Q2866001G CRUZ ROJA ESPA&XD1OLA`), a mutilated HTML entity `&#XD1;`. The 2026-09-13 re-measurement missed it, most likely because it searched for the five UTF-8/latin-1 shapes and not for an entity. Mojibake therefore comes in **six** families, and `normalizar_busqueda` in `migraciones/0018_busqueda.sql` handles all six.*

## Legal form is not entity type

The prefix is reliable as **legal form** and unreliable as **entity type**. There are two
measurements, over two different populations, kept separate because mixing their
denominators would misstate both.

**Earlier sample, 726 organisation beneficiaries:**

| prefix | n | contents |
|---|---|---|
| `G` | 255 | FUNDACION TRIANGULO · FUNDACION SECRETARIADO GITANO · asociaciones |
| `B` | 150 | S.L. |
| `P` | 139 | AYUNTAMIENTO DE … |
| `A` | 82 | S.A. |
| `F` | 40 | cooperativas (SCCL) |
| `Q` | 17 | **MIXED**: UNIVERSIDADE DA CORUÑA · SEGURIDAD SOCIAL · **CRUZ ROJA ESPAÑOLA** · a state school |
| `V` | 12 | **MIXED**: GRUPO MUNICIPAL VOX / PSOE / PP / COMPROMIS · COMITE DISCAPACIDAD |
| `J` | 8 | sociedades civiles |
| `H` | 6 | comunidades de propietarios |
| `E` | 6 | comunidades de bienes |
| `R` | 6 | **CARITAS DIOCESANA** · JUVENTUD OBRERA CRISTIANA · HIJAS DE LA CRUZ |
| `U` | 4 | UTEs, **including as grant recipients**, not only contract awardees |
| `S` | 1 | RED FERROVIARIA VASCA |

**Measured 2026-09-13, 12-day aggregate sample: 29,215 BDNS grant organisations with an
extractable NIF, out of 29,413 surviving organisations and 205,485 records received
(`../ingestion/08-measurements.md`):**

| prefix | records | distinct NIFs | amount | share of sampled money |
|---|---|---|---|---|
| `Q` | 297 (1.02% of 29,215) | 205 | €139,583,357.56 | 13.3% |
| `V` | 475 (1.63% of 29,215) | 420 | €36,207,723.06 | 3.4% |
| `U` | 5 (0.017% of 29,413 organisations) | 5 | €63,278.10 | 0.006% |
| `N` | 18 | 17 | €138,150.68 | — |
| `W` | 6 | 6 | €252,397.16 | — |
| `D` | 1 | 1 | €3,000.00 | — |
| `C` | 1 | 1 | €390.00 | — |

`N` + `W` + `D` + `C` together: 26 of 29,215 (0.089%), €393,937.84 (0.037%).

**Confirmed on a second, independent population, 2026-09-13** (unit 6): the 32,665
NIF-bearing rows of `grandesbeneficiarios` for `ejercicio=2025` carry `N` 19 · `W` 13 · `D`
2 · `C` 1, **35 of 32,665 (0.107%)**. So the four unmapped prefixes are not an artifact of
the 12-day `concesiones` sample: they arrive through the aggregate endpoint too, at a
comparable rate. The full prefix distribution of that population is in
`../ingestion/08-measurements.md`.

Four consequences follow, one of them new:

1. **`Q` cannot classify Cruz Roja.** It shares the prefix with SEGURIDAD SOCIAL and a state school. "Q = NGO" would count ministries as NGOs; "Q = public body" would classify Cruz Roja as government.
2. **`R` is a category easily missed**: religious institutions, including Cáritas. Between them, Cruz Roja (`Q`) and Cáritas (`R`) are arguably Spain's two largest NGOs, and **neither is in `G`**. A "G = NGO" rule misses both.
3. **UTEs receive grants, and are far rarer than the older table suggested.** 4 of 726 (0.55%) becomes 5 of 29,413 (0.017%) on the larger sample, 32x rarer. (Separately, the "2.4% of sampled awardees" in `ingestion/05-scope-rules.md` is a **BOE contract-award figure** from a different population, and that file now says so.)
4. **`N`, `W`, `D` and `C` have no entry in the mapping below.** They are small in money (0.037% combined), but they are a `KeyError` waiting to happen the day the mapping is actually applied in code; see "Mapping".

## Mapping

**Built by P1, 2026-09-22** ([design](../2026-09-22-unidad-p1-tipo-entidad-design.md),
`PROGRESS.md` §24). The mapping is data: `src/boe_agent/datos/tipo_entidad_prefijos.csv`
(`prefijo,tipo,nota`, fourteen rows, each citing Orden EHA/451/2008 or the decision) and
`src/boe_agent/datos/tipo_entidad_excepciones.csv` (`nif,nombre_observado,tipo,nota`, the
curated `Q` list). `src/boe_agent/dominio/tipo_entidad.py` (stdlib, the shape of
`dominio_politica.py`) loads both, refuses a file that lies at load time, and gives a
**total** `tipo_de(nif)`: `None`, an unmapped prefix and the empty string all return
`sin_clasificar`, never `KeyError`, which honours the note with teeth below. Migration
`0016` adds `entidad.tipo_entidad text NOT NULL DEFAULT 'sin_clasificar'` with CHECK
`entidad_tipo_en_el_conjunto_cerrado` on five literals, and `proyectar_entidades`
(`_upsert_entidades`) writes `tipo_de(nif)` on insert and on `DO UPDATE`, so a CSV change is
a re-run of `entidades`, never a re-ingest.

What the build settled against the block below:

- **`C D -> empresa`.** Orden EHA/451/2008 art. 3 assigns `C` to sociedades colectivas and
  `D` to sociedades comanditarias, both commercial companies. The block left them out for
  lack of measurement, not out of doubt. This departs from the block and is reversible
  (DP1-7).
- **`V -> sin_clasificar` by an explicit row** in the prefix file, whose `nota` names D-1,
  so the absence is readable. D-1 is still the owner's, open.
- **`N W` have no row.** They are foreign entities and permanent establishments of
  non-residents, a legal situation and not a form, and they fall to `sin_clasificar`,
  counted. `Q` has no prefix row on purpose: an uncurated `Q` is `sin_clasificar`.
- **The curated `Q` list is twenty rows, all observed in January 2025**, none from memory:
  `administracion` 13 (eight public universities, namely Barcelona, Burgos, Málaga,
  Cantabria, Politècnica de València, Valladolid, Vigo and the Instituto Universitario
  General Gutiérrez Mellado, plus CSIC, ADIF-Alta Velocidad, Autoridad Portuaria de Vigo,
  CREAF and AECT Galicia–Norte de Portugal); `otros` 4 (corporaciones de derecho público:
  two consejos reguladores, two colegios oficiales; DP1-6); `sin_animo_lucro` 3 (Cruz Roja
  Española `Q2866001G`, two sports federations). **`TESORERO SCE`** (`Q8855008B`, €141k) is
  left out: its name does not say what it is, and a curated row that cannot cite its basis
  is a guess with a file extension.
- **The 12-day `Q` premise did not transfer.** On January 2025 (41,170 current grants with a
  NIF, €976,437,322.50), `Q` is 496 distinct NIFs carrying €14,083,898.34, **1.44% of the
  money**. The top 25 `Q` NIFs resolve **59.05%** of `Q`'s money and the top 100 **80.59%**,
  against the 95% of 25 NIFs measured below on 12 days, which one €85M grant dominated
  (60.9% of that sample's `Q` money). The tail is **414 public schools** (measured by name
  regex for characterisation only, never keyed on): ≈ 41.1% of `Q`'s money, ≈ **0.59% of all
  money**, left `sin_clasificar` and counted, because nothing citable says their NIF digits
  encode "school".

The paragraph below is kept as it was written:

> **Not implemented in unit 5.** The mapping and the curated `Q`/`V` exception list are P1's
> ([postproceso/IMPLEMENTATION-ORDER.md](../postproceso/IMPLEMENTATION-ORDER.md)), and today
> there is **no data directory anywhere in this repository** where a curated list could live,
> and no code path in this unit that could populate `tipo_entidad`. A column no code path can
> fill is the house defect in schema form — the same reason unit 4 refused to create
> `finalidad` in `0007`: the coverage invariant would either pass vacuously (always `NULL`) or
> fail always, and either way it stops informing anything. `tipo_entidad` is created when the
> curated list exists as data and a code path applies it — not before. `forma_juridica` (the
> published prefix — see above) is populated in this unit; `tipo_entidad` is not.
>
> *The "no data directory anywhere in this repository" sentence stopped being true with S7
> (`src/boe_agent/datos/` holds `dominio_politica.csv` since 2026-09-22), and the rest of
> the paragraph stopped being true when P1 built the column the same day.*

The design intended for whenever `tipo_entidad` is built:

```
A B E F J U  -> empresa
G R          -> sin_animo_lucro
P S          -> administracion
H            -> otros
Q            -> curated exception list; unresolved -> sin_clasificar
V            -> sin_clasificar. NOT a curated list: the premise is refuted
                below, with its denominator
N W D C      -> no entry today. Whatever fills tipo_entidad must not raise
                KeyError on an unmapped prefix (26 of 29,215, measured)
```

**That block read `Q V -> curated exception list` until 2026-09-13** (branch review, m-11).
The prose immediately below already refuted curating `V` with its denominator, so the damage
was contained, but the block is the part somebody copies, and it said the opposite of the
conclusion. `V` is withdrawn from the curated row and the refutation is left standing below;
the unmapped prefixes are named here for the same reason.

For `Q`, the exception list would be **published as data alongside the code**: Cruz Roja -> `sin_animo_lucro`, Seguridad Social -> `administracion`, municipal party groups -> their own category if wanted.

**The premise behind curating `Q`/`V`, "29 of 726 records, and the high-value entities are
few and stable", does not survive measurement for `V`.** Measured 2026-09-13 (see table
above): **420 distinct `V` NIFs in 12 days alone**, of which only **16 (3.8%) repeat across
more than one of those 12 days**. 71.1% of all `V` money (€25.7M of €36.2M) sits in
**A.I.E.**, single-film production companies that mint a new NIF with every film. A curated
list would be stale before it shipped, so both "few" and "stable" are refuted.

**For `Q`, the premise holds better, with a concentration warning that cannot be dropped.**
There are 205 distinct `Q` NIFs, of which 25 (12.2%) repeat across days, so `Q` is more
stable than `V`. A curated list of just **25 NIFs would resolve 95% of `Q`'s money** (1 NIF
alone is already 50%). But **one single record, an €85M grant to IFMIF-DONES, is 60.9% of
all `Q` money in the sample**; strip it out and `Q` falls to 5.2% of sampled money. 12 days
is not enough to call that typical, and any coverage number for `Q` must be read next to
that concentration, not instead of it.

**Whoever picks up P1 should not regex a legal-form suffix like `A.I.E.` out of
`beneficiario` to recover the `V` money.** That is exactly the name-matching decision 2
forbids, for the reason Cruz Roja demonstrates (133 spellings of one name, five of them
mojibake). Measuring by that suffix to characterise `V`, as done above, is different from
keying by it in production, and the two must not be confused. Whether to open a bounded,
explicit exception for it is an owner decision, not an implementer's, recorded as open in
`PLAN.md` (D-1). *(2026-10-16, E13: not in the plan. The open question, with this exception
as its option (d), is unit 5's `_medido.md` D-1; the plan's D-1 only records that the
curation premise is refuted. Both are copied in
[`../../notas-citadas/unidad-5-entidades/`](../../notas-citadas/unidad-5-entidades/).)*

**The note for P1, with teeth:** whatever code applies this mapping **must not raise
`KeyError` on an unrecognised prefix.** `N`, `W`, `D` and `C` already exist with valid NIFs
and no entry (see above), and more may appear.

Once `tipo_entidad` exists to have a `sin_clasificar` value, `sin_clasificar` is **counted
and published** like the quarantine and unattributed shares.

## Unidentifiable recipients

**BOE: unchanged.** A synthetic entity per source holds records with no usable NIF. 4% of BOE awardees carry masked NIFs (`****6112*`), and `Supeim, S.L.` proves masking does **not** imply a natural person in BOE.

**BDNS: amended 2026-09-13** (`../ingestion/00-decisions.md` decision 2, `PLAN.md` §O2). The
bucket is **one entity per `idPersona`**, not one synthetic entity per source. Measured: on
2025-11-20, the 144 BDNS records with no extractable NIF are **31 distinct `idPersona`,
1:1**. BDNS already tells these 31 apart, and one of them alone (a single foreign airline)
holds 114 of those 144 records. A single synthetic bucket would have merged all 31 and
buried that. `idPersona` is a BDNS-issued identifier, never a name resemblance, so decision
2's ban on name matching is untouched.

**Scale, with denominators** (12-day aggregate sample, measured 2026-09-13; see
`../ingestion/08-measurements.md`): BDNS records with no extractable NIF are **198 of 29,413
organisations (0.673%)** and **0.096% of the 205,485 records received**, with 80 distinct
`beneficiario` strings.

**Re-measured on 2025-only population, including a mega-day (2026-09-13, unit 6).** The
12-day sample above spans 2023-2026 and contains **no mega-day**, which was an explicit open
question. Redone over 2025 alone (five days swept end to end plus four pages of 10,000 from
the two mega-days), the quota holds, slightly lower: **80 of 14,394 organisations
(0.556%)**, and **2 of 624 (0.321%) within the mega-day pages** specifically. It varies a
lot by day (0/61 · 0.32% · 0.15% · 0.077% · **1.34%** on 2025-12-02), so no single day fixes
it, and 624 organisations is a small window on a 2.2M-record day. The tripwire agrees on
this population too: **0 of 14,394** NIFs have the shape of a natural person. This is
overwhelmingly **Spanish public spending abroad** (development cooperation, emigrant
associations, Spanish centres overseas), identified by a foreign id (an airline,
international bodies, German *Vereinsregister* numbers, Spanish consular registry numbers),
and it is not data noise. **29 of these 198 (0.099% of organisations, 0.014% of records
received) are foreign natural persons BDNS publishes unmasked.** See
`../ingestion/05-scope-rules.md` for the owner's decision to keep them, with the name, for
the same reason: to know where the money went.

Body-level totals stay correct. Entity rankings carry an explicit unattributed share, and
for BDNS that share is now **more** informative: it separates the money by `idPersona` and
names the part whose entity has no NIF, where a single row would have merged it into one
undifferentiated bucket.

## UTEs

`forma_juridica = 'U'`, `es_ute = true`, **never decomposed**. Participation shares are not public: Civio's FOI request and appeal both failed. A UTE's awards belong to the UTE.

**Measured 2026-09-13, and rarer than any figure previously stated for this table:** 5 of
29,413 BDNS grant organisations (0.017%), 5 distinct NIFs, none appearing in more than one
of the 12 sampled days, carrying €63,278.10 of €1,050,988,328.33 sampled (0.006%); see the
table above. **The single day this project has as a committed fixture holds zero of them.**
A real, reproducible population exists without anything synthetic: `nifCif=U02560001` alone
returns **180 concessions across the full history** for one UTE (`forma_juridica = 'U'`,
`es_ute` must read `true`). Whether to capture that query as a second fixture, or accept a
synthetic declaration instead (which would fabricate exactly the prefix the flag reads), is
open: `PLAN.md` D-7. *(2026-10-16, E13: not open. The plan's D-7 decides it: the flag is
exercised on that real population, `nifCif=U02560001`, captured as
`tests/fixtures/concesiones_nif_U02560001.json` and read by
`tests/bdd/features/unidades/unidad-5-la-bandera-de-ute.feature`. The open wording is unit
5's `_medido.md` D-7. Both are copied in
[`../../notas-citadas/unidad-5-entidades/`](../../notas-citadas/unidad-5-entidades/).)*
