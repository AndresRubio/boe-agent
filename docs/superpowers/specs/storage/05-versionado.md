# Versioning

**Append-only versions, current-state view on top** ([ingestion decision 4](../ingestion/00-decisions.md)).

```
valid_from    timestamptz   when this version was first observed
valid_to      timestamptz   NULL = current
content_hash  text          hash of the source record as fetched
```

Current state is `WHERE valid_to IS NULL`.

## Why

BDNS states its data is *"de naturaleza dinámica … sometidos a correcciones"* and exposes **no modification timestamp**, only `fecha_concesion` and `fecha_alta`. Content hashing is the only way to detect a correction, and when one is detected the previous version needs somewhere to go.

> *"This figure was changed after publication"* is unavailable to anyone querying the API live, because BDNS only ever shows the present. Accumulated history becomes an asset the source itself cannot provide.

## Change detection

| Change | Detected by |
|---|---|
| record added | per-day count probe |
| record removed | per-day count probe, then ID set difference on re-page |
| **field edited in place** | **content hash only**; the count is unchanged |

The count-ledger probe cannot see an in-place edit. Per-record content hashing catches it on the next full re-page, backed by a periodic re-sweep.

## Tombstones

A record that disappears from a re-paged day gets `valid_to` set. **It is never hard-deleted**: a disappearance is itself an observation worth keeping, and the store is append-only.

Distinguishing a genuine withdrawal from a correction that changed the record's ID is not possible from the source. Both appear as a tombstone plus an insert; the spec does not claim to tell them apart.

> *2026-11-14, unit B6 ([design](../2026-11-14-unidad-b6-dia-menguante-design.md) §2.2, §2.4).
> A tombstone pass that would close more than a fifth of a window's current versions
> (`VentanaMenguada`), or an empty batch over a window L1 holds (`LoteVacio`), is applied once
> the shrink is confirmed: the total L1 was last projected against (`recorte_proyectado`) is
> bigger than the cut's, and a complete ledger observation at least 12 h after the cut's newest
> page declares the cut's total. Even then it is applied, all or nothing, only if its tombstones
> are no more than the records the source dropped since that projection
> (`lapidas_consentidas`). What the rule refuses, a person can accept for one day
> (`proyeccion --aceptar-merma`, recorded in `merma_aceptada`). A grant whose
> `fechaConcesion` moved sits in the current cuts of two days; the newer L0 observation (by
> `fetched_at`) speaks for it, and the older copy counts as a fifth outcome, `desplazada`,
> which writes nothing. A hand projection over unchanged L0 therefore writes no version.*

## Grain

Versioning is **per record**, not per fetched page. Re-paging a day of 10,000 records where one changed writes one new version, not 10,000.

## Rebuilding

L1 and L2 are rebuildable from L0. A parser fix replays with no network traffic. That is what earns the raw layer its keep, and why quarantined records carry their L0 reference.

## The grants store in `db/concesiones_versionadas.py`

This section holds the cases of `db/concesiones_versionadas.py`, BDNS's L1 store and its quarantine, with the reason for each rule. The module's docstrings say what each function returns and raises, and point here.

### Module invariants

- One row per version. `id` is not the primary key: the current version is the row with `valid_to IS NULL`, and a disappearance is a tombstone, never a `DELETE`.
- A record is unchanged if and only if both hashes match. `content_hash` moves when the source corrected the record, and `fila_hash` moves when the parser produces something else. That is why `corregida` and `reparseada` are two states.
- `parser_version` is the version that first produced those values. It is not touched when a new parser reproduces the same ones.
- A grant that L0 holds under two days lives in L1 under the day of its newest observation, and a window whose other day cannot be read is not written: the [B6 design, §2.4](../2026-11-14-unidad-b6-dia-menguante-design.md) gives the rule and its reasons.

### What `guardar_concesiones` writes

`guardar_concesiones` leaves the projection of a window in L1. It compares each writable grant with its current version:

