# Implementation order — storage

Slots into the ingestion build sequence. Each unit is independently testable.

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
`tipo_entidad` and the curated `Q`/`V` exceptions are **out of scope for unit 5** — P1's, and
undeliverable today (no curated-list data directory exists yet; see `03-entidades.md`
§Mapping).
**Done when:** `Q2866001G` resolves to exactly one entity across all observed name variants,
however many there are (measured 2026-09-13: 133, over the full history — see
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
`numerator/denominator [concesiones vigentes]` — the denominator being the projection's own
input count, never a literal; **the payer count is produced from the row count** by the
projection itself, so a dimension built from a different population than the one it reports
is visible rather than plausible; **two current rows with the same normalised triple and two
different non-null `codigo_invente` raise and write nothing**, rather than one of the two
being chosen; and the recompute is **upsert only** — a payer that stops appearing keeps its
row with `concesiones_vigentes = 0` and its spellings, so a `DELETE` or `TRUNCATE` anywhere
in the path turns a gate red. Each clause has a mutation on record in the design's §5.
**The normaliser's measured merge count is zero, and that is a measurement, not a gap.**
Over the 41,170 current January rows (read-only, 2026-09-22) the raw triple yields 421
distinct payers and *every* candidate normalisation — whitespace, case, accents,
punctuation, and one deliberately too aggressive — yields 421 as well; per component, 406
distinct `nivel3` stay 406 and 305 distinct `nivel2` stay 305. The shipped rule collapses
whitespace and case and nothing more. A later reader must not read the zero as an untested
normaliser: it was run at every rung, on both populations, and the rungs above the shipped
one were rejected for a demonstrated failure mode (`ALICANTE/ALACANT` split into two real
place names), not for want of a test.
Built 2026-09-22 (`PROGRESS.md` §20); `migraciones/0012_convocantes.sql` is **not yet
applied to any persistent database**, so the figures above are the design's read-only
January measurement, not a run's.
Spec: [01](01-model.md) · [design](../2026-09-22-unidad-s5-convocante-design.md)

### S6. `anuncio` + `lote`
Contract tables. `lote` keyed on the extracted lot number. Nullable award columns for unawarded lots.
**Done when:** `BOE-B-2026-24087` stores 22 lots with 13 awards; `BOE-B-2026-29418` (template B) parses.
Pairs with ingestion unit 8. Spec: [01](01-model.md)

### S7. `organo` payer dimension + `dominio_politica`
Buyer NIF key; the buyer -> policy-domain mapping published as data.
Spec: [04](04-taxonomias.md)

### S8. Serving views
`v_concesion_rollup` (exposes only `ayuda_equivalente`), `v_adjudicacion`, `v_cobertura`.
**Done when:** every published figure can state its own quarantine rate, unattributed share, discard count and soft-flag rate.
Pairs with ingestion unit 10. Spec: [01](01-model.md)

---

S1-S5 deliver the complete grants store. S6-S7 add contracts. S8 makes coverage queryable and should not be deferred — it is what makes the numbers auditable rather than merely present.
