# Unit B6 with RV-3: the day that shrinks and the grant seen under two days, design, 2026-11-14

B6 is a BDNS day that loses grants after it was loaded: the code refuses the smaller day, the
day never closes again, and the grants BDNS withdrew stay current in L1. RV-3 is a grant whose
`fechaConcesion` moved from one day to another: every hand projection of the old day writes a
new `corregida` version from unchanged L0. Both ask the same storage question, which L0
observation speaks for what L1 holds, so they share a unit (design T1 §2.10, DT1-13). R-2, the
coverage figure that sums a cut `_recorte_vigente` refuses, comes with them because the fix
for B6 changes what the cut is.

The owner ordered the work T1, T2, T3, then this unit (`pendientes.md` §5). T3 waits on two
owner steps (O-11, O-12) and nothing here depends on it. The owner asked for this design's
open questions to be answered by the most logical choice so the loop does not wait; §9 lists
each answer as a proposal accepted by default, with its alternative.

Zero live requests were spent. Everything measured is code read by line at `11e951f` and
read-only SQL on 5433 on 2026-11-14 (§10). Where a fact needs a live request the text says
"unmeasured" and names the request that would measure it.

Spec lineage: `ingestion/04-sync.md` (*The 2025-only seed is not settled*, the 2026-09-23 note
on two shrinking days), `ingestion/07-layers.md`, `storage/05-versionado.md`, `AGENTS.md`
(append-only, tombstones, the rules after the six ways BDNS fails), T1's design §1.7 and
§2.10, T2's design §2.3 and §2.6, `pendientes.md` rows B6, R-2 and RV-3.

## 1. What exists, measured

### 1.1 Three ways a shrinking day gets stuck, and one that does not

A BDNS day is stored in L0 as pages (`l0_paginas`, one row per observed page) and projected
to L1 (`concesion`) window by window. A day can shrink in four shapes. The code handles one.

1. It loses a few records and keeps its pages. The sweep's probe sees a smaller
   `totalElements`, `_resolver_dia` re-pages the day (`comandos/barrido.py:234-270`), every
   page gets a new observation because the declared total moved
   (`db/paginas_redactadas.py:340-344`), the cut reconciles, and the projection writes one
   tombstone per missing record. This happened on 2026-09-23 to three January 2025 days, each
   one record smaller (2025-01-22 2,499→2,498, 2025-01-28 211,800→211,799, 2025-01-31
   5,863→5,862, read from `conteos_dia`). It wrote the one retired grant L1 holds today
   (`130547713`, 2025-01-22, €3,745) and the gap in `89121518`'s history (§1.3).
2. It loses a whole page. A day of `T` records at `pageSize = 10000` has `⌈T/10000⌉`
   pages. If it shrinks to fewer pages, the walk stops at the new last page and nobody asks
   for the old last one again. Its last observation stays in L0 declaring the old total, so
   `_recorte_vigente` sees two totals among the current pages and raises
   `CoberturaIrreconciliable` (`db/paginas_redactadas.py:703-712`). The sweep re-pages once,
   still cannot declare coverage and records `fallo` (`barrido.py:257-269`); the queue fails
   the day five times and parks it in `dead_letter`; the projection cannot read the window
   (`leer_ventana`, `:835`), so the pipeline lists it in `sin_proyectar` every run. Two tests
   pin this as a known limit "not fixed on purpose"
   (`tests/db/test_paginas_redactadas.py::test_un_dia_que_encoge_perdiendo_una_pagina_sigue_sin_cuadrar`,
   `tests/comandos/test_barrido.py::test_un_dia_multipagina_que_pierde_una_pagina_no_cuadra_pero_no_se_da_por_bueno`),
   and both say they must turn into the version that reconciles once someone fixes it.
   On 5433, 319 of 673 BDNS windows have more than one page (largest 220), so a day only has
   to lose more than its last page's records.
3. It loses more than a fifth of what L1 holds for it. L0 reconciles at the new total, and
   the projection's tombstone pass meets `VentanaMenguada`
   (`db/concesiones_versionadas.py:677-731`): surviving versions below `UMBRAL_MERMA = 0.8`
   of the current ones (from five versions up, `MINIMO_PARA_JUZGAR_MERMA`). Nothing is written,
   and the next projection of the same L0 raises the same error. Its docstring asks a person
   to "check against the source and apply it as a deliberate change"
   (`:357-359`), and no command does that. If the remaining batch is empty (every record left
   is a natural person, or every organisation was withdrawn), the guard is `LoteVacio`
   instead (`:865-890`), with the same outcome.
4. It drops to zero. The probe answers `totalElements: 0`, `_sondear` raises
   `VentanaVacia` (`barrido.py:116-139`), and because L0 holds the day it is a `fallo`, not
   `vacia` (`:190-201`). L0 cannot represent an empty day (`l0_paginas` requires
   `registros + registros_descartados > 0`), so the projection keeps reading the old cut and L1
   keeps every grant. The queue parks it in `dead_letter`; `reabrir_temporales` never reopens
   it, because `VentanaVacia` is not in `CAUSAS_TEMPORALES` (`comandos/cola.py:302`).

