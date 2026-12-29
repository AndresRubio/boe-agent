# Validation and quarantine

## Three failure modes that all return HTTP 200

1. **WAF block**: latin-1 HTML page titled *"Página Rechazada"*, served from `webpub2.igae.hacienda.gob.es` with a support ticket number. Status 200.
2. **Silently ignored filter**: unknown parameters are dropped and the full unfiltered table is returned. Status 200.
3. **Wrong-encoding body**: error pages are latin-1 where success is UTF-8.

**Therefore: validate content shape before status code.** A body beginning `<html` is a block, not data.

Two more have since been measured and live in [02](02-api-bdns.md): a fourth, **`204 No
Content` with an empty body** (2026-09-12), and a fifth, **HTTP 200 carrying valid JSON
`{"codigo":"ERR_MANTENIMIENTO_BBDD",...}`** (2026-09-13). The fifth matters here because
of where it is caught: every rung of `http.py` passes it except `exige_advertencia`, an
**optional** parameter, and it costs ~180 s per day that provokes it, since
`RespuestaInvalida` is retryable. A sweep that does not **count** these leaves exactly
the gap the failed-count invariant below exists to close.

*(Added 2026-12-27, PROGRESS.md §133.)* Two more bodies are a `RespuestaInvalida`: one that
cannot be decompressed (`httpx.DecodingError`, which is not a `TransportError`), and JSON with an integer of more
than 4,300 digits, which Python refuses to convert. The client retries both, except in the BOE summary's JSON, which
is read after the client returns; there the day fails and the queue tries it again. A gzip body cut short is not
one of them: `httpx` returns the part that arrived. Whether BDNS or BOE has ever sent any of these is unmeasured.

*(Added 2026-12-29, PROGRESS.md §138.)* The client asks only once when the source refuses the request itself: any 4xx
except 408 and 429 (a 404 was already an `AusenciaEsperada`). It is still a `RespuestaInvalida`, so the sweeps and the
queue treat the day as before. Status 408, 429 and 5xx are retried. When the answer carries `Retry-After` in seconds, the
client waits that long if it is more than its own wait, up to 60 s (`ESPERA_MAXIMA_PEDIDA`). If the source asks for
more, the request fails there. The date form of `Retry-After` is not read. Whether BDNS or BOE sends either form is
unmeasured.

## Invariants

Violation means **quarantine**, never best-effort admission.

| Invariant | Source |
|---|---|
| every `Formalización contrato` yields >=1 awardee | BOE |
| awardee count **==** selected-offer-value count | BOE (held 176/176) |
| any `<dt>` heading label never seen before -> quarantine + alert | BOE |
| re-paged day count **==** count-ledger probe | BDNS |
| per-entity totals reconcile against `grandesbeneficiarios` **by `ayuda_equivalente`, and the comparison publishes its coverage with a denominator** | BDNS |
| `advertencia` field present on paged responses | BDNS |
| **no record arrives twice in one paging pass**: every record's key is kept for the pass and a repeat raises `PaginacionIncompleta` before the page is written. The key is the `id`, or the whole record when it has no integer `id`; a record without one is not refused, so it reaches L0 and goes to quarantine on its own. The aggregate has no `id`, so its rows go whole, since `(idPersona, ejercicio)` is only measured unique within 2025. The lengths summing to `totalElements` does not show it: a grant added at the front and one withdrawn further down, during one pass, shift every later page by one with the total intact (ING-1, unit §109). A set and not the cheaper "first id below the previous page's last", because no document guarantees the order; 2,199,126 integer ids, the largest day, take about 137 MB. It does not see the mirror case, a skip (a grant withdrawn from a fetched page plus an older one entering below the boundary shift the next pages left with nothing repeated): that is ING-3 in `pendientes.md` | BDNS |
| **a failed count is never folded into a sum**; it is an explicit error state, not a zero | both |
| **a suspiciously empty result is an error state, not data**; an empty batch is never applied | both (BDNS grants have one exception since 2026-11-14, unit B6: see the note under *Guard at both layers*) |
| `finalidad` coverage on ingested concesiones is 100% | BDNS |
| no level of the granting body carries `U+001F` or `U+001E`, the marks of the payer dimension's key (added 2026-12-27, PROGRESS.md §134; see [`01-model.md`](../storage/01-model.md)) | BDNS |

## Differential filter tests in CI

Every filter parameter, every run: **a bogus value must return 0, and a valid value must return strictly less than the unfiltered baseline.**

- `finalidad=999` -> 0: passes
- `grandesbeneficiarios?ejercicio=2026` vs `=2025` -> both **148,916**, identical to unfiltered: **fails** (re-measured 2026-09-13; this line recorded **148,763** until then, the count measured 2026-09-11. The total grows, and `ejercicio` still does not filter it. The verdict of the differential test does not change; the figure does. See `02-api-bdns.md` and `08-measurements.md`, which were annotated on the branch while this copy was missed.) Re-verified 2026-09-13 with a **second** value, `ejercicio=1999`, an exercise with no rows: also 148,916. One value proves less than two.
- **`grandesbeneficiarios?nifCif=` -> passes**, added 2026-09-13. `Q2866001G` -> **5**, bogus `ZZZZZZZZZ` -> **0**, misspelt `ZZZnifCif=Q2866001G` -> **148,916**. This parameter had not been tested on this endpoint before (untested, not broken), so the endpoint had one proven-ignored filter recorded and no proven-working one.

This is the only mechanism that catches a filter silently ceasing to filter.

### Reconciling by the wrong column would not be caught here

