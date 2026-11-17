# Storage spec set (step 2)

How the data is stored once ingested. Agreed 11 September 2026.
Ingestion is specified separately in [../ingestion/](../ingestion/README.md).

**Building? Start with [IMPLEMENTATION-ORDER.md](IMPLEMENTATION-ORDER.md).**

| File | Contents |
|---|---|
| [IMPLEMENTATION-ORDER.md](IMPLEMENTATION-ORDER.md) | Ordered schema build |
| [00-decisions.md](00-decisions.md) | Decisions 11-18 |
| [01-model.md](01-model.md) | Tables and grain, and the rules of BOE's contract store |
| [02-importes.md](02-importes.md) | Which column is the money |
| [03-entidades.md](03-entidades.md) | Entity dimension, legal form vs entity type |
| [04-taxonomias.md](04-taxonomias.md) | finalidad, CPV, dominio_politica |
| [05-versionado.md](05-versionado.md) | Append-only versions, tombstones, and the rules of the grants store |

## Naming rule

**Source-derived columns keep their published Spanish names verbatim.** Only columns with no source counterpart (system and lineage fields) are English.

A column named `valor_oferta_seleccionada` traces back to a published field unambiguously. `selected_offer_value` needs a translation step someone can get wrong.

Derived analytical columns are also Spanish (`dominio_politica`, `tipo_entidad`) to stay consistent; they are marked **derived** everywhere they appear.
