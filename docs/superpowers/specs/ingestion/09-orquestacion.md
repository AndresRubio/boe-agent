# Orchestration

**Decision 21: a Postgres work queue plus cron. No Temporal, no DBOS.**

> *2026-11-11 (the owner; design [`2026-11-11-tuberia-programada-design.md`](../2026-11-11-tuberia-programada-design.md)):
> the queue stays, and cron becomes launchd on the Mac and a systemd timer on the AWS demo. Both
> start one pipeline command that runs the whole runbook unattended (units T1–T3). DBOS was
> weighed again and stays out: its schedules need a resident process, and no step of the
> pipeline waits for a person, which was the strongest reason to take it.*

> *Note 2026-11-13 (unit T2b): cron was never installed. The `es.boe-agent.tuberia` launchd job
> (09:00 each day, `despliegue/mac/`) runs the pipeline command `comandos.tuberia` in a container,
> and that replaces the cron line this decision names. The AWS demo's systemd timer is a later unit.*

## Why no framework

The count ledger ([04-sync.md](04-sync.md)) already provides what durable execution sells. Each `(fuente, dia)` unit is:

- idempotent: re-running upserts by content hash
- checkpointed: the stored count is the completion marker
- independently retryable: a failed day blocks nothing
- order-independent: ~365 units at concurrency 2-4

The data's requirements produced these properties; no tool was chosen to get them.

### What actually runs

| Job | Shape |
|---|---|
| 2025 backfill | one-off: ~2,000 BDNS page requests + ~12,450 BOE, across ~365 day-units |
| Daily sync | ~365 count probes over the trailing window; at the 2025-only seed, finds nothing |
| Post-processing | mapping recompute + metric refresh |

The **day is the transaction boundary**. Crash mid-day and the count is not recorded, so the next run redoes it.

The one exception is mega-days: 2025-12-01 is 215 pages and ~1.5 hours, so a crash at page 200 is expensive. Persisting `ultima_pagina` solves that without a framework.

> *Note 2026-09-23 (unit O1 design): both sentences above are superseded by what was built
> before this unit. A crash mid-day leaves the committed pages **in `l0_paginas`** (the day
> is the ledger's boundary, not L0's), and resumption is derived from those pages by
> `db/paginas_redactadas.py::reanudacion_almacenada` with a control page, **without an
> `ultima_pagina` column**: a separate column would be a second assertion about the same
> fact. The queue built by O1 (`cola_de_trabajo`, `0021`) therefore has no such column
> (design DO1-3). The mega-day is 2025-11-03 (220 pages, ~41 min at `pageSize=10000`), not
> 2025-12-01; see `04-sync.md` §Pagination.*

### The standard this project holds itself to

Every other decision here rejected machinery the data does not justify: no Kafka, no vector store, no embeddings, no PDF parser. A Temporal server plus workers for a daily job that mostly does nothing would be the one place the project contradicts its own standard.

**If durable-execution infrastructure is later wanted for its own sake, DBOS is the better fit.** It is a library on the Postgres already running, so workflow state and data commit together, with no separate server or worker fleet. The seam below makes that a wrapper, not a rewrite.

## The queue

```
work_item
  fuente          text        bdns_concesiones | bdns_convocatorias | boe
  dia             date
  estado          text        pendiente | en_curso | hecho | fallido | dead_letter
  ultima_pagina   int         resume point within a day
  intentos        int
  ultimo_error    text
  disponible_en   timestamptz backoff
  actualizado_en  timestamptz
  PRIMARY KEY (fuente, dia)
```

Claim with `SELECT … FOR UPDATE SKIP LOCKED`. Exponential backoff via `disponible_en`. After N attempts the item goes to `dead_letter`, where it is surfaced and never silently dropped.

> *Built 2026-09-23 as `cola_de_trabajo (fuente, ventana)`, with `ventana` ISO text like
> every ledger, `fuente ∈ {bdns, boe}` (no `bdns_convocatorias` ingest exists), a `reclamada_en`
> for the lease that a committed claim needs, and the dead-letter count served as a
> `v_cobertura` companion per libro. Design:
> [`2026-09-23-unidad-o1-cola-design.md`](../2026-09-23-unidad-o1-cola-design.md).*

