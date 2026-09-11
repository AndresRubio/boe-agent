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
NIF key, `forma_juridica` from prefix, `tipo_entidad` from the mapping, curated `Q`/`V` exceptions, unidentified buckets, UTE flag.
**Done when:** `Q2866001G` resolves to one entity across all 42 name variants and types as `sin_animo_lucro`; `sin_clasificar` count is queryable.
Pairs with ingestion unit 5. Spec: [03](03-entidades.md)

### S5. `convocante` payer dimension
Normalised `(nivel1, nivel2, nivel3)`, raw retained, `codigo_invente` where present.
Spec: [01](01-model.md)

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
