# Review fixes — B1, B3, B4, B7 (2026-10-15)

From the whole-project review of 2026-10-15 at `main` `2b84fd5` (suite 3,584). The owner
chose five items to fix first: **B1, B3, B4, B7** (this design) and **F1** (the verify
skill, docs only). The review's A items (spec gaps) wait for the owner's ranking and are not
touched here.

**Nothing here is measured on 5433.** A read-only connection to 5433 was blocked by the
session's auto-mode classifier on 2026-10-15; every figure below comes from reading the code,
and every behaviour is proven on throwaway test containers. The read-only query that would
measure the new rows on 5433 is in §6, for the owner to run.

`0032` is **written, not applied**. Applying it to 5433 freezes its checksum, so that is the
owner's call, like every migration before it.

## 1. B1 — the queue cannot re-sweep a day it has done

**What happens.** `db/cola.encolar` inserts with `ON CONFLICT DO NOTHING`, and
`reabrir=True` only resets `dead_letter`. `reclamar` takes `pendiente`, `fallido` and stale
`en_curso` rows. A `hecho` row therefore never runs again. The recipe in `PROGRESS.md` §29
for the daily re-sweep — `cola encolar bdns <hoy-400d> <hoy>` then `cola procesar bdns` —
processes only the days never queued before: after the first night it re-sweeps one day, not
400. Late arrivals (a 562-day lag is measured, `ingestion/04-sync.md`) and withdrawals stop
being seen, and the queue exits 0. The docstring's way out, "encolarlo en una cola nueva",
cannot exist: the key is `(fuente, ventana)` and `fuente` is a closed set of two.

**Decision DR-1.** `encolar` gains `rebarrer: bool = False`. With it, every listed window
that is `hecho` goes back to `pendiente` with `intentos = 0`, `ultimo_error = NULL` and
`disponible_en = ahora`, in the same transaction as the insert of the new ones. It returns
`rearmadas` beside `nuevas`, `ya_encoladas` and `reabiertas`. **Nothing else moves:**
`en_curso` is someone's claim, `fallido` already has its backoff, and `dead_letter` is left
for a person (`reabrir`). `rebarrer` and `reabrir` are independent flags.

**Why reset `intentos`.** A re-sweep is a new cycle; the five-attempt budget applies to it
afresh. What the previous cycle cost is in `conteos_dia`/`observaciones_boe`, which a
re-sweep appends to and never rewrites.

**The command.** `cola rebarrer bdns|boe DESDE HASTA`: queues the days of the range not
queued yet and re-arms the done ones; prints `n/total nuevas, m/total rearmadas [dias del rango]` (until the 2026-10-15 code review, `m rearmadas` without its denominator).
It applies pending migrations (it writes) and does not go to the network; `cola procesar`
does, one day at a time, through each source's `barrer` — which re-probes the count and
re-pages only a day whose count moved (`04-sync.md`). The daily recipe becomes
`cola rebarrer bdns <hoy-N> <hoy>` then `cola procesar bdns`.

**Invariant that changes.** `db/cola.py`'s "`hecho` no lo resetea nadie" becomes "`hecho`
sólo vuelve a `pendiente` por `encolar(..., rebarrer=True)`, explícito". The O1 design's C4
(the fifth failure is `dead_letter` and the row stays) is untouched.

## 2. B7 — the person guard's failure path stores the person

**What happens.** `paginas_redactadas._verificar_sin_personas_fisicas` raises
`PersonaFisicaEnL0` with `registro.get('beneficiario')!r` in the message — the masked NIF
**and the name** (`dominio/mascara.py`). `comandos/cola._procesar_uno` writes
`describir(bug)` into `cola_de_trabajo.ultimo_error`, which has no mask guard, and the
traceback prints it. The guard that exists to keep a natural person off disk puts one on
disk when it fires.