The pipeline re-sweeps every BDNS day: the last 120 days daily *(180 since 2026-12-21, PROGRESS.md §126, O-2.)* (`tuberia.py:136`,
`DIAS_DEL_REBARRIDO`) and the rest weekly (`_rango_profundo`, `:495`). So once the pipeline
runs, any shrink in shapes 2 to 4 is found within a week and stays stuck from then on.

### 1.2 How many days are stuck today

None. Measured on 5433, 2026-11-14:

| read | value |
|---|---|
| `cola_de_trabajo` | 678 `hecho` per source, 0 `fallido`, 0 `dead_letter` |
| `conteos_dia` | 721 rows: 672 `ingerida`, 34 `sin_cambios`, 10 `repaginada`, 5 `vacia`, 0 `fallo` |
| BDNS windows whose current cut does not reconcile | 0 of 673 |
| shrinks ever seen in the ledger | 3, each of one record (§1.1, shape 1) |
| `v_cobertura` `dias en dead_letter` (concesiones) | 0/678 |
| runs table | absent: `0042` is not applied on 5433, so the pipeline has not run there |

So no grant is held by a stuck day. B6 is a failure that has not happened yet on this data,
and the 2025 measurements say it will: the year lost 3,956 records net over one or two days
in September 2026 (`hechos-medidos.md`, *A closed year is not a settled year*).

### 1.3 Grants seen under two days (RV-3)

- L1 holds 1,484,128 versions of 1,484,063 ids; 1,484,062 are current.
- 32 ids have versions under two `fecha_concesion` values. In every one the move is
  forward in time (a 2025 day to an autumn 2026 day), and L1's current version is the later
  day.
- In L0, 31 ids sit in the current cuts of two windows (1,484,801 records, 1,484,770
  distinct ids). For each, the copy under the later date was fetched later, and it is the one
  L1 holds. The 32nd, `89121518`, left its old day when 2025-01-31 was re-swept on 2026-09-23:
  it was tombstoned there and came back as `nueva` under 2026-09-08 on 2026-10-27.
- The 31 stale copies sit in 27 windows, and those 27 are exactly the
  `ventanas de L0 sin reflejo en L1` of `v_cobertura` (27/673): each window's L0 count
  exceeds L1's by its stale copies (31 in all).

Why the stale copy is a problem: `_vigentes_por_id` finds the current version by `id` alone
(`concesiones_versionadas.py:893-912`), so projecting the old day A compares A's copy with the
version under B, sees another `content_hash` and writes `corregida`, moving the grant back to
A. Projecting B moves it forward again. Each hand projection of a range that holds both days
writes two false versions per moved grant. The pipeline avoids it only because it projects the
days whose L0 moved (T1 §2.10), and a stale day's L0 does not move.

Why a weekly re-sweep would clear the stale copies: re-sweeping A counts one record fewer,
re-pages A and stores pages without the moved grant. The pipeline's deep pass does this, so
the 27 windows clear by themselves once the pipeline runs, as long as their counts did not
move back by coincidence (the sweep guarantees the number of records, not their content).

### 1.4 What the coverage figure sums (R-2)

`v_cobertura` reads L0's current cut three times (`migraciones/0040_cobertura_barata.sql`,
`descartes de L0` at `:204-220` and `:222-238`, `ventanas de L0 sin reflejo en L1` at
`:241-283`), each a `DISTINCT ON` copy of `_recorte_vigente`'s first two steps without its
third: it never checks that the pages agree on one total and sum to it. A shape-2 day adds its
stale page's records to both figures, and an unreconciled window can read as reflected or not
by coincidence. No test covers it.

## 2. What the unit builds

### 2.1 The cut ends where the newest observation says the day ends [B6 shape 2]

`_recorte_vigente` reads the newest observation of the window for its `page_size` today. It
also reads that observation's `total_elements`, and drops every page whose first record would
lie at or beyond that total: `pagina * page_size >= total_elements`. The remaining pages go
through the same two checks as now (one total, and the sum equals it).

A stale page beyond the end is outside the cut by arithmetic. Nothing in L0 is marked,
expired or deleted, so the observation stays as history. A walk that was interrupted still
fails the check: its newest page declares the new total while older pages inside the new
range declare the old one. A page beyond its own declared end cannot be the newest
observation of a consistent source (a page holds records `[pagina·page_size, …)`), and if it
were, the cut would not reconcile. *(Task 1's review added a guard of its own for it: the newest
observation must satisfy `pagina * page_size < total_elements`, or the cut is refused, since an
older page declaring the same total could otherwise make the cut reconcile by coincidence.)*

`cobertura`, `leer_ventana` and `completitud_del_rango` read the cut through
`_recorte_vigente`, so all three follow. `reanudacion_almacenada` reads all pages of a
`page_size` and requires one total; with a stale page beyond the end it returns `None`, which
means "walk the day from page 0". That costs requests only for a shrunk day that is also
interrupted, and it is safe, so it stays.

