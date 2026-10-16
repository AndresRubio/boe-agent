# Taxonomies

## Grants: `finalidad`

21 policy areas matching the PGE spending categories. **100% coverage, verified on both entities** — 2026 convocatorias (coded sum equals total, both "unknown" buckets empty) and 2025 concesiones (19,692,438 of 19,692,438 **as measured 2026-09-11**, **0 uncoded**), including concessions under calls published years earlier. *(The denominator is an instant: 2025 measured 19,688,482 on 2026-09-13. The coverage claim is 100% of whatever the year holds when it is asked, which is why the invariant is a ratio and not a row count.)*

Stored **denormalised** on the grant row rather than joined at query time, because the API cannot answer year-scope aggregates: `finalidad=15` over 2025 failed five attempts at a 300-second timeout. Aggregation has to live in our store.

Nullable plus an invariant is defensive: an uncoded record surfaces as a failing assertion, never as a silently missing slice.

Reference tables loaded from the 8 BDNS taxonomy endpoints — `finalidades` (21), `instrumentos` (6), `actividades` (22 CNAE sections), `regiones` (tree, 153 nodes — see below), `beneficiarios` (5), `objetivos` (186), `reglamentos` (9), `sectores` (24). These return a **bare JSON array**, not the paged envelope.

### Distribution

2025 concesiones: transporte 12,403,428 (**63.0%**) · agricultura/pesca 2,555,645 · educación 1,668,750 · comercio/turismo/PYMEs 598,511 · cultura 461,317 · servicios sociales 331,614 · defensa 1,287.

The transporte slice is the Canarias/Baleares/Ceuta/Melilla resident air-travel discount — ~100% individual beneficiaries at median EUR 88.50 — and is discarded by the individual-exclusion rule. It alone explains the 2025 volume anomaly.

> **Record counts are not euros.** Sampling 2026-09-01..11 by amount: cultura 736 grants/EUR 33.7M · servicios sociales 820/EUR 12.8M · educación 238/EUR 9.0M · **sanidad 25/EUR 672k · defensa 0**. Health and defence are funded through budgets and contracts, not subsidies — so grants alone systematically misrepresent government priorities. This must be stated wherever a priorities chart appears.

## Contracts: CPV, as published

100% coverage via `<materias_cpv>`. Stored verbatim, never mapped to `finalidad`.

Sampled divisions: 50 repair/maintenance (20) · 45 construction (12) · 72 IT services (11) · 71 engineering (10) · 79 business services (8) · 90 environmental (7).

> *2026-10-16, A2 (`0034`): stored on `contrato` as `cpv_raw` (the element's text, verbatim) and `cpv_codigos` (each line's eight digits, in order). Measured on January–February 2025: present in 1,238 of 1,238 formalizaciones, and the codes there are coarse — division level (`45000000`) but for a few group-level ones (`50700000`). The detailed codes are in the free-text block `Códigos CPV`, 1,122 of 1,238, per lot in 257; they are not stored (`pendientes.md` A2b). Figures: [`hechos-medidos.md`](../hechos-medidos.md).*

## The common axis: `dominio_politica` (derived)

CPV says what was **bought**; `finalidad` says what the money is **for**. A crosswalk cannot be faithful — CPV 45 is construction whether the building is a hospital, a school or a barracks — and would manufacture a cross-ledger chart that looks comparable and is not.

Instead `dominio_politica` is derived from the **contracting body**: a contract let by Ministerio de Sanidad is health spending whatever it purchased. A small, stable, auditable mapping of ~22 state buyers against 21 policy areas, **published as data**.

### How it is keyed, and where the unknown lives — built 2026-09-22 (unit S7)

The paragraph above says *"derived from the contracting body"* and leaves the key open.
Unit S7 closed it, and three of the four choices differ from what
[01-model.md](01-model.md) drew:

- **The mapping is keyed on `<departamento codigo>`, not on `nif_organo`.** Measured over
  the 47 announcement fixtures: **15 distinct departamentos against 26 distinct órgano
  NIFs**, and **0 NIFs appear under two departamento codes**, so the composition
  NIF → departamento → domain is well defined and the coarser key is the one this section's
  own *"~22 state buyers"* promise is written at. An órgano-keyed list has no natural bound
  — the NIFs are sub-units (*Jefatura de la Sección Económico-Administrativa 26 - Base
  Aérea de Zaragoza*) that keep arriving — and it would repeat the same ministry's decision
  3 times for Interior and 4 for Defensa, with three and four chances to disagree with
  itself. The bounded-error argument below is stated for ministries; keying on NIFs would
  quietly withdraw it.
