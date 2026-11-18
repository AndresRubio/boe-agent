# BDNS request contract

Base: `https://www.infosubvenciones.es/bdnstrans/api/`  ·  no auth  ·  `Accept: application/json`

## The governing rule

**BDNS silently drops unrecognised parameters.** `ZZZbogus=1` returns the identical unfiltered count to no filter at all. It returns `400` only for a *known* parameter in a *bad format*.

A typo'd filter does not fail: it returns the whole table. **Nothing is a filter until a differential test proves it** ([06](06-validation.md)).

## `concesiones/busqueda`

```
GET /api/concesiones/busqueda?page=0&pageSize=10000&fechaDesde=01/01/2025&fechaHasta=31/12/2025
```

2026 YTD baseline for the evidence column = `6,358,753`.

| Parameter | Format | Status | Evidence |
|---|---|---|---|
| `page` | int, 0-based | works | verified to page 2,147 |
| `pageSize` | int | works | 10,000 honoured |
| `fechaDesde` / `fechaHasta` | **dd/mm/yyyy** | works, differential-proven | filters `fechaConcesion`; Jan 2025 alone 2,468,555 vs full-year 19,688,482 (2026-09-13). **The wrong format that matters does not fail** (see below) |
| `nifCif` | NIF string | works, **not year-scoped** | `Q2866001G` -> 5,867 (full history, 2022-01-01 -> 2026-09-10, measured 2026-09-13); combines with `fechaDesde`/`fechaHasta`, and scoped to 2026 YTD alone it is 375 |
| `finalidad` | int id | works | bogus `999` -> 0 |
| `instrumentos` | int id | works | `1` -> 6,346,522 |
| `regiones` | int id | works | `3` -> 124,180 |
| `tipoAdministracion` | char | works | `C` -> 4,345,425 |
| `numeroConvocatoria` | string | works | |
| `beneficiario` | unknown | **400** | known param, format undiscovered |
| `beneficiarios`, `descripcionBeneficiario`, `idPersona`, `nivel1`, `mrr` | — | **silently ignored** | return unfiltered baseline |

`nifCif` is the workhorse: it answers "how much did this entity receive".

### `nifCif` is not scoped to the current year

The 372/42 figure in `08-measurements.md` and elsewhere in this spec set was measured within
a 2026-YTD context, and is correct for that window: it describes **the context the number
was taken in, not a limit `nifCif` enforces**. Measured 2026-09-13 on `Q2866001G`, `nifCif`
alone, with no date filter, returns the **entire history**: 5,867 records, 2022-01-01 ->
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
different day with status 200 and a valid envelope. That is a third instance of
this API's governing pattern, and the reason the ingestion code takes a
`datetime.date` and formats `dd/mm/yyyy` in exactly one place.

**Record fields:** `id, codConcesion, fechaConcesion, beneficiario, instrumento, importe, ayudaEquivalente, urlBR, tieneProyecto, numeroConvocatoria, idConvocatoria, convocatoria, descripcionCooficial, nivel1, nivel2, nivel3, codigoInvente, idPersona, fechaAlta`.

**There is no modification timestamp.** Content hashing is the only way to detect a correction ([04](04-sync.md)).

`urlBR` links back to the BOE disposition, which gives a free cross-source key.

## Other endpoints

```
GET /api/convocatorias/busqueda?page=&pageSize=&fechaDesde=&fechaHasta=&finalidad=
GET /api/grandesbeneficiarios/busqueda?page=&pageSize=
GET /api/{finalidades|instrumentos|actividades|regiones|beneficiarios|objetivos|reglamentos|sectores}?vpd=GE
```

- `grandesbeneficiarios?ejercicio=` is **silently ignored**. It was re-verified 2026-09-13
  with **two** values, not one: `ejercicio=2025` **and `ejercicio=1999`** (an exercise with
  no rows at all) both return the whole **148,916**, as do unfiltered and
  `ZZZbogus=1`. It paginates exactly like `concesiones/busqueda` (same envelope, `advertencia`
  present, `page=1` != `page=0` by `idPersona`); the whole table is 15 pages at
  `pageSize=10000`, ~1 s each, and paginating it end to end returns **148,916 of 148,916
  declared** with no page repeating. Record shape: **`ayudaETotal`, `beneficiario`,
  `ejercicio`, `idPersona`**. That is four fields and no `nif` field, but the NIF is the first
  token of `beneficiario` just as in `concesiones/busqueda`, and `idPersona` is also present.
  A row is (entity, `ejercicio`), not entity, except within one exercise: for `ejercicio=2025`
  the 32,934 rows carry **32,934 distinct `idPersona`**, 1:1, so there one row is one entity.
  See `08-measurements.md` for the full findings.
