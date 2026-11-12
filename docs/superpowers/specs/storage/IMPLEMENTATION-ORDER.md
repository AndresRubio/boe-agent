# Implementation order — storage

Slots into the ingestion build sequence. Each unit can be tested on its own.

> **State on 5433, 2026-10-16:** `0001`–`0033` are applied and frozen there (`tests/db/test_migraciones_congeladas.py`; `0032` and `0033` on 2026-10-16, PROGRESS §55). Every "unapplied" or "applied to no persistent database" below is as written on its date and annotated with the date it stopped being true.

### S1. Taxonomy tables
`finalidades`, `instrumentos`, `actividades`, `regiones`, `beneficiarios`, `objetivos`, `reglamentos`, `sectores`. Bare-array response shape.
**Done when:** all 8 loaded; `regiones` tree flattened.
Pairs with ingestion unit 1. Spec: [04](04-taxonomias.md)

### S2. `concesion` table + system columns
Grant rows with `importe`, `ayuda_equivalente`, `instrumento`, `finalidad`, payer levels, and the lineage columns.
**Done when:** a known day round-trips; `finalidad` coverage invariant passes; the CI test asserting no aggregate references `importe` is in place.
Pairs with ingestion unit 4. Spec: [01](01-model.md) · [02](02-importes.md)

### S3. Versioning
`valid_from` / `valid_to` / `content_hash`, current-state view, tombstones on disappearance.
**Done when:** a simulated in-place edit produces two versions; a simulated disappearance produces a tombstone, not a delete.
Spec: [05](05-versionado.md)

### S4. `entidad` + `entidad_nombre`
Key admitting both NIF and (amended 2026-09-13, see `03-entidades.md`) `idPersona` for BDNS's
unkeyable bucket; `forma_juridica` from prefix; unidentified buckets; UTE flag.
`tipo_entidad` and the curated `Q`/`V` exceptions are **out of scope for unit 5**: they are P1's, and
undeliverable today (no curated-list data directory exists yet; see `03-entidades.md`
§Mapping).
**Done when:** `Q2866001G` resolves to exactly one entity across all observed name variants,
however many there are (measured 2026-09-13: 133, over the full history, see
`../ingestion/08-measurements.md`; do not restate as a fixed number); the unattributed share
is queryable; **and the `nif IS NOT NULL AND forma_juridica IS NULL` population is counted
and published with its denominator**, as owner decision O1.3 requires (`PLAN.md` §O1, as
amended by integration I-6 to the K/L/M superset). *(That last clause was added 2026-09-13,
branch review m-14: until then neither this gate nor `../ingestion/IMPLEMENTATION-ORDER.md`
§5 named the quota O1.3 makes mandatory, so it could have been removed with both gates
still green.)*
Pairs with ingestion unit 5. Spec: [03](03-entidades.md)

### S5. `convocante` payer dimension
Normalised `(nivel1, nivel2, nivel3)`, raw retained for all three levels, `codigo_invente`
where present. Derived and recomputable like `entidad`, not versioned.
**Done when:** after a recompute, **0** current `concesion` rows lack a row in
`convocante_grafia` for their raw triple, and the command prints that coverage as
`numerator/denominator [concesiones vigentes]`, with the projection's own input count as
the denominator, never a literal; **the payer count is produced from the row count** by the
projection itself, so a dimension built from a different population than the one it reports
is visible rather than plausible; **two current rows with the same normalised triple and two
different non-null `codigo_invente` raise and write nothing**, rather than one of the two
being chosen; and the recompute is **upsert only**: a payer that stops appearing keeps its
row with `concesiones_vigentes = 0` and its spellings, so a `DELETE` or `TRUNCATE` anywhere
in the path turns a gate red. Each clause has a mutation on record in the design's §5.
**The normaliser's measured merge count is zero, and that is a measurement, not a gap.**
Over the 41,170 current January rows (read-only, 2026-09-22) the raw triple yields 421
distinct payers and *every* candidate normalisation (whitespace, case, accents,
punctuation, and one deliberately too aggressive) yields 421 as well; per component, 406
distinct `nivel3` stay 406 and 305 distinct `nivel2` stay 305. The shipped rule collapses
whitespace and case and nothing more. A later reader must not read the zero as an untested
normaliser: it was run at every rung, on both populations, and the rungs above the shipped
one were rejected for a demonstrated failure mode (`ALICANTE/ALACANT` split into two real
place names), not for want of a test.
Built 2026-09-22 (`PROGRESS.md` §20); `migraciones/0012_convocantes.sql` is **not yet
applied to any persistent database** *(applied and frozen on 5433 on 2026-09-22, §23)*, so the figures above are the design's read-only
January measurement, not a run's.
Spec: [01](01-model.md) · [design](../2026-09-22-unidad-s5-convocante-design.md)

