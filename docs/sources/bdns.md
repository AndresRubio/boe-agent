# The BDNS source

BDNS (Base de Datos Nacional de Subvenciones) is Spain's national register of public grants. It is published by SNPSAP, the national transparency portal for subsidies, at `infosubvenciones.es`. It is the only source of the grants ledger.

The API is public and needs no key. It is also hard to trust: several of its failures arrive as HTTP 200 with a body that looks usable. This page describes those failures and what the code does about each one. The other source is described in [boe.md](boe.md).

## Endpoints

The base address is `https://www.infosubvenciones.es/bdnstrans/api/`.

| Endpoint | Used for |
|---|---|
| `concesiones/busqueda` | Grants, asked one award day at a time |
| `grandesbeneficiarios/busqueda` | Yearly totals per large beneficiary, used to reconcile our own sums |
| `finalidades`, `instrumentos`, `actividades`, `regiones`, `beneficiarios`, `objetivos`, `reglamentos`, `sectores` | The eight taxonomies, sent with `vpd=GE` |

`convocatorias/busqueda`, the calls for applications, exists and is not ingested.

`vpd` names a portal. It must be present for some taxonomies (`finalidades` and `beneficiarios` answer 400 without it), an unknown value returns an empty 204, and `GE` and an empty value return the same bytes (measured 2026-09-12). The code always sends it, so the stored source address reproduces the request.

`src/boe_agent/sources/bdns.py` holds this knowledge. `src/boe_agent/network/client.py` does the HTTP work and knows nothing about BDNS.

## Six ways of answering wrong

| # | What happens | What the code does |
|---|---|---|
| 1 | The web application firewall blocks us with a latin-1 HTML page titled "Página Rechazada" and status 200 | A body that starts like HTML is a block whatever its status. The client stops, does not retry and refuses every later request |
| 2 | An unknown query parameter is dropped, and the whole unfiltered table comes back with status 200 | Only parameters proven by a differential test are used, and each record's date is checked against the day requested |
| 3 | Error bodies are latin-1 while successful bodies are UTF-8 | Bodies are decoded as UTF-8 only. A decoding failure is an invalid response, with no fallback |
| 4 | `204 No Content` arrives with an empty body, which is a success status | An empty body is an invalid response |
| 5 | An impossible date does not fail. Day 32 or month 13 rolls forward to a real date | Functions take a `date` object and format it in one place |
| 6 | An expensive query answers 200 with valid JSON, `ERR_MANTENIMIENTO_BBDD`, saying the database is under maintenance, after about 60 seconds | The response lacks the `advertencia` field that every real page carries, so it is rejected |

The sixth cannot be told apart from real maintenance. It was seen when counting a year of grants with a purpose filter (2026-09-13). The client makes three attempts, so one such query costs about three minutes before it fails.

Checks run in a fixed order: decoding, HTML block, status, empty body, JSON shape, `advertencia`. Shape comes before status because the status is right in most of the cases above.

## Which parameters filter

A parameter counts as a filter only when a made-up value returns zero and a valid value returns strictly fewer records than no filter at all.

| Parameter | Behaviour |
|---|---|
| `page`, `pageSize` | Work. Pages start at 0 and a size of 10,000 is honoured |
| `fechaDesde`, `fechaHasta` | Work, on the award date (`fechaConcesion`), in `dd/mm/yyyy` |
| `nifCif` | Works, over the whole history and not a year |
| `finalidad`, `instrumentos`, `regiones`, `tipoAdministracion`, `numeroConvocatoria` | Work |
| `beneficiario` | Answers 400; the format it expects is unknown |
| `beneficiarios`, `descripcionBeneficiario`, `idPersona`, `nivel1`, `mrr` | Ignored |
| `ejercicio` on `grandesbeneficiarios` | Ignored: 2025 and 1999 both returned 148,916 rows (2026-09-13) |

The date format matters. For 3 September 2026 the right form returned 600 records, the ISO form returned 400, and the day and month swapped returned 124,471 records with no error (2026-09-12).

