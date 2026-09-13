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
| `fechaDesde` / `fechaHasta` | **dd/mm/yyyy** | works, differential-proven | filters `fechaConcesion`; Jan 2025 alone 2,468,555 vs full-year 19,688,482 (2026-09-13). **The wrong format that matters does not fail** — see below |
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

- `grandesbeneficiarios?ejercicio=` is **silently ignored** — re-verified 2026-09-13 with
  **two** values, not one: `ejercicio=2025` **and `ejercicio=1999`** (an exercise with no
  rows at all) both return the whole **148,916**, as does unfiltered and as does
  `ZZZbogus=1`. Paginated exactly like `concesiones/busqueda` (same envelope, `advertencia`
  present, `page=1` != `page=0` by `idPersona`); the whole table is 15 pages at
  `pageSize=10000`, ~1 s each, and paginating it end to end returns **148,916 of 148,916
  declared** with no page repeating. Record shape: **`ayudaETotal`, `beneficiario`,
  `ejercicio`, `idPersona`** — four fields, no `nif` field, but the NIF is the first token
  of `beneficiario` just as in `concesiones/busqueda`, and `idPersona` is also present. A
  row is (entity, `ejercicio`), not entity — except within one exercise: for `ejercicio=2025`
  the 32,934 rows carry **32,934 distinct `idPersona`**, 1:1, so there one row is one entity.
  See `08-measurements.md` for the full findings.
- **`nifCif` DOES filter `grandesbeneficiarios`** — measured 2026-09-13, and the unit-5
  spec set left it explicitly untested ("not tested: not needed for the question"), which
  is not the same as untrue. Differential-proven with all three pieces the governing rule
  demands:

  | request | `totalElements` |
  |---|---|
  | `nifCif=Q2866001G` | **5** |
  | `nifCif=ZZZZZZZZZ` (bogus, same length) | **0** |
  | `ZZZnifCif=Q2866001G` (misspelt parameter name) | **148,916** |

  That third row is what makes it a proof rather than a coincidence. Consequence for unit
  6: a full 2025 reconciliation still needs the 15-page sweep, but **investigating one
  disagreeing entity costs one request per side**, not a re-paginate. Not tested: whether
  `nifCif` returns an entity's complete history here. It returned 5 rows for Cruz Roja,
  which are its five exercises 2022-2026 and fits — but no entity with gaps in its
  exercises was tried.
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

## A fifth failure mode: HTTP 200, valid JSON, "Aplicación en Mantenimiento"

Measured 2026-09-13. The year-scope count with `finalidad=15` **does not time out**. It
answers, after **60.2 seconds**, with this:

```
HTTP 200 · Content-Type: application/json · 165 bytes
{"codigo":"ERR_MANTENIMIENTO_BBDD","error":"Aplicación en Mantenimiento. Lo
 sentimos, la aplicación no está disponible en estos momentos. Inténtelo más
 tarde."}
```

Status 200, UTF-8, syntactically valid JSON, a `dict` — it walks past rungs 2 through 7
of `http.py` untouched. **The only thing that stops it is rung 8, `exige_advertencia`,
which is an optional parameter.** Three consequences worth having in front of you:

1. **The project is protected, and only just.** `Cliente.total_elements` and
   `recorrer_dia` both pass `exige_advertencia=True`, so this arrives as
   `RespuestaInvalida`. A future caller using `get_json` at its default
   (`exige_advertencia=False`) against an enveloped endpoint **would eat this body as
   data**. The defence is a parameter somebody has to remember.
2. **It costs 60 s per attempt and is retried three times.** `RespuestaInvalida` is in
   `_REINTENTABLES`, so a day that provokes it burns **~180 s** before being recorded as
   a failure. Across 365 days, a half-hour maintenance window is not one lost day, it is
   every day attempted in that window, at three minutes each.
3. **It is indistinguishable from real maintenance.** Nothing in the body says whether
   the query was too expensive or the database is down. Both want the same reaction — stop
   and come back later — so perhaps they need not be told apart; but they do need to be
   **counted**, because a sweep that swallows them leaves exactly the hole where a broken
   result reads as a clean zero.

Open decisions this raises, none of them taken: whether `exige_advertencia` should stop
being optional for enveloped endpoints, whether a body carrying `codigo: ERR_*` deserves
its own rung and its own exception, and whether this is worth retrying at 60 s a go at
all (`.superpowers/sdd/unidad-6-backfill/_medido.md` D6-6).

**How that body was read.** The project's client raised `RespuestaInvalida` without
showing it. To describe the failure mode, **one** request was made with `httpx` directly,
carrying the same `USER_AGENT` and `ACCEPT` imported from `boe_agent.http` — the only
request of that measurement session not made through the client, and it only read what
the client had already rejected.

## Encoding

Search responses are UTF-8. **Error and block pages are latin-1.** Decode accordingly. Raw bytes are inspected before decoding (the `<html` check precedes everything) but **not stored**: the individual filter runs before L0, so what persists is the re-serialised surviving records ([07](07-layers.md)).
