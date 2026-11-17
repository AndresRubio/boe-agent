# Post-processing spec set (step 4)

Deriving L2 from L1. Agreed 11 September 2026.
See also [../ingestion/](../ingestion/README.md) and [../storage/](../storage/README.md).

**Building? Start with [IMPLEMENTATION-ORDER.md](IMPLEMENTATION-ORDER.md).**

| File | Contents |
|---|---|
| [IMPLEMENTATION-ORDER.md](IMPLEMENTATION-ORDER.md) | Ordered build |
| [00-decisions.md](00-decisions.md) | Decisions 19-20 |
| [01-derivadas.md](01-derivadas.md) | Derived columns and how each is produced |
| [02-busqueda.md](02-busqueda.md) | The search layer, and why there is no vector index |
| [03-clasificacion.md](03-clasificacion.md) | Award route: the only uncertain classification in the project |
| [04-metricas.md](04-metricas.md) | What is computable, what decision 16 removed, and the rules of the `metricas` report |

## The shape of this step

Almost everything here is a **join or a mapping**, not an inference. `finalidad`, CPV, `forma_juridica` and `instrumento` all arrive coded from the source at 100% coverage.

Exactly one derived value is uncertain: the **award route**. It gets a labelled evaluation set, a measured error rate, and error bars on every figure it produces.