*(Added 2026-11-14 after the gate review, N-2.)* The cut also refuses a page that is older than
the window's last total change. A day of six records at `page_size` 3 shrinks to three: its walk
rewrites page 0 at total 3, and page 1 now lies beyond the end. If the day regrows to six and
the walk stops after page 0, the cut is page 0 (new, total 6) plus page 1 (the pre-shrink
observation, also total 6). They agree on one total and sum to it, so the cut reconciles with
records from before the shrink, and the next probe matches and never fetches page 1 again.
A walk that changes the total rewrites every page it reaches, so a page of the cut observed
before the newest observation of the window that declares a different total (any `page_size`,
the same fuente, endpoint and window) was not reached by the walk that set the current total.
`_recorte_vigente` raises `CoberturaIrreconciliable` for it, naming the page and the instant of
the last total change, and the next sweep re-pages the day. For that to hold, `guardar_pagina`
no longer reports `sin_cambios` for a page whose last observation is older than a different-total
observation of its window: it writes an observation (`redeclarada`), since an identical page
that comes back after the total moved is exactly the page the rule would otherwise refuse for
good. Both read the same definition (`_ULTIMO_CAMBIO_DE_TOTAL`), and `recorte_l0` in `0043`
repeats it: `cuadra` is false when a kept page's `fetched_at` is older than the newest
`fetched_at` among the window's observations whose total differs from the newest observation's.
`reanudacion_almacenada` is unchanged: its control page is fetched again and so is re-observed,
and the pages before it are written in order. `total_anterior` (§2.2) is unaffected.

Two readers are added to `db/paginas_redactadas.py`, both built on `_recorte_vigente`:

- `declaracion_vigente(conn, *, ventana) -> Declaracion | None`: the cut's declared
  `total_elements`, `observada_en` (the newest `fetched_at` among its pages) and
  `total_anterior`, the total declared by the newest observation of the window older than the
  cut's oldest page (`None` if there is none), the anchor's fallback of §2.2. `None` when the
  window has no observation;
  `CoberturaIrreconciliable` when the cut does not reconcile.
- `observaciones_de(conn, *, ventana, ids) -> dict[int, datetime] | None`: for each of `ids`
  present in the window's reconciled cut, the `fetched_at` of the page that holds it. `None`
  when the window has no observation or its cut does not reconcile: L0 cannot say, for that day,
  which copy is newer (§2.4).

### 2.2 A shrink seen twice is applied, within what the source dropped since the last projection [B6 shapes 2 and 3]

*(Rewritten 2026-11-14 after the lead's review of `d6ffce3`. Three rounds had patched a rule
anchored on L0's history: the immediately previous total, then the biggest total ever declared.
Each patch left a hole. A flicker row blocked confirmation for good, a shrink that partly
recovered was never confirmed, and a bound sized by a shrink applied long ago kept both guards
off. The rule below anchors on what the last successful projection of the window read, and
confirms from complete observations only. The superseded rule and its holes are in
`PROGRESS.md` §103.)*

The two guards stay. They give way, within a bound, only when the shrink is confirmed.