- **`nifCif` DOES filter `grandesbeneficiarios`**, measured 2026-09-13. The unit-5 spec
  set had left it explicitly untested ("not tested: not needed for the question"), which
  is not the same as untrue. It is differential-proven with all three pieces the governing
  rule demands:

  | request | `totalElements` |
  |---|---|
  | `nifCif=Q2866001G` | **5** |
  | `nifCif=ZZZZZZZZZ` (bogus, same length) | **0** |
  | `ZZZnifCif=Q2866001G` (misspelt parameter name) | **148,916** |

  That third row is what makes it a proof rather than a coincidence. Consequence for unit
  6: a full 2025 reconciliation still needs the 15-page sweep, but **investigating one
  disagreeing entity costs one request per side**, not a re-paginate. Not tested: whether
  `nifCif` returns an entity's complete history here. It returned 5 rows for Cruz Roja,
  its five exercises 2022-2026, which fits; but no entity with gaps in its exercises was
  tried.
- Taxonomy endpoints return a **bare JSON array**, not the paged envelope. The parser must branch. `regiones` is a nested tree with `children`.

### `vpd` is a required gate whose value does not filter

Differential-proven 2026-09-12 over `finalidades`, `instrumentos`, `beneficiarios`:

| variant | result |
|---|---|
| `vpd=GE` | 21 / 6 / 5 records |
| `vpd=` (empty) | **byte-identical** to `vpd=GE`, same sha256 |
| `vpd=ZZZ` | **HTTP 204**, empty body |
| omitted | **HTTP 400** on `finalidades` and `beneficiarios`; succeeds on `instrumentos`, byte-identical |

So `vpd` is neither of the two categories above. It is **not silently ignored**: a bogus
value is rejected and omission 400s on most endpoints. It is **not a filter** either,
because `GE` and empty return the same bytes. It is a gate you must pass, whose value
selects nothing. Send `vpd=GE` and record it in provenance, because a replay without it
fails, even though it does not change what comes back.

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
error as data, which is invariant 4 exactly, arriving in a success costume. The ladder in
`http.py` catches it today only as a side effect: `json.loads("")` raises and becomes
`RespuestaInvalida`. **Fixed 2026-09-12:** an explicit rung now raises
`RespuestaInvalida` naming the status code, and it sits *below* the 404 rung so a
legitimately empty 404 (BOE on a Sunday) stays an expected absence instead of becoming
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

Status 200, UTF-8, syntactically valid JSON, a `dict`: it walks past rungs 2 through 7
of `http.py` untouched. **The only thing that stops it is rung 8, `exige_advertencia`,
which is an optional parameter.** That has three consequences:

1. **The project is protected, and only just.** `Cliente.total_elements` and
   `recorrer_dia` both pass `exige_advertencia=True`, so this arrives as
   `RespuestaInvalida`. A future caller using `get_json` at its default
   (`exige_advertencia=False`) against an enveloped endpoint **would eat this body as
   data**. The defence is a parameter somebody has to remember.
2. **It costs 60 s per attempt and is retried three times.** `RespuestaInvalida` is in
   `_REINTENTABLES`, so a day that provokes it burns **~180 s** before being recorded as
   a failure. Across 365 days, a half-hour maintenance window costs every day attempted
   in that window, at three minutes each, and not just one day.
3. **It is indistinguishable from real maintenance.** Nothing in the body says whether
   the query was too expensive or the database is down. Both want the same reaction (stop
   and come back later), so perhaps they need not be told apart; but they do need to be
   **counted**, because a sweep that swallows them leaves exactly the hole where a broken
   result reads as a clean zero.

Open decisions this raises, none of them taken: whether `exige_advertencia` should stop
being optional for enveloped endpoints, whether a body carrying `codigo: ERR_*` deserves
its own rung and its own exception, and whether this is worth retrying at 60 s a go at
all (`PROGRESS.md` §14b, D6-6).

**How that body was read.** The project's client raised `RespuestaInvalida` without
showing it. To describe the failure mode, **one** request was made with `httpx` directly,
carrying the same `USER_AGENT` and `ACCEPT` imported from `boe_agent.red.cliente`. It was the
only request of that measurement session not made through the client, and it only read what
the client had already rejected.

## Encoding

Search responses are UTF-8. **Error and block pages are latin-1.** Decode accordingly. Raw bytes are inspected before decoding (the `<html` check precedes everything) but **not stored**: the individual filter runs before L0, so what persists is the re-serialised surviving records ([07](07-layers.md)).

## The source module `fuentes/bdns.py`