- **`dominio_politica` lives on `organo`, never on the contract row**, although
  `01-model.md` drew it on `anuncio`. Denormalising a mapping-dependent value onto an
  append-only versioned row would make `fila_hash` a function of the mapping: editing one
  CSV line would re-version every contract of that ministry, and
  [01-derivadas.md](../postproceso/01-derivadas.md)'s promise that *a mapping change is a
  re-run, not a re-ingest* would become false in the most expensive place it could.
- **The codomain is `finalidad`'s integer id, not free text.** The whole point of this
  column is a common axis with `concesion.finalidad`, which is an `int`. One side reading
  `9` and the other `'SANIDAD'` would need a translation step on every cross-ledger query,
  and the 21 labels would get a second home.
- **Unmapped is `0`, an explicit value, and it is counted.** `finalidades`'s ids are 1–21
  (contiguous, no `0`), so the sentinel cannot collide. The column is `NOT NULL` with
  `CHECK (dominio_politica >= 0)` — deliberately not `BETWEEN 0 AND 21`, because closing a
  set inside a frozen migration is a mistake this project has already made once; what
  replaces it is the command publishing the distinct-value count. Reusing `21 INFORMACIÓN
  NO DISPONIBLE` or `19 SIN INFORMACION ESPECIFICA` would conflate *"BDNS published no
  code"* with *"our mapping has no row"* — different facts with different owners.

**The file is `src/boe_agent/datos/dominio_politica.csv`** — `departamento_codigo`,
`departamento_nombre`, `finalidad`, `nota` — loaded by
`src/boe_agent/dominio/dominio_politica.py` with stdlib `csv`, keyed on the code alone.
`departamento_nombre` is documentation, so that a human reviewing a mapping diff can see
what they are approving; matching on it would breach decision 2's ban on name matching.