The anchor. Every projection of a BDNS window that commits records the cut it read in a new
append-only table, `recorte_proyectado` (migration `0044`): the cut's declared total and the
`fetched_at` of its newest page. It writes one row per change, so a projection of the same cut
writes nothing. The anchor of a window is its newest row there, the total L1 was last made to
reflect. A window projected before this unit has no row yet, and a full projection right after
the migrations anchors every window (run on 5433 on 2026-11-18, `PROGRESS.md` §116).
Skipping it costs safety as well as liveness: an unprojected walk at a bigger total can make the fallback wider than what
L1 reflects, so a second fault could bury within it (the gate review's N-1). Until its first projection under
this unit commits, its anchor is `Declaracion.total_anterior`, the total of the newest L0
observation older than the cut (the rule that held up to `defc1e4`, right for a one-step shrink).
DB6-11 says why the anchor is stored rather than derived.

The rule, in `comandos/proyeccion.py` as pure functions over values the conductor reads:

- the window's cut reconciles, with declared total `T` and newest page `t`
  (`declaracion_vigente`);
- the anchor `A` is known and `A > T`: the source declares fewer records than L1 was made to
  reflect;
- the newest ledger row that carries a total, whatever its `accion`, declares `T`: a later
  probe that saw another total, even one whose walk failed, is the source's last word, and the
  shrink waits until a newer observation settles it *(added 2026-11-14 after the gate review,
  SF-1; the manual acceptance already refused this)*;
- some ledger row of the window observed at `t + ESPERA_PARA_CONFIRMAR` (12 h) or later is a
  complete observation declaring `T`. Complete means its `accion` is `sin_cambios`,
  `repaginada` or `ingerida`: the probe's total matched a reconciled cut, or a walk reconciled
  it. A `fallo` row, whose walk wrote nothing or did not finish, neither confirms nor blocks,
  and a row without a total never counts.

When the rule holds, the bound `lapidas_consentidas` is `A - T`; otherwise it is 0. The sequences
the review named:

- 10, then 3, then 5 before confirming gives 5;
- 100, then 10, then 8 gives 92;
- 300, then 100 (applied), then 200 (applied), then 190 gives 10;
- once a shrink is applied, the anchor becomes `T`, so the bound is 0 until the source drops again.

A flicker that a failed walk recorded does not stop a later confirmation.

`guardar_concesiones` takes the bound as `lapidas_consentidas: int`, not negative. A tombstone
pass whose tombstones are at most the bound is written whole; above it, `VentanaMenguada` falls
back to the threshold as before. An empty batch over a window L1 holds goes to the tombstone
pass only when the window's current versions are at most the bound; above it, `LoteVacio`
refuses. It is all or nothing. The bound exists because the source declared `A - T` fewer
records (natural persons included) than the cut L1 reflects, so more organisation tombstones
than that cannot come from the declared shrink. A shrink mixed with additions is above the
bound and waits for a person's acceptance (§2.3). Tombstones below the threshold are written at
the first sighting, as before (shape 1).

Under the pipeline, the run that re-sweeps the day projects it and raises `VentanaMenguada`, so
the day is listed in `sin_proyectar`. A day within 120 days *(180 since 2026-12-21, PROGRESS.md §126, O-2.)* is probed again by the next daily
run, about 24 h after the walk, and projects then. An older day is probed again by the weekly
deep re-sweep, so it waits up to a week and fails `VentanaMenguada` on each daily run meanwhile.
Every tombstone counts in `lapidas`, which the pipeline's gate subtracts as rows closed on
purpose (`proyeccion_de_corrida.menguadas`).

What tells a shrink apart from the failures `AGENTS.md` lists:

- a block page and an outage never reach L0 or the ledger as a total (the client rejects them
  first);
- a truncated walk leaves a cut that does not reconcile, or raises `PaginacionIncompleta`
  before writing the page where the total changed, and its ledger row is a `fallo`.

What remains is a source that declared a smaller total and served pages that sum to it. One
sighting of that could still be a bad moment of the source; a second complete observation twelve
hours later is the evidence this unit asks for. The second sighting is a count, not the content,
so only the bound ties the tombstones to it.

### 2.3 A person accepts what the rule cannot [B6 shape 4, and a shrink mixed with additions]

*(Rewritten 2026-11-14 after the lead's review: "waits for a person" led nowhere, since no
command let a person act.)*

Two cases stay refused by design, and neither is applied automatically:

- a shrink above its bound: records withdrawn while others were added, or a drop a person has
  checked before the rule could confirm it;
- a day the source declares empty (`totalElements: 0`). L0 cannot store it, and it is the shape
  of a known BDNS failure (`VentanaVacia`).

The pipeline never waits on a person: the day stays in `sin_proyectar` or `dead_letter`, and the
report names it every run.

A person who has checked the source runs, for one BDNS day:

    python -m boe_agent.comandos.proyeccion --aceptar-merma AAAA-MM-DD TOTAL "motivo"

The command is `[writes]`. `TOTAL` is the total the person saw in the source: the cut's total
for a shrink, or 0 for an empty day. The command writes one row in a new append-only table,
`merma_aceptada` (migration `0044`: the day, the total, the instant and the reason), and projects
that day in the same transaction. An acceptance applies while it is newer than the window's
newest L0 page:

- if its total equals the cut's total, the bound for that projection is every current version
  of the window: the person accepted the whole shrink. It is used once: that projection records
  the cut as the anchor in the same transaction, and from then on the automatic rule governs,
  so a later burial from our side on the same L0 still meets `VentanaMenguada`. The command
  refuses a cut L1 already reflects (the anchor equals it): there is nothing to accept;
- if its total is 0, the window projects as empty whatever L0 still holds. Every current version
  gets its tombstone, and pending quarantine rows close as substituted. A 0 is accepted only when
  the newest ledger row after the window's newest L0 page says the source answered 0 (`vacia`,
  or a `fallo` whose cause is `VentanaVacia`), and it expires once a complete ledger observation
  with records is newer than the acceptance: the source is back, and the day reprojects from L0
  (its grants return as `nuevas`, a true record that the source took them away and gave them
  back). If the source came back with the same total, the sweep writes no page, so the
  pipeline picks such a day on its own (`mermas.ventanas_con_cero_caducado`, through
  `FuenteDeCorrida.ventanas_por_reproyectar`) *(added 2026-11-14 after the gate review, SF-2)*;
- otherwise it does not apply, and the command refuses before writing anything. It also refuses
  a total that the newest ledger row with a total after the cut contradicts.

Once L0 moves (a later walk writes newer pages), the acceptance no longer applies and the cut
speaks again.

For the empty day, the sweep stops calling the zero a contradiction. When the probe answers 0
and an acceptance of 0 is newer than the window's newest L0 page, the ledger records `vacia` and
the queue closes the day `hecho`. So after the acceptance, `cola reabrir bdns AAAA-MM-DD
AAAA-MM-DD` clears its dead letter. An accepted empty day reads as without reflection in
`v_cobertura`, because L0 still holds the old cut. That is true, and it says where to look.

### 2.4 The newer observation speaks for a grant seen under two days [RV-3]

When the batch of window A holds an `id` whose current version is dated another day B, the
projection asks which copy is newer:

- `_vigentes_por_id` also returns the current version's `fecha_concesion`;
- for those ids, `guardar_concesiones` asks `paginas_redactadas.observaciones_de` for B's
  cut, one call per distinct B;
- if B's cut holds the id and its page was fetched at the same instant as A's copy or later,
  A's copy is stale: the id counts as `desplazada` and nothing is written for it;