This section holds the cases and the reasons behind the walks in `fuentes/bdns.py`. The module's docstrings say what each function returns and raises, and point here.

### Incomplete pagination

`PaginacionIncompleta` means nobody can assert that the day was walked in full. Four situations share the exception, because they have the same consequence: the coverage that would be published is not the one that was measured.

1. The sum of the `content` arrays received falls short of the `totalElements` that the response itself declares, or exceeds it.
2. A page arrives empty while records remain to be received. That page cannot be the stop signal, which would declare the day complete with fewer records than the envelope states. It cannot leave the loop requesting empty pages indefinitely either.
3. `totalElements` changes in the middle of the walk. The sum would then compare the walk of one state against the size of another, and a day can gain or lose records between two requests.
4. A record arrives twice in the same pass. It takes two shapes, and in both the lengths add up to the total:
   - A silently dropped `page` parameter. The server would return page 0 three times, the sum would come to exactly `totalElements`, and guard 1 would pass while two thirds of the day are missing.
   - A day that shifts. A new record with the highest id at the front and a withdrawal further down leave the total intact and move every later page by one position, so a page starts with the last record of the page before it (ING-1, local review of 2026-11-13).

   A guard that is satisfied while what it protects is broken is this project's characteristic failure mode.

### Seeing a record twice

`_sin_repetidos` is guard 4. It adds the keys of each page to the set of keys seen in the pass, and raises `PaginacionIncompleta` before the page reaches `al_recibir` if one was already there.

It looks at every key. Checking the first record of each page alone would miss the overlap that matters, which does not start at the first record. When a day shifts, the next page starts with the last record of the previous one and no first record repeats. The lengths adding up to the total does not reveal it, and the window would count as complete with one record seen twice and another never seen (ING-1, `2026-11-13-revision-local.md`).

It keeps a `set`, and does not compare borders (the first record of each page against the last of the page before), on purpose. Comparing borders is only valid if the source orders strictly by key, an order that no specification guarantees and the request does not ask for. Measured: 2,199,126 integers, the largest day of 2025 ([`hechos-medidos.md`](../hechos-medidos.md)), take about 137 MB in a `set`.

The key of a record depends on the endpoint:

- In `recorrer_dia` it is the record's `id` when that is an integer (`_clave_de_concesion`), because an integer takes little room: the largest day fits in those 137 MB. A record without an integer `id` gets the whole record as its key, a string that can never be confused with an `id`. Such a record is not refused. Refusing it brought the whole day down, and the queue retried the day until `dead_letter`, over one bad record. It reaches L0 with the others, and the projection quarantines it alone (`INVARIANTE_TIPO`, `parseo/concesiones.py`), which is what happened before guard 4 looked at every key. Outside the parser, what counts as an integer `id` has one definition, `id_de_concesion`: a JSON `true` or `2.0` is not one, although Python equates them to 1 and 2. The parser keeps its own check for its three integer fields (`_revisar_enteros`), and a test in `tests/parseo/test_concesiones.py` holds the two to the same answer. `paginas_redactadas.observaciones_de` reads a stored record through `id_de_concesion`, so a record of that kind never stands in for the grant 1 or 2 when the projection asks which day holds the newer copy. The quarantine step of `comandos/proyeccion.py` uses it too, to know which `id` to spare a tombstone.
- In `recorrer_grandes_beneficiarios` it is the whole record in canonical form (`_clave_entera`), because the endpoint carries no `id`. A record that the shift repeats arrives identical, byte for byte, on both pages, and two records that differ in anything are two records. Nobody knows whether a part of the row already tells them apart: that `(idPersona, ejercicio)` is unique in `grandesbeneficiarios` is only measured within 2025 ([`08-measurements.md`](08-measurements.md)), and a missing `id` tells nothing apart. Taking a part without measuring it would fail every pass over two legitimate rows. Two rows equal byte for byte do fail every pass, as they failed with the pair, and whether the source publishes any is not measured.

### Walking a day

`recorrer_dia` walks `concesiones/busqueda` for one whole day, page by page, and hands each page to `al_recibir` already filtered.

Its summary lists `paginas`, `desde_pagina`, `recibidos`, `registros`, `descartados` and `total_elements`. `paginas`, `recibidos`, `registros` and `descartados` count this pass only and are not the day's coverage: `paginas_redactadas.cobertura` answers that. Confusing the two is how a healthy-looking summary ends up describing something else. `total_elements` is the total the source declares for the whole day.

A large day takes tens of minutes. Without resuming, a late failure would throw away every request and everything already written to L0. With a `Reanudacion`, computed by the module that knows what is stored and not by this one, the walk starts at the control page in place of page 0.

