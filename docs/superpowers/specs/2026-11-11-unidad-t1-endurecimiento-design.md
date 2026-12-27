# Unit T1: "Endurecimiento", design, 2026-11-11

T1 changes the existing library and commands so that a caller nobody watches can run the
runbook of `carga-de-meses.md` without hurting a public service, the database or the queue.
It adds no entry point, no table and no migration. T2 (the pipeline command on the Mac) and
T3 (AWS) call what T1 leaves; this document marks, item by item, what waits for them.

The owner confirmed the pipeline design on 2026-11-11: our own command, started at 09:00
Europe/Madrid, at boot or by hand, never waiting for a person. Ten fixes and eight rules came
with it. T1 builds the library part of each.

Zero live requests were spent on this document. Everything measured is code read by line at
`fc6740a`, read-only SQL on 5433 (2026-11-11), or one container started with
`--network none`. The unit is large enough to split in two, T1a and T1b (§3). The owner
answered the four questions of §9 on 2026-11-11 and accepted every proposal.

Spec lineage: `ingestion/09-orquestacion.md` (decision 21), `2026-09-23-unidad-o1-cola-design.md`
(the queue this unit hardens), `carga-de-meses.md` (the runbook the pipeline will run),
`pendientes.md` rows RV-1, RV-3, RV-4, B6 and B12, `AGENTS.md` (layers, append-only, the six
ways BDNS fails).

## 1. What exists, measured

### 1.1 A block page is retried, and the next day is asked anyway

- `BloqueoWAF` is in `_REINTENTABLES` (`red/cliente.py:58`), so `_con_reintentos` (`:191-208`)
  sends a blocked request up to `reintentos` times, 3 by default (`:125`).
- The detection is any body that starts with `<html` or `<!doctype html`, on any host and
  with any status (`red/cliente.py:259-261`). It runs before the 404 step (`:264`).
- `barrido._barrer_dia` turns the exhausted block into one failed day
  (`comandos/barrido.py:213-216` for the probe, `:225` for what follows it), because
  `BloqueoWAF` is an `ErrorIngesta` and `_FALLOS_DE_UN_DIA` is `(ErrorIngesta,
  httpx.TransportError)` (`:70`). `barrido_boe._observar_dia` does the same (`:247-253`).
- `cola.procesar` then claims the next day (`comandos/cola.py:298-307`). A blocked run sends
  three requests per queued day into the block and adds one failed attempt to each day. The
  fifth failure is `dead_letter` (`db/cola.py:72`).

### 1.2 Nothing caps the requests of a run

- `--maximo` counts days (`comandos/cola.py:298`). A day is 1 request or 221.
- Every request of the project leaves through `Cliente._traer_cuerpo`
  (`red/cliente.py:232-283`), retries included: the pace lives there for that reason (`:238-241`).
- The largest BDNS day in L0 is 2025-11-03 with 220 pages, then 2025-12-01 with 215 (5433,
  2026-11-11, `count(DISTINCT pagina)` per `ventana` over `l0_paginas`). The largest BOE day
  is 2025-12-19 with 168 documents, its sumario included; the mean over 583 days with
  documents is 45 (`count(DISTINCT documento_id)` per `ventana` over `l0_documentos`).

### 1.3 Only `aplicar` knows whether the schema matches the code

- `db/migraciones.aplicar` (`:132-207`) is the only code that compares `migraciones/` with
  the `migracion` table, and it applies what is pending. `exigir_tablas` (`:70`) checks
  relation names and nothing else.
- Twelve `_main` functions call `aplicar`: `cola.py:404`, `barrido.py:714`,
  `barrido_boe.py:775`, `recogida_boe.py:204`, `ingesta_de_un_dia.py:140`,
  `proyeccion.py:944`, `proyeccion_boe.py:1110`, `entidades.py:76`, `convocantes.py:71`,
  `organos.py:80`, `rutas.py:53`, `taxonomias.py:62`. No function below a `_main` calls it
  (`grep -rn "aplicar(conn" src/`), so a caller of library functions applies nothing.
- 5433 holds `0001` to `0041` (41 rows in `migracion`, the last `0041_metricas_paralelas`,
  2026-11-11).
- `despliegue/Dockerfile` copies `pyproject.toml`, `uv.lock` and `src` (lines 6-7). It does
  not copy `migraciones/`, and `DIRECTORIO_POR_DEFECTO` is derived from the repository layout
  (`db/migraciones.py:24`).

### 1.4 Nothing stops two runs at once

- The queue's lease is per day (`ARRENDAMIENTO`, `db/cola.py:81`).
- The three recomputes serialize each among its own kind with `pg_advisory_xact_lock`
  (`db/entidades.py:1310`, `db/convocantes.py:187`, `db/organos.py:214`; keys
  `50_008_0001`, `50_012_0001`, `50_013_0001`). The lock ends with the transaction.
- `proyeccion`, `proyeccion_boe`, the sweeps and `taxonomias` take no lock.

### 1.5 An error the sweep does not expect leaves the day `en_curso`

- `_procesar_uno` catches only `BUGS_QUE_NO_SE_ANOTAN` of the source's sweep
  (`comandos/cola.py:260-266`). Its docstring says the rest (`:241-244`): any other exception
  rises and the row stays `en_curso` until the lease expires, 3 hours.
- RV-1 is one such exception: `recogida_boe.recoger_dia` calls `json.loads` on the sumario
  with no guard (`comandos/recogida_boe.py:110`). `JSONDecodeError` is a `ValueError`, so
  `_observar_dia` does not catch it either.
- An expired lease is not an attempt (`db/cola.py:19-20`) and `reclamar` orders by `ventana`
  (`:270`). A day that crashes the process is therefore claimed first by every later run,
  crashes it again, and never reaches `dead_letter`.
- For the two L0 bugs (`PersonaFisicaEnL0`, `ContenidoAlterado`) the driver calls `fallar`
  and re-raises. Five runs later the day is `dead_letter` and the sixth run carries on past it.
- `ultimo_error` holds the sweep's `motivos_de_salida` joined by `; ` (`comandos/cola.py:269`).
  Those sentences count days and name them; the cause (`BloqueoWAF: ...`, `ConnectError: ...`)
  stays in `conteos_dia.error` or `observaciones_boe.error`. On 5433 no row has an
  `ultimo_error` or an attempt: 678 `hecho` per source, 2025-01-01 to 2026-11-09 (2026-11-11).

### 1.6 `procesar` reports health over a queue it could not touch

- When `reclamar` returns nothing on the first turn, `procesar` prints `nada que procesar`
  and returns True (`comandos/cola.py:309-311`), also when rows sit `fallido` in backoff,
  `en_curso` under a live lease, or `dead_letter`.