| State | When | What it writes |
|---|---|---|
| `nueva` | there is no current version | one `INSERT` |
| `sin_cambios` | both hashes match | nothing: zero SQL, not even a courtesy `UPDATE` of `ingested_at` |
| `corregida` | `content_hash` differs | closes the current version (`valid_to = now()`) and inserts a new one, because the source changed |
| `reparseada` | `content_hash` matches and `fila_hash` differs | the same close and insert, because the parser changed and the source did not |
| `desplazada` | the current version is dated another day, and L0 holds that day with an observation as new as this copy's or newer | nothing: zero SQL, and L1 stays as it is ([B6 design, §2.4](../2026-11-14-unidad-b6-dia-menguante-design.md)) |

`desplazada` is counted apart from `sin_cambios` because it says that L0 keeps the grant under two days. If L0 cannot read that other day, the function raises `DiaAjenoIlegible` before writing anything, and the window waits.

When both hashes move, `corregida` wins, because it is the stronger statement: calling a record `reparseada` when the source also corrected it would hide the correction behind a fix of ours.

The tombstones come last. Every `id` with a current version in this window that does not come in `concesiones` is closed with `valid_to = now()`, never with a `DELETE`.

The unchanged path emits no SQL, and that includes the tombstone pass: the closing statement is emitted only when there is something to close. An `UPDATE ... WHERE <nothing>` would break nothing visible, but it would make the property unobservable, and `ingested_at` marks when this value was observed, not when someone looked again.

### The arguments of `guardar_concesiones`

`cuarentenar` is the destination of the rows that cannot be written. The function calls it once per `Rechazo`, at the end, with everything else already written. Normally it wraps `poner_en_cuarentena` with the L0 coordinates that only the conductor has. This module does not write the quarantine; the callback does. `'rechazos'` travels in the result as information, not as a destination: it lets the caller check that records read = `nuevas` + `sin_cambios` + `corregidas` + `reparseadas` + `desplazadas` + `len(rechazos)`. A `Rechazo` does not abort the window, and a rejected `id` stays out of the tombstone pass: if it already had a current version, that version stays alive with its earlier values.

`ids_cuarentenados` is the other half of the tombstone pass: the `id`s that the source did publish in this window and that do not arrive in `concesiones` because the parser set them aside earlier. If the caller does not name them here, this module takes them as absent from the source. They only go into `vistos`.

`procedencia_por_id` is the L0 provenance of each record (`ProcedenciaL0`: the `source_url` and the `fetched_at` of its page), required for every writable row. The `source_url` is written into the row, and the instant decides which of two copies of the same `id` is the newer. A `desplazada` stays in `vistos`: the source published it in this window and its current version belongs to another day, so the tombstone pass neither misses it nor touches it.

`lapidas_consentidas` is the bound on the tombstones of a shrinking day, and it is never negative. The conductor computes it ([B6 design, §2.2](../2026-11-14-unidad-b6-dia-menguante-design.md)). `VentanaMenguada` is not raised while the tombstones to write are no more than the bound, and an empty batch goes to the tombstone pass only if the current versions it would bury are no more than the bound either. Above it, both guards behave as always, and their messages say how much the bound admits. This layer receives the value and decides none of that, the same as with `ids_cuarentenados`.

The arguments are required, with no default. Forgetting `cuarentenar` always loses the record, and this way it is a `TypeError` at the call site. Forgetting `lapidas_consentidas` would leave the decision to bury a day to a default nobody chose. Forgetting `procedencia_por_id` would leave the decision of which copy wins to the order in which someone projects the windows. Forgetting `ids_cuarentenados` has a second defence in `VentanaMenguada`, with a hole of its own: a batch where only one or two ids are quarantined stays above the threshold and gets its false tombstone in silence.

### The guards of `guardar_concesiones`

There are four batch guards, and none leaves anything in the table: `VentanaAjena`, `IdRepetido`, `LoteVacio` and `VentanaMenguada`. The first three are checked in that order and before any write, so when one raises there is nothing to undo. The fourth cannot be checked that early: how much will be buried is not known until the batch is written, so it raises with rows already inserted and requires the caller's `rollback`.

A fifth check works per row, not per batch: `_revisar_escribible`, which can raise `PersonaFisicaEnL1` or set the row aside as a `Rechazo`. One more works per batch, reads L0 and writes nothing: `DiaAjenoIlegible`, raised before anything is planned ([B6 design, §2.4](../2026-11-14-unidad-b6-dia-menguante-design.md)).