- if B's cut cannot be read (no observation, or it does not reconcile), L0 cannot say which
  copy is newer, so the window waits. `guardar_concesiones` raises `DiaAjenoIlegible` before
  writing anything, the window is a failed one with that reason, and the pipeline keeps it in
  `sin_proyectar` until B reads again. L1 stays as it is. *(Changed twice on 2026-11-14. It
  first let A's copy win, and the lead's review showed a stale copy moving a grant back from
  unchanged L0. Counting the id as `desplazada` and committing A then lost a grant in the
  adversarial review: B's later tombstone closed it while the window that held its newer copy
  had already left `sin_proyectar`.)*
- otherwise A's copy is the newer word of the source, and the id goes through `_planificar`
  as today (a `corregida` that moves it to A).

The instant of each record of A comes from the conductor, which has it in `RegistroL0`:
`guardar_concesiones` takes, per id, the L0 provenance of the record (its `source_url` and its
`fetched_at`) in one mapping, `procedencia_por_id`, checked by one guard.

Why this converges: the observations of an id form a total order by `fetched_at`, every
projection compares A's copy only with the current version's window, and a stale copy is never
written. Whatever order the windows are projected in, the current version ends at the newest
reconciled copy, and projecting any window again writes nothing for that id. This holds while
both copies stay in L0's cuts. If B later withdraws the grant and B's tombstone closes it while
A still holds its stale copy (A not re-swept, or its count unchanged by coincidence), a hand
projection of A finds no current version and writes the stale copy as `nueva`. The pipeline does
not project A unless A's L0 moves; DB6-7 covers the neighbouring case.

A `desplazada` id stays in `vistos`, so A's tombstone pass does not see it as missing, and its
current version is dated B, so the pass does not touch it either. The reconciliation of
`ResultadoVentana` becomes
`leidos == nuevas + sin_cambios + corregidas + reparseadas + desplazadas + cuarentenados`.

The pending quarantine row of a `desplazada` copy is closed as substituted, not admitted, by
the coordinates of the copies the store returned in `ids_desplazados`: an explicit case of the
conductor's closing pass, ahead of the "other observation or other parser" case, since a row
written by today's parser on the current observation (a taxonomy loaded later, then the old day
reprojected) would otherwise stay open.