- `proyeccion` over a day L0 never held exits 0: `_proyectar_sin_transaccion` hands
  `guardar_concesiones` an empty batch (`comandos/proyeccion.py:497-513`), which refuses it
  only when L1 holds current rows of that day (`db/concesiones_versionadas.py:865-890`).
  This is RV-4, read from the code and not reproduced.
- `proyeccion_boe` exits 1 on a finished range with routine quarantine
  (`carga-de-meses.md` step 5).

### 1.7 A full reprojection writes versions nobody published (RV-3)

- `_vigentes_por_id` looks the current version up by `id` alone
  (`db/concesiones_versionadas.py:893-912`), while the batch and the tombstones belong to one
  `ventana` (`_poner_lapidas`, `:1001`; `_verificar_ventana_no_sostenida` compares
  `fecha_concesion` with the day, `:875`).
- A grant whose `fechaConcesion` moved from day A to day B, with A's pages in L0 still holding
  the old record, is `corregida` once when A is projected and once more when B is.
  `pendientes.md` RV-3 says it was reproduced; this document read the code and did not
  rerun it.
- `guardar_pagina` and `guardar_documento` write nothing when the page or the document is
  byte-identical to its last observation (`db/paginas_redactadas.py:265-267`,
  `db/documentos_integros.py:75-76`). A BDNS page with identical content is still written when
  its discard count or its declared total changed (`recontada`, docstring of `guardar_pagina`
  around `db/paginas_redactadas.py:265-270`). So `fetched_at` in L0 moves when the content, the
  discard count or the total moved, and a reader of it errs toward more days, never fewer.

### 1.8 The database address and the calendar

- `db/conexion.py:12` sets `_DSN_POR_DEFECTO = "postgresql://boe:boe@localhost:5432/boe"`
  and `dsn()` falls back to it without a word (`:23-25`). `comandos/conciliacion.py:715`
  holds a second copy of the literal. The dev database listens on 5433.
- `src/` has no `date.today()`, `datetime.now()` or `utcnow()` (grep, 2026-11-11). Every
  command takes its days as arguments. 5433 runs in `Etc/UTC` (`SHOW timezone`).
- `dominio/calendario.py` holds three functions: `dias_del_rango`, `tramos`, `describir`.
- A Sunday 404 is stored as `sin_edicion` (`comandos/recogida_boe.py:100-104`,
  `fuentes/boe.py:183-191`), and nothing re-asks BOE for a day that is `hecho`
  (`09-orquestacion.md`, note of 2026-10-15). A Sunday asked before BOE published an
  extraordinary edition would stay `sin_edicion`.
- The base image `ghcr.io/astral-sh/uv:0.11-python3.12-trixie-slim` (`despliegue/Dockerfile:3`)
  has `/usr/share/zoneinfo` and resolves `Europe/Madrid`: started with `--network none`,
  `zoneinfo.ZoneInfo("Europe/Madrid")` turned 2026-11-11 23:30 UTC into 2026-11-12 00:30+01:00
  (image `7b5a3c8f80fb`, 2026-11-11). The PyPI `tzdata` in `uv.lock` is for `win32` only.

### 1.9 One conflict aborts a whole dimension (B12)

- `db/organos._plegar` calls `_exigir_un_solo_dominio` on every buyer (`:311-331`), which
  raises `OrganoIncoherente` when one buyer's `departamento_codigo` values lead to different
  `dominio_politica` (`:334-354`). Nothing is written for any buyer.
- `DOMINIO_SIN_MAPEAR = 0` (`dominio/dominio_politica.py:26`) and `organo` accepts it
  (`organo_dominio_no_negativo`, `migraciones/0013_organos.sql:159`). 330 of 465 buyers carry
  it today (`contratos/comprador sin dominio mapeado`, `v_cobertura`, 2026-11-11).
- `ConvocanteIncoherente` (`db/convocantes.py:88`) is a different conflict: two
  `codigo_invente` under one payer (`_exigir_un_solo_codigo`, `:299-314`). `convocante` has no
  `dominio_politica` column; `codigo_invente` is nullable and 1,822 of 2,090 payers have none
  (2026-11-11).

### 1.10 The stops that describe a bug of ours are nine classes in five names

| name | class |
|---|---|
| `PersonaFisicaEnL0` | `db/paginas_redactadas.py:161` |
| `ContenidoAlterado` | `db/paginas_redactadas.py:141` |
| `PersonaFisicaEnL1` | `parseo/concesiones.py:125` |
| `DimensionVacia` | `db/entidades.py:93`, `db/convocantes.py:66`, `db/organos.py:79` |
| `DimensionMenguada` | `db/entidades.py:109`, `db/convocantes.py:76`, `db/organos.py:89` |

All nine derive from `ErrorIngesta`. Each caller keeps its own tuple of what aborts:
`barrido.BUGS_QUE_NO_SE_ANOTAN` (`:76-79`), `barrido_boe.BUGS_QUE_NO_SE_ANOTAN`
(`boe.SumarioIlegible`, `:81`), `proyeccion._NO_SE_ANOTA` (`:181`, with `FilaIncoherente` and
`TaxonomiaInstrumentosVacia`), `proyeccion_boe._NO_SE_ANOTA` (`:273`). No list names the nine.

Two more classes describe a bug of ours and sit outside the owner's five names:
`FilaIncoherente` (`db/concesiones_versionadas.py:385`), which aborts a projection, and
`DimensionIncoherente` (`db/entidades.py:137`), whose docstring says it "describe un bug
nuestro". The owner put both among the hard stops on 2026-11-11 (§9, answer 3).

### 1.11 Quarantine and the projection loops

- BDNS quarantine: `cuarentena.invariante` is one of five (`parseo/concesiones.py:42-58`) and
  `detalle` names the field for what the parser sets aside (`:161`). 708 open rows on 5433,
  all `(valor_fuera_de_rango, beneficiario)`, first detected 2026-10-25 (2026-11-11).
- BOE quarantine: `contrato_cuarentena.invariante` is one of four (`0028`). `detalle` is a
  sentence that can carry an identifier: 31 open rows, one `invariante`
  (`sin_adjudicatarios`), six distinct `detalle`, five of them with a NIF inside (2026-11-11).
- `proyeccion.proyectar` records a failed `ventana` by name only; the reason goes to the
  event log (`comandos/proyeccion.py:761-768`). `CuarentenaExcesiva` (`:96`) is such a
  failure: nothing of the day is written and the range continues.
- The BDNS range quota (`UMBRAL_CUARENTENA_RANGO`, `:73`) and the BOE one
  (`UMBRAL_CUARENTENA_RANGO_BOE`, `proyeccion_boe.py:61`) need two confirmed `ventanas`
  (`MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2`, `proyeccion.py:85`, `proyeccion_boe.py:67`).
  A one-day call never reaches them.
- `DiaEnteroEnCuarentena` (`proyeccion_boe.py:203`) stops a BOE range after the day's
  quarantine rows are committed. It carries the partial `resumen`.