The checks that need no database run first, in this order and before any write: `VentanaAjena`, `IdRepetido`, the row mirror of `_revisar_escribible`, and the L0 provenance of each writable row. `LoteVacio` has to read the table, so it runs after them, inside the transaction.

The safety net covers what the mirror does not see. The mirror in `_revisar_escribible` is a list of known bad values, and nothing readable in the migration bounds the set of ways a value can be unacceptable to the engine. So the `executemany` runs inside a `SAVEPOINT`, and if a `DataError` fires, the batch is reinserted row by row, each row in its own savepoint. The rows that fail come out as `Rechazo` instead of bringing down the window. The net does not make the mirror redundant: only the mirror can tell a natural person from a rejection, by the position of the asterisk.

### The row mirror

`_revisar_escribible` is the Python mirror of what the schema of `concesion` rejects for the value of a text. It checks five things, none stricter than the schema, in this order and no other, and the first that fires decides the outcome:

1. `es_mascara_inicial` on `beneficiario_raw` or `nif_beneficiario`: `PersonaFisicaEnL1`. It goes first, in a pass of its own over the two columns, because the owner's constraint wins over any other classification. Interleaved with the other checks, a row with a NUL and an initial mask would come out as a `Rechazo`, that is, to quarantine, which is exactly what Global Constraint 1 forbids.
2. `contiene_mascara` at any other position, in the same two columns (the exact mirror of `NOT LIKE '%*%'`): `Rechazo`.
3. `_NUL` in any text column. Postgres does not accept it in `text` in any column, so here the "schema" is the type and not a CHECK.
4. `id_persona <= 0`. This is a question of the domain, not of the type or the range (the value fits easily in a `bigint`): `entidad` builds its primary key on this value and rejects it when it is not positive. A zero written here leaves that dimension unable to be built on every retry, with a raw `CheckViolation`. It goes before the range because its diagnosis is more specific: "does not fit its column" would send someone looking for an overflow that is not there.
5. The integers that do not fit their column (see `_RANGOS_ENTEROS`).

It runs before touching the database because the Postgres exception does not carry the value, only the name of the constraint, and from there the two asterisk cases cannot be told apart. It is not the only defence. Nothing readable in the migration bounds the list, so behind it stands the safety net, by exception class, of `_escribir_plan`.

### Sanitising a quarantine row

`_sanear_para_cuarentena` is the same mirror on the `cuarentena` side: if `detalle` or `parcial` carry the mask character or a `NUL`, they are not persisted. The quarantine row is written anyway, which is what keeps the record visible and reprocessable, but with a redacted `detalle` that says what happened and points to L0. `parcial` is set to `None` instead of being redacted: today the parser never fills it, so there is no redacted form anyone would read.

The function inspects the structure, not its serialisation. `json.dumps` escapes the `NUL` into a six-character sequence, so searching for it in the serialised text is always false, and the row would reach `jsonb` for Postgres to reject with `DataError`.