When the resumption does not fit, `recorrer_dia` abandons it and walks the whole day from page 0. It does not raise, because raising would never converge: the sweep would re-page, `paginas_redactadas` would offer the same resumption, and the day would stay red for good. Resuming is an optimisation, and when its precondition fails the walk pays for the full pass.

Resuming switches off none of the four guards of `PaginacionIncompleta`:

- The final comparison is against `recibidos_antes + recibidos`, so it still measures the whole window, the pages fetched before this pass included.
- The set of keys seen starts empty, but a silently dropped `page`, which would return page 0 over and over, does not match the control page. The walk then abandons the resumption and hits guard 4 in the full pass.

Resuming does not see everything. The pages before the control page come from another pass, and the control page does not answer for them. If records enter and leave in equal number inside those pages between the two passes (a new record at the front and a withdrawal on page 1), the control page stays identical and the total intact, the sum adds up, and L0 keeps the withdrawn record and lacks the new one. No guard sees it. Only `ingesta_de_un_dia` resumes: the sweep, the queue and the scheduled run do not. It is ING-4 in [`pendientes.md`](../pendientes.md).

`recorrer_dia` is not a generator, on purpose. The checks that make "the pagination is complete" falsifiable can only run at the end, and in a generator they run only if the consumer exhausts it. A `break`, a lone `next()` or an `islice` would skip them without a sound, and leave a half-walked day that looks complete. With a callback the loop belongs to `recorrer_dia`, and nobody can dodge the checks. `taxonomias.cargar_todas(al_completar=)` follows the same pattern: it reports as it goes, because what is already written is real state even when the walk ends up raising.

### Resuming a walk

`Reanudacion` carries what `recorrer_dia` needs to know about a started day to continue it without going back to page 0. Its five values are bare on purpose. `db.paginas_redactadas`, which knows what is stored, computes them (its conditions are in [07, Resuming an interrupted day](07-layers.md#resuming-an-interrupted-day)). `fuentes/bdns.py` only compares them, and `recorrer_dia` stays the owner of its loop and of its checks. Making a walk resumable carelessly loses those checks, because the complete-pagination guards can only be checked at the end.

There is a control page, and not a plain `desde_pagina`, because resuming is exactly the operation that can fabricate a window that looks complete and is not: half the pages of one pass, half of another, and the sum adding up. Between two passes hours apart, two things change, and the check that catches one does not see the other:

1. The declared total moves. If it differs from the total the stored pages declared, the stored pages and the new ones describe different states and cannot be summed.
2. The content shifts while no figure moves. A withdrawn record and a newly registered one leave the total intact and shift every later page by one position. No sum reveals it (`cobertura()` would reconcile all the same). Only requesting the last stored page again and comparing shows it, and that page is `pagina_control`.

`content_hash` is the sha256 of the canonical serialisation of the surviving records, the value `l0_paginas.content_hash` stores. `descartados` travels separately because the hash does not see natural persons: a page with the same organisations and new natural persons has the same hash and is not the same page.

`recibidos_antes` is what pages 0 to `pagina_control` - 1 received. The control page is not included, because it is requested again and counted in the current pass. Without `recibidos_antes`, the final check would compare 20 pages against a total of 220.

None of the five values has a default, so a resumption without a hash or without a total cannot be built. A loose `desde_pagina` would be the back door that dodges `PaginacionIncompleta`.

### Walking `grandesbeneficiarios`

`recorrer_grandes_beneficiarios` walks all of `grandesbeneficiarios`, or the slice its filters impose, page by page.

The endpoint has no day parameter, since it is an annual aggregate by design, so the rule that fetching data is day-scoped ([04, Query scoping](04-sync.md#query-scoping)) does not apply to it. This API's governing failure mode does apply: an ignored filter returns the full table without warning.

Its four checks are those of `recorrer_dia`, for the same reasons and with the same exceptions. Only the key of a record changes: here it is the whole row (`_clave_entera`), because the endpoint carries no `id`. As in `recorrer_dia`, guard 4 looks at every key received in the pass. The reason for the whole row is in [Seeing a record twice](#seeing-a-record-twice).

A `totalElements` of 0 is refused, although a nonexistent `nifCif` produces it legitimately. `contar_grandes_beneficiarios` exists for that question, and there 0 is the answer. In the walk, the 0 arrives at the end of a pass that will be written or reconciled, and a summary of zeros that looks healthy is exactly what `VentanaVacia` prevents.

`recorrer_grandes_beneficiarios` is not a generator, for the reason given for `recorrer_dia`: the checks can only run at the end, and a caller's `break` would skip them silently.
