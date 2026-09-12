# Derived columns

Everything here is produced from L1. Each carries the method that produced it, so it can be recomputed and compared rather than silently overwritten.

| Column | On | Produced from | Certainty |
|---|---|---|---|
| `forma_juridica` | `entidad` | NIF prefix, as published | **objective** |
| `tipo_entidad` | `entidad` | prefix mapping + curated `Q`/`V` list | mapping, auditable |
| `dominio_politica` | `anuncio` | `nif_organo` -> buyer mapping | mapping, auditable |
| `retraso_publicacion` | `concesion` | `fecha_alta - fecha_concesion` | **arithmetic** |
| `ruta_concesion` | `convocatoria` | classifier over `descripcion` | **uncertain — see [03](03-clasificacion.md)** |
| `es_ute` | `entidad` | `forma_juridica = 'U'` | **objective** |
| `nombre_preferido` | `entidad` | most frequent observed variant | display only |

Only `ruta_concesion` is inferred. The rest are joins, arithmetic or published mappings — because `finalidad`, CPV, `instrumento` and `forma_juridica` all arrive coded from source at 100% coverage.

## `retraso_publicacion`

`fecha_alta - fecha_concesion`, in days. Trivial arithmetic, and nobody else computes it.

The LGS sets legal deadlines for publishing grant awards, so sliced per granting body this is a **compliance metric with a statutory benchmark**. Population figures withdrawn 2026-09-12 as unreproducible — see `ingestion/08-measurements.md`. Because this is a statutory compliance metric, it must be published only on a distribution measured per award month with truncation marked.

Unavailable to anyone querying BDNS live, because the API exposes the two dates but no aggregation.

## `tipo_entidad` and `dominio_politica`

Both are mappings **published as data alongside the code**, not logic buried in a function. Both emit an explicit unknown class (`sin_clasificar`, and an unmapped buyer) that is counted and surfaced rather than silently dropped.

## Recomputation

All derived columns are rebuildable from L1 with no network traffic. A mapping change is a re-run, not a re-ingest — which is the point of keeping the source-coded values untouched beside the derived ones.