It redacts instead of rejecting because an asterisk in the `detalle` of `instrumento_desconocido` (which embeds the source's raw text) says nothing about natural persons, but the CHECK rejects it and would drop the quarantine row, which is the only path left to that record. It does not clean character by character because, if the text were the masked name of a person, removing the asterisks would persist the rest.

### What `poner_en_cuarentena` records

`poner_en_cuarentena` returns one of three outcomes (`CUARENTENA_INSERTADA`, `CUARENTENA_REPLAY` or `CUARENTENA_REABIERTA`), and on return there is always a pending row for that grain. That is what the three mean, and it is the only reason a caller can count a record as "in quarantine". The outcome is a return value because "a resolved row has broken again" is a fact to report, and the conductor counts it.

Projecting the same observation again with the same parser does not duplicate the row: a replay is not a new anomaly. With a different parser it adds another row, because knowing that version 2 also rejected the record (or stopped rejecting it) is information this ledger exists to keep. `cuarentena_grano` decides that, not a read.

The grain does not include `resuelta_en`, so a new break on a row already resolved would collide with it, and `ON CONFLICT DO NOTHING` would swallow it whole, leaving the conductor adding one to `cuarentenados` with nothing recorded. So the resolved row is reopened with today's `invariante`, `detalle` and `parcial`, and the `detalle` keeps a note naming when the row was resolved. What reopening does not fix: `detectada_en` keeps the first detection of that grain, because a row is a row.

The replay writes nothing. The first statement is a `SELECT` of the grain, and if the row exists and is still pending, the function ends there without burning a sequence value. That `SELECT` does not decide whether to insert, since another transaction could fit between it and the `INSERT`. It is a shortcut that can only save work, and the engine takes the decision in one statement that covers the three cases with no race window.

`page_size` is needed although it is not on the record's surface: `cuarentena_l0_paginas_fk` references a six-column grain, so without it the row has nothing to point at. `paginas_redactadas.leer_ventana` does not return it, so whoever drives the projection has to take it from somewhere else.

`detalle` and `parcial` are redacted when they carry the mask character or a `NUL`, and the row is written anyway (see "Sanitising a quarantine row"). `parcial` travels as real `jsonb`, not as text, and `None` is written as SQL NULL, not as the `'null'::jsonb` that `Jsonb(None)` would produce.

The four integers are checked against the width of their column (`_RANGOS_ENTEROS`), in two ways, because they are two different cases:

- `page_size`, `pagina` and `posicion` are produced by our code from coordinates that L0 already stores as `integer`, so one out of range is a bug of ours: `FilaIncoherente`.
- `id_origen` comes from the source's record, and the column is nullable. An `id` that does not fit in `bigint` cannot drop the quarantine row (there is nothing behind it), so the row is written with `id_origen = NULL` and the reason in `detalle`. The `id` stays recoverable from L0 through the coordinates.

### The shrink guard

`VentanaMenguada` counts survivors, not arrivals: the ids that stay current after the batch is written, against those that were current just before the tombstone pass. An `id` that is `corregido` or `reparseado` survives (its earlier version was closed, but there is a new one), so only tombstones count.

If the disappearance were real, the guard still refuses it unless the shrink bound covers it. Lowering `UMBRAL_MERMA` to fit a case is not the way out. The conductor gives the bound, `lapidas_consentidas`, and the guard stays quiet while the tombstones to write are no more than that figure. The conductor decides when the bound is above 0 ([B6 design, §2.2](../2026-11-14-unidad-b6-dia-menguante-design.md)).

`LoteVacio` looks at whether anything comes, and `VentanaAjena` at whether it belongs to this day. Neither looks at how much is about to be buried. This guard is the net in case there is one more door to the same damage: it asks how much and not why, so it does not depend on knowing the mechanism.

`_verificar_merma_no_cubierta` applies it. When the tombstones are no more than the bound, it returns before counting: there is nothing to judge, and the query of current versions would be work for a verdict nobody uses. Its argument `trajo` is the number of distinct ids the window delivered, batch and parser quarantines together. It separates "the window came short" from "it came full, but with other ids", which a count of tombstones alone confuses.

The bound is all or nothing. Above it, the guard judges the threshold as always, so a fault of ours (a parser that buries a thousand versions of a window that shrank by one) does not slip in behind a small shrink.

The function counts the current versions itself instead of receiving the figure, because the count has to be the resulting state, with this pass's batch already written: an `id` that is `corregido` or `reparseado` survives although its earlier version was closed.

### Why `FilaIncoherente` relabels

`FilaIncoherente` describes a bug of ours, and the module relabels it anyway, unlike `paginas_redactadas.guardar_pagina`. In L1 no source anomaly can violate a constraint, because the parser already turned those anomalies into quarantine rows before they got here. The relabelling exists because a bare `CheckViolation` says the name of the constraint and nothing more, and `FilaIncoherente` also says which window and which row.

Being an `ErrorIngesta` does not make it something to report. Whoever drives the projection has to put it on its list of bugs that are not recorded. If it records the error and goes on, it has turned a divergence between the parser and the schema into a "processed" window.

An unclassified constraint rises raw, which is the safe direction. So does a `NOT NULL`, because it has no constraint name: `exc.diag.constraint_name` arrives as `None`, and there is nothing to classify it by.

### Totals of L1 for one year

`totales_de_l1` sums `ayuda_equivalente`, and no branch sums `importe`. `migraciones/0007_l1_concesiones.sql` already marks the two columns (*AUTORITATIVO* / *SOLO DETALLE*), and a second source of the administration itself confirmed it from outside ([02-importes.md, "Corroborated from outside, 2026-09-13"](02-importes.md)).

It counts only the current state (`valid_to IS NULL`). `concesion` is append-only and versioned, so summing the closed versions would count the same euro again for every correction BDNS has published.

The year is filtered by a half-open range on `fecha_concesion`, not with `EXTRACT(YEAR FROM ...)`. Both give the same result, and neither form uses `0007`'s index on `fecha_concesion`. Measured, that index serves the tombstone pass (which goes by day), not a query that asks for 100 % of the table. The range will be the right form the day `concesion` holds more than one year; today it buys no performance.

That `ejercicio` is the year of `fechaConcesion` is measured over 19 (entity, year) cells: it is not the call year nor the payment year ([06-validation.md, "Reconciling by the wrong column would not be caught here"](../ingestion/06-validation.md)).

It returns the two dictionaries because the cross uses those two keys and no other. The name is not a key and is not read here.

### What `retencion_de_cuarentena` counts

The retention takes a query and not a column. `cuarentena` stores neither the NIF nor the amount but the reference to the L0 observation (the six coordinates of the grain plus the `posicion` inside the `contenido`), and never a copy of the record, because L0 already is the copy and a second one could diverge. To know whose the retained euros are and how many, the query goes back to L0 by the route the row gives.

The year is filtered by `ventana`, not by the record's `fechaConcesion`. `ventana` is the `fecha_concesion` (`guardar_concesiones` refuses the whole batch if any grant brings another one, `VentanaAjena`), it is always there and it is always ISO, while a quarantine row may have no readable `fechaConcesion`. Filtering by what can be missing would leave out exactly the most broken rows.

Only pending rows count (`resuelta_en IS NULL`). A resolved row was reprocessed and is already in L1: counting it again would subtract the same euro twice from the same gap.

A record counts once ([revision design, §3](../2026-10-15-revision-correcciones-design.md)). The grain of `cuarentena` carries the L0 observation and the parser, so a record that stayed broken when its window was re-paged, or when the parser changed, has one row for each time. The query takes the newest open row of each record: the row of the newest observation and, at equal observation, the one inserted last. The record is `(ventana, id_origen)`, or its L0 coordinates when the `id` could not be read. Two rows without an `id` are two records, since nothing says they are the same.

The query leaves out records whose current version is in their same cell. Take a record whose `id_origen` has a current version in `concesion` (the projection keeps it when the newer observation fails: `ids_cuarentenados`) and that falls in the same cell of the reconciliation (the same year, and the same NIF or, without a NIF, the same `idPersona`). That record is already in L1's total for that cell, with the euros of that version. Adding the euros of the quarantined observation would count it twice and push "sin explicar" below zero. Whatever the two amounts differ by stays "sin explicar", which is what it is. If the current version is in another cell (the source corrected the beneficiary, or the date crossed into another year), its euros are in another cell's total and the record's are in none. Then the record stays, or the new cell would blame BDNS for what our quarantine retains. `_en_la_celda_de_su_vigente` decides it.

The NIF, the `idPersona` and the amount leave this function. The name does not: the query reads it to extract the first token, and it goes no further. Restriction 1 is not relaxed for the convenience of a diagnosis.

What the function cannot resolve is published, not hidden. A record with no readable amount, or with neither a NIF nor an `idPersona`, enters the census and not the attribution, and `cuota_con_importe_legible` and `cuota_atribuible` say so with their denominator. A `posicion` outside its page's array (it should not happen, because `fetched_at` fixes the exact observation) sets the three values to `None` and lands in the same place.

The query returns one row per pending record, with the `id` of its page and its `posicion`. `_registros_de_l0` then reads each page once and takes the records from it in Python, with every number kept as the text L0 holds. `contenido` is `text`, and L0 accepts pages that a cast to `jsonb` refuses: an escaped NUL, a bare `NaN` or half of a UTF-16 pair. An `ayudaEquivalente` that is not a finite number counts as unreadable, since one `NaN` would turn the year's total into `NaN`. *(Changed 2026-12-27, PROGRESS.md §133: until then the query cast the page to `jsonb` once per row.)* It is not measured at the scale of a year against a real database. The population that makes it necessary is measured ([08-measurements.md, "Projection L0 → L1: every window ever projected, and its quarantine rate"](../ingestion/08-measurements.md)).