**Decision DR-2.** The message names the window, the page and the **position** of the
record in the page, never a value from it. The record stays findable (the page is in memory
when it fires and in the source on a re-fetch); nothing about the person leaves the process.
No CHECK is added to `ultimo_error`: a CHECK that rejected a `*` would make `fallar` itself
fail on a legitimate BOE message carrying a masked organisation NIF (`****6112*`, PROGRESS
§6), and the queue would lose the failure instead of the name. The other edge messages were
read: `BeneficiarioAusente` names a type, `FiltroDeFechaIgnorado` a date, and
`PersonaFisicaEnL1` no value. *(Corrected by the adversarial review: `PersonaFisicaEnL1` carries
the grant's `id` and, at one site, its date, in a traceback only — it is a bug of
`proyeccion`, which writes no failure to any table. `PaginacionIncompleta`'s repeated-page
message carried the `id` of the first record of an **unfiltered** page into
`conteos_dia.error_accion`; the `id` is gone from it, with a test.)*

## 3. B3 — the BDNS quarantine is counted once per observation

**What happens.** A `cuarentena` row's grain includes the L0 observation (`page_size`,
`fetched_at`) and `parser_version`. When a window is re-paged, or re-projected with a new
parser, a still-failing record gets a **new** pending row and the old one stays pending
forever: `proyeccion._cerrar_las_cuarentenas_que_esta_pasada_ha_escrito` (renamed
`…_ha_vuelto_a_juzgar` by this change) skips rows whose
observation is not the current one, and `reprocesar_cuarentena` only counts them
(`sin_observacion_vigente`). Then:

- `v_cobertura` `concesiones / cuarentena` counts rows (`count(*)`, `0031`), so the record
  is counted once per re-page or parser bump, in the numerator and the denominator.
- A record whose earlier version is still current in `concesion` (the projection keeps it,
  `ids_cuarentenados`) and whose newer observation is quarantined is counted in **both**
  terms of the denominator — the case S9e fixed for BOE (`0030`), which excluded BDNS on the
  premise that its quarantine is per record.