- `comandos/taxonomias.cargar_todas(conn, cliente)` (`:24-53`) is already a library
  function and applies no migration.

## 2. What T1 builds

Each item names the fix (F1 to F10) or the rule (R1 to R8, in the order the owner gave them)
it serves, and the half of the split it belongs to.

### 2.1 `red/cliente.py`: a block stops the client, and a cap does too [T1a, F1, F2]

`Cliente` gains a stopped state. `red/` still knows no source: the cap is a number its
caller passes, and what a stop means for a run is decided above.

- `BloqueoWAF` leaves `_REINTENTABLES`. The first block page raises at once.
- `Cliente(tope=N)`, `None` by default, `ValueError` below 1. `_traer_cuerpo` counts every
  request before sending it, retries included, in the function the pace already lives in.
- `Cliente.parada` is `None` or a `Parada(motivo, peticiones)`. `motivo` is
  `PARADA_POR_BLOQUEO` or `PARADA_POR_TOPE`. A block page sets it before raising
  `BloqueoWAF`. A request that would be number `tope + 1` sets it and raises `ClienteParado`
  without sending. Once it is set, every later request raises `ClienteParado` without sending.
- `ClienteParado(ErrorFuente)` goes in `dominio/errores.py` beside its siblings. It derives
  from `ErrorIngesta` on purpose: the day handlers that exist (`_FALLOS_DE_UN_DIA`) turn the
  refused request into the day's `fallo` row in its ledger, and no loop needs a new clause.
- `Cliente.peticiones` (read-only) is the count, for T2's record of the run.
- One new event, `http.parada` (`motivo`, `host`, `ruta`, `peticiones`), added to the
  catalogue in `2026-10-20-registro-design.md`. `http.reintento` no longer fires for a block.

The two range loops read the state: `barrido.barrer` and `barrido_boe.barrer` leave their
loop after recording a day when `cliente.parada` is set. The branch `dias != dias_pedidos`
of `motivos_de_salida`, which no caller could reach, then says how far the sweep got and the
command exits 1. Without this a hand sweep of a month against a block would write one
`ClienteParado` row per remaining day.

Deferred to T2: building the client with the cap (`Cliente(tope=cola.TOPE_POR_FUENTE[fuente])`,
§2.3), one client per source per run, and writing `parada` into the runs table.

### 2.2 `db/cola.py`: give a day back, and read what is not closed [T1a, F1, F5, F6]

- `devolver(conn, trabajo) -> None`: `en_curso` to `pendiente`, `reclamada_en` cleared,
  `intentos`, `ultimo_error` and `disponible_en` untouched. Own commit, like `completar`.
  `TransicionInvalida` on a row that is not `en_curso`. The day is claimable again at once,
  by the next run.
- `sin_cerrar(conn, *, fuente, ahora=None) -> list[FilaAbierta]`: every row of the source
  that is not `hecho`, ordered by `ventana`, as `(ventana, estado, intentos, ultimo_error,
  disponible_en, reclamable)`. `reclamable` is the predicate of `reclamar`, written once and
  shared by both queries. Read-only, caller's transaction.

- `reclamar(conn, *, fuente, n=1, ahora=None, desde=None, hasta=None)`: with a window, it
  claims only days inside it (§2.3 says why). Without one it behaves as today.

No column and no state is added: `pendiente` with `intentos > 0` is already legal.

### 2.3 `comandos/cola.py`: a claimed day ends in a recorded state [T1a, F1, F2, F5, F6, F9, R5]

`_procesar_uno` closes the day four ways:

| what happened | the row | the run |
|---|---|---|
| the sweep's `motivos_de_salida` are empty | `completar` | continues |
| `cliente.parada` is set after the sweep, whatever it returned or raised | `devolver` | ends for this source |
| a `ParadaDura` (§2.4) rose | `devolver`, then the exception rises | ends for this source |
| the sweep left motivos, or any other `Exception` rose | `fallar` | continues with the next day |

- The last row fixes RV-1's second half and the poison day: the driver rolls back, records
  the attempt with `describir(exc)` and claims the next day (a `psycopg.Error` goes as its
  class and SQLSTATE, `CheckViolation (sqlstate 23514)`, because its message can quote a row
  and no event carries one). `KeyboardInterrupt` and `SystemExit` still rise untouched, and so
  does a database failure while the driver rolls back or records the day. Each leaves the row
  `en_curso` until its 3 h lease expires.
- `boe.SumarioIlegible` becomes a failed attempt under the queue. `barrido_boe` run by hand
  over a range still raises it.
- `ultimo_error` starts with the day's cause when the ledger has one. The driver passes
  `al_completar` to `barrer`, reads `error` or `error_accion` of the day's `ResultadoDia`
  (both are `describir(exc)`: the class name, a colon, the message) and writes
  `causa; motivos`. With no cause the text is the motivos, as today.
- `procesar` returns a `Pasada`: `cerradas` (each `ventana` with its estado), `devueltas`,
  `parada`, and `sin_cerrar`, read from the database when the loop ends because nothing was
  claimable, and kept to the pass's window when it has one. `Pasada.limpio` is true when every
  closed day is `hecho`, no day went back, nothing is left unclosed and the client did not
  stop (a client that was already stopped before the pass is not clean either). `_main`
  exits 1 unless `limpio`.
- The last line says what the database holds. `nada que procesar` is printed only when the
  source has no row outside `hecho` (inside the window, for a pass that has one). Otherwise:
  `nada reclamable: 2/3 fallido, 1/3 en_curso, 0/3 dead_letter [dias sin cerrar de bdns]`, then one
  line per day with its `disponible_en` or its `ultimo_error`.
- `TOPE_POR_FUENTE = {"bdns": 1000, "boe": 1000}`. One day with every request sent three
  times fits under it: 3 × 221 = 663 for 2025-11-03 (220 pages and the probe) and 3 × 168 =
  504 for 2025-12-19. At the client's pace 1,000 requests take at least 16 min 40 s.
  `cola procesar` by hand keeps a client with no cap (DT1-4).
- The Sunday deep re-sweep does not fit that cap. Its 678 BDNS days (`cola_de_trabajo`, 678
  `hecho`, 2026-11-11) need at least 678 count requests before any re-paging, so one moved
  mega-day (221 requests) takes it past 1,000. Since `reclamar` claims the oldest `ventana`
  first (`db/cola.py:270`), the days a capped Sunday run gave back would then be claimed ahead
  of yesterday by every later daily run. So `reclamar` and `procesar` take an optional window
  (`desde`, `hasta`) and claim only inside it: a daily run claims its own window, and T2 runs
  the Sunday re-sweep as a separate run after the daily one, with its own cap sized on its
  window (§9, answer 2).
  A windowed pass is judged on its window too: its `sin_cerrar`, its `nada reclamable` line and
  `Pasada.limpio` leave out the days outside it. Judged on the whole source, T2's daily run would
  exit 1 every day while one older `dead_letter` waits for a person, and `cola estado` over the
  source's range still shows that day. The owner chose this on 2026-11-12, after the review of
  pull request 2 found the code and this section disagreeing.