**It shipped with exactly one row**, `4335,Ministerio de Sanidad,9` — the only mapping this
document writes out in prose (*"a contract let by Ministerio de Sanidad is health spending
whatever it purchased"*). **The other departamentos were not written from a model's memory
and the file is not padded to look complete.** On the fixture corpus that is a mapped share
of `1/12 [órganos vigentes]`, printed by the command — the honest state of a mapping nobody
has filled, and visible rather than silent. Filling it is the owner's, or P1's
(`postproceso/IMPLEMENTATION-ORDER.md` §P1). **`1/12` is not a bug and must not be read as
one.**

> *On 2026-09-22, after the first real run showed seven ministries on one BOE day, the owner
> delegated the filling and six rows were added, each with its reasoning in `nota`. Hacienda
> was left without a row on purpose: no `finalidad` is general administration. The
> Transición Ecológica → 16 row is the weakest (the ministry is also energy, 13); it is
> written down so it can be argued with, not so it can be trusted.*

`<departamento codigo="9207">Otros Poderes Adjudicadores</departamento>` gets its own
sentence: it is a **catch-all, not a ministry**, the same shape as `regiones`'s `XXX` and
`XXXX` roots below. A mapping row giving `9207` a policy area would attribute money to a
domain on the strength of a bucket. It must never have one.

**Stated limitation:** cross-cutting buyers break it. Hacienda procures IT for the whole administration; Defensa builds housing. Those land in the buyer's domain, not the beneficiary's. For a 99.5% state-level corpus with ~22 buyers the error is bounded and inspectable — unlike a CPV crosswalk, where it would be spread across thousands of codes and invisible.

## Loading a batch: the shrinkage rule

An id present in the table but absent from an incoming batch is read as a retirement and tombstoned, so a batch that returns a fraction of a dimension would quietly tombstone the rest and report healthy-looking counters. `cargar` therefore rejects a batch that **retains** fewer than 80% of the currently live ids (`UMBRAL_MERMA`). What is counted is survivors, not arrivals: a batch of the right size carrying entirely different ids passes an arrivals count and wipes the dimension. On an empty table the threshold is zero, so the first load needs no special case.

**There is deliberately no override.** If BDNS ever genuinely renumbered a whole dimension, the guard would keep rejecting it, and that is the intended behaviour: from inside the loader, a real wholesale re-coding and a wrong endpoint, wrong vertical, or a 200 carrying someone else's body are the same observation — a batch of unknown ids — and only a person checking against what the source published can tell them apart. Applying one is a judgement call each time, and the exit is to verify it against the source, record the decision and its evidence here and in the commit (the re-coding is itself an auditable event that tombstones alone do not explain), and apply it as a deliberate reviewed change — never by lowering `UMBRAL_MERMA`, which would lower it for every future accident too.

## `regiones` is not only a NUTS tree

Measured, not assumed: **153 nodes, 30 top-level roots, maximum depth 3.**

`ES - ESPAÑA` is one root among thirty. Verified 2026-09-12 against the loaded table:
**28 of the 30 are countries** (`DE - DEUTSCHLAND` and the rest), used for grants whose
activity falls outside Spain, and **two are catch-alls** — `XXX - Regiones o países no
europeos, no contemplados en NUTS` and `XXXX - TODO EL MUNDO`. The catch-alls matter:
they are not geography and must not be aggregated as if they were. So a regional aggregate that assumes a single Spanish root silently mixes
cross-border grants into national totals, or drops them.

The earlier description of this dimension as "the NUTS tree" was wrong, and the
implementation plan repeated the error by describing the flattener's output as
having "a root". Flattening treats the response as a **list** of roots.

Descriptions are stored exactly as the source sends them, trailing whitespace
included (`"ES - ESPAÑA "`). Normalising here would mean the stored value no
longer matches what the source published, which is the one thing this store
exists to preserve.

`id_padre` carries **no foreign key**. With several versions per id there is no
single row for it to reference.

**Two hierarchy properties are checked at runtime — orphans and `nivel` consistency, not "the hierarchy" in general.** `cargar` runs both against the resulting state, inside the same transaction as the writes and before the commit, and raises `JerarquiaRota` (rolling back the whole batch) if either fails:

1. **No orphans.** Every live row with a non-null `id_padre` points to a live row — the check from `migraciones/0002_taxonomias.sql`'s comment, which still can't be a FOREIGN KEY for the reason that comment gives.
2. **`nivel` agrees with `id_padre`.** Every live root has `nivel = 0`, and every live row with a parent has `nivel = parent.nivel + 1`. This makes `nivel` load-bearing instead of decorative — it was written and never read, so a row could be re-rooted (`id_padre` → NULL) while keeping `nivel: 1` and nothing noticed. It also rules out **cycles** as a consequence: every row in a cycle has a live parent, so the orphan check passes it, but `nivel` cannot strictly increase all the way around a cycle. Without this, a batch that turned two rows into a rootless 2-cycle committed silently and any recursive walk downstream would loop forever.

Verified 2026-09-12 against the loaded table: 0 roots with `nivel <> 0`, 0 children with `nivel <> parent.nivel + 1`; `nivel` distribution 0→30, 1→45, 2→19, 3→59.

Which dimensions get checked is decided by **the table's own columns** — does the relation being written have `id_padre`? — never by the shape of the incoming batch. Gating on the batch (`"id_padre" in registros[0]`) switches the check off precisely when it is needed: a flattener that stopped emitting null keys for roots would produce a first record without the key, and the gate would close while the rows themselves still carried their parents. Nothing would then check orphans or `nivel`, and the shrinkage guard would be satisfied because every id survives.

The lookup is `to_regclass` on the same quoted identifier the writes are composed from, checked against `pg_attribute`. Not `information_schema.columns` filtered by `current_schema()`: the point is not merely that a hand-maintained list of hierarchical tables drifts, it is that **the gate must resolve the same relation the writes resolve**. Writes use an unqualified identifier, so `search_path` resolves them, while `current_schema()` is only the first schema on that path — enough divergence to return "no hierarchy" for a table that has one, silently, which is a narrower instance of the very failure the gate exists to eliminate. If `to_regclass` resolves nothing, the load raises rather than answering "no hierarchy".
