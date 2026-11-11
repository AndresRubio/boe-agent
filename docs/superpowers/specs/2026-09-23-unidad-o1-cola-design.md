# Unit O1 — "The work queue" Design, 2026-09-23

The first orchestration unit: decision 21's Postgres work queue
(`ingestion/09-orquestacion.md`), built as one table, one module and one entry point, so
that a backfill or a daily re-sweep is a set of `(fuente, ventana)` items that are claimed,
completed or failed with backoff, and dead-lettered after N attempts and surfaced, never
silently dropped. No Temporal, no DBOS, no cron inside the repository.

Zero live requests were spent on this document. Everything measured is read-only SQL
on 5433 (2026-09-23) or code read by line; the fake BDNS server in
`tests/apoyo/servidor_concesiones.py` and `httpx.MockTransport` are what the tests drive.

Spec lineage: `ingestion/09-orquestacion.md` (decision 21), `ingestion/04-sync.md` (the
count ledger, the trailing re-sweep, request discipline), `AGENTS.md` (append-only,
checksummed migrations, sixteen entry points after this unit).

## 1. What exists, measured

### 1.1 The day is already idempotent, checkpointed and resumable

Decision 21 says durable execution "fell out of the data's requirements". Measured on the
code, three of its four properties already hold without a queue:

- Idempotent: `barrido.barrer` probes `pageSize=1`, compares against L0's own
  `cobertura`, and re-pages only on mismatch (`comandos/barrido.py:233-269`). BOE's
  `observaciones_boe.registrar_observacion` emits zero SQL when the day says the same as
  its last observation (`db/observaciones_boe.py:179-210`).
- Checkpointed: `conteos_dia` gets one row per day per pass (`db/conteos.py:131-150`);
  `observaciones_boe` one row per change. A day with no row is "never attempted"
  (`barrido.py:333-336`, `observaciones_boe.py:327-344`).
- Resumable inside a mega-day: `paginas_redactadas.reanudacion_almacenada` derives the
  resume point from `l0_paginas` (a contiguous prefix from page 0, one `page_size`, one
  `total_elements`), and `bdns.recorrer_dia` verifies it with a control page
  (`db/paginas_redactadas.py:424-491`, `fuentes/bdns.py:418-464`). The spec's
  `ultima_pagina` column is therefore not built: the module's own docstring calls a
  separate column "a second assertion about the same fact" (:453-456), and this design
  agrees (DO1-3).

What does not exist is the fourth property, *independently retryable with a record of
the retries*: a failed day is written to the ledger as `fallo` and the range exits 1
(`barrido.py:400-477`, `:693-694`); the next attempt is a human re-running the range. There
is no backoff, no attempt count, no dead letter, and nothing that says a day is in
progress: a process that dies mid-day leaves committed pages in L0 and no row anywhere
(`ingesta_de_un_dia.py:28-122`, `recogida_boe.py:83-174`).

### 1.2 The populations on 5433 (read-only, 2026-09-23)

| table | rows | windows | range |
|---|---|---|---|
| `conteos_dia` (bdns, concesiones/busqueda) | 43 | 34 | 2025-01-01 → 2026-09-05 |
| `observaciones_boe` | 1 | 1 | 2025-01-15 |

Zero `fallo`, zero `vacia`. The queue starts empty; nothing is migrated into it (DO1-5).

### 1.3 What the spec names and this unit does not build

- `bdns_convocatorias` as a `fuente`: no ingest for it exists in `src/`. The closed set is
  `{'bdns', 'boe'}` (DO1-2); a third value is a new migration.
- Cron: an environment concern. The entry point is what cron calls; nothing in the
  repository schedules.
- Concurrency 2-4: `04-sync.md:178-193` says it is an intention, not a measured safe rate.
  `reclamar` takes `n` so two processes *can* share a queue, and `SKIP LOCKED` is what makes
  that safe; the shipped runner claims one item at a time and never opens a second
  client.

## 2. What O1 builds