- `encolar`, `rebarrer` and `reabrir` refuse a range whose `hasta` is today or later in
  Madrid (`calendario.hoy_en_madrid`, §2.6), with `hoy` injectable for tests. A day queued
  before it ends is probed half-published, and BOE is not asked twice. This changes the recipe
  `cola rebarrer bdns <hoy-N> <hoy>` in `ingestion/04-sync.md` (lines 5-7), whose end becomes
  yesterday; T1 updates that text with the code.
- `reabrir_temporales(conn, *, fuente) -> Reapertura`: reads `sin_cerrar`, reopens the
  `dead_letter` days whose `ultimo_error` starts with a name in `CAUSAS_TEMPORALES`
  (`encolar(..., reabrir=True)`), and returns the reopened days and the ones that stay, each
  with its `ultimo_error`. `CAUSAS_TEMPORALES` is `RespuestaInvalida` plus every subclass of
  `httpx.TransportError`, by class name, computed from the classes at import. It lives in
  `comandos/`: `db/cola.py` knows nothing of HTTP.

Deferred to T2: calling `reabrir_temporales` once a week, and listing the days that stay in
the report. `cola reabrir` by hand does not change.

### 2.4 `dominio/errores.py`: one closed list of hard stops [T1a, R7]

`class ParadaDura(ErrorIngesta)`. Eleven classes derive from it in place of `ErrorIngesta`:
the nine of §1.10's table, plus `FilaIncoherente` and `DimensionIncoherente` (§9, answer 3).
Nothing changes for the handlers that exist: each of the eleven is already caught before
`ErrorIngesta` where it matters (`barrido.py:221`, `proyeccion.py:759`, `proyeccion_boe.py:827`)
or has no handler and rises (`DimensionIncoherente` out of the entities recompute), and a
`ParadaDura` is still an `ErrorIngesta`.

The list is closed by a guard, `tests/guardas/test_paradas_duras.py`: it imports every
module of `boe_agent`, collects the subclasses of `ParadaDura` and compares them with the
eleven written names. A twelfth class fails the guard until someone adds it there on purpose.

Under the queue a `ParadaDura` gives the day back without counting an attempt (§2.3). The
day stays first in line, so every run stops at it until a person removes the cause. Counting
attempts would resolve the stop by exhaustion after five runs (§1.5).

Deferred to T2: `except ParadaDura` around each step, stopping that source and publishing
nothing.

### 2.5 `comandos/recogida_boe.py`: a sumario that is not JSON is a malformed response [T1a, F5]

`recoger_dia` catches `json.JSONDecodeError` at `:110` and raises `RespuestaInvalida`
naming the day. `_observar_dia` then records a `fallo` observation, and the queue a failed
attempt with a temporary cause. RV-1 closes with this and §2.3.
*(Added 2026-12-27, PROGRESS.md §133: it catches `ValueError`, which also covers an integer of more than
4,300 digits.)*

### 2.6 `dominio/calendario.py`: today in Madrid [T1a, F9]

- `hoy_en_madrid(ahora: datetime | None = None) -> date`: the calendar day in
  `Europe/Madrid` of `ahora`, or of the clock. `ValueError` when `ahora` has no zone.
- `ayer_en_madrid(ahora=None) -> date`: the last day a window may end at.

`zoneinfo` is standard library, so `dominio/` gains no dependency. The zone data comes from
the system: macOS has it and the base image has it (§1.8). T2 needs no extra package while
the image keeps that base; a test in T2's image guard that resolves `Europe/Madrid` inside
the built image would hold it. CI's runner is unverified.

Deferred to T2: computing each window from the database and ending it at `ayer_en_madrid()`.
The window has no fixed length: it starts at the source's oldest day still open in the queue,
or the day after its newest `hecho` day, so a run after hours or weeks off fetches everything
due since the last pull (overall design, §3).

### 2.7 `db/migraciones.py`: read the difference without applying it [T1b, F3]

- `estado(conn, directorio) -> EstadoDelEsquema`: `pendientes` (files with no row),
  `sobrantes` (rows with no file: the database is ahead of the code, or a file was deleted)
  and `alteradas` (checksum differs), three tuples of versions in order. Read-only, and it
  rolls back the read it opened.
- `aplicar` calls `estado` for its check before applying and raises `MigracionAlterada`
  with the messages it has today. The comparison exists once. The plan introduced two side
  effects: `aplicar` no longer rolls back a transaction the caller had open when nothing is
  pending, and with both kinds present it reports a missing file before an edited one. No
  caller in `src/` meets the first: `escritura.abrir` always passes an idle connection.

Deferred to T2: refusing to start unless the three tuples are empty, and copying
`migraciones/` into the image or passing the directory (§1.3). Where
`DIRECTORIO_POR_DEFECTO` resolves inside the image is unverified.

### 2.8 `db/cerrojo.py` and `db/escritura.py`: one writer at a time [T1b, F4, F8]

- `cerrojo.tomar(conn) -> None`: `SELECT pg_try_advisory_lock(CLAVE_DE_CORRIDA)`, then a
  rollback so the connection is idle again. `CorridaEnCurso(ErrorIngesta)` when another
  session holds it. `CLAVE_DE_CORRIDA = 50_000_0001`, in the family of the three recompute
  keys. A session-level advisory lock outlives the transaction and ends with the connection
  (PostgreSQL manual, *Advisory Locks*); a `db` test pins both halves. Nothing releases it
  by hand: closing the connection does.
- `escritura.abrir(cadena=None) -> Connection`: `conectar`, `cerrojo.tomar`,
  `aplicar(DIRECTORIO_POR_DEFECTO)`, and the connection is closed if either of the last two
  raises. The twelve `_main` functions of §1.3 call it where they call `conectar()` and
  `aplicar(...)` today. Their read-only modes (`--completitud`, `cola estado`) keep
  `conectar()` and take no lock.
- A hand command that meets the lock prints `CorridaEnCurso` and exits 3. The plan
  (`2026-11-12-unidad-t1b.md`) puts that once in `comandos/registro.correr`, which every entry
  point's `__main__` already goes through, and logs `comando.fin` at WARNING for 3, as for 143.
- `tomar` raises `ValueError` on a connection with an open transaction, since its rollback would
  discard the caller's work (added by the plan).

The lock is per database, so a clone on the same cluster (the verify skill) and 5434 do not
contend with 5433. The three transaction-level recompute locks stay: they protect a library
caller that never took the session lock, such as a test.

