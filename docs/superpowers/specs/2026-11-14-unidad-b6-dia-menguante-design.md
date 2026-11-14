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

The pipeline re-sweeps every BDNS day: the last 120 days daily (`tuberia.py:136`,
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
were, the cut would not reconcile.

`cobertura`, `leer_ventana` and `completitud_del_rango` read the cut through
`_recorte_vigente`, so all three follow. `reanudacion_almacenada` reads all pages of a
`page_size` and requires one total; with a stale page beyond the end it returns `None`, which
means "walk the day from page 0". That costs requests only for a shrunk day that is also
interrupted, and it is safe, so it stays.

Two readers are added to `db/paginas_redactadas.py`, both built on `_recorte_vigente`:

- `declaracion_vigente(conn, *, ventana) -> Declaracion | None`: the cut's declared
  `total_elements`, `observada_en` (the newest `fetched_at` among its pages) and
  `total_anterior`, the total declared by the newest observation of the window older than the
  cut's oldest page (`None` if there is none), and `total_maximo_anterior`, the biggest total
  any of those older observations declared. `None` when the window has no observation;
  `CoberturaIrreconciliable` when the cut does not reconcile.
- `observaciones_de(conn, *, ventana, ids) -> dict[int, datetime]`: for each of `ids` present
  in the window's reconciled cut, the `fetched_at` of the page that holds it. A window with no
  observation, or whose cut does not reconcile, holds none of them and returns `{}`: the same
  rule that keeps such a window out of the projection.

### 2.2 A shrink seen twice is applied [B6 shapes 2 and 3]

The two guards stay. They give way only when the shrink is confirmed: the source declared the
smaller day in two observations at least `ESPERA_PARA_CONFIRMAR = 12 h` apart.

The rule, in `comandos/proyeccion.py` as a pure function over values the conductor reads:

- the window's cut reconciles (otherwise there is nothing to project anyway), with declared
  total `T` and newest page `t` (`declaracion_vigente`);
- the observation before the cut declared a bigger day (`total_anterior > T`): the source's
  last change to the day was a shrink;
- the ledger rows of the window observed after `t` that carry a `total_elements`
  (`conteos.totales_desde`, new) all declare `T`;
- and at least one of them was observed at `t + ESPERA_PARA_CONFIRMAR` or later.

The confirmation is not a yes or a no but a bound, `lapidas_consentidas` (a pure function beside
the rule): `total_maximo_anterior - T` when the rule holds, the records fewer the source
declared against the biggest day it had declared before (natural persons included), and 0 when
it does not. *(Changed 2026-11-14 after the final review: a plain yes switched both guards off
for a window that had shrunk by one record, so a later parser fault burying a thousand versions
would have passed. Its re-review found that `total_anterior - T` left a day stuck for good when
it shrank in two steps before the first was confirmed (100, 10, then 8: a bound of 2 against 92
tombstones), so the bound starts from the biggest earlier day.)*

The cut's own walk is the first sighting; a later probe that finds the same total is the
second. A ledger row without a total (a probe that failed, or a probe that answered 0) does not
count as a sighting and does not block one. A later row with another total means L0 is behind
the source, so the shrink is not confirmed until L0 catches up.

The condition on `total_anterior` keeps both guards for a window whose total did not fall. A
stable day re-swept daily gains a matching probe every run, so without it the guards would be
off for every routine window, where a burial can only come from our side (a parser change,
other ids). *(Added 2026-11-14 after Task 2's review found the rule true for any stable window.)*
What stays: while L0 does not change after a confirmed shrink, the window stays confirmed, with
the same bound, so a later projection of the same L0 is guarded only above it.

The bound is all or nothing: a pass whose tombstones are within it is written whole, and one
above it raises as before (`VentanaMenguada` falls back to the threshold, `LoteVacio` refuses);
nothing is buried in part. An empty batch compares the bound with every current version of the
window, including ids the parser set aside, which the tombstone pass would spare; that errs on
the refusing side.

`guardar_concesiones` gains a mandatory keyword-only `lapidas_consentidas: int`, not negative
(`ValueError` otherwise). `_verificar_ventana_no_menguada` returns without raising when the
tombstones it would write are at most that number; above it, it raises as today, and its message
says how many the declared shrink allows. An empty batch over a window L1 holds goes to the
tombstone pass only when the window's current versions it would bury are at most that number;
above it, `LoteVacio` as today. Why a bound: the source declared `total_maximo_anterior - T`
fewer records, so more organisation tombstones than that cannot come from the declared shrink. A
shrink mixed with additions is refused and waits for a person, which is the conservative side.
Both guards' messages say what confirmation waits for. Tombstones below the threshold are
written at the first sighting, as today (shape 1).

Under the pipeline the sequence is: run N re-sweeps the day, re-pages it, and its projection
raises `VentanaMenguada`, so the day is listed in `sin_proyectar` with that class; run N+1
re-sweeps it again (daily within 120 days, weekly beyond), the probe matches, the ledger gains
a `sin_cambios` row about 24 h after the walk, and the day projects with its tombstones. Every
tombstone counts in `lapidas`, which is what the pipeline's gate subtracts as rows closed on
purpose (`proyeccion_de_corrida.menguadas`).

What tells a shrink apart from the failures `AGENTS.md` lists: a block page and an outage
never reach L0 or the ledger as a total (the client rejects them first); a truncated walk
leaves a cut that does not reconcile, or raises `PaginacionIncompleta` before writing the page
where the total changed. What remains is a source that declared a smaller total and served
pages that sum to it. One sighting of that could still be a bad moment of the source; two,
twelve hours apart, are the evidence this unit asks for.

### 2.3 A day that drops to zero stays a dead letter [B6 shape 4]

Nothing changes. `totalElements: 0` is the shape of a known BDNS failure (`VentanaVacia`'s
docstring, `fuentes/bdns.py:365-375`), L0 cannot store it, and `AGENTS.md` refuses an empty
result as data. The day stays in `dead_letter` with `VentanaVacia` as its cause, the pipeline
reports it every run (`dead_letter:bdns:<ventana>`), and its grants stay current until a person
decides. §9, Q4 asks the owner whether to build that decision.

### 2.4 The newer observation speaks for a grant seen under two days [RV-3]

When the batch of window A holds an `id` whose current version is dated another day B, the
projection asks which copy is newer:

- `_vigentes_por_id` also returns the current version's `fecha_concesion`;
- for those ids, `guardar_concesiones` asks `paginas_redactadas.observaciones_de` for B's
  cut, one call per distinct B;
- if B's cut holds the id and its page was fetched at the same instant as A's copy or later,
  A's copy is stale: the id counts as `desplazada` and nothing is written for it;
- otherwise A's copy is the newer word of the source, and the id goes through `_planificar`
  as today (a `corregida` that moves it to A).

The instant of each record of A comes from the conductor, which has it in `RegistroL0`:
`guardar_concesiones` gains a mandatory `observado_en_por_id: Mapping[int, datetime]`, built
like `source_url_por_id`.

Why this converges: the observations of an id form a total order by `fetched_at`, every
projection compares A's copy only with the current version's window, and a stale copy is never
written. Whatever order the windows are projected in, the current version ends at the newest
reconciled copy, and projecting any window again writes nothing for that id.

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

## 4. Decisions

- DB6-1. The cut ends at the newest observation's declared total. Reversible: code, and the
  CTE of `0043`, which a later migration can redefine. Rejected: marking an L0 observation as
  expired (a new column or table in an append-only layer, with a writer that decides when a
  page is gone); deleting the stale page (`AGENTS.md`: nothing is ever deleted).
- DB6-2. A shrink beyond the threshold, or to an empty batch, is applied once seen twice at
  least 12 h apart. Reversible. Rejected: lowering `UMBRAL_MERMA` (the docstring at
  `concesiones_versionadas.py:357-359` already refuses it); a command or flag for a person to
  apply it (the pipeline runs unattended, and every run would list the day until someone
  came); applying it at the first sighting (one moment of the source is the evidence a fault
  would also give).
- DB6-3. `ESPERA_PARA_CONFIRMAR` is 12 hours. Reversible, one constant. Rejected: 24 hours,
  which a daily run that starts a few minutes earlier than yesterday's would miss by those
  minutes; two Madrid calendar days, which a sweep at 23:59 and another at 00:01 would satisfy.
- DB6-4. A day that drops to zero stays a dead letter (§2.3). Reversible. Rejected: an empty
  observation in L0 so the same rule could apply (it needs `l0_paginas`'s CHECKs changed and
  `VentanaVacia` moved out of the walk, for the one answer BDNS is known to give when it fails).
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
- DB6-10. `AGENTS.md`'s "An empty batch is refused, never applied" gains "until the source has
  declared the smaller day twice, 12 h apart, and then only for as many tombstones as the records fewer it declared (B6)". Reversible.

## 5. Guards, and what each refuses

| guard | refuses |
|---|---|
| `pagina * page_size >= total_elements` in `_recorte_vigente` | a stale page beyond the end counting in the cut |
| the existing one-total and sum checks | an interrupted walk passing for a complete cut |
| `lapidas_consentidas` 0 unless the shrink is confirmed | a shrink seen once burying more than a fifth of a day |
| `lapidas_consentidas = total_maximo_anterior - T` | a confirmed shrink of a few records covering the burial of many versions, a later parser fault, or a shrink mixed with additions |
| `total_anterior > T` | a day whose total did not fall passing for a confirmed shrink |
| a later ledger row with another total | confirming a cut the source has already moved past |
| rows without a total ignored | a failed probe counting as a sighting |
| `desplazada` on `>=` | a stale copy, or a tie, rewriting the current version |
| `observaciones_de` returns `{}` on an unreconciled cut | a window the projection cannot read deciding for another |
| `recorte_l0.cuadra` in `0043` | an unreconciled window reading as reflected |

## 6. Tests

`db` marks the files that need Docker. Each new test gets one mutation through
`tests/apoyo/mutar.py`; the plan names the text to mutate.

| test file | `db` | behaviour |
|---|---|---|
| `tests/db/test_paginas_redactadas.py` | yes | a day that loses a page reconciles at the new total (the "sigue sin cuadrar" test becomes this); a walk interrupted inside the new range still does not; `declaracion_vigente` returns the total and the newest instant; `observaciones_de` returns the page instant per id, `{}` for an unreconciled or absent window |
| `tests/comandos/test_barrido.py` | yes | the multi-page day that loses a page is `repaginada`, not `fallo` (the existing test becomes this) |
| `tests/db/test_conteos.py` | yes | `totales_desde` returns the rows after an instant, oldest first, with `None` for a failed probe |
| `tests/comandos/test_proyeccion.py` | no + yes | the pure rule and the bound: confirmed, too soon, another total later, rows without total ignored, no row; the bound is `total_maximo_anterior - T` or 0; a shrink beyond the threshold confirmed projects with its tombstones; unconfirmed still raises and writes nothing; a shrink of one record confirmed still raises `VentanaMenguada` when L1 holds many other versions; an empty batch within the bound tombstones the window and above it raises `LoteVacio` |
| `tests/db/test_concesiones_versionadas.py` | yes | `lapidas_consentidas` equal to the tombstones lets them through and an empty batch tombstone, one below raises, a negative one is a `ValueError`; the RV-3 reproduction: B then A, A's copy older, `desplazada` and zero writes; A newer, `corregida`; a tie, `desplazada`; B unreconciled, `corregida`; projecting both twice writes nothing the second time |
| `tests/comandos/test_proyeccion.py` | yes | `desplazadas` in `ResultadoVentana`, the `resumen`, the event and the reconciliation |
| `tests/db/test_cobertura_recorte.py` (new) | yes | after `0043`, a window that lost a page counts as reflected and its stale page adds no discards; a window whose cut does not reconcile counts as unreflected; the figures agree with `paginas_redactadas.cobertura` on the same windows |

The full offline suite runs once on the final tree.

## 7. What changes in a figure the demo shows

On the day `0043` is applied, nothing: no window has a stale page beyond its end and none
fails to reconcile (§1.2), so `descartes de L0` and `ventanas de L0 sin reflejo en L1` keep
their values (27/673 for the latter, checked on a clone, §10). The 27 are RV-3's stale copies.
They are not errors of the projection, and they clear when their days are re-swept (§1.3).

When a day shrinks after this unit: `registros retirados` and `dinero retirado` rise by its
withdrawn grants one run after the shrink is first seen (§2.2), where before they stayed at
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
costs a code change, and for Q5 a new migration once `0043` is applied.

1. Q1. Apply a shrink beyond the threshold, or an empty batch, once the source declared it
   twice at least 12 h apart (DB6-2, DB6-3). Alternative: keep refusing and build a command a
   person runs after checking the source.
2. Q2. A stale copy of a moved grant writes nothing and counts as `desplazada`, the newer
   observation speaking (DB6-5, DB6-6). Alternative: the later award date wins.
3. Q3. The old day's tombstone of a moved grant stays (DB6-7). Alternative: search every
   window before each tombstone, at about 12 s per window that has tombstones.
4. Q4. A day BDNS declares empty after holding grants stays a dead letter (DB6-4).
   Alternative: let L0 store an empty observation and apply the same two-sighting rule.
5. Q5. `0043` re-creates `v_cobertura`; an unreconciled window counts as unreflected (DB6-8).
   Alternative: leave such windows out of numerator and denominator.
6. Q6. `AGENTS.md`'s empty-batch rule gains the two-sighting exception (DB6-10).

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