> *2026-10-15 (`PROGRESS.md` §52): a `hecho` day is never claimed again unless re-armed, so the
> BDNS daily sync is `cola rebarrer bdns <hoy-N> <hoy>`, `cola procesar bdns`, then `proyeccion <hoy-N> <hoy>` and the recomputes (`entidades`, `convocantes`, `rutas`): `procesar`
> fills L0 only, and without the projection nothing it finds reaches a figure. BOE has no
> daily re-sweep: a published summary does not change. The earlier recipe with `cola encolar`
> swept only the days never queued.*

## `db/cola.py`, the queue's lock and counter

This section holds the cases and reasons of `db/cola.py`, and the module's docstrings point here.

### The life of a row

`encolar` puts days in the queue, and `reclamar` takes the ones that are due. Each claimed day
ends in `completar` or in `fallar`. `fallar` retries with a growing wait and, when the day
reaches `MAXIMO_INTENTOS`, leaves the row in `dead_letter` as "The queue" above says.
`devolver` leaves the day `pendiente` without spending an attempt, for a day that did not
finish for a reason that is not the day's own.

The module knows nothing of pages or sources. The driver, `comandos/cola.py`, decides what
processing a day means: it passes each window through its source's sweep. `db/cola.py` holds
only the lock and the counter.

A row is never deleted. A `dead_letter` row leaves that state only through
`encolar(..., reabrir=True)`, and a `hecho` row goes back to `pendiente` only through
`encolar(..., rebarrer=True)`; both are explicit in the call.

### One clock

Every instant comes from a single clock: the `ahora` the caller passes or, when it passes none,
Postgres's `now()`. The module never reads Python's clock, which is not the clock that wrote
`disponible_en` or `reclamada_en`.

### Transactions and `BaseException`

`encolar`, `reparto`, `sin_cerrar` and `extremos` leave the transaction to the caller.
`reclamar`, `completar`, `fallar` and `devolver` commit their own, and with it whatever the
caller had pending on the connection, and roll it back if they raise. The `except BaseException`
in those four is deliberate: a Ctrl-C in the middle of the `UPDATE` has to roll back too, and
the four always re-raise.

### What `encolar` reopens and re-arms

`encolar` does not touch a window that already has a row, whatever its state
(`ON CONFLICT DO NOTHING`): queuing a `hecho` day leaves it `hecho`. Two independent flags change
that for the rows they name:

| flag | rows it moves | what the row becomes |
|---|---|---|
| `reabrir=True` | `dead_letter` | `pendiente` with `intentos = 0`, no `ultimo_error`, available from `ahora` |
| `rebarrer=True` | `hecho` | the same |

Neither flag touches a `pendiente`, an `en_curso` or a `fallido` row.

`reabrir` is the only way out of `dead_letter`. A day that used up its attempts has a problem
that retrying on its own does not fix, and processing it again is a person's decision, written
in the call.

`rebarrer` re-arms the same row. The key is `(fuente, ventana)` and `fuente` is a closed set of
two, so a day has no other row to be queued in again. Without the flag a `hecho` day would never
be claimed again while the source keeps moving behind it (late additions, withdrawals). It
rewrites nothing of what the day was worth: the ledgers (`conteos_dia`, `observaciones_boe`) say
that, and the re-sweep adds to them and never removes. `intentos` goes back to 0 because a
re-sweep is a new cycle and the whole `MAXIMO_INTENTOS` budget is its own. What the earlier
cycle cost is also in the ledgers.

### Claiming with `reclamar`

`reclamar` selects with `FOR UPDATE SKIP LOCKED`, so two processes that claim at once take
disjoint rows and neither waits for the other. Without `SKIP LOCKED` the second process blocks
on the first one's first row until the first commits, and then finds that row already
`en_curso`.

`reclamar` commits before it returns because the claim has to be visible from another process
before the day's work starts, and that work can last 40 minutes. Why it takes a window
(`desde`, `hasta`) is in the [T1 design, §2.3](../2026-11-11-unidad-t1-endurecimiento-design.md).