### S6. `contrato` (drawn here as `anuncio` + `lote` until 2026-09-22)
Contract table. `lote` keyed on the extracted lot number, never on position.
**Done when:** `BOE-B-2026-24087` stores 22 lots with 13 awards; `BOE-B-2026-29418` (template B) parses.
Pairs with ingestion unit 8. Spec: [01](01-model.md)

> *This item was headed "`anuncio` + `lote`" and neither table was ever built. Unit 8
> shipped `contrato` and `contrato_cuarentena` (decision 16's reaffirmation collapsed the
> pair into one row per award), and the **buyer columns fell out with the bid fields**,
> which is what left S7 with no L1 to derive from. Renamed 2026-09-22; the amendment with
> its reasoning is in [01](01-model.md).*

> *2026-09-25, unit S6b ([design](../2026-09-25-unidad-s6b-procedimiento-propuesta.md)): `contrato` gains the award procedure and the contract type, code and label as published (`0026`); a parser bump now re-versions as `reparseado`, not as a source correction. `PROGRESS.md` §36.*

### S7. `organo` payer dimension + `dominio_politica`
Buyer NIF key; the buyer -> policy-domain mapping published as data. **Two halves under
one name**, because `contrato` carried no buyer field of any kind: `0013` and the parser
put the buyer into L1 first, and only then is there something to `GROUP BY`.
**Done when:** after a recompute, **0** current `contrato` rows with a non-null
`nif_organo` lack a row in `organo`, and the command prints **two** coverage quotas and not
one (buyers covered over *contratos vigentes con órgano*, and rows-with-a-buyer over *all*
current `contrato` rows), each with a denominator from its own `SELECT`, never the
numerator's sum, because `nif_organo` is nullable and merging them would publish 100% on a
table where a tenth of the rows had no buyer; **the key is the published NIF**, so two rows
whose buyer names differ under one NIF produce **one** `organo` row with `grafias = 2` and
two rows with different NIFs produce two however similar their names; **`nombre` and `nuts`
are absent from `organo`** in `information_schema.columns` and both of `Q2826000H`'s names
and both of its NUTS (`ES300`, `ES511`) are retained in `organo_grafia`; **two current rows
sharing a `nif_organo` with two different non-null `departamento_codigo` raise
`OrganoIncoherente` and write nothing**, asserted against the database as well as against
the exception *(2026-10-25, `PROGRESS.md` §76: only when the codes lead to different
`dominio_politica`; codes of one domain write a NULL department)* *(2026-11-12, unit T1b: no longer refused. The buyer is written unmapped and listed in `incoherentes`; design `2026-11-11-unidad-t1-endurecimiento-design.md` §2.11.)*; **an unmapped departamento yields `dominio_politica = 0`**, a row that
exists, and a mapped share printed as `n/m [órganos vigentes]` and never over `contratos
vigentes`, which is a different claim; **the CSV keys on the code**, so renaming a row's
`departamento_nombre` to nonsense still maps and a `finalidad` the `finalidades` array does
not hold turns the codomain test red; and the recompute is **upsert only**: a buyer that
stops appearing keeps its row with both counters at zero and its grafías, so a `DELETE` or
`TRUNCATE` anywhere in the path turns a gate red, `DimensionMenguada` below
`UMBRAL_MERMA_ORGANOS` and `DimensionVacia` on an empty aggregate, neither with a flag to
skip it. Each clause has a mutation on record in the design's §5 and each was observed red.