The award procedure cannot be filtered or read. The parameters that look like it are ignored, and no field states it. How the project estimates it is in [coverage and metrics](../coverage-and-metrics.md).

## What a record holds

A page has `content`, `totalElements`, `totalPages`, `number`, `size`, `last` and `advertencia`. The last one is a notice that the data is dynamic and subject to correction.

| Source field | Stored in `grants` as | Note |
|---|---|---|
| `id` | `id` | The key of the grant |
| `fechaConcesion`, `fechaAlta` | `grant_date`, `registration_date` | Award, and entry in the register |
| `beneficiario` | `beneficiary_nif`, `beneficiary_raw` | One text field. The NIF (Spanish tax number) is its first word |
| `idPersona` | `person_id` | BDNS's own identifier of the recipient |
| `ayudaEquivalente` | `aid_equivalent` | The authoritative amount |
| `importe` | `face_amount` | The nominal amount |
| `instrumento` | `instrument`, `instrument_raw` | Free text, matched to the taxonomy after folding case and spaces |
| `nivel1`, `nivel2`, `nivel3`, `codigoInvente` | `level1`, `level2`, `level3`, `invente_code` | The body that awarded it |

The record also carries the call for applications, its number and title, and the link to its rules. It has no modification date and no purpose, so a correction can only be found by comparing content.

`ayudaEquivalente` is the amount to add up. For a guarantee, `importe` is the sum guaranteed and overstates the aid by up to 16.7 times: one record states 499,697.91 against 29,981.87 euros. The two agree in 99.3% of the records sampled. Against BDNS's own yearly totals, `ayudaEquivalente` matched 19 of 19 cells and `importe` 17 of 19 (2026-09-13).

## Limits

BDNS documents no rate limit and offers no bulk export. The client leaves at least one second between the start of one request and the next. That interval cannot be lowered against the real source. It respects `Retry-After` up to 60 seconds and fails on a longer one. Status 408, 429 and 5xx are retried with a doubling wait; other 4xx are not. An optional cap limits the requests of a run, retries included.

The firewall has no clear threshold. In December 2026 it blocked runs after 7, 15, 18 and 186 requests, while 522 requests on 2026-12-27 met no block.

Cost depends on the offset. Past about 400,000 records a page takes 11 to 14 seconds whether it holds 200 rows or 10,000 (2026-09-13), so the code asks for 10,000. The largest day of 2025, 3 November, has 2,199,126 records: 220 pages, or about 41 minutes. At 200 rows a page it would take about 35 hours.

History starts in 2022, and the years before 2025 are thin. Between 2024 and 2025 the register grows from 1,204,002 to 19,692,438 records (2026-09-11). That growth comes from more bodies publishing, so totals from different years should not be compared.

## Walking a day

Pages are read in order while BDNS may be changing them. The walk fails, and the day is not marked as done, when any of these happens:

- the records received do not add up to `totalElements`
- a page is empty while records remain
- the total changes during the walk
- a record appears twice
- the total is zero

An interrupted day resumes when its stored pages are contiguous from page 0, there are at least two, and they share one page size and total. The last stored page is requested again as a control. If its hash, discarded count or total differs, the walk restarts at page 0.

One gap remains: if a record leaves a page already read while another enters it, the totals still match and one record can be skipped. An edit that keeps the day's count unchanged is also invisible to the daily check in [ingestion](../ingestion.md).

## Decisions

Shape is checked before status. Relying on `raise_for_status()` was rejected because most failures arrive as 200 or 204.

A block is never retried. Retrying was rejected because more requests to a firewall that has just refused us only lengthen the block.

Requests are sequential. A few parallel requests would be faster. The source is a public service with an undocumented limit, so one client sends one request at a time.

Days are asked by award date. It is the only date the API filters on. The register often receives a grant months after its award, so past days are checked again, as [ingestion](../ingestion.md) explains.
