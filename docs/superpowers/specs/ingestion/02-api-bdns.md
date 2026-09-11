# BDNS request contract

Base: `https://www.infosubvenciones.es/bdnstrans/api/`  ·  no auth  ·  `Accept: application/json`

## The governing rule

**BDNS silently drops unrecognised parameters.** `ZZZbogus=1` returns the identical unfiltered count to no filter at all. It returns `400` only for a *known* parameter in a *bad format*.

A typo'd filter does not fail — it returns the whole table. **Nothing is a filter until a differential test proves it** ([06](06-validation.md)).

## `concesiones/busqueda`

```
GET /api/concesiones/busqueda?page=0&pageSize=10000&fechaDesde=01/01/2025&fechaHasta=31/12/2025
```

2026 YTD baseline for the evidence column = `6,358,753`.

| Parameter | Format | Status | Evidence |
|---|---|---|---|
| `page` | int, 0-based | works | verified to page 2,147 |
| `pageSize` | int | works | 10,000 honoured |
| `fechaDesde` / `fechaHasta` | **dd/mm/yyyy** | works | filters `fechaConcesion`; year 1900 -> 0 |
| `nifCif` | NIF string | works | `Q2866001G` -> 372 |
| `finalidad` | int id | works | bogus `999` -> 0 |
| `instrumentos` | int id | works | `1` -> 6,346,522 |
| `regiones` | int id | works | `3` -> 124,180 |
| `tipoAdministracion` | char | works | `C` -> 4,345,425 |
| `numeroConvocatoria` | string | works | |
| `beneficiario` | unknown | **400** | known param, format undiscovered |
| `beneficiarios`, `descripcionBeneficiario`, `idPersona`, `nivel1`, `mrr` | — | **silently ignored** | return unfiltered baseline |

`nifCif` is the workhorse — it answers "how much did this entity receive".

**Record fields:** `id, codConcesion, fechaConcesion, beneficiario, instrumento, importe, ayudaEquivalente, urlBR, tieneProyecto, numeroConvocatoria, idConvocatoria, convocatoria, descripcionCooficial, nivel1, nivel2, nivel3, codigoInvente, idPersona, fechaAlta`.

**There is no modification timestamp.** Content hashing is the only way to detect a correction ([04](04-sync.md)).

`urlBR` links back to the BOE disposition — a free cross-source key.

## Other endpoints

```
GET /api/convocatorias/busqueda?page=&pageSize=&fechaDesde=&fechaHasta=&finalidad=
GET /api/grandesbeneficiarios/busqueda?page=&pageSize=
GET /api/{finalidades|instrumentos|actividades|regiones|beneficiarios|objetivos|reglamentos|sectores}?vpd=GE
```

- `grandesbeneficiarios?ejercicio=` is **silently ignored** — 2025 and 2026 both return 148,763, identical to unfiltered.
- Taxonomy endpoints return a **bare JSON array**, not the paged envelope. The parser must branch. `regiones` is a nested tree with `children`.

## Response envelope

`content[]`, `totalElements`, `totalPages`, `last`, `number`, `size`, `advertencia`.

`advertencia` states the reuse conditions and warns the data is *"de naturaleza dinámica ... sometidos a correcciones"*. Assert its presence as a shape check.

## Encoding

Search responses are UTF-8. **Error and block pages are latin-1.** Decode accordingly, and store raw bytes before decoding.