- `retencion_de_cuarentena` (the reconciliation's "retained by our quarantine") sums every
  pending row, so it counts a record's euros once per stale row, and also counts euros whose
  earlier version is already in L1; "sin explicar" can go negative.

**Decision DR-3 (the data).** When a window is projected, every pending row of that window
that this pass **superseded** is closed: a row whose page's current observation is not the
one it points to, or whose `parser_version` is not today's. This pass has re-judged the
window's current observation with today's parser, so each record now has exactly one live
judgment: written (its row closes as admitted, as today), quarantined again (a fresh row
under today's grain), or absent from the source. The close is `marcar_sustituida`, in the
same transaction: `resuelta_en = now()` and a note appended to `detalle` saying it was
superseded, not admitted — the way a reopened row already carries a note. Admitted wins: a
row whose coordinate this pass wrote closes as `marcar_resuelta`, whatever its parser. No
schema change to `cuarentena`. `reprocesar_cuarentena` keeps its classification; the rows it
counts in `sin_observacion_vigente` are now closed by its own re-projection. The window's
report line gains `N sustituidas`.

**Decision DR-4 (the view, `0032`).** Each record counts once:
- `concesiones / cuarentena`: numerator, distinct records with an open quarantine row;
  denominator, distinct records with a current `concesion` **or** an open quarantine row. A
  record is `(ventana, 'id:' || id_origen)`, or its L0 coordinate when the id was unreadable.
- `concesiones / cuarentena con concesion vigente` (new, right after): of the records in
  open quarantine, those whose `id_origen` has a current `concesion`. The mirror of BOE's
  `cuarentena con contrato vigente`.

**Decision DR-5 (the reconciliation).** `retencion_de_cuarentena` counts each record once
(the newest open row) and leaves out records whose `id_origen` is current in `concesion`:
their euros are already in L1's total (the earlier version's), and adding the quarantined
observation's euros on top would count the record twice. The difference between the two
amounts stays "sin explicar", which is what it is. *(Narrowed by the adversarial review of 2026-10-15: a record is
left out only when its current version is in the **same cell** of the reconciliation — same
year, and the same NIF or, without one, the same `idPersona`. When the source moved the
beneficiary or the year, the current version's euros sit in another cell and the record's in
none, so it stays retained.)*

## 4. B4 — no figure says whether L1 holds what L0 holds

**What happens.** Every period line reads L0: `ficha`'s "periodo observado", the home page's
"qué hay cargado", `completitud del sumario` and `ventanas del mes barridas`. Projection is
a separate step (`cola procesar` fills L0 only). A day collected and never projected, or
projected from an older observation, is missing from every euro figure while the period line
claims it. It happened: in S9b, 351 of 492 contracts on 12 days were missing from L1 and
coverage read `completo`; only an exit code showed it.

**Decision DR-6 (`0032`, two ledger-wide rows, `ventana IS NULL`).** Ledger-wide so that
`cobertura`, `metricas`, `ficha` and the chat's companion card print them with no code
change.
- `concesiones / ventanas de L0 sin reflejo en L1`: numerator, windows whose current cut's
  surviving records (`sum(registros)` over the latest fetch of each page of the latest
  `page_size`, the cut `descartes de L0` already uses) differ from the window's distinct
  records in L1 (current `concesion` by `id`, plus open quarantine by DR-4's key); 
  denominator, windows with pages in L0. A count check: two errors that cancel would pass it,
  and the population says so.
- `contratos / formalizaciones de L0 sin contrato ni cuarentena`: numerator, announcements
  whose latest observation in `l0_documentos` is a formalización and which have neither a
  current `contrato` nor an open `contrato_cuarentena` row; denominator, formalizaciones in
  L0. Every formalización yields contracts or a quarantine row (`anuncios.parsear` never
  returns empty), so the numerator is 0 exactly when L1 holds every award L0 holds.

The formalización test in SQL is the parser's own: the first `<modalidad …>text<` with the
text trimmed, equal to `anuncios.MODALIDAD_ADJUDICA`. That literal and the pattern are
**bound** to the Python constants by a test (`pruebas.md`'s bindings), so the two cannot drift.

## 5. What `0032` does not do

It re-creates `v_cobertura` (the whole body of `0031`, one row changed, three added) and
nothing else: no table, no column, no write. `0001`–`0031` are frozen and untouched. The
chat prompt and its fingerprint (`3ef39f777eb8`) do not change: the fingerprint covers the
schema text and the examples, not the view's rows, and the chat's companion card reads every
ledger-wide row of the libros it touched. *(Found in the build: one prompt rule,
`pregunta/instrucciones.py`, lists the figures of `v_cobertura` by name, and the three new
ones are not in it. The companion card shows them anyway; a question that needs one by name
is answered without it. Adding them changes the fingerprint, so the model is re-baked and
re-scored: the owner's call, `pendientes.md` C8.)*

## 6. For the owner — read-only measurement on 5433

Not run (blocked). Inside `SET TRANSACTION READ ONLY`, after `0032`'s body is available:
`SELECT * FROM v_cobertura WHERE figura IN ('cuarentena', 'cuarentena con concesion vigente',
'ventanas de L0 sin reflejo en L1', 'formalizaciones de L0 sin contrato ni cuarentena')`.
Expected on today's data, from PROGRESS §38 and §40 (0 quarantined in both ledgers):
`cuarentena` 0 over the current grants; the companion 0/0; and the two reflection rows
should read 0 except where L0 holds windows nobody projected — the three 2026-09
development windows in `l0_paginas` (PROGRESS §38) are candidates.

## 7. Tasks (each test seen red under its mutation, restored byte-identical)

1. **B1**: `encolar(rebarrer=True)` and `cola rebarrer`. Tests: a `hecho` is re-armed with
   `intentos = 0` and is claimable; `en_curso`, `fallido`, `dead_letter` untouched; without
   the flag a `hecho` stays `hecho` (existing test); the CLI line and its usage.
2. **B7**: the message carries page and position and no value. Test: the masked string and
   the name are absent from `str(exc)` and from `cola_de_trabajo.ultimo_error` after
   `_procesar_uno` anotates the bug.
3. **B3**: `marcar_sustituida`; the projection closes superseded rows; the report counts
   them; `retencion_de_cuarentena` once per record and without records current in L1.
   Tests: a re-paged window leaves one open row per failing record; a parser bump the same;
   a written record still closes as admitted; the retention case.
4. **B3 + B4**: `0032`. Tests against a migrated container: each new row's numerator and
   denominator equal an independent query; the duplicate cases of task 3 count once; a
   collected, unprojected BDNS window and BOE formalización each turn their row to 1; the
   binding test for the modalidad literal and pattern.