### 2.1 Migration `0021_cola_de_trabajo.sql`

```sql
CREATE TABLE cola_de_trabajo (
  fuente          text        NOT NULL,
  ventana         text        NOT NULL,
  estado          text        NOT NULL DEFAULT 'pendiente',
  intentos        integer     NOT NULL DEFAULT 0,
  ultimo_error    text,
  disponible_en   timestamptz NOT NULL DEFAULT now(),
  reclamada_en    timestamptz,
  actualizado_en  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (fuente, ventana),
  CONSTRAINT cola_de_trabajo_fuente_en_el_conjunto_cerrado
    CHECK (fuente IN ('bdns', 'boe')),
  CONSTRAINT cola_de_trabajo_estado_en_el_conjunto_cerrado
    CHECK (estado IN ('pendiente', 'en_curso', 'hecho', 'fallido', 'dead_letter')),
  CONSTRAINT cola_de_trabajo_ventana_es_iso
    CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$'),
  CONSTRAINT cola_de_trabajo_intentos_no_negativos CHECK (intentos >= 0),
  CONSTRAINT cola_de_trabajo_error_no_vacio
    CHECK (ultimo_error IS NULL OR length(ultimo_error) > 0),
  CONSTRAINT cola_de_trabajo_en_curso_lleva_reclamada_en
    CHECK ((estado = 'en_curso') = (reclamada_en IS NOT NULL))
);
CREATE INDEX cola_de_trabajo_reclamable_idx
  ON cola_de_trabajo (fuente, disponible_en)
  WHERE estado IN ('pendiente', 'fallido', 'en_curso');
```

Plus two `v_cobertura` rows (`CREATE OR REPLACE VIEW`, body of `0020` carried verbatim),
one per libro, so the queue's failures are companions, not a separate report:

| libro | figura | numerador / denominador | poblacion |
|---|---|---|---|
| `concesiones` | `dias en dead_letter` | `dead_letter` / all rows with `fuente = 'bdns'` | `dias encolados de BDNS` |
| `contratos` | `dias en dead_letter` | the same for `boe` | `dias encolados del BOE` |

Spec deviations, each a decision below: the table is `cola_de_trabajo` not `work_item`,
the column is `ventana` not `dia` (every ledger in the house keys days as ISO `text`
called `ventana`), `ultima_pagina` is absent, and `reclamada_en` is added because the lease
(§2.3) needs the claim time and `actualizado_en` moves on every write.

### 2.2 `db/cola.py` — the seam

The three functions decision 21 names, plus the two the reporter needs:

| function | does | transaction |
|---|---|---|
| `encolar(conn, *, fuente, ventanas) -> dict` | `INSERT … ON CONFLICT DO NOTHING`; returns `{nuevas, ya_encoladas}` | caller's |
| `reclamar(conn, *, fuente, n=1, ahora=None) -> list[Trabajo]` | `SELECT … FOR UPDATE SKIP LOCKED` over rows that are `pendiente`/`fallido` with `disponible_en <= ahora`, or `en_curso` with `reclamada_en < ahora - ARRENDAMIENTO` (§2.3); sets `en_curso`, `reclamada_en = ahora`; commits | own commit (the claim must be visible to a second process before the day's work starts) |
| `completar(conn, trabajo) -> None` | `hecho`, clears `reclamada_en` and `ultimo_error`; commits | own commit |
| `fallar(conn, trabajo, *, error, ahora=None) -> str` | `intentos += 1`; if `intentos >= MAXIMO_INTENTOS` → `dead_letter`, else `fallido` with `disponible_en = ahora + ESPERA_BASE * 2 ** (intentos - 1)`; stores `error`; commits; returns the new estado | own commit |
| `reparto(conn, *, fuente, ventanas) -> dict[str, int]` | counts per estado over the given windows, plus `sin_encolar` for windows with no row, so the five groups sum to `len(ventanas)` | read-only |

`Trabajo` is a frozen dataclass `(fuente, ventana, intentos)`. Constants, all reversible:
`MAXIMO_INTENTOS = 5`, `ESPERA_BASE = timedelta(minutes=5)` (so 5 min · 10 · 20 · 40; the
fifth failure dead-letters), `ARRENDAMIENTO = timedelta(hours=3)`, four times the measured
mega-day (`04-sync.md:109-113`, ~41 min), so a live 2025-11-03 is never stolen mid-run.

Every function refuses `autocommit=True` (as `barrer` and `aplicar` do) and refuses an
estado transition it does not own: `completar` on a row that is not `en_curso` raises
`TransicionInvalida`, as does `fallar`. A `dead_letter` row is never touched again except by
`encolar(..., reabrir=True)`, which resets it to `pendiente` with `intentos = 0`; it is the only
way out, and explicit.

### 2.3 The lease

The claim commits, so a process that dies mid-day leaves `en_curso` behind. Without a lease
that row is stuck forever; with a short one a legitimate mega-day gets claimed twice and two
processes page the same day (harmless to L0, which upserts by content hash, but a waste of
2×220 requests against a public service). `ARRENDAMIENTO` is three hours: a stale `en_curso`
is reclaimable after it. The reclaim does not bump `intentos`: it is silent about why
the previous holder vanished, and only an observed failure counts as an attempt (DO1-9).
`reparto` reports stale rows as `en_curso` until they are reclaimed; nothing expires them in
the background.

### 2.4 `comandos/cola.py` — the sixteenth entry point

Three sub-commands, no argparse (house style, `barrido.py:647-655`):

```
cola encolar  bdns|boe  DESDE  HASTA          # applies migrations, writes the rows
cola procesar bdns|boe  [--maximo N]          # applies migrations, claims one at a time
cola estado   bdns|boe  DESDE  HASTA          # read-only: exigir_tablas, exits 2 if 0021 is missing
```

> *2026-10-15, the review fixes (`PROGRESS.md` §52, B1): a fifth sub-command, `cola rebarrer
> bdns|boe DESDE HASTA` (applies migrations, no request), re-arms a range's `hecho` days as
> `pendiente` with `intentos = 0` so `procesar` sweeps them again (into L0; `proyeccion` then
> carries them into L1); `encolar(...,
> rebarrer=True)` underneath. Without it a `hecho` day was never claimed again, and the daily
> re-sweep this design names could not run. `reabrir` was the fourth, added by O1 itself.*

`procesar` loop: `reclamar(n=1)`, then run the day through the existing public sweep for one
window (`barrido.barrer(conn, cliente, desde=v, hasta=v)` or
`barrido_boe.barrer(conn, cliente, desde=v, hasta=v)`), then, if the resumen's `_motivos_de_salida`
would be empty, `completar`, else `fallar` with the joined motivos; a `_BUGS_QUE_NO_SE_ANOTAN`
exception propagates after `fallar` (a bug is not a retryable day; the item goes to
`fallido` with the bug's text and the process exits 1, as today). Stops when `reclamar`
returns nothing or after `--maximo` items. Prints one line per item
(`bdns 2025-01-03: hecho (intentos 1)` / `… fallido, disponible 2026-09-23T12:05Z` /
`… dead_letter`) and a final line with the pairs from `reparto` over the processed windows.
Exit code: 1 if any processed item ended `fallido` or `dead_letter`, 0 otherwise; an empty
queue is exit 0 with `nada que procesar`.

The sweep functions already apply the per-day request discipline (`Cliente` pause 1.0 s,
retries) and already write the ledgers; `procesar` adds nothing to the day and never talks to
`fuentes/` directly. That is the seam: everything below `barrer` knows nothing about the
queue, and the queue knows nothing about pages.

`estado` prints the six groups over the range as pairs
(`hecho: 31/31 [dias del rango]`, `dead_letter: 0/31`, `sin_encolar: 0/31`, …) and then the
two `v_cobertura` companions verbatim.

## 3. Derived and recomputable

The queue holds no fact about the source. Every row can be dropped and re-created from a
range and the ledgers say what the day's state is; `encolar` never resets a `hecho` *(since
2026-10-15 only `encolar(..., rebarrer=True)` does, explicitly)*. It is
therefore not versioned and not append-only (the one table in the house that
`UPDATE`s in place), and `AGENTS.md`'s append-only rule gets a dated exception naming this
table and why: the row is a lock and a counter, not a record of what the source published.

## 4. The guards, and what each refuses

| guard | refuses |
|---|---|
| PK `(fuente, ventana)` | the same day queued twice |
| `fuente` CHECK | `bdns_convocatorias`, which has no ingest |
| `estado` CHECK | any sixth state |
| `en_curso ⇔ reclamada_en` CHECK | a claim with no time, a time with no claim |
| `TransicionInvalida` | `completar`/`fallar` on a row nobody claimed |
| `SKIP LOCKED` | two processes taking the same item |
| `disponible_en` filter | retrying before the backoff has elapsed |
| `ARRENDAMIENTO` | stealing a live mega-day; leaving a dead one forever |
| `MAXIMO_INTENTOS` | an infinite retry loop |
| text test on `0021` | any `DELETE`/`TRUNCATE`, and any change to `v_cobertura`'s earlier rows |

## 5. Done when — falsifiable, each with its mutation

| # | Criterion | Mutation that must turn it red |
|---|---|---|
| O1-C1 | Two connections claiming from the same queue get disjoint items, and the second does not block while the first's claim transaction is open. | Remove `SKIP LOCKED` → the second `reclamar` blocks (test uses `statement_timeout`), red. |
| O1-C2 | After `fallar`, the item is not claimable until `disponible_en`, and `disponible_en - ahora == ESPERA_BASE * 2**(intentos-1)` exactly. | Drop the `disponible_en <= ahora` predicate → claimable at once, red. |
| O1-C3 | The `MAXIMO_INTENTOS`-th failure yields `dead_letter`; the row still exists; `v_cobertura` publishes `dias en dead_letter` as `1/N`. | `DELETE` instead of `dead_letter` → row count and the companion both red. |
| O1-C4 | `encolar` of a window already `hecho` returns `ya_encoladas = 1` and leaves the row `hecho`; `reabrir=True` is the only reset. | `ON CONFLICT DO UPDATE SET estado = 'pendiente'` → red. |
| O1-C5 | `procesar bdns` over the fake server: a day that sweeps clean ends `hecho` and `conteos_dia` has its row (from `barrer`, not from the queue); a day whose probe fails (transport error) ends `fallido` with the motivo text. | Swap the `completar`/`fallar` branches → red. |
| O1-C6 | An `en_curso` item with `reclamada_en` older than `ARRENDAMIENTO` is reclaimed with `intentos` unchanged; one younger is not. | Drop the `en_curso` branch → the stale row is never returned, red. |
| O1-C7 | `AGENTS.md` says **Sixteen entry points** and the guard sees `cola`; `NUMEROS` gains `"sixteen"`. | Edit AGENTS.md before adding the file → guard red. |
| O1-C8 | `0001`–`0020` byte-identical; `0021` is the only new migration and contains no `DELETE`, `UPDATE` or `TRUNCATE`. | Any edit to a frozen file → `MigracionAlterada` on 5433; a `DELETE` in `0021` → text test red. |
| O1-C9 | `cola estado` on a schema without `0021` exits 2 and names the table; it never applies a migration. | Call `aplicar` in `estado` → the `to_regclass` check after the run is red. |
| O1-C10 | `procesar` exits 1 when any processed item ends `fallido`/`dead_letter`, 0 when all `hecho`, 0 with `nada que procesar` on an empty queue. | Return 0 unconditionally → red. |

## 6. Decisions

### Irreversible — take these before `0021` is first applied

- **DO1-1 Name and grain: `cola_de_trabajo (fuente, ventana)`**, `ventana` ISO text like
  every ledger; not `work_item (fuente, dia date)`.
- **DO1-2 `fuente ∈ {bdns, boe}`**, closed by CHECK; `bdns_convocatorias` waits for an ingest.
- **DO1-3 No `ultima_pagina`.** Resumption is derived from L0 (`reanudacion_almacenada`);
  a column would be a second assertion about the same fact.
- **DO1-4 Five states**, `pendiente | en_curso | hecho | fallido | dead_letter`, the spec's
  set; `en_curso` carries `reclamada_en`.
- **DO1-5 The queue starts empty**: nothing is back-filled from `conteos_dia`; a queued day
  is a day someone asked for.
- **DO1-6 The dead-letter count is a `v_cobertura` companion**, one row per libro, not a
  figure of the reporter's own.

### Reversible

- **DO1-7** `MAXIMO_INTENTOS = 5`, `ESPERA_BASE = 5 min`, `ARRENDAMIENTO = 3 h`: constants
  in `db/cola.py`, each with the measurement it leans on.
- **DO1-8** The runner claims one item at a time and opens one `Cliente`; `reclamar(n)`
  exists for a second process, not for threads.
- **DO1-9** A reclaimed stale lease does not count as an attempt.
- **DO1-10** `procesar` runs the day through `barrer(desde=v, hasta=v)`; if a single-day
  entry point in `barrido`/`barrido_boe` is later carved out, the runner switches to it.

## 7. What this design cannot prove

- That `ARRENDAMIENTO` is long enough for a mega-day under a slower network; it is 4× the
  one measurement there is.
- That two processes sharing a queue stay under whatever rate BDNS tolerates:
  `04-sync.md` says the safe rate is unmeasured, which is why the shipped runner is one
  process.
- Anything about a live day: every test drives the fake server; the first real `procesar`
  is the owner's.

## 8. Provenance

Measurement report by the exploration subagent, 2026-09-23 (read-only); code lines cited
inline. `09-orquestacion.md` amended in place with two dated notes (resumption without
`ultima_pagina`; the partial day *is* on disk in L0).

> *Notes after the build, 2026-09-23. (a) `encolar` returns `{nuevas, ya_encoladas,
> reabiertas}`, three counts, not two, so a caller can see whether `reabrir` did anything;
> `reabrir=True` reopens `dead_letter` rows only. (b) The review added a fourth sub-command,
> `cola reabrir bdns|boe DESDE HASTA`, so that the person who decides to reopen a dead letter
> does not need a Python prompt; §2.4's "three sub-commands" is therefore four. (c) A
> `_BUGS_QUE_NO_SE_ANOTAN` exception is `fallar`ed (so it is retried after its backoff) and
> re-raised; any other exception leaves the row `en_curso` until the lease expires. (d)
> `ultimo_error` holds the sweep's motivo text; the transport error stays in the ledgers.
> (e) The feature file lives in `tests/bdd/features/unidades/`, where the house keeps them.*

> *Note, 2026-11-11, unit T1a (`2026-11-11-unidad-t1-endurecimiento-design.md` §2.3, DT1-3):
> notes (c) and (d) and the exit codes of §2.4 no longer hold. A hard stop (`ParadaDura`, eleven
> classes, `PersonaFisicaEnL0` and `ContenidoAlterado` among them) gives the day back to
> `pendiente` with `devolver`, without an attempt, and re-raises. A stopped client (a block page
> or the request cap) gives its day back too and ends the run for that source. Any other
> exception is `fallar`ed with `describir(exc)` and the run claims the next day, so
> `SumarioIlegible` is a failed attempt under the queue. `ultimo_error` starts with the cause the
> ledger recorded (`ConnectError: …`), then the motivos. `procesar` exits 1 unless every closed
> day is `hecho`, none went back, the client did not stop and, when the loop ran out of
> claimable days (a pass that ends on `--maximo` does not look), the queue holds nothing it
> could not claim; it prints
> `nada reclamable: …` and one line per such day, and `nada que procesar` only when the run
> processed nothing, the client did not stop and the source has no row outside `hecho` in the
> window.*