## `comandos/cola.py`, the queue's driver

This section holds the cases and reasons of `comandos/cola.py`, and the module's docstrings
point here. The [O1 design, §2.4](../2026-09-23-unidad-o1-cola-design.md) tells what the driver
adds to a day and why it never talks to `fuentes/`. Each claimed day ends in a recorded state as
the table and bullets of the [T1 design, §2.3](../2026-11-11-unidad-t1-endurecimiento-design.md)
say, and that section also covers the range that ends today and `reabrir_temporales`.
`cerrar_huerfanas` and `parar_tras_fallidos` are in the
[T2 design, §2.4](../2026-11-12-unidad-t2-tuberia-mac-design.md), with their reasons in its §9,
answers 4 and 3.

### When a day is `hecho`

A day is `hecho` if and only if the exit motives of the sweep over that day
(`motivos_de_salida` of the sweep's module) come out empty. That is the same decision that turns
the sweep's own exit code red, so the decision is made in one place. The driver uses those
motives, read again from the ledger and from L0, and not the count of failures, because they
are that decision.

### When a pass ends

A pass ends for one of four reasons:

1. The queue gives no more days.
2. The pass reached `maximo`.
3. The client stopped.
4. The caller asked for `parar_tras_fallidos`, and that many consecutive days ended `fallido` or
   `dead_letter`. The `Pasada` then says `cortada`, and the remaining days are not touched.

`cola procesar` run by hand does not ask for the fourth, so the pass runs to its end.

### How `_procesar_uno` closes a day

The four ways a day closes, and the failures that leave a row `en_curso` until its lease
expires, are in the [T1 design, §2.3](../2026-11-11-unidad-t1-endurecimiento-design.md).

`barrer` commits the day's transaction, and `completar`, `fallar` and `devolver` commit their
own. After an exception the driver rolls back whatever the sweep left half done before it closes
the row, because closing the row commits, and would commit that too.

The day goes back with `devolver` on a stop because a block or a cap says nothing about the day,
and a hard stop is a bug of ours: counting the attempt would resolve it by exhaustion at the
fifth run (decisions DT1-2 and DT1-3 of the
[T1 design](../2026-11-11-unidad-t1-endurecimiento-design.md)). Any other exception is failed
with `fallar` because a row left `en_curso` would be claimed first by every run, crash it again
and never reach `dead_letter` ([T1 design, §1.5](../2026-11-11-unidad-t1-endurecimiento-design.md)).

### Why `procesar` claims one day at a time

The claim commits before the day's work starts. A process that took ten days and died on the
first would leave nine `en_curso` for three hours with nobody doing them (DO1-8 of the
[O1 design](../2026-09-23-unidad-o1-cola-design.md)).

The cut after `parar_tras_fallidos` days exists because a BDNS maintenance window answers each
request after 60 s and the client retries it three times. Without the cut, a run with nobody
watching would spend an attempt of every day in the window and be held for hours. Three failed
days in a row are enough to know that the source does not answer
([T2 design, §9, answer 3](../2026-11-12-unidad-t2-tuberia-mac-design.md)). Why `procesar` takes
a window is in the [T1 design, §2.3](../2026-11-11-unidad-t1-endurecimiento-design.md).

## The seam

One interface, so the runner is swappable:

```
claim(fuente, n)        -> [work_item]
complete(item, count)   -> records the count, advances the ledger
fail(item, error)       -> increments intentos, sets disponible_en, or dead-letters
```

Everything above this line is pipeline logic and knows nothing about scheduling.

## Environment

uv-managed Python 3.12, Docker for Postgres, testcontainers for tests. Cron drives the daily run.

## The day sweep, `comandos/barrido.py`

This section holds the cases and the reasons of `comandos/barrido.py`, the BDNS day sweep. The module's docstrings say what each function returns and raises, and point here.

### Why the sweep asks again

The sweep drives: it opens the connection, walks the range, commits once per day and prints. It does not decide what valid data is. BDNS publishes no modification mark and corrects backwards, so the only way to find out is to ask again. The `pageSize=1` probe costs one request and returns the same `totalElements` as the whole walk.

The sweep guarantees the number of records of each swept window, not their content. A correction that does not move the count is invisible to the probe ([04-sync.md](04-sync.md#per-day-count-ledger) calls it the known gap). Sweeping again does not mitigate it, because a new sweep repeats the same probe. Detecting it would require fetching the day again and comparing hashes even when the count matches. That is a design decision of the periodic re-sweep, and the sweep does not slip it in.

### The baseline for a changed day

The baseline for "did this day change?" is `paginas_redactadas.cobertura()`, never a count from the ledger. Comparing against what the sweep itself recorded would leave at "unchanged" for good the day whose re-paging died halfway.

### A probe of zero

A 0 from the probe is never a count. It is `vacia` if L0 holds nothing of that day, and `fallo` if it does, because then it is a contradiction. There is one exception: a person who has looked at the source accepted the empty day (`proyeccion --aceptar-merma AAAA-MM-DD 0`), and that acceptance is newer than the newest page of L0. Then the 0 no longer contradicts anything and it is `vacia` ([B6 design, §2.3](../2026-11-14-unidad-b6-dia-menguante-design.md)).

### What the ledger records for each day

Each day records one `accion` in the ledger:

| `accion` | Meaning |
|---|---|
| `ingerida` | the window had nothing in L0, and the whole day was fetched |
| `repaginada` | L0 held something that did not match the probe, and the day was redone |
| `sin_cambios` | L0 matched; nothing was written, but the ledger records that the day was looked at |
| `vacia` | the source declares the day without records and L0 has nothing of its own either; this is the only place in the system where that is recorded |
| `fallo` | the day could not be finished, or what the source declares contradicts what is stored; if the probe failed there is no count, and if what came after failed the count is recorded and the reason goes in `error_accion` |

A day that was never attempted has no row. Only `completitud_del_rango` sees it, and that is why the exit code is decided over the range and not over the loop. A sweep relaunched over what was missing cannot exit 0 while keeping quiet about the earlier days.

### Sweeping one day

`_barrer_dia` returns its failures instead of raising them. A day that fails must not bring the sweep down, and where it failed decides what is recorded (see `ResultadoDia`).

The count of a re-paged day is the walk's count, not the probe's. Seconds pass between the two, the day can move in them, and the ledger counts what was really fetched.

After re-paging, the sweep asks for the coverage again. Without that second query the sweep would report "all in order" for a day L0 still cannot declare, and the day is re-paged only once. One pass is enough for `cobertura` to reconcile, also on the day that shrinks by losing a whole page. That page is no longer requested and its last observation stays in L0 declaring the old total, but it lies beyond the end the newest observation declares, and the cut does not read it ([B6 design, §2.1](../2026-11-14-unidad-b6-dia-menguante-design.md)). Without that cut, the day that loses a page would never converge: it would request all its pages again on every sweep and leave the exit red. What still does not reconcile after one pass, a walk the source leaves half done, is recorded as `fallo` with its reason, and the sweep goes on.

### What `barrer` returns

The summary splits the days by action. `vacias` is kept apart from `fallos`, because a confirmed empty day is not something that went wrong.

The summary describes the range as well as the invocation. The loop itself produces the counters, so none of them can reveal that the loop covered fewer days than were asked for. To the counters the summary adds `desde` and `hasta`, `dias_pedidos` (the denominator, counted over the calendar) and `completitud`, the split read again from the ledger and from L0 at the end. `completitud` is the only part of the summary that can contradict the counters, and so it is the only part that decides the exit.

`al_completar(resultado)` is called as each day commits, not at the end. What was recorded before a failure is real state, and a report emitted only on return would be lost to the exception.

With the client stopped (`Cliente.parada`, a WAF block or its cap) the loop leaves after recording that day. The remaining days have no row, and `completitud` counts them as never attempted ([T1 design, §2.1](../2026-11-11-unidad-t1-endurecimiento-design.md)).

### The completeness of a range

`completitud_del_rango` puts each day of `[desde, hasta]` in one of five states:

| State | When |
|---|---|
| `cubiertos` | the ledger says the day was fetched (`ingerida`, `repaginada` or `sin_cambios`) and L0 can declare its coverage |
| `vacios` | the ledger says `vacia` |
| `fallidos` | the ledger says `fallo` |
| `nunca_intentados` | the day has no row in the ledger; at 365 days this is the dominant failure mode |
| `sin_respaldo_en_l0` | the ledger says the day was fetched and `paginas_redactadas.cobertura` refuses to declare it |

The five states partition the calendar: they sum exactly to `dias_pedidos`, and the function itself raises `ValueError` if they stop doing so. It does not go to the network, so asking about a whole year costs zero requests.

The fifth state exists because "covered" means "there is an observation and L0 backs it". Folding the opposite case into it would mean believing the ledger because the ledger is what is being read. `vacia` is not checked against L0, on purpose: that contradiction is already prevented at write time (`_barrer_dia` records `fallo`), whereas "covered" states something about the content of L0 that can stop being true later.

The denominator is the calendar, not the rows. A year over an empty ledger gives `nunca_intentados: 365` and a year of `vacia` gives `vacios: 365`. Both have `cubiertos: 0`, and only one is complete.

### Why a sweep exits non-zero

`motivos_de_salida` returns the reasons a sweep cannot exit with code 0, and an empty list when it can. Each reason carries its denominator: "200 de 365", not "200". This table says which branch each caller can reach, and no caller reaches the closing guard. "No" means the caller cannot produce the branch, not that the branch is untested.

| Branch | `barrer` | `--completitud` |
|---|---|---|
| `fallos` | yes, redundant | no: `_main` sets it to 0 |
| `dias != dias_pedidos` | yes: stopped client | no: `_main` makes them equal |
| `nunca_intentados` | yes | yes |
| `fallidos` from the ledger | yes | yes |
| `sin_respaldo_en_l0` | yes | yes |
| closing guard | not with these five | no |

`fallos` and `dias != dias_pedidos` stay on purpose. `fallos` is redundant by membership, since every day that failed went through the ledger, but it says something else: what broke in this invocation, against what the ledger records as broken from earlier passes. `dias != dias_pedidos` happens when the client stops and the loop leaves before finishing the range ([T1 design, §2.1](../2026-11-11-unidad-t1-endurecimiento-design.md)). It says how far the sweep got, and it has to be loud instead of exiting green with a smaller denominator.

### The command line

`_main` is a script, without argparse. The range is two ISO dates, explicit on purpose: there is no implicit "active window".

`--completitud` is read-only and applies no migrations: it checks what it needs from the database with `exigir_tablas`. Applying migrations would freeze their checksums (the whole file, comments included) for good, which is the most irreversible action in the project, and it would do so before reading a single row. `--completitud` costs zero requests to BDNS.

The exit code looks at the whole range as well as at the loop. At 365 days the dominant failure mode is the day that was never attempted. The day that failed is not the dominant one, and `fallos` does not count a day that was never attempted.

## The sweep in `comandos/barrido_boe.py`

This section holds the cases and reasons of `comandos/barrido_boe.py`, the BOE day sweep, as built. The module's docstrings give what each function returns and raises, and point here. Where it shares a rule with the BDNS sweep above, it says so in one sentence and links it. The [unit 9 design](../2026-09-17-unidad-9-boe-barrido-design.md) records how the sweep was designed.

### The sweep's invariants

The sweep only collects. Projecting to L1 is `proyeccion_boe`, because re-projecting is cheap and collecting again is not ([unit 9 design, D9-7](../2026-09-17-unidad-9-boe-barrido-design.md)).

The sweep needs a ledger, and L0 is not enough: a Sunday answers 404 and leaves not one byte, so in L0 "did not publish" and "was not attempted" are the same absence ([unit 9 design, §3.4](../2026-09-17-unidad-9-boe-barrido-design.md)).

A day ends in one of five outcomes, and `sin_5a` and `sin_edicion` are never merged:

| Outcome | Meaning |
|---|---|
| `completo` | the summary declared N > 0 5A announcements and all of them are stored |
| `incompleto` | the summary declared N > 0 and one or more are missing |
| `sin_5a` | there was an edition and it declared ZERO contracting announcements |
| `sin_edicion` | the day was asked for, answered 404, and is a Sunday |
| `fallo` | the day could not be closed; the row carries a diagnosis |

The database enforces the separation (`observaciones_boe_desenlace_coherente`). The reasons for it belong to the ledger (the comment on the outcome constants of `db/observaciones_boe.py`, and [unit 9 design, §3.2 and §3.4](../2026-09-17-unidad-9-boe-barrido-design.md)), and the sweep does not argue them again.

`SumarioIlegible` aborts the range in place of being noted day by day. It is a schema change and not N bad days, and noting it N times produces N correct diagnoses of a single defect ([unit 9 design, D9-5](../2026-09-17-unidad-9-boe-barrido-design.md)). That is why `_BUGS_QUE_NO_SE_ANOTAN` is checked before `_FALLOS_DE_UN_DIA`.

The coverage of a range is never called `completo` alone. Its name is `COBERTURA`, for the reason [unit 9 design, §3.3](../2026-09-17-unidad-9-boe-barrido-design.md) gives: there is no second witness of the summary, so if BOE under-declared, our store would match the short declaration and we would publish 100%.

### How a collected day becomes an outcome

`_observacion_del_resultado` translates the `Resultado` of a collected day into the outcome that is noted. The branches, and what is none of them:

- `sin_edicion`: no summary and no figures. A 0 here would say "declared zero", which is `sin_5a`.
- `sin_5a`: there was an edition, so there is an identifier, and `declarados = 0`.
- `completo`: `declarados > 0` and none is missing.
- `incompleto`: `declarados > 0` and one or more are missing.
- anything else raises `ValueError`. A day with `declarados == 0` that is neither `sin_5a` nor `sin_edicion` is a contradiction, and so is both flags being true at once: those are the two facts this function exists to keep apart.

The classification is total and explicit, because a partial one does not fail: it falls silent into the most lenient outcome.

`almacenados` is `declarados - len(faltan)` and not `Resultado.almacenados`. The two count different populations (of the declared ones, against the ones the window holds), and a day whose summary shrinks leaves in L0 more announcements than are declared today, which would break the CHECK.

The function does not reimplement the coherence rule: `observaciones_boe_desenlace_coherente` decides it.

### Sweeping a range

`barrer` leaves one row per day and per pass, or no statement and `sin_cambios` when the day says the same as last time. That idempotence belongs to `registrar_observacion`, and the sweep depends on it: without it, a month re-swept five times would hold 155 rows describing 31 facts.

The summary splits the days by outcome (`completos`, `incompletos`, `sin_5a`, `sin_edicion`, `fallos`), counts `omitidos`, and carries `dias`, `ventanas_con_fallo` and the four range keys the BDNS summary carries ([What `barrer` returns](#what-barrer-returns)): `desde`, `hasta`, `dias_pedidos` and `completitud`, which alone decides the exit. `{'dias': 20}` does not say which 20, hence `desde` and `hasta`, in ISO. `omitidos` are the announcements that were already on disk and were not asked of BOE again: the bill this pass did not hand to a public service.

`re_observar` is passed on to `recoger_dia` and not decided here: skipping what is already on disk is knowledge of `documentos_integros` and lives one layer down ([unit 9 design, §4.2](../2026-09-17-unidad-9-boe-barrido-design.md)). By default the sweep skips, which is right for a closed historical range and arguable for a recent one ([unit 9 design, D9-4](../2026-09-17-unidad-9-boe-barrido-design.md)), hence the explicit flag.

`al_completar(resultado)` is called after each day's commit, and a stopped client ends the loop after that day is noted, both for the reasons the BDNS sweep gives ([What `barrer` returns](#what-barrer-returns)).

A day that fails does not bring the sweep down, and it does not disappear either: it is noted as `fallo` with its diagnosis, and the CLI exits non-zero. `SumarioIlegible` does bring the sweep down, on purpose: what is already noted stays noted, and the range stops in place of noting the same schema change thirty times.

### Whether L0 backs the ledger

`_l0_respalda` asks `l0_documentos` two questions about a day the ledger claims was collected:

1. Is the summary there? `recogida_boe` writes the summary before walking its 5A, so a day the ledger calls collected with no summary in L0 is a contradiction: no set difference can have been computed against a summary that is not there. The function compares the identifier, not the mere presence of something. `observaciones_boe_sumario_anio_concuerda_con_ventana` catches a day noted under the wrong window, and this catches a changed summary.
2. Are there at least as many announcements as the ledger says? The comparison is `>=` and not `==` on purpose. L0 deletes nothing, so a day whose summary shrank keeps the announcements of the long declaration, and holding more does not contradict the ledger. Holding fewer does.

It compares figures and does not take the set difference. Exact coverage would require reading the summary again and walking its 5A, and the declared set is not a regex over the summary: `BOE-B-\d{4}-\d+` returns 104 identifiers where 5A carries 46, because 5B uses the same prefix ([unit 9 design, §1.4](../2026-09-17-unidad-9-boe-barrido-design.md)). The correct walk is `fuentes.boe.identificadores_5a`, and repeating it here would put a second copy of a day's coverage beside the one `recoger_dia` already computes. This check only catches what the ledger cannot refute about itself: that it claims to have collected a day of which L0 holds nothing.

### The completeness of a BOE range

`completitud_del_rango` says which state each day of `[desde, hasta]` is in, without asking BOE anything. It is a claim about the calendar, which is the only thing that can be claimed about a range. The seven states form a partition, so they add up to exactly `dias_pedidos`:

| State | When |
|---|---|
| `completos` | the ledger says `completo` and L0 backs it |
| `sin_5a` | the ledger says `sin_5a` and L0 has the summary. This is a day published with zero contracting announcements: a success, not a hole, and this row is the only place in the system where that zero stays as a figure |
| `sin_edicion` | the ledger says `sin_edicion`. L0 is not asked, for the reason the comment on `_DESENLACES_QUE_AFIRMAN_EDICION` gives |
| `incompletos` | the ledger says `incompleto`: the summary declared announcements that are not there |
| `fallidos` | the ledger says `fallo` |
| `nunca_intentados` | the day has no row in the ledger. This is the dominant failure mode of a backfill, and without a ledger it would have no way to come to light: in L0 a Sunday and a day nobody looked at leave the same trace, none |
| `sin_respaldo_en_l0` | the ledger claims the day was collected and L0 does not back it. The two claims cannot both be true, and believing the ledger's is publishing coverage over a hole |

The denominator is the calendar, as in the BDNS sweep ([The completeness of a range](#the-completeness-of-a-range)). It comes from `dias_del_rango`, which also rejects an inverted range: there is no way to ask for a range of zero days and have it answer "complete".

`cobertura_del_rango` decides and `dias_nunca_intentados` checks. The second is written over the first, so calling both pays one more query for a cross-check: if the two lists stopped matching, one definition would have changed under the other, and that has to be loud. Today they cannot disagree. The guard stays for the day someone writes their own "never attempted" query in place of deriving it from the coverage.

### The exit reasons

`motivos_de_salida` says why the sweep cannot exit 0, under the BDNS sweep's rule ([Why a sweep exits non-zero](#why-a-sweep-exits-non-zero)): the exit code is a function of the range, and the loop's counters cannot reveal a loop that covered fewer days than requested. That is why the last five branches read `completitud`. A sweep that collected 20 of 31 days does not exit 0, and the 11 never attempted count against the range although the loop never reached them: they have no row, and the absence of a row is what the first query asks about.

Each reason carries its denominator and the name of its population: "11 de 31 días de [2025-01-01, 2025-01-31]", never "11".

Which branch each caller can reach:

| Branch | `barrer` | `--completitud` |
|---|---|---|
| failures of this pass | yes, redundant | no: `_main` sets it to 0 |
| `dias != dias_pedidos` | yes: client stopped | no: `_main` makes them equal |
| `nunca_intentados` | yes | yes |
| `incompletos` | yes | yes |
| `fallidos` (from the ledger) | yes | yes |
| `sin_respaldo_en_l0` | yes | yes |
| closing guard | not with these six | no |

The first branch is redundant on purpose, for the reason the BDNS sweep gives: it separates "what I just broke" from "what is broken".

## The ledger in `db/observaciones_boe.py`

This section holds why the BOE observation ledger exists as built ([unit 9 design, D9-3 and §3.4](../2026-09-17-unidad-9-boe-barrido-design.md)), and the cases and reasons of `db/observaciones_boe.py`. The module's docstrings give what each function returns and raises, and point here.

### Why the ledger exists

`observaciones_boe` is the sibling of `conteos`. That ledger records what BDNS's `pageSize=1` probe declared, and this one records an outcome, because BOE has no probe and the summary is both the declaration and the document ([unit 9 design, §3.2](../2026-09-17-unidad-9-boe-barrido-design.md)). Why `conteos_dia` cannot be reused although it has a `fuente` column: the header of `0011_observaciones_boe.sql`, and the same §3.2.

The ledger answers what `documentos_integros` cannot: which days of a range were ever attempted. A BOE Sunday answers 404 and `recogida_boe` returns before writing anything, so in `l0_documentos` `sin_edicion` and `nunca_intentado` are the same absence ([unit 9 design, §3.4](../2026-09-17-unidad-9-boe-barrido-design.md)). That is 4 of the 31 days of January 2025 (13%) and 52 of the 365 days of the year (14.2%).

The module decides no outcome. Whether the set difference is empty, whether the day was a Sunday, or whether a failure deserves stopping the range is the conductor's call (`recogida_boe` and the sweep).

The module does not compare the edition sequence, because that is a range decision ([unit 9 design, D9-2 and §3.3](../2026-09-17-unidad-9-boe-barrido-design.md)). `sumario_id` is stored so that it can be done: a gap in `BOE-S-AAAA-N` is evidence of a day we never saw, without spending a request. The regularity is not an invariant: it held over the 27 publication days of January 2025 and fails outside that month (2025-08-15, off by +1, [unit 9 design, §1.3](../2026-09-17-unidad-9-boe-barrido-design.md)).

### Recording an observation

`registrar_observacion` records how `ventana` came out and commits. It returns one of three states:

| State | When | What it writes |
|---|---|---|
| `nueva` | there was no earlier observation of that day | one observation |
| `sin_cambios` | the last observation says exactly the same | nothing, not even a move of `observado_en`: moving it would say the day was observed again when nobody looked again |
| `cambiada` | the day says something different | one observation; the earlier one stays as it is |

The caller decides which outcome fits a day. The database enforces the coherence between `desenlace` and the four columns (`observaciones_boe_desenlace_coherente`, total over the five outcomes), and Python does not repeat it, so that there are not two places that can diverge.

The comparison covers every column of `_COLUMNAS_OBSERVADAS`, the outcome among them: a day that goes from 41-of-42 to 20-of-42 is still `incompleto` and has really changed. `observado_en` is not part of the comparison.

The function opens its transaction and commits it, or rolls it back when there is nothing to write *(2026-12-29, §138: until then `sin_cambios` left the read open)*, like `guardar_documento` and unlike `conteos.registrar_observacion`. That is deliberate: a day's verdict has to survive whatever happens next, and a rollback of the next day that took yesterday's row with it would be the hole again. For the same reason this module does the `rollback` after a rejection: the next day has to be able to write its row without the conductor remembering any rule.

### Coverage of a range of days

`cobertura_del_rango` is level 2 coverage, the one about the calendar, and its answer is read with the whole population name that [unit 9 design, §3.3](../2026-09-17-unidad-9-boe-barrido-design.md) sets, "complete against the summary the source served", never as "complete".

The calendar arrives whole and rules. The query is a `LEFT JOIN` against `unnest(ventanas)` with the calendar on the left, so a day with no row comes out as `None`. A `WHERE ventana = ANY(...)` would return zero rows over an empty ledger, and zero rows read as "nothing to report" is the broken sweep that comes out green. Here a whole January over an empty ledger returns 31 `None`.

An empty `ventanas` is rejected in place of returning `{}`: a coverage of zero days has nothing to say and would say it in green. It is the same reason `dias_del_rango` rejects an inverted range.