**The mapping holds seven rows since 2026-09-22, and one seen ministry is unmapped on
purpose.** `src/boe_agent/datos/dominio_politica.csv` shipped with `4335 → 9` alone (the only
row [04](04-taxonomias.md) writes out in prose). After the first real run showed seven
ministries on 2025-01-15, the owner delegated the filling and six rows were added (Cultura
→ 11, Defensa → 2, Interior → 3, Transición Ecológica → 16, Transportes → 16, Educación → 10),
each with its reasoning in the `nota` column; **Hacienda (5140) has no row**, because no
`finalidad` is "general administration" and forcing 18 would attribute money on a bucket.
The remaining departamentos are still the owner's or P1's to fill
(`../postproceso/IMPLEMENTATION-ORDER.md` §P1). Populations, all measured
**2026-09-22** against the 47 announcement fixtures with zero live requests and zero
writes: 47 announcements → **30** `contrato` rows carrying **€8,791,668.15**; **43 of 47**
announcements publish a buyer and **30 of 30** contract rows do; **26** distinct buyer NIFs
over the 47 and **18** over the 30; **15** distinct departamentos over the 47 and **12**
over the 30, hence `1/12`. **These are the fixture corpus's figures, not a run's.**
Built 2026-09-22 (`PROGRESS.md` §21) and run the same day (§23): `0013` is applied and
frozen on 5433, which holds one BOE day *(January–February 2025 since 2026-09-30, §40)*.
Spec: [04](04-taxonomias.md) · [01](01-model.md) · [design](../2026-09-22-unidad-s7-organo-design.md)

### S8. Serving views
`v_concesion_rollup` (exposes only `ayuda_equivalente`), `v_adjudicacion`, `v_cobertura`, all
three in `migraciones/0014_vistas.sql`. **Requires S7**: `v_adjudicacion` reads
`contrato.nif_organo` and `organo`, and `v_cobertura` reads `organo.dominio_politica`, none
of which exists before `0013`. A view is validated at `CREATE`, so `0014` cannot even be
applied before it.
**Done when:**
- `v_concesion_rollup`'s column set, read from `information_schema.columns`, is exactly every
  domain column of `concesion` except `importe`, plus `convocante_id`. The set is closed,
  so `importe AS importe_bruto` fails it too.
- The rollup neither loses nor multiplies rows: `count(*)` over it equals `count(*) FROM
  concesion WHERE valid_to IS NULL`, with a payer under two grafías and a NULL `nivel3` in
  the population.
- `v_adjudicacion` drops **no** award: a current `contrato` row with a null NIF and one with
  a masked NIF both appear, both flagged `adjudicatario_sin_clave`.
- `dominio_politica` keeps three distinct states on it: NULL (no buyer), `0` (buyer with no
  mapping row), and the `finalidad` id. The NULL and the `0` are never folded together.
- `v_cobertura` publishes no `porcentaje` column, and a figure over an empty population is a
  row with denominator `0`, not a `0 %`.
- Every denominator equals an independent query run by the test, not a literal; the
  per-ventana discard rows sum to the whole-population row, numerator and denominator both.
- **Every `v_*` view except `v_cobertura` maps to a `libro` that has rows in `v_cobertura`.**
  A fourth serving view over a ledger with no companions turns this red. This is the
  governing property, enforced at the only place S8 can enforce it.
- No view casts `l0_paginas.ventana` to `date` (that column carries no ISO CHECK, so a range
  value is legal); the views are plain, not materialised, and reflect the current transaction.

**Two companions do not exist, and an absent row is not a bug.** Contracts have **no
soft-flag** row: `ayuda_supera_importe` compares `importe` against `ayuda_equivalente` on
`concesion`, and `contrato` has one money column. BOE has **no discard count**:
`registros_descartados` is `l0_paginas`, a BDNS ledger; BOE's L0 completeness is the
summary's `almacenados/declarados` in `observaciones_boe` instead. Inventing either as a zero
is forbidden and tested for.

Built 2026-09-22 (`PROGRESS.md` §22). **`0014` is applied to no persistent database** *(applied and frozen on 5433 on 2026-09-22, §23)*; every
test ran on throwaway containers, and the first real read is the owner's.
Pairs with ingestion unit 10. Spec: [01](01-model.md) · [design](../2026-09-22-unidad-s8-vistas-design.md)

---

S1-S5 deliver the complete grants store. S6-S7 add contracts. S8 makes coverage queryable and should not be deferred, because it is what makes the numbers auditable and not merely present.