One thing the runbook loses: step 2 of `carga-de-meses.md` runs `cola procesar bdns` and
`cola procesar boe` in parallel. Under one lock the second one exits 3. §78's load would
have taken about 2 h 54 min plus 2 h 28 min in sequence. The owner accepted sequential fills
on 2026-11-11 (§9, answer 1), and T1b changes step 2 of the runbook to match.

On the demo copies the lock functions are not open to every role: `despliegue/roles_demo.sql`
(around lines 45-66) revokes EXECUTE on every `pg_advisory_*` and `pg_try_advisory_*` function
from PUBLIC, and around line 74 USAGE on schema `public`. The admin keeps them, so T1's
commands are unaffected. The pipeline role without DDL rights that T2 creates needs, besides
row rights: EXECUTE on `pg_try_advisory_lock(bigint)` and `pg_advisory_xact_lock(bigint)`,
USAGE on schema `public`, USAGE on the sequences, and TEMP on the database.

Deferred to T2: the pipeline takes the lock on its own connection and checks `estado` in
place of `aplicar`. Deferred to T3: the restore command takes the same lock.

### 2.9 `db/conexion.py`: the address is stated or the command stops [T1b, F8]

`_DSN_POR_DEFECTO` goes. `dsn()` raises `DsnAusente` when `BOE_AGENT_DSN` is unset or
empty, and the message names the variable and the dev port. `conciliacion.py:715` calls
`conectar()` like the rest. The change is for every caller, by hand or not: the default
pointed at `localhost:5432`, where the dev database does not listen (DT1-9).

Texts that describe the default change with it: `AGENTS.md` (*Conventions*), `pruebas.md`
(*Environment*), the Setup comment of `carga-de-meses.md`, and the usage strings in
`cola.py:112`, `recogida_boe.py:197` and `barrido_boe.py:744`.

### 2.10 Projection: say why a day stayed out, and which days changed [T1b, F7, R1, R6]

- Both `proyectar` functions add `motivos_de_fallo` to their `resumen`: `ventana` to
  `describir(exc)` for each day in `ventanas_con_fallo`, cut to `LARGO_DEL_ERROR` like the
  `error` of the `proyeccion.ventana_fallida` event (the plan's choice: `proyeccion.rango`
  carries the whole `resumen`). The count and the list stay.
- `paginas_redactadas.ventanas_tocadas(conn, *, desde: datetime) -> list[str]` and
  `documentos_integros.ventanas_tocadas(conn, *, desde)`: the `ventanas` with an L0
  observation whose `fetched_at >= desde`. Since L0 writes only on change (§1.7), these are
  the days whose projection can differ. On 5433 the two reads took 8 ms and 15 ms for
  `desde = 2026-11-10` (13 and 8 days, 2026-11-11).
  The BDNS one also filters on `fuente = 'bdns'` and on the concesiones endpoint, the one
  `proyectar_ventana` reads. The BOE one keeps both endpoints, since a changed sumario counts.
- `concesiones_versionadas.causas_abiertas(conn, *, desde: datetime)`: the open rows grouped
  by `(invariante, detalle)`, each with its count, the first `detectada_en` of the pair over
  all its rows, resolved ones included, and `nueva` when that first instant is `>= desde`.
  A cause that was seen, resolved and came back is not new.
- `contratos.causas_abiertas(conn, *, desde)`: the same grouped by `invariante` alone,
  because a BOE `detalle` carries identifiers and would make every row its own cause (§1.11).

The unattended caller projects one day per call with the functions that exist:
`proyectar(conn, dia, dia)`. On a one-day call the range quotas cannot fire (§1.11). For
BDNS a `CuarentenaExcesiva` day comes back in `ventanas_con_fallo` with its reason and
nothing of it is written. For BOE a day wholly in quarantine raises `DiaEnteroEnCuarentena`
with its `resumen`; its quarantine rows are committed and no contract of it is. Later days
continue in both. T1 pins these three behaviours with tests where none exists, and changes
no threshold.

RV-3 is not fixed here. Projecting only the touched days removes the case that repeats: a
day whose L0 did not move is not projected, so its stale copy of a moved grant is not read
again. A hand `proyeccion` over a range still writes the false versions. The fix decides
which L0 observation speaks for an `id` seen under two `ventanas`, which is the storage
question B6 also asks (a day that shrinks). It wants its own unit, with B6, after T3. RV-4
stays open for the hand command for the same reason: the pipeline never projects a day L0
does not hold.

Deferred to T2: `desde` (the start of the last run whose projection finished, from the runs
table), the loop over touched days, and the report of new causes. *(2026-11-13, T2's design
DT2-5: `desde` is the instant that projection read its own days, so a day a run fetched is not
projected again by the next run.)* `ventanas_tocadas` alone
misses one case: a day whose projection failed (a BDNS `CuarentenaExcesiva`, a BOE
`DiaEnteroEnCuarentena`, any `ventanas_con_fallo` row) has no new L0 by the next run, so it
would never be projected again. T2 adds the days that earlier runs failed to project, read
from its runs table, to the touched days until one projection of each succeeds. A parser or
taxonomy change that should reach days already projected is a reprojection by hand, outside
the schedule.

### 2.11 Dimensions: a conflict costs one row [T1b, R2]

- `organos`: `_plegar` no longer raises. A buyer whose codes lead to different domains is
  written with `dominio_politica = DOMINIO_SIN_MAPEAR` and `departamento_codigo = NULL`
  (`_departamento_de` already returns `None` for several codes). Its codes stay in
  `organo_grafia`. `ResultadoOrganos` gains `incoherentes`, each buyer with its codes, and
  the command prints them as a pair over `organos vigentes`.
- `convocantes`: a payer with two `codigo_invente` is written with `codigo_invente = NULL`.
  `ResultadoConvocantes` gains `incoherentes`. The owner's rule named `dominio_politica` for
  both dimensions; `convocante` has no such column (§1.9), and no code is the unmapped
  value of this one.
- `OrganoIncoherente` and `ConvocanteIncoherente` are deleted: nothing raises them.
  `DimensionVacia` and `DimensionMenguada` stay and are hard stops.

B12 of `pendientes.md` closes. Step 6 of `carga-de-meses.md` changes its last paragraph.

### 2.12 `db/entidades.py`: the public bodies nobody typed [T1b, R3]

`organismos_q_sin_clasificar(conn, *, minimo=MINIMO_AYUDA_Q) -> list[...]`: the query of
step 8 of `carga-de-meses.md` as a function (`nif`, the observed name, the first award
month, current `ayuda_equivalente`), with `MINIMO_AYUDA_Q = Decimal("1000000")`. The
runbook's step 8 then cites the function. The bodies stay `sin_clasificar`; typing one is
still a person editing the CSV.

### 2.13 What T1 does not touch

- R4, the runs table: T2, as migration `0042` or whatever number is free above the last
  frozen one when it is built.
- R8, `taxonomias` weekly: `cargar_todas` is already callable (§1.11). Under §2.1 a block
  while it loads raises at the first page. T2 schedules it.
