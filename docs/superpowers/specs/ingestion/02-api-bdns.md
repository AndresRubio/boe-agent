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
| `fechaDesde` / `fechaHasta` | **dd/mm/yyyy** | works, differential-proven | filters `fechaConcesion`; Jan 2025 alone 2,468,555 vs full-year 19,692,455. **The wrong format that matters does not fail** — see below |
| `nifCif` | NIF string | works, **not year-scoped** | `Q2866001G` -> **5,867** (full history, 2022-01-01 -> 2026-09-10, measured 2026-09-13); combines with `fechaDesde`/`fechaHasta` — scoped to 2026 YTD alone it is 375 |
| `finalidad` | int id | works | bogus `999` -> 0 |
| `instrumentos` | int id | works | `1` -> 6,346,522 |
| `regiones` | int id | works | `3` -> 124,180 |
| `tipoAdministracion` | char | works | `C` -> 4,345,425 |
| `numeroConvocatoria` | string | works | |
| `beneficiario` | unknown | **400** | known param, format undiscovered |
| `beneficiarios`, `descripcionBeneficiario`, `idPersona`, `nivel1`, `mrr` | — | **silently ignored** | return unfiltered baseline |

`nifCif` is the workhorse — it answers "how much did this entity receive".

### `nifCif` is not scoped to the current year

The 372/42 figure in `08-measurements.md` and elsewhere in this spec set was measured within
a 2026-YTD context, and is correct for that window — it describes **the context the number
was taken in, not a limit `nifCif` enforces**. Measured 2026-09-13 on `Q2866001G`: `nifCif`
alone, with no date filter, returns the **entire history** — 5,867 records, 2022-01-01 ->
2026-09-10, 133 distinct spellings, one `idPersona`. It combines correctly with
`fechaDesde`/`fechaHasta`: scoped to 2026 YTD it gives 375 (still 42 spellings); scoped to
2025 it gives 1,290 (100 spellings). See `08-measurements.md` "Entity identity".

### The date format fails silently in the direction that matters

Measured 2026-09-12 on `concesiones/busqueda`, same day either way:

| `fechaDesde`=`fechaHasta` | result |
|---|---|
| `03/09/2026` (correct) | 600 records |
| `2026-09-03` (ISO) | **HTTP 400** |
| `09/03/2026` (day and month transposed) | **124,471 records, no error** |

ISO fails loudly, which is the harmless case. The one that bites returns a
different day with status 200 and a valid envelope — a third instance of this
API's governing pattern, and the reason the ingestion code takes a
`datetime.date` and formats `dd/mm/yyyy` in exactly one place.

**Record fields:** `id, codConcesion, fechaConcesion, beneficiario, instrumento, importe, ayudaEquivalente, urlBR, tieneProyecto, numeroConvocatoria, idConvocatoria, convocatoria, descripcionCooficial, nivel1, nivel2, nivel3, codigoInvente, idPersona, fechaAlta`.

**There is no modification timestamp.** Content hashing is the only way to detect a correction ([04](04-sync.md)).

`urlBR` links back to the BOE disposition — a free cross-source key.

## Other endpoints

```
GET /api/convocatorias/busqueda?page=&pageSize=&fechaDesde=&fechaHasta=&finalidad=
GET /api/grandesbeneficiarios/busqueda?page=&pageSize=
GET /api/{finalidades|instrumentos|actividades|regiones|beneficiarios|objetivos|reglamentos|sectores}?vpd=GE
```

- `grandesbeneficiarios?ejercicio=` is **silently ignored** — measured 2026-09-13,
  `ejercicio=2025` and unfiltered both return **148,916** (this total has grown since the
  148,763 last recorded here — see `08-measurements.md`). Paginated exactly like
  `concesiones/busqueda` (same envelope, `advertencia` present, `page=1` != `page=0` by
  `idPersona`). Record shape: **`ayudaETotal`, `beneficiario`, `ejercicio`, `idPersona`** —
  four fields, no `nif` field, but the NIF is the first token of `beneficiario` just as in
  `concesiones/busqueda`, and `idPersona` is also present. A row is (entity, `ejercicio`), not
  entity. See `08-measurements.md` for the full findings.
- Taxonomy endpoints return a **bare JSON array**, not the paged envelope. The parser must branch. `regiones` is a nested tree with `children`.

### `vpd` is a required gate whose value does not filter

Differential-proven 2026-09-12 over `finalidades`, `instrumentos`, `beneficiarios`:

| variant | result |
|---|---|
| `vpd=GE` | 21 / 6 / 5 records |
| `vpd=` (empty) | **byte-identical** to `vpd=GE`, same sha256 |
| `vpd=ZZZ` | **HTTP 204**, empty body |
| omitted | **HTTP 400** on `finalidades` and `beneficiarios`; succeeds on `instrumentos`, byte-identical |

So `vpd` is neither of the two categories above. It is **not silently ignored** — a bogus
value is rejected and omission 400s on most endpoints — but it is **not a filter** either,
because `GE` and empty return the same bytes. It is a gate you must pass, whose value
selects nothing. Send `vpd=GE` and record it in provenance, because a replay without it
fails; not because it changes what comes back.

## Response envelope

`content[]`, `totalElements`, `totalPages`, `last`, `number`, `size`, `advertencia`.

`advertencia` states the reuse conditions and warns the data is *"de naturaleza dinámica ... sometidos a correcciones"*. Assert its presence as a shape check.

## A fourth failure mode: 204 with an empty body

Three failure modes arrive as HTTP 200 (WAF block as latin-1 HTML; silently dropped
parameters returning the unfiltered table; latin-1 error bodies). There is a fourth, and
it is not a 200: **`?vpd=ZZZ` returns `204 No Content`, `Content-Type: application/json`,
zero bytes.** Measured 2026-09-12.

204 is a *success* status, so `raise_for_status()` does not fire, and the body is empty
rather than malformed. Any code that reached for "no records" here would be reading an
error as data — invariant 4 exactly, arriving in a success costume. The ladder in
`http.py` catches it today only as a side effect: `json.loads("")` raises and becomes
`RespuestaInvalida`. **Fixed 2026-09-12:** an explicit rung now raises
`RespuestaInvalida` naming the status code, and it sits *below* the 404 rung so a
legitimately empty 404 — BOE on a Sunday — stays an expected absence rather than becoming
a retryable error.

## Encoding

Search responses are UTF-8. **Error and block pages are latin-1.** Decode accordingly. Raw bytes are inspected before decoding (the `<html` check precedes everything) but **not stored**: the individual filter runs before L0, so what persists is the re-serialised surviving records ([07](07-layers.md)).