What stays as it is: when A is re-swept first (the id is gone from A's cut) and projected
before B, A's tombstone pass closes the old version and B's projection writes it as `nueva`
(lapida then nueva, the history of `89121518`). It records what each window said in turn,
and the pipeline projects touched days in date order, so this is the usual path for a grant
moved forward. §4, DB6-7 says why it is not avoided.

### 2.5 The coverage figure reads the same cut [R-2]

Migration `0043` re-creates `v_cobertura` from `0040`'s body with one change: a materialized
CTE `recorte_l0` holds, per BDNS window, the pages of the cut by §2.1's rule, each window's
declared total, and whether the cut reconciles (one total among its pages, and the sum of
`registros + registros_descartados` equals it). The three branches that read L0 read it:

- `descartes de L0`, global and per window: sums over the cut's pages, so a stale page beyond
  the end no longer counts.
- `ventanas de L0 sin reflejo en L1`: a window whose cut does not reconcile counts in the
  numerator, since L0 cannot declare its count; the rest compare as today.

Every other branch is copied as it stands. `0043` writes no data and adds no relation.

### 2.6 What reports and events say

- `ResultadoVentana` gains `desplazadas`; `proyectar`'s `resumen`, the `proyeccion.ventana` and
  `proyeccion.rango` events and the per-window stdout line carry it. The pipeline sums every
  integer of the `resumen`, so `cuentas` gains it without a change there.
- `VentanaMenguada` and `LoteVacio` say, when they raise, that the shrink is not confirmed yet
  and what would confirm it (a later observation at least 12 h after the cut's newest page
  declaring the same total).
- The sweep's `repaginada` for a shape-2 day replaces its `fallo`; the queue closes the day
  `hecho`.

### 2.7 What the unit does not touch

The BOE (`documentos_integros`, `contratos`), which has its own sumario-based shrink rules
(`barrido_boe`). `reanudacion_almacenada` (§2.1). The `0.8` threshold and the floor of five.
The lapida-then-nueva path of DB6-7. RV-4. Any write to 5433.

## 3. The split

One unit, four code tasks and a documentation task, in order (each later task builds on the
earlier one's signatures):

1. L0: the cut rule and the two readers (§2.1).
2. The confirmed shrink: the ledger reader, the rule, `merma_confirmada` and the bound `lapidas_consentidas` (§2.2).
3. RV-3: `observado_en_por_id`, `desplazadas` (§2.4, §2.6).
4. `0043` and its tests, verified on a clone (§2.5).
5. Documents.
6. The rework after the lead's review (2026-11-14): the stored anchor and the complete
   observations of §2.2 (`0044`'s `recorte_proyectado`), RV-3 keeping L1 when the other cut
   cannot be read, one provenance mapping in `guardar_concesiones`, and the reprocess count.
7. The person's acceptance of §2.3 (`0044`'s `merma_aceptada`, `proyeccion --aceptar-merma`,
   the sweep's `vacia` for an accepted empty day).

## 4. Decisions

- DB6-1. The cut ends at the newest observation's declared total. Reversible: code, and the
  CTE of `0043`, which a later migration can redefine. Rejected: marking an L0 observation as
  expired (a new column or table in an append-only layer, with a writer that decides when a
  page is gone); deleting the stale page (`AGENTS.md`: nothing is ever deleted).
- DB6-2. A shrink beyond the threshold, or to an empty batch, is applied once seen twice at
  least 12 h apart, within the bound of §2.2. Reversible. Rejected: lowering `UMBRAL_MERMA`
  (the docstring at `concesiones_versionadas.py:357-359` already refuses it); applying it at the
  first sighting (one moment of the source is the evidence a fault would also give). *(This
  decision first rejected a command for a person too. The lead's review showed that left two
  shapes with no way out, so DB6-12 adds one beside the automatic rule.)*
- DB6-3. `ESPERA_PARA_CONFIRMAR` is 12 hours. Reversible, one constant. Rejected: 24 hours,
  which a daily run that starts a few minutes earlier than yesterday's would miss by those
  minutes; two Madrid calendar days, which a sweep at 23:59 and another at 00:01 would satisfy.
- DB6-4. A day that drops to zero is never applied automatically; a person's acceptance
  (DB6-12) applies it. Reversible. Rejected: an empty observation in L0 so the automatic rule
  could apply (it needs `l0_paginas`'s CHECKs changed and `VentanaVacia` moved out of the walk,
  for the one answer BDNS is known to give when it fails).
- DB6-5. The newer L0 observation, by `fetched_at`, speaks for a grant seen under two days; a
  tie keeps L1 as it is. Reversible. Rejected: the later `fechaConcesion` (all 32 measured
  moves went forward, which describes the data, not a rule); the window of the current version
  (it would keep a stale version whenever the newer copy lands in a window projected later);
  `valid_from` of the current version (the instant of the projection, not of the observation).
- DB6-6. A stale copy counts as `desplazada` and writes nothing. Reversible. Rejected: a
  quarantine row (nothing is wrong with the record) and a new table of superseded copies
  (state that only restates L0).
- DB6-7. The old day's tombstone still closes a grant that moved, when that day is re-swept
  and projected first. Reversible. Rejected: looking for the id in every other window before a
  tombstone, a scan of every current cut's JSON (12.5 s over 5433's whole L0, measured) for a
  case where lapida then nueva is a true record of what each window said.
- DB6-8. `v_cobertura` reads the cut from one materialized CTE, and a cut that does not
  reconcile counts as unreflected. Not reversible in place: `0043` freezes when the owner
  applies it, and a later change is a new migration. Rejected: a separate view of the cut (one
  more relation for `roles_demo.sql`, the chat's allowlists and the catalogue tests to
  classify); leaving unreconciled windows out of the figure (it would hide the one window that
  most needs a look).
- DB6-9. The shrink rule lives in the conductor, the readers in `db/`. Reversible. `conteos`
  "compares nothing" (its docstring) and `paginas_redactadas` knows no ledger, so the
  comparison of the two is the conductor's, beside `UMBRAL_CUARENTENA`. `guardar_concesiones`
  receives that answer as a number, the bound `lapidas_consentidas`, like `ids_cuarentenados`. RV-3's comparison is different:
  `guardar_concesiones` makes it itself (§2.4), because only it knows which current versions
  are dated elsewhere, and it reads L0 through `paginas_redactadas`, which it already imports.
  It also returns the ids it counted as `desplazada` (`ids_desplazados`), so the conductor
  closes their pending quarantine rows as substituted, not admitted.
- DB6-11. The bound's anchor is stored: `recorte_proyectado` records the total and newest page
  of each cut a projection committed, one row per change. Reversible: a new table in `0044`,
  unapplied. Rejected: deriving it from L1's `valid_from` and `valid_to` (a projection that
  writes nothing leaves no trace, so a change in persons only would leave the anchor on an older
  observation and loosen the bound); the history of L0 (the immediately previous total left a
  partly recovered shrink stuck for good, and the biggest total ever declared sized the bound by
  a shrink applied long before, `PROGRESS.md` §103); a backfill of the table in the migration
  (it would claim, for a window whose fetched shrink is not projected yet, an anchor no
  projection read). Windows with no row fall back to `total_anterior` until their next projection.
- DB6-12. A person accepts, for one day, what the automatic rule refuses:
  `proyeccion --aceptar-merma AAAA-MM-DD TOTAL "motivo"`, recorded in `merma_aceptada` and
  valid while it is newer than the window's newest L0 page (§2.3). Reversible. Rejected: a flag
  that switches the guards off for a range (it would accept what nobody checked); editing L0 or
  L1 by hand (`registros/` scripts, no record of the decision in the data); keeping "waits for a
  person" with no tool (the lead's review: those days stay stuck with their grants current).
- DB6-13. Only complete observations confirm a shrink: ledger rows whose `accion` is
  `sin_cambios`, `repaginada` or `ingerida`. Reversible. Rejected: every row with a total (one
  `fallo` row left by a walk that failed before writing, with another total, blocked a
  confirmation for good while L0 was never behind the source).
- DB6-10. `AGENTS.md`'s "An empty batch is refused, never applied" gains one clause naming the
  exception for a BDNS day whose shrink the source confirmed or a person accepted, and points
  to `ingestion/06-validation.md`, where the rule lives. Reversible.

## 5. Guards, and what each refuses

| guard | refuses |
|---|---|
| `pagina * page_size >= total_elements` in `_recorte_vigente` | a stale page beyond the end counting in the cut |
| the existing one-total and sum checks | an interrupted walk passing for a complete cut |
| `lapidas_consentidas` 0 unless the shrink is confirmed | a shrink seen once burying more than a fifth of a day |
| `lapidas_consentidas = A - T`, `A` the last projected cut's total | a confirmed shrink of a few records covering the burial of many versions, a later parser fault, a shrink mixed with additions, or an old applied shrink sizing today's bound |
| `A > T` | a day whose total did not fall since the last projection passing for a confirmed shrink |
| only `sin_cambios`, `repaginada` and `ingerida` rows confirm | a failed walk's row confirming, or blocking for good |
| rows without a total ignored | a failed probe counting as a sighting |
| `recorte_proyectado` written only on a change | a projection of unchanged L0 writing a row |
| `merma_aceptada` applies only while newer than L0's newest page, and only for the cut's total or 0 | a person's old decision overriding what the source said since, or accepting a total nobody saw |
| an acceptance of the cut's total is spent by the projection that applies it | a person's acceptance switching the guards off for later projections of the same L0 |
| `desplazada` on `>=` | a stale copy, or a tie, rewriting the current version |
| `DiaAjenoIlegible` when the other day's cut cannot be read | an older copy moving a grant back from unchanged L0, or a grant lost when the other day is tombstoned later |
| a 0 accepted only after the source answered 0, and expiring with the next complete observation with records | a typo wiping a day for good, or a day that recovered staying empty in L1 |
| an acceptance refused when a newer ledger total contradicts it | a person burying what the source has already given back |
| `pagina * page_size < total_elements` for the newest observation | a cut that reconciles by coincidence around a newest page beyond its own end |
| `recorte_l0.cuadra` in `0043` | an unreconciled window reading as reflected |

## 6. Tests

`db` marks the files that need Docker. Each new test gets one mutation through
`tests/apoyo/mutar.py`; the plan names the text to mutate.

| test file | `db` | behaviour |
|---|---|---|
| `tests/db/test_paginas_redactadas.py` | yes | a day that loses a page reconciles at the new total (the "sigue sin cuadrar" test becomes this); a walk interrupted inside the new range still does not; `declaracion_vigente` returns the total and the newest instant; `observaciones_de` returns the page instant per id, `None` for an unreconciled or absent window |
| `tests/comandos/test_barrido.py` | yes | the multi-page day that loses a page is `repaginada`, not `fallo` (the existing test becomes this) |
| `tests/db/test_conteos.py` | yes | `totales_desde` returns the rows after an instant, oldest first, with `None` for a failed probe |
| `tests/comandos/test_proyeccion.py` | no + yes | the pure rule and the bound: confirmed, too soon, another total later, rows without total ignored, no row; the bound is the anchor minus `T` or 0, the anchor read from `recorte_proyectado` or, with no row, `total_anterior`; a shrink beyond the threshold confirmed projects with its tombstones; unconfirmed still raises and writes nothing; a shrink of one record confirmed still raises `VentanaMenguada` when L1 holds many other versions; an empty batch within the bound tombstones the window and above it raises `LoteVacio` |
| `tests/db/test_concesiones_versionadas.py` | yes | `lapidas_consentidas` equal to the tombstones lets them through and an empty batch tombstone, one below raises, a negative one is a `ValueError`; the RV-3 reproduction: B then A, A's copy older, `desplazada` and zero writes; A newer, `corregida`; a tie, `desplazada`; B unreconciled, `desplazada` and L1 unchanged; projecting both twice writes nothing the second time |
| `tests/comandos/test_proyeccion.py` | yes | `desplazadas` in `ResultadoVentana`, the `resumen`, the event and the reconciliation |
| `tests/comandos/test_proyeccion.py` | yes | the review's three scenarios, failing before the rework: a failed walk's row with another total does not block a later confirmation; 10, 3, 5 confirms with a bound of 5; after an applied shrink, a burial from our side raises `VentanaMenguada`; 300, 100, 200 (each applied), 190 gives a bound of 10; a projection of unchanged L0 writes no `recorte_proyectado` row |
| `tests/comandos/test_proyeccion.py` | yes | `--aceptar-merma`: a shrink above its bound accepted at the cut's total projects with its tombstones; an accepted 0 tombstones the window whatever L0 holds; an acceptance older than L0's newest page does not apply; a total that is neither the cut's nor 0 is refused before writing; `reprocesar_cuarentena` counts a displaced copy's closed row as substituted |
| `tests/comandos/test_barrido.py` | yes | a probe of 0 on a day with an accepted 0 newer than its L0 is `vacia`, and without the acceptance still `fallo` |
| `tests/db/test_cobertura_recorte.py` (new) | yes | after `0043`, a window that lost a page counts as reflected and its stale page adds no discards; a window whose cut does not reconcile counts as unreflected; the figures agree with `paginas_redactadas.cobertura` on the same windows |

The full offline suite runs once on the final tree.

## 7. What changes in a figure the demo shows

On the day `0043` is applied, nothing: no window has a stale page beyond its end and none
fails to reconcile (§1.2), so `descartes de L0` and `ventanas de L0 sin reflejo en L1` keep
their values (27/673 for the latter, checked on a clone, §10). The 27 are RV-3's stale copies.
They are not errors of the projection, and they clear when their days are re-swept (§1.3).

When a day shrinks after this unit: `registros retirados` and `dinero retirado` rise by its
withdrawn grants once the shrink is confirmed (§2.2: the next daily run for a day within 120
days, up to a week for an older one), where before they stayed at
their old value and the day sat in `dead_letter` or `sin_proyectar`. The grant totals of every
metric view fall by the same grants.

Hand `proyeccion` over a range that holds both days of a moved grant stops writing versions:
on 5433, a projection of 2025-01-08 would write nothing for `81394343` instead of a
`corregida` back to that day.

## 8. What this design cannot prove

- What BDNS serves for a withdrawn grant. The 2026-09-23 check found one annulled record
  absent under its NIF (`04-sync.md`); whether a day ever loses a page's worth of records at
  once is unmeasured. A live re-sweep of a day known to have lost grants would measure it.
- That a source declaring a smaller total twice, 12 hours apart, is never a fault. The rule is
  a bet sized by the pipeline's daily rhythm.
- That the instants of the ledger and of L0 are comparable. They are both `now()` of the same
  Postgres server, which makes them so; no test can prove the server's clock does not jump.
- That page `p` holds records `[p·page_size, (p+1)·page_size)`. The walk already relies on it
  (`recorrer_dia` stops at the declared total); this unit adds a second reader of the same
  assumption.
- Anything about a live day. Every test drives the fake server in
  `tests/apoyo/servidor_concesiones.py` or writes L0 rows directly.

## 9. The owner's answers, taken by default on 2026-11-14

The owner asked for the most logical answer to each question so the loop would not wait. Each
answer below is a proposal accepted by default; overturning one before anything runs on 5433
costs a code change, and for Q5, Q7 and Q8 a new migration once `0043` and `0044` are applied.
*(Q1, Q4 and Q6 were rewritten on 2026-11-14 after the lead's review; Q7 to Q9 are new.)*

1. Q1. Apply a shrink beyond the threshold, or an empty batch, once a complete observation at
   least 12 h after the walk declares the same total, and only for as many tombstones as the
   records the source dropped since the last projection (DB6-2, DB6-3, DB6-11, DB6-13).
   Alternative: the biggest total ever declared as the anchor, which the review showed can keep
   the guards off for good.
2. Q2. A stale copy of a moved grant writes nothing and counts as `desplazada`, the newer
   observation speaking (DB6-5, DB6-6). Alternative: the later award date wins.
3. Q3. The old day's tombstone of a moved grant stays (DB6-7). Alternative: search every
   window before each tombstone, at about 12 s per window that has tombstones.
4. Q4. A day BDNS declares empty after holding grants is applied only by a person's
   acceptance (DB6-4, DB6-12). Alternative: let L0 store an empty observation and apply the
   automatic rule.
5. Q5. `0043` re-creates `v_cobertura`; an unreconciled window counts as unreflected (DB6-8).
   Alternative: leave such windows out of numerator and denominator.
6. Q6. `AGENTS.md`'s empty-batch rule gains one clause for the BDNS exception and points to
   `06-validation.md` (DB6-10).
7. Q7. The anchor is stored in `recorte_proyectado`, and windows projected before the unit fall
   back to `total_anterior` until their next projection (DB6-11). Alternative: backfill the
   table from L0 in the migration.
8. Q8. A person's acceptance is a row in `merma_aceptada`. At the cut's total it is spent by the
   projection that applies it; at 0 it needs the source to have answered 0 and lasts until a
   complete observation with records (DB6-12). Alternative: a flag that switches the guards off
   for one run, leaving no record.
9. Q9. When the other day's cut cannot be read, a window that holds a copy of a grant seen under
   two days waits (`DiaAjenoIlegible`) and L1 stays as it is (§2.4). Alternative: let the copy
   that can be read win, as the unit first did.
10. Q10. The bound counts natural persons with organisations, since the ledger and L0's totals do.
   A drop in persons opens a bound an organisation burial could use, and a mixed day waits for a
   person. Alternative: rebuild the anchor's cut from L0 (it is append-only) and bound by the ids
   it held that the current cut lacks; exact, and a reading of the whole old cut per shrink.

## 10. Provenance

Code read at `11e951f` in the worktree of branch `claude/b6`, lines cited inline. Read-only
SQL on 5433, 2026-11-14, through `docker exec boe-agent-db-1 psql` with
`default_transaction_read_only`: the queue's reparto; `conteos_dia` by `accion` and the history
of every window with more than one row; per-window reconciliation of the current cut (673
windows, 319 multi-page, 0 unreconciled, largest window 22,044 organisations, median 1,626);
`concesion` versions, current and retired, and ids with two `fecha_concesion`; the current cuts'
JSON expanded to ids (12.5 s, 1,484,801 records, 31 ids under two windows, each listed with its
`fetched_at`); the windows where L0 and L1 counts differ (27, the same set); `v_cobertura` with
`ventana IS NULL`; `migracion` (last applied `0041`). The clone checks of `0043` are recorded in
`PROGRESS.md` §103.