- F10, verified backups (`pg_restore --list` before rotating): T2.
- The role without DDL rights, the publish gate, launchd, notices: T2. The boot check, the
  restore command, the timer, SNS, the 36-hour rule: T3.

## 3. The split

T1 touches about twenty modules. Two units, each one review:

| | T1a: the source and the queue | T1b: the session and the readers |
|---|---|---|
| items | §2.1 to §2.6 | §2.7 to §2.12 |
| nature | the request path to two public services and the queue's state machine | twelve entry points changed the same way, readers, two dimensions |
| effort | `high`: retries, counters, transitions | `medium`, `high` for §2.8 and §2.11 |
| moves a figure | no | yes (§7) |

T1a goes first. The only file both touch is `comandos/cola.py`: T1a rewrites `procesar`,
T1b changes two lines of `_main`. T1b is built on T1a's merge.

## 4. Decisions

None is irreversible: T1 adds no migration and writes no row a later unit cannot rewrite.
Each can be undone by a code change.

- DT1-1. The client latches: it keeps a stopped state that the sweeps read after each day.
  Reversible. Rejected: a stop exception outside `ErrorIngesta` that crosses `_barrer_dia`
  and `barrer`. It would leave the blocked day without its ledger row, and every loop that
  uses a client (two sweeps, `recoger_dia`, `cargar_todas`, `conciliacion`) would need to
  learn to let it pass.
- DT1-2. A stopped client's day goes back with `devolver`, and the ledger keeps its `fallo`
  row. Reversible. Rejected: `fallar`, which burns an attempt for a block that says
  nothing about the day. The ledger row is true (the attempt did not finish) and the next
  pass writes over its meaning.
- DT1-3. A `ParadaDura` gives the day back too. Reversible. It changes note (c) of the O1
  design, which fails the day and re-raises. Rejected: keeping `fallar`, because five runs
  later the stop resolves itself as `dead_letter`.
- DT1-4. The cap is 1,000 per source and per client, and `cola procesar` by hand has
  none. Reversible. Rejected: a default cap for everyone. The backfills of the runbook need
  thousands of requests with the owner watching (§78: 184 days), and a default would end them
  at the first large day.
- DT1-5. The cause goes at the head of `ultimo_error`, and "temporary" is read from that
  class name. Reversible. Rejected: a `causa` column with a CHECK, cleaner and a
  migration. If T2's migration is being written anyway, the column can move there and
  `CAUSAS_TEMPORALES` becomes its closed set.
- DT1-6. `CAUSAS_TEMPORALES` leaves out `BloqueoWAF` and `AusenciaEsperada`. Reversible.
  The owner's rule lists the block page. After §2.3 a block never reaches `fallar`, so the
  name would be a branch no caller reaches. A weekday 404 from BOE is not in the rule and
  stays listed for a person.
- DT1-7. Hard stops are a base class in `dominio/` closed by a guard. Reversible.
  Rejected: a tuple in `db/`. `PersonaFisicaEnL1` lives in `parseo/`, so the tuple would
  need a module that imports both layers, and a caller in any layer would import it to
  write one `except`.
- DT1-8. One session-level lock for every command that writes, taken on the working
  connection. Reversible. Rejected: a second connection that only holds the lock. If that
  one drops while the work goes on, the exclusion is lost in silence. Rejected: one lock per
  source, which keeps the parallel fills and needs the pipeline to take three locks in order.
  The owner accepted the sequential fills on 2026-11-11.
- DT1-9. `BOE_AGENT_DSN` is required for every caller. Reversible. Rejected: a second
  function for unattended callers beside a `dsn()` that still defaults. Two behaviours for
  one variable, and the default helps nobody: the dev database does not listen on
  `localhost:5432`.
- DT1-10. A conflicting buyer or payer is written unmapped, for every caller.
  Reversible. Rejected: a flag that only the pipeline sets. A dimension is recomputable when
  the same L1 gives the same rows whoever runs the command.
- DT1-11. The changed days are read from L0's `fetched_at`. Reversible. Rejected: the
  `accion` of `conteos_dia`, which has no BOE twin with the same meaning, and the days this
  process swept, which a crash between the fill and the projection forgets.
- DT1-12. Eleven parts ship before their caller, which is T2's pipeline: the two
  `ventanas_tocadas`, the two `causas_abiertas`, `organismos_q_sin_clasificar`,
  `reabrir_temporales`, `TOPE_POR_FUENTE` with the `Cliente(tope=...)` path,
  `Cliente.peticiones`, `ayer_en_madrid`, and the window of `reclamar` and `procesar`. Each
  has tests and no non-test caller in T1. Reversible. `CODING_STANDARDS.md` (*Unused
  branches*) reads against code no caller reaches. Rejected: building them in T2 beside the
  pipeline. Each has a contract a test can pin today, and T2 is then composition only. The
  owner accepted shipping them before their caller on 2026-11-11.
- DT1-13. RV-3 and B6 get their own unit. Reversible. Rejected: fixing RV-3 here. It
  changes which observation L1 believes, in the module with the most guards in the house.
- DT1-14. `FilaIncoherente` and `DimensionIncoherente` are hard stops, by the owner's
  answer of 2026-11-11. Reversible. By hand nothing changes: both already abort their command.
  Under T2 a step that meets one stops its source and publishes nothing, where an ordinary
  failure of the step would let the run go on to the gate. Rejected: ordinary failures, since
  either one means the code wrote, or tried to write, a row the schema refuses.

## 5. Guards, and what each refuses

| guard | refuses |
|---|---|
| `BloqueoWAF` outside `_REINTENTABLES` | a second request into a block |
| `Cliente.parada` | any request after a block or after the cap, from any loop that holds the client |
| `Cliente(tope=N)` | request `N + 1`, counted where retries are sent |
| `tope < 1` raises `ValueError` | a client that could never ask |
| the `parada` check in both `barrer` loops | one `ClienteParado` row per remaining day of a hand range |
| `devolver` | an attempt charged to a day for a block, a cap or a bug of ours |
| `TransicionInvalida` in `devolver` | giving back a row nobody claimed |
| `except Exception` in `_procesar_uno` | a row left `en_curso` by an error the sweep did not expect |
| `ParadaDura` before it | a hard stop recorded as an ordinary failure and passed over |
| `tests/guardas/test_paradas_duras.py` | a twelfth hard stop nobody listed, or one of the eleven dropped |
| `Pasada.limpio` and the last line of `procesar` | exit 0 and `nada que procesar` over days that are stuck |
| `hasta >= hoy_en_madrid()` in `encolar`, `rebarrer`, `reabrir` | queueing a day that has not ended in Madrid |
| `RespuestaInvalida` in `recoger_dia` | a sumario that is not JSON crashing the process |
| `CAUSAS_TEMPORALES` | reopening a `dead_letter` day whose cause a retry cannot change |
| `cerrojo.tomar` | a second writer on the same database, by hand or scheduled |
| `escritura.abrir` as the only caller of `aplicar` in `comandos/` | a command that writes without the lock |
| `migraciones.estado` | learning the schema's state by changing it |
| `DsnAusente` | writing to whatever answers on 5432 |