Measured 2026-09-13 over **19 (entity, year) cells** from 4 entities chosen by size
(`Q2866001G`, `A85309219`, `Q1800796C`, `Q2818002D`; 13,887 concession records between
them): `grandesbeneficiarios.ayudaETotal` equals our sum of **`ayudaEquivalente` in 19 of
19 cells, to the cent**, and our sum of **`importe` in 17 of 19**. Both misses are small
and neither has a visible pattern (€1,415.00 on €154,292,520.05 and €264,464.91 on
€761,946,962.65), which is how the wrong column survives for months, read as "source
rounding". Hence the invariant above names the column.

Two things that measurement also settles: `ejercicio` in `grandesbeneficiarios` **is the
year of `fechaConcesion`** (19/19 cells, so not the call year and not the payment year),
and the concept is **committed, not paid, with no separate minorations**: there is no
residue left to explain, and none of the 13,887 records carries a negative `importe` or
`ayudaEquivalente`.

**The denominator, which every verdict needs.** Four entities out of 32,934 is a tiny
sample skewed to the large; it demonstrates the *mechanism*: had the concept been
anything else it would have failed in all four. The ceiling for the real thing is
measured separately: of the **32,934** `grandesbeneficiarios` rows for `ejercicio=2025`,
**32,665 (99.18%)** yield an extractable NIF, carrying **98.997%** of the money
(€38,250,942,381.08 of €38,638,483,597.36). The remaining **269 rows are
€387,541,216.28** that no NIF key can cross. That figure is published, never rounded
away into "they all reconcile".

### Why the failed-count invariant exists

Summing 2025 concesiones across all 21 `finalidad` values gave "62.99% uncoded". The largest slice had timed out and been treated as absent. The true figure is **0.000% uncoded**.

Same failure family as the other three: a silent failure producing a confident, wrong number. Treat an unanswered request as an error that aborts the aggregate, never as a zero.

## Quarantine store

The quarantine store is separate from the ledger and can be reviewed. Each record retains:

- its L0 raw reference
- the invariant it violated
- the parser version
- whatever partially parsed

A parser fix **reprocesses quarantined records from L0 with no network traffic**.

> *2026-10-15 (`PROGRESS.md` §52, B3): a record keeps one open quarantine row. When a window
> is projected from a newer observation or with another parser, the rows of the earlier one
> are closed as superseded (a note in `detalle`), not left open beside the new one.*

## Coverage as a published number

Every view carries `N records quarantined · €X unattributed` beside the headline, not in a methodology page nobody opens. Quarantine above threshold pages a human instead of degrading silently.

**Rationale.** What the project offers is numbers that can be audited. A system that under-reports by a stated amount is credible. One that silently reports wrong numbers is worthless, and you cannot tell which you have.

It has already happened: a number-anchored BOE parser ran clean, reported 60/60 success, dropped 11.4% of announcements including a €4.9M contract, and produced a single-bidder rate 12 points wrong.

## Why the empty-result invariant exists

The same failure family, one layer down. The taxonomy loader treated "no ids in
this batch" as "every id was withdrawn", so a BDNS `200` carrying an empty array
would tombstone an entire dimension (all 21 `finalidades`, all 186 `objetivos`),
return a cheerful counter dict, and raise nothing. The next run would reinsert
them as new records, fabricating a version-change event that never happened.

`WHERE valid_to IS NULL` is what every downstream join reads, so the coverage
figure would have gone to zero while every check passed.

Caught in review, before it ran against real data. It is recorded here because
the original rule was written about *counts* and stopped there: an aggregate
refusing to swallow a failed count is worth little if the batch beneath it can
still arrive empty and be believed. **Neither a count nor a batch is allowed to
fail silently.**

Guard at both layers: the source rejects an empty array from an endpoint that
is never legitimately empty, and the loader refuses an empty batch before
touching the database.

*Note, 2026-11-14 (unit B6, design §2.2 and §2.3).* The refusal has one exception,
for the projection of BDNS grants only; the BOE's guards are unchanged. A BDNS day
whose batch came out empty, or whose tombstones would close more than a fifth of what
L1 holds, is applied in two cases, all or nothing:

- the shrink is confirmed. The total L1 was last projected against (the anchor, in
  `recorte_proyectado`) is bigger than the cut's total, and a complete observation of
  the ledger (`sin_cambios`, `repaginada` or `ingerida`) at least 12 h after the cut's
  newest page declares the cut's total. Then at most `anchor - total` tombstones are
  written. A `fallo` row neither confirms nor blocks;
- a person who checked the source accepted it with
  `proyeccion --aceptar-merma AAAA-MM-DD TOTAL "motivo"`, at the cut's total (used
  once, and refused if a newer ledger total contradicts it) or at 0. A 0 is accepted
  only after the ledger shows the source answered 0, and it expires once a complete
  observation with records is newer than it.

Without either, the batch is still refused. A day the source declares at
`totalElements: 0` is never applied automatically.

## Provenance must reproduce the fetch

A `source_url` that cannot be replayed is worse than no column at all: it
invites a reader to trust a check nobody can actually run.

The taxonomy loader first recorded a URL built from the endpoint name, which omitted the
`vpd=GE` selector that the real request carried. Lineage is now taken from the request
that actually went out, not re-assembled afterwards.

**Corrected 2026-09-12: right conclusion, wrong reason.** This passage used to say the
stored URL pointed at "a different vertical, or none". It does not: `vpd=GE` and `vpd=`
return byte-identical responses, so the value selects nothing ([02](02-api-bdns.md)). The
real defect is replayability: replaying `finalidades` without `vpd` returns **HTTP 400**,
not different data. A provenance URL that 400s on replay is the unusable check
this section warns about, so the rule stands unchanged.