## 6. Tests

`db` marks the files that need Docker. The mutation column gives the file, the text to
replace and its replacement; run as
`uv run python -m tests.apoyo.mutar FICHERO VIEJO NUEVO -- <test file> -q`.

### T1a

| test file | `db` | behaviour | mutation that turns it red |
|---|---|---|---|
| `tests/red/test_cliente.py` | no | a block page is requested once with `reintentos=3` | `red/cliente.py`: `(RespuestaInvalida, httpx.TransportError)` to `(BloqueoWAF, RespuestaInvalida, httpx.TransportError)` |
| same | no | after a block the next call raises `ClienteParado` and the transport sees no request | remove the assignment of `PARADA_POR_BLOQUEO` |
| same | no | with `tope=2`, `reintentos=3` and a 500 on every request, the transport sees 2 | the cap's `>=` to `>` |
| same | no | `tope=0` raises `ValueError` | `tope < 1` to `tope < 0` |
| `tests/db/test_cola.py` | yes | `devolver` leaves `pendiente`, `reclamada_en` NULL and the same `intentos`; the row is claimable at once | `db/cola.py`: add `intentos = intentos + 1` to its `UPDATE` |
| same | yes | `devolver` on a `hecho` row raises `TransicionInvalida` | drop its call to `_bloquear_en_curso` |
| same | yes | `sin_cerrar` returns `fallido`, `en_curso` and `dead_letter` rows and no `hecho`; `reclamable` agrees with what `reclamar` then takes | `estado <> 'hecho'` to `estado = 'fallido'` |
| same | yes | `reclamar` with a window claims the day inside it while an older `pendiente` day sits outside | drop the window's predicate from the claim query |
| `tests/comandos/test_cola.py` | yes | RV-1: a sumario that is not JSON ends `fallido` with `RespuestaInvalida` first in `ultimo_error`, and the next day is processed | `comandos/cola.py`: `except Exception` to `except modulo.BUGS_QUE_NO_SE_ANOTAN` |
| same | yes | a block on day 2 of 3: day 1 `hecho`, day 2 `pendiente` with `intentos` 0, day 3 never requested, `Pasada.parada.motivo` is the block | `if cliente.parada is not None` to `if False` |
| same | yes | `PersonaFisicaEnL0`: the row is `pendiente` with `intentos` 0 and the exception rises | `except ParadaDura` to `except ()` |
| same | yes | a probe that fails by transport writes `ultimo_error` starting `ConnectError:` | the join `causa; motivos` to the motivos alone |
| same | yes | a queue with one `fallido` in backoff prints `nada reclamable` with `1 fallido`, and `Pasada.limpio` is false | the literal `nada reclamable` to `nada que procesar` |
| same | yes | `encolar` with `hasta` equal to `hoy` raises; with the day before it queues | `hasta >= hoy` to `hasta > hoy` |
| same | yes | `reabrir_temporales` reopens a `dead_letter` whose error starts `ReadTimeout:` and leaves one that starts `KeyError:` | `in CAUSAS_TEMPORALES` to `not in CAUSAS_TEMPORALES` |
| same | yes (the file is marked `db`) | `3 * 221 < TOPE_POR_FUENTE["bdns"]` and `3 * 168 < TOPE_POR_FUENTE["boe"]` | `1000` to `663` |
| `tests/comandos/test_barrido.py`, `test_barrido_boe.py` | yes | a range of 3 against a server that blocks on day 2 writes 2 ledger rows and the motivos say `2 días de los 3` | the `break` after the `parada` check to `pass` |
| `tests/comandos/test_recogida_boe.py` | yes | a sumario body `<<<` raises `RespuestaInvalida` naming the day | remove the `except json.JSONDecodeError` clause |
| `tests/dominio/test_calendario.py` | no | 2026-11-11 23:30 UTC is 2026-11-12 in Madrid; 2026-07-01 21:59 UTC is 2026-07-01 and 22:00 UTC is 2026-07-02 | `"Europe/Madrid"` to `"UTC"` |
| same | no | an `ahora` with no zone raises `ValueError` | drop the check |
| `tests/dominio/test_errores.py` | no | `ParadaDura` derives from `ErrorIngesta` and from nothing in `ErrorFuente` | its base to `ErrorFuente` |
| `tests/guardas/test_paradas_duras.py` (new) | no | the subclasses found in the tree are the eleven classes of §2.4 | `db/organos.py`: `class DimensionVacia(ParadaDura)` to `(ErrorIngesta)` |

The existing `TestReintentos.test_reintenta_y_acaba_saliendo` uses the block page as its
transient failure (`tests/red/test_cliente.py:224-235`); it moves to a 500. The new guard
gets its row in the table of `pruebas.md`, which `tests/guardas/test_pruebas_md.py` pins.

### T1b

| test file | `db` | behaviour | mutation that turns it red |
|---|---|---|---|
| `tests/db/test_migraciones.py` | yes | `estado` on a database missing the last file's row names it in `pendientes`, and `migracion` has the same rows after the call | `db/migraciones.py`: empty `pendientes`; and drop `estado`'s rollback, which leaves the connection in a transaction (the plan's change: once `aplicar` calls `estado`, making `estado` call `aplicar` recurses and proves nothing) |
| same | yes | a row whose file is absent comes back in `sobrantes`; an edited file in `alteradas` | swap the two tuples in the return |
| same | yes | `aplicar` still raises `MigracionAlterada` with today's two messages | covered by the tests that exist |
| `tests/db/test_cerrojo.py` (new) | yes | a second connection gets `CorridaEnCurso` while the first is open, also after the first rolls back; it gets the lock once the first closes | `pg_try_advisory_lock` to `pg_try_advisory_xact_lock` |
| `tests/db/test_escritura.py` (new) | yes | `abrir` returns an idle connection that holds the lock, with migrations applied; when the lock is held it raises and leaves no connection open | swap `tomar` and `aplicar`, with a test that a locked-out caller applies nothing |
| `tests/guardas/test_capas.py` | no | in `comandos/`, `aplicar` is not imported; `escritura.abrir` is its only caller outside `db/migraciones.py` | add `aplicar(conn, ...)` back to one `_main` |
| `tests/db/test_conexion_dsn.py` | no | `dsn()` with the variable unset or empty raises `DsnAusente` naming `BOE_AGENT_DSN` | restore a fallback literal |
| `tests/comandos/test_proyeccion.py` | yes | a `CuarentenaExcesiva` day appears in `motivos_de_fallo` with that class name; a one-day call above the range quota's rate does not raise | drop the assignment to `motivos_de_fallo` |
| `tests/comandos/test_proyeccion_boe.py` | yes | the same for `VentanaSinDocumentos`; a one-day call wholly in quarantine raises `DiaEnteroEnCuarentena` with `rango_intentado_entero` true and its rows committed | the same |
| `tests/db/test_paginas_redactadas.py`, `test_documentos_integros.py` | yes | `ventanas_tocadas` returns a day re-paged with a changed page and omits a day re-fetched identical | `fetched_at >= %s` to `fetched_at <= %s` |
| `tests/db/test_concesiones_versionadas.py`, `test_contratos.py` | yes | a pair first detected after `desde` is `nueva`; a pair seen before, resolved, and open again is not | restrict the `min(detectada_en)` to open rows |
| `tests/db/test_organos.py` | yes | of two buyers, the one with codes of two domains is written with `dominio_politica` 0 and no `departamento_codigo`, the other with its domain, and `incoherentes` names the first | the conflicting branch's `DOMINIO_SIN_MAPEAR` to `dominio_de(min(organo.codigos))` |
| `tests/db/test_convocantes.py` | yes | the payer with two codes is written with `codigo_invente` NULL and the rest keep theirs | `None` to `min(c.codigos)` in that branch |
| `tests/db/test_entidades.py` | yes | `organismos_q_sin_clasificar` returns a `Q` NIF at 1,000,000.00 and omits one at 999,999.99 and a typed one | `>=` to `>` |

The command tests need a double for `abrir`. Today 46 tests monkeypatch a command's
`conectar`, many with `ConexionQueNoSeCierra` (for example `tests/comandos/test_proyeccion.py:2234`),
and `tests/comandos/test_cola.py:618` patches `cola.aplicar`. Once the twelve `_main` call
`escritura.abrir`, those tests patch `abrir` instead, with one fake in `tests/apoyo/` that
returns the test's connection and takes no session lock. A test then never leaves the lock
held on a connection it does not close. Only `test_escritura.py` drives the real `abrir`.

`comandos/entidades.py` and `comandos/taxonomias.py` have no mirror file (`pruebas.md`);
their `_main` change runs the package rung. T1b touches no file that skips the ladder. Each
half ends on the full suite, `uv run pytest -n auto`. The `DsnAusente` tests moved to an
unmarked file so the smoke layer runs them (final review of T1b).

## 7. What changes in a figure the demo shows

On the day T1 lands, nothing: the last `organos` and `convocantes` runs wrote their
dimensions, so they met no conflict (unverified against today's L1 beyond that).

When a conflict appears:

- `contratos/comprador sin dominio mapeado` (`v_cobertura`, `0040:366`; 330/465 on
  2026-11-11) rises by one per conflicting buyer, and that buyer's contracts count under
  domain 0 in the `dominio_politica` cut of `v_metrica_composicion` (`0041:192-195`). Before
  T1 the same conflict froze every buyer figure at the previous run.
- For payers, the `con código INVENTE` quota that `convocantes` prints
  (`comandos/convocantes.py:44`) falls by one per conflict. Whether a web page shows
  `codigo_invente` is unverified; `0014_vistas.sql:258` carries it into a view.

After a run that a block or the cap stopped, the day in flight has a `fallo` row as its last
ledger observation until the next run completes it. `contratos/ventanas cuya última
observación es fallo` (0/678 today) shows it meanwhile. Whether such a run publishes is the
gate's decision in T2.

`dias en dead_letter` (0/678 per source) can only fall against what it would have been: a
block, a cap and a hard stop no longer add attempts.

`cola procesar` changes its exit code and its last line (§2.3), and every writing command
exits 3 when another holds the lock. Those are the operator's surfaces, outside the demo.

## 8. What this design cannot prove

- That a body starting `<html` from BOE is always a block. What BOE serves on a 5xx is
  unverified. A URL that answers HTML for good would stop BOE at the same day every run,
  with no attempt counted. T1 has nowhere to count consecutive stops; T2's runs table does,
  and its report must say when the same `(fuente, ventana)` stopped the last N runs.
- That 1,000 is the right cap for a catch-up after days off. It is derived from one day at
  its worst. A run that reaches it stops with its days given back, and the next run goes on.
  The Sunday deep re-sweep needs its own cap (§2.3).
- BDNS maintenance (`ERR_MANTENIMIENTO_BBDD`, 200 after about 60 s) is a `RespuestaInvalida`
  and is retried three times per day (`tests/red/test_cliente.py:194-212`). T1 does not stop
  the source for it. Each queued day fails once and the cap bounds the run.
- An `en_curso` row whose holder died still waits out its 3-hour lease, though under the lock
  no other holder can be alive. `sin_cerrar` names it; shortening the lease for a caller that
  holds the lock is left for T2 to ask for.
- Anything about a live day. Every test drives `httpx.MockTransport` or the fake server in
  `tests/apoyo/servidor_concesiones.py`. The first real run is the owner's.

## 9. The owner's answers, 2026-11-11

The owner accepted the four proposals as written.

1. One lock for every command that writes. The parallel `cola procesar bdns` and
   `cola procesar boe` of the runbook's step 2 become sequential: about 5 h 22 min for a load
   like §78's, against about 2 h 54 min. 2025 and 2026 are loaded and the daily run is small.
2. `TOPE_POR_FUENTE` is 1,000 for both sources on a daily run, and `cola procesar` by hand
   has no cap. The Sunday deep re-sweep runs separately after the daily one, with a window on
   `reclamar` and its own cap sized on its window, which T2 fixes once it has counted two
   weeks of re-paging.
3. `FilaIncoherente` (`db/concesiones_versionadas.py:385`) and `DimensionIncoherente`
   (`db/entidades.py:137`) join the hard stops (§2.4, DT1-14).
4. T1 is built as T1a and then T1b (§3), and the readers of DT1-12 ship in T1b, before the
   pipeline that calls them.

## 10. Provenance

Code read at `fc6740a` in the worktree `tuberia`, lines cited inline. Read-only SQL on 5433
on 2026-11-11: the queue's reparto, `migracion`, `SHOW timezone`, pages and documents per
`ventana`, the open quarantine of both books, `v_cobertura` with `ventana IS NULL`, `organo`
and `convocante` counts, and the two `ventanas_tocadas` reads. The zone data check ran the
base image with `--network none`. A reviewer's evidence list came with the task; where it
differed from the code this document follows the code: `_REINTENTABLES` is at
`red/cliente.py:58`, the default address at `db/conexion.py:12`, the `aplicar` calls at
`entidades.py:76`, `organos.py:80` and `proyeccion.py:944`, `DimensionVacia` and
`DimensionMenguada` exist three times, `ConvocanteIncoherente` is about `codigo_invente`,
and `ultimo_error` does not hold the cause today.
