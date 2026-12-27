# Storage layers

| Layer | Contents | Mutability |
|---|---|---|
| **L0 redacted, BDNS only** (`l0_paginas`) | Surviving records per `(source, endpoint, window, page, fetched_at)`, re-serialised canonically and content-hashed. Organisations only ([05](05-scope-rules.md)): the individual filter runs *before* this layer, so these are **not** the exact response bytes and the layer is **not** unparsed. | Immutable, append-only |
| **L0 verbatim, BOE only** (`l0_documentos`) | One whole announcement or summary per `(source, endpoint, window, documento_id, fetched_at)`, stored as the exact bytes received and hashed over them. **No filter runs at the edge**: all awardees are kept ([05](05-scope-rules.md)), natural persons included, so this layer *is* unparsed and replaying `source_url` returns exactly what is stored. It is a sibling table, not a `fuente` value in the one above: a page is a slice of a declared universe and carries `page_size`/`total_elements`; a document is a whole thing with its own identifier and carries neither. | Immutable, append-only |
| **L1 normalised** | Parsed -> validated -> versioned records. Failures go to quarantine. | Versioned |
| **L2 serving** | Two ledgers, entity + payer + taxonomy dimensions, rollups | Derived, rebuildable |

A parser fix replays **L0 -> L1 with no network traffic**, which is what earns the raw layer its keep.

L0 is internal: never served, never indexed, never reaches a model.

## Versioning

**Append-only versions, current-state view on top.** Every observed version is retained with `valid_from` / `valid_to`.

BDNS states its data is *"de naturaleza dinámica ... sometidos a correcciones"* and exposes **no modification timestamp**. Content hashing is the only way to detect a correction, and when one is detected, the previous version needs somewhere to go.

> *"This figure was changed after publication"* is unavailable to anyone querying the API live, because BDNS only ever shows the present. Accumulated history becomes an asset the source itself cannot provide.

The count-ledger probe detects added and removed records; only per-record hashes catch an in-place edit.

## The page store (`db/paginas_redactadas.py`)

The contract of BDNS's L0 store, case by case, with the reason for each rule. The module's docstrings give what each function returns and raises, and point here.

### What `guardar_pagina` returns

`guardar_pagina` stores one page and commits. It returns one of five states:

| State | When | What it writes |
|---|---|---|
| `nueva` | there was no earlier observation of this page | one observation |
| `sin_cambios` | the page's last observation has the same content, the same discard count and the same declared total, and no other observation of the window declared a different total after it | nothing, not even `fetched_at` |
| `modificada` | the content changed | one observation; the earlier one stays as it is |
| `recontada` | the content is identical and the number of discarded natural persons is not | one observation |
| `redeclarada` | content and discards are identical, and either the `total_elements` the source declares for the whole window changed, or the window declared another total after this page's last observation and now declares the same one again | one observation |

When more than one thing changed, the strongest statement wins (content, then discards, then declared total): calling a page `redeclarada` when its content also changed would hide the correction.

The comparison covers content, discards and declared total, where the hash covers only the first. `registros_descartados` is the coverage figure published per day. `total_elements` describes the window and not this page: a page that does not move would let it go stale although the day did move, and `cobertura`, which requires every page to declare the same total, would never reconcile again. The cost: re-paging a day that grew writes one observation per page, up to 220 on the largest day of 2025 (2025-11-03, [`hechos-medidos.md`](../hechos-medidos.md)), and then converges to `sin_cambios`.

The second case of `redeclarada` is the day that shrinks and grows back ([B6 design, §2.1](../2026-11-14-unidad-b6-dia-menguante-design.md)). A page left beyond the end while the day was small keeps its old observation, which already declared the recovered total. Compared only with itself it would come out `sin_cambios`, and its `fetched_at`, older than the total change, would make `_recorte_vigente` refuse for good however often the day was re-paged. So a walk that changes the total re-observes every page it reaches, which is what `_recorte_vigente` assumes. The query that reads the page's last observation also brings the instant of that change (`_ULTIMO_CAMBIO_DE_TOTAL`).

The function commits once per page, and rolls back on the `sin_cambios` path and on any exception. A failure in the middle of a day leaves a partial day that the next run completes, in place of one transaction held open across the 220 requests of that day.

`l0_paginas` is append-only and has no `valid_to`: BDNS only shows the present, so the appended rows are the only record that the data changed.

*(Added 2026-12-27, PROGRESS.md §133.)* Half of a UTF-16 pair does not stop a page. JSON can carry one as a lone escape (`\ud800`), and neither UTF-8 nor PostgreSQL's `text` accepts the character it stands for. `serializar_canonico` writes it back as that escape, so the page is hashed and stored, and reading it returns the same record. The projection then sets aside only the record that has one in a top-level field (`valor_fuera_de_rango`). No text without one changes, so no stored hash does.

### The current cut

`_recorte_vigente` answers which rows of `l0_paginas` count for a window right now. It takes four steps, and none is optional:

1. The cut is the `page_size` and the `total_elements` of the newest observation, and observations of another `page_size` are ignored. A window may have been fetched with more than one `pageSize`, and those are different partitions of the same data, never versions of each other. The declared total also fixes where the day ends: a page whose first record would fall at `pagina * page_size >= total_elements` is outside the cut.
2. The last observation of each page of that cut, with `DISTINCT ON`. L0 is append-only, and summing every observation would count too much.
3. Reconcile against `total_elements`, and raise `CoberturaIrreconciliable` in place of publishing a sum that does not reconcile. The cut's total is the newest observation's by construction, and every page of the cut has to declare the same one. Before anything else, that newest observation has to fit inside its own end (`pagina * page_size < total_elements`): a page beyond what it declares itself is a contradiction of the source, and it is refused even if the cut, ignoring it, reconciled by coincidence.
4. No page of the cut is older than the window's last total change (`_ULTIMO_CAMBIO_DE_TOTAL`, any `page_size`). A walk that changes the total re-observes every page it reaches (`guardar_pagina`), so a page older than that change was not reached by the walk that set the current total, even when it declares the same total. This is what a day leaves when it shrinks, loses a page, grows back and is cut off after page 0: page 1, from before the shrink, would reconcile with records that are no longer the day's ([B6 design, §2.1](../2026-11-14-unidad-b6-dia-menguante-design.md)). Re-paging cures it.

The cut ends where the day ends because a day that shrinks by a whole page leaves its old observation declaring the earlier total, and without this limit two totals would sit side by side for good. The old observation is neither marked nor deleted, since L0 is history: the cut does not read it ([B6 design, §2.1](../2026-11-14-unidad-b6-dia-menguante-design.md)). A walk interrupted inside the new range still fails to reconcile, as it should.

The rule lives in one function because two copies could diverge, and the one that diverged would be the one that returns the content. What to do with `None` (the window has no observation) is left to each caller: "not ingested" and "has no records" are different answers.

### When coverage is refused

`CoberturaIrreconciliable` means the coverage of a window cannot be declared, so no number is declared. Five situations cause it:

1. The window has no observation. "I have not ingested it" and "it has no records" are different things, and a confident 0 confuses them.
2. The pages of the current cut declare different `total_elements`: observations of two states of the source sit side by side.
3. The sum of the pages falls short of the declared `total_elements`, or exceeds it. This is what a half-walked day leaves.
4. The newest observation lies beyond the end it declares itself (`pagina * page_size >= total_elements`): the source contradicts itself, and it is refused even if the cut, ignoring it, reconciled.
5. A page of the cut is older than the window's last total change: the walk that set the current total did not reach it. This is the day that shrinks and grows back with its walk cut short. The old page, beyond the end while the day was small, declares the recovered total again and would reconcile with records from before the shrink ([B6 design, §2.1](../2026-11-14-unidad-b6-dia-menguante-design.md)).

Re-paging cures it in the three cases of a day that changes size:

- If the day grows, `guardar_pagina` also compares the declared total.
- If it shrinks by a whole page, its old observation lies beyond the end the newest one declares, and the cut does not read it.
- If it shrinks and grows back, the complete walk re-observes every page it reaches, the one that comes back identical too, and the cut reads them all.

L0 deletes and expires nothing, and it does not need to. Every published figure has to be able to declare its own coverage, so when what is stored does not reconcile with the universe the source declared, the right answer is to refuse and never to return the sum of whatever is there.

### Resuming an interrupted day

`reanudacion_almacenada` says whether a half-walked day can be continued and from which page. It returns `None` when any of five conditions fails, and `None` means "walk the whole day": it is never an error.

0. At least two pages are stored. With one, the control page is page 0: no request would be saved, and one more would be spent when it did not match.
1. Only the `page_size` about to be requested counts. Page 3 at 200 and page 3 at 10000 are different cuts, never versions of each other.
2. The prefix is contiguous from page 0. That is what an interrupted walk leaves, because `guardar_pagina` commits in order. A gap means something else happened, and skipping it is not the answer.
3. Every page declares the same `total_elements`. A lagging page is only cured when someone requests it again, and resuming means not requesting it: without this condition `cobertura` would see two totals for good.
4. What is stored falls short of the declared total, which is the mark of an interrupted day. A window that already sums to its total is not half-walked.

The function does not look at the window's last total change, and it does not need to ([B6 design, §2.1](../2026-11-14-unidad-b6-dia-menguante-design.md)). The control page is requested again and `guardar_pagina` re-observes it if it fell behind that change, and the pages before it cannot be older, because a walk writes them in order. If something did leave them behind, `_recorte_vigente` refuses and the next sweep walks the whole day.

No new schema is needed for this: "which pages of this window do I hold" is a query, and a separate column would be a second statement about the same fact. The function does not reuse `_recorte_vigente`, because that one raises as soon as the sum does not reconcile, which is exactly the situation here.

## The BDNS projection (`comandos/proyeccion.py`)

The cases and reasons of the conductor that projects BDNS's L0 (`l0_paginas`) onto L1 (`concesion`). The module's docstrings give what each function returns and raises, and point here. The shrink rule, a person's acceptance and the grant seen under two days are told in the [B6 design](../2026-11-14-unidad-b6-dia-menguante-design.md), §2.2 to §2.4, and this section adds what that design leaves out.

### No network

The module reaches no network. No function receives a `Cliente`, and importing the module loads neither `httpx` nor `red.cliente`, not even transitively. `tests/comandos/test_proyeccion.py::TestPurezaEstructural` checks this in a clean interpreter. The module reaches `fuentes.bdns` by two paths: it imports it itself, and `db.paginas_redactadas` imports it. `fuentes.bdns` names `red.cliente` only under `TYPE_CHECKING`, for its annotations.

### The invariants

1. One transaction per window: one `commit` at the end, and a `rollback` if anything raises. A half-projected window cannot stay committed.
2. The conductor names the `id`s the parser set aside to `guardar_concesiones` (`ids_cuarentenados`). Without them, its tombstone pass would bury their current version as absent.
3. A shrink is a day that loses more than `guardar_concesiones` consents to, or loses everything. It is applied only when a complete observation of the ledger declares the cut's total 12 h or more after the cut's newest page, and only up to the records fewer that the cut declares against the anchor, the cut the last committed projection read (`lapidas_consentidas`, [B6 design, §2.2](../2026-11-14-unidad-b6-dia-menguante-design.md)). This conductor computes the bound and the store receives it. Every committed projection records its cut in `db/mermas.py`.
4. What the rule does not apply on its own (a shrink above its bound, an empty day) a person applies with `--aceptar-merma` (`merma_aceptada`, [B6 design, §2.3](../2026-11-14-unidad-b6-dia-menguante-design.md)). The projection only reads acceptances, and the command writes them. An accepted 0 projects the day empty without reading L0.
5. Every record travels with its L0 provenance (`procedencia_por_id`). A grant that L0 holds under two days stays under the day of the newer observation ([B6 design, §2.4](../2026-11-14-unidad-b6-dia-menguante-design.md)).
6. The quarantine of a record is written when the conductor finds it, in that same transaction.
7. After a window is projected, each of its records has one live judgement: what was pending from another observation or another parser is closed as substituted.
8. Three guards: per window (`CuarentenaExcesiva`), per range (`CuotaDeCuarentenaDeRangoExcedida`), and `_NO_SE_ANOTA`, which aborts the run.

### What `ResultadoVentana` counts

`ResultadoVentana` says what happened to one window when it was projected. `leidos` is what L0 held for the window when the pass read it, and it reconciles:

`leidos == nuevas + sin_cambios + corregidas + reparseadas + desplazadas + cuarentenados`

Three fields stay out of that sum on purpose:

| Field | What it counts | Why it stays out of the sum |
|---|---|---|
| `lapidas` | records absent from the batch | they were not read in this pass |
| `reabiertas` | the quarantines of this pass that fell on a row already resolved | it is a subset of `cuarentenados`, not one more destination |
| `sustituidas` | quarantine rows of earlier passes that this pass closed because they pointed at another L0 observation or another parser (`concesiones_versionadas.marcar_sustituida`) | they are not a destination of this pass |

`desplazadas` are records the pass read and did not write, because L1 holds them under another day where L0 holds them with an observation as new or newer. This window's copy does not move a grant that L0 sees under two days ([B6 design, §2.4](../2026-11-14-unidad-b6-dia-menguante-design.md)). If that other day cannot be read there are no `desplazadas`, because the window is not projected (`DiaAjenoIlegible`). They are counted apart from `sin_cambios` because a nonzero figure says L0 holds a grant twice. Without the figure the reconciliation would not add up, and that fact would not show.

`cuarentenados` sums two origins that the field does not tell apart: what the parser set aside before writing anything, and what the store refused with the row already in hand. The detail per row is in `concesiones_versionadas.cuarentena_pendiente`.

A nonzero `reabiertas` says that something fixed has broken again, such as a taxonomy that went backwards or a source correction that was undone. Without it, the old row's `ON CONFLICT` swallows the new row while `cuarentenados` keeps adding up.

`sustituidas` is the only figure that says the window was re-paged or changed parser with broken records inside. Before those rows were closed, each record was counted once per row.

### Closing the quarantine a pass judged again

`_cerrar_las_cuarentenas_que_esta_pasada_ha_vuelto_a_juzgar` closes the pending quarantine rows of a window that the pass has judged again. Each pending row of this projection (`bdns`, `ENDPOINT_CONCESIONES`) falls into one of four cases, checked in this order:

1. Its full L0 coordinate (`_Coordenada`) is in `escritas`. The record is in `concesion` from the observation the row pointed at, and the row is closed as admitted (`marcar_resuelta`) whatever its `parser_version`: admitted wins.
2. Its coordinate is in `desplazadas`. Another day speaks for that record, because it holds it with an observation as new or newer, so the pass did not write it here and its pending judgement belongs to a copy that does not govern. The row is closed as substituted (`marcar_sustituida`) even when the observation and the parser are today's ([B6 design, §2.4](../2026-11-14-unidad-b6-dia-menguante-design.md)).
3. The current observation of its page is not the row's, or its `parser_version` is not `PARSER_VERSION`. This pass judged the record from another observation or with another parser: it wrote it, quarantined it at today's grain, or found it gone from the source. The row is closed as substituted (`marcar_sustituida`).
4. Otherwise the row is this pass's own refusal, and it stays open.

A row of another source or another endpoint was not judged by this pass, which reads only its own.

The function runs in the caller's transaction, the same one as the write that justifies the mark, so both commit or neither does. It does not classify rows for the operator: that is the breakdown `reprocesar_cuarentena` gives.

Every projection of a window runs it inside the window's transaction, and a reprojection by `reprocesar_cuarentena` is one of them. Without it, reprojecting a fixed day would leave its records correctly written and their quarantine rows at `resuelta_en IS NULL` for good, and every later reprocess would reproject that day again. It also closes substituted rows because the grain of `cuarentena` carries the observation and the parser. A record still broken after re-paging or a parser change gets a new row, and with the old one open it was counted once per row.

### When a shrink counts as confirmed

`merma_confirmada` applies the confirmation rule of the [B6 design, §2.2](../2026-11-14-unidad-b6-dia-menguante-design.md). A `fallo` row never confirms, and a row without a total never counts: a walk that failed before writing can leave another total in the ledger while L0 is not behind the source. The walk that left the cut is the first observation and the later ledger row is the second: that sweep already saw the total, and another complete observation that sees the same total twelve hours later is what a bad moment of the source does not usually give. The newest row with a total has the last word, as it does when the conductor refuses a manual acceptance (`_exigir_que_la_fuente_no_lo_desmienta`). So a `fallo` row that carries another total holds the shrink back while it is the newest row with a total (`merma_confirmada` reads the last row with a total whatever its `accion`), and it stops holding it back as soon as a newer row with the cut's total arrives.

### The range quota

`CuotaDeCuarentenaDeRangoExcedida` means the run has quarantined more than `UMBRAL_CUARENTENA_RANGO` of what it read, counted over the whole range. `CuarentenaExcesiva` judges each window on its own, so a year at 99 % would pass day by day. The range quota is not recorded as a window failure, because it describes the run and not a day.

The quota undoes nothing. Each window makes its own `commit`, so what was already committed stays written, with its quarantine, which is the way back from L0. The quota only stops the run from writing more: `_main` exits nonzero and labels the report.

There are two outcomes, and `_main` labels them differently through `rango_intentado_entero`, because what the operator has to do changes:

| Outcome | `sin_intentar` | Label | What the operator does |
|---|---|---|---|
| the run stopped midway | not empty | `PARCIAL` | resume from the first window not attempted |
| the range was attempted whole and ends above the quota | empty | `COMPLETO PERO POR ENCIMA DE LA CUOTA` | look at the rate |

Mixing them up sends the operator to look for a window that does not exist.

The exception carries what resuming needs: `proyectadas`, `con_fallo` and `sin_intentar` (the three exact lists), plus `leidos` and `cuarentenados`. `proyectar` fills `resumen` with the partial report accumulated up to the stop.

### Reprocessing the quarantine

`reprocesar_cuarentena` reprojects each window that has pending quarantine rows (`resuelta_en IS NULL`), the whole window. The tombstone pass of `guardar_concesiones` closes every current `id` of the window that is not in the batch, so a partial batch would bury the rest. With `ventana=None` it reprocesses every window with something pending.

A row is closed as admitted if and only if this reprojection really wrote it into `concesion`, from the same observation the quarantine pointed at, by its full L0 coordinate (`_Coordenada`). The reprojection sets that mark itself, inside its transaction, and `reprocesar_cuarentena` only classifies. Each pending row of a reprojected window lands in one count, checked in this order:

| Count | Which pending rows | What happened to the row |
|---|---|---|
| `sin_observacion_vigente` | its `pagina` no longer has the observation the row stored, with no further check | the reprojection closed it as substituted (`marcar_sustituida`): the record already has its judgement on the current observation, and the row does not stay open for good |
| `admitidas` | the reprojection wrote it from the same observation | closed as admitted |
| `desplazadas` | the reprojection counted its copy as `desplazada`, because another day speaks for that grant | the reprojection closed it as substituted too ([B6 design, §2.4](../2026-11-14-unidad-b6-dia-menguante-design.md)) |
| `sin_id_origen` | the others not written whose `id` could not even be read | left as it was |
| `siguen_en_cuarentena` | the others not written, which keep their `id_origen` | left as it was |

The last two reconcile the same way once written: what `sin_id_origen` lacks is the `id` to go and look at them. A row of another parser on the current observation also falls into those two. The reprojection closed it as substituted and opened today's, so the record stays in quarantine although the counted row is no longer open.

`sustituidas` and `reabiertas` do not split the pending rows: they count what the reprojections found or closed on their own. `sustituidas` includes the `sin_observacion_vigente` and the `desplazadas` rows. The function reports `reabiertas` because "something you took as fixed is not" is the first thing whoever runs this path needs to know.

A window whose reprojection raises an `ErrorIngesta` counts in `fallos`, and its pending rows are left as they are, without splitting them, because nobody knows what state they are in. `_NO_SE_ANOTA` propagates raw, as in `proyectar`.

## The projection in `comandos/proyeccion_boe.py`

This section holds the reasons of `comandos/proyeccion_boe.py`, the BOE projection, that no design tells. The module's docstrings point here, and to the [S9b](../2026-09-30-unidad-s9b-importe-cero-design.md), [S9c](../2026-10-01-unidad-s9c-varios-adjudicatarios-design.md), [S9e](../2026-10-02-unidad-s9e-cuarentena-parcial-design.md) and [arreglos-baratos](../2026-10-16-arreglos-baratos-design.md) designs where one of those tells a part. The [unit 9 design](../2026-09-17-unidad-9-boe-barrido-design.md), §5, records how its guards were designed.

### The projection's invariants

The population of every guard is the formalizaciones, not the announcements: putting licitaciones in the denominator would dilute the rate with the half of the day that can never fail.

A rejected lot, the empty window and the grain of one current contract per announcement, lot and winner are told in [S9b, §2.2](../2026-09-30-unidad-s9b-importe-cero-design.md), [arreglos-baratos, B11](../2026-10-16-arreglos-baratos-design.md) and [S9c, §2.1](../2026-10-01-unidad-s9c-varios-adjudicatarios-design.md).

### What a projected window counts

`Resultado` holds what happened to one window when it was projected. Besides the destinations, it carries these counts:

- `resueltas` is not one more destination. It counts the rows of `contrato_cuarentena` that were pending when this pass began and are now closed because this same pass wrote their contracts, or read a modality that says the announcement awards nothing (`anuncios.MODALIDADES_SIN_ADJUDICACION`), after closing its contracts. It counts rows and not announcements, unlike `cuarentena_pendiente`: an announcement with two pending rows (two parser versions that did not understand it) comes out as two resolved. It is the proof that reprocessing works, and without it the report would keep naming what is already fixed.
- `reabiertas` is its inverse, and a subset of `cuarentenados` rather than a separate destination: of the announcements going to quarantine today, how many had once been taken as resolved. It says what the BDNS field says ([What `ResultadoVentana` counts](#what-resultadoventana-counts)): a correction did not hold, which "something new broke" does not say.
- `parciales` is another subset of `cuarentenados`, defined in [S9e, §2.2](../2026-10-02-unidad-s9e-cuarentena-parcial-design.md). Because it counts the lot that comes back `sin_cambios` too, what matters is that the announcement has a current contract, not that this pass touched it. Without this figure the report would not tell a lost day from a day with one lost lot.
- `reparseados` is, like `sin_cambios`, a subset of `contratos`: the contracts rewritten because the parser changed and the source did not. The L0 bytes that produced them were already there when their current version was written (`db/contratos.py::guardar_contrato`). Without it, raising `PARSER_VERSION` would read in the report as thirty corrections by BOE.
- `retirados` is not a subset of `contratos`: it counts current rows this pass closed because the reading of the announcement no longer carries them (`db/contratos.py::cerrar_ausentes`), and also every current row of an announcement that today reads as one that awards nothing. `sustituidos` is a subset of `retirados`: those of a lot in which the same pass wrote a new key, a winner replaced by another or the same winner under another key. The two are kept apart because "BOE removed a winner" and "BOE put another in its place" are two different corrections, and only the first leaves a lot with fewer winners.

### Projecting one window

`proyectar_ventana` is idempotent. What is already there comes out `sin_cambios` without a write, and a quarantine that is still broken on the same observation and the same parser adds no row: the grain of `contrato_cuarentena` sets this, and `db/contratos.py::poner_en_cuarentena` names it in its `ON CONFLICT`. That makes it safe to re-run a whole range without thinking, because projecting costs zero requests. What is not idempotent, and is counted for that reason: an announcement taken as resolved that breaks again today reopens its row and adds to `reabiertas`.

A lot the database rejects (`ContratoIncoherente`) follows [S9b, §2.2](../2026-09-30-unidad-s9b-importe-cero-design.md). If the announcement also has a lot written or already current and unchanged, it counts in `parciales` as well. The error is not raised, because raising it left the rest of the window unprojected and, in a range, noted the window as a failure with no quarantine row saying which announcement it was.

The two steps that follow from the grain, the repeated-key check before writing and `cerrar_ausentes` after it, are in [S9c, §2.1](../2026-10-01-unidad-s9c-varios-adjudicatarios-design.md). The parser's quarantine path closes nothing, because an announcement that is not understood does not say what is missing. An announcement whose modality says it awards nothing (`anuncios.MODALIDADES_SIN_ADJUDICACION`) does say it, all of it: it brings no lot, so `cerrar_ausentes` closes every current row of it and they count in `retirados` (the bullet added to S9c §2.1 on 2026-11-16). A modality that is missing, empty or unknown closes nothing, and neither does `Otros`.

### The BOE range quota

`_verificar_cuota_de_cuarentena_del_rango` works on figures cumulative over the range, not over one window. `formalizaciones` sums only the windows in `proyectadas`, since a window that failed read nothing and adds no denominator. `cuarentenados` is the same numerator the summary publishes.

The two floors are separate decisions, each with its own constant:

- `MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO` answers whether this is a range or a window under another name.
- `MINIMO_DE_FORMALIZACIONES_PARA_JUZGAR_EL_RANGO` answers whether the denominator is enough to say something the day guard does not already say.

The guard counts every quarantine, partial ones included, as [S9e, §2.2](../2026-10-02-unidad-s9e-cuarentena-parcial-design.md) decided.

## Sizing — 2025 seed

| | Records | Requests @ pageSize 10000 |
|---|---|---|
| BDNS `concesiones` 2025 | 19,688,482 (2026-09-13; 19,692,438 on 2026-09-11) | 2,024 – 2,297 data pages **+ 365 count probes** |
| BDNS `convocatorias` 2025 | 70,210 | ~8 |
| BDNS taxonomies | ~300 | 8 |
| BOE 5A 2025 | ~12,200 | ~12,450 (N+1) |

Backfill is dominated by mega-days; expect hours, not minutes, with modest concurrency.

**The cost of the 2025 `concesiones` sweep, measured** (2026-09-13; arithmetic over the
exact year and month totals, the exact counts of 92 days, the per-request cost by offset in
[04](04-sync.md), and five days paginated end to end, with no extra requests spent on the
estimate itself):

| | |
|---|---|
| total requests | **2,389 – 2,662** |
| wall clock, network only | **~3.3 h** |
| wall clock, 1 s pause between requests | **~3.9 – 4.0 h** |
| downloaded | **≈ 14.06 GB** (19,688,482 × 714 B/record, measured at `pageSize=10000`) |

The page bound is firm and needs no day estimates: at least `total/10000` pages, at most
one partial page more per day. **Three days of 365 are 48% of the clock** (2025-11-03
44.3 min, 2025-12-01 43.0, 2025-12-19 27.4), and that decides retry granularity: a
failure on page 200 of 2025-11-03 costs 44 minutes if the day is redone whole.

**L0 sizing said "L0 compresses to roughly 1-2 GB". It was unfounded, and it is now
measured on Postgres for the two largest days of the year** (unit 6 task 6,
2026-09-14). Figures below are `l0_paginas` only; `l0_documentos` is unmeasured. It had
been computed over all 19.7M records, but the individual filter runs
*before* `l0_paginas`, so what that table holds is only the surviving organisations:

| window, swept end to end | pages | records received | rows in L0 | `contenido` on disk | JSON text |
|---|---|---|---|---|---|
| 2025-11-03 | 220 | 2,199,126 | **4,596** | **407 kB** | 3,744,648 chars |
| 2025-12-01 | 215 | 2,147,632 | **4,291** | **434 kB** | 3,526,740 chars |
| 2025-06-30 | 6 | 57,519 | 5,186 | 420 kB | 4,282,793 chars |
| 2025-01-01 | 1 | 4,076 | 1,585 | 111 kB | 1,207,766 chars |

The whole `l0_paginas` table for all four days (442 pages, 15,658 surviving records) is
**1,736 kB including indexes**. `jsonb` plus TOAST compression puts the stored form at
roughly **a tenth of the JSON text**, and the JSON text is itself ~0.2% of what was
downloaded, because 99.8% of a mega-day is discarded at the edge.

**What this does not license:** it is four days, two of them the year's largest, and the
year's L0 total depends on the 361 days not swept. The measured statement is per-window,
not annual.

### Post-filter L1 volume — the 3-4M estimate is refuted

`08-measurements.md` estimates **3-4M L1 rows** for 2025. Measured 2026-09-13, the order
is **~0.86 – 1.0M**: three to four times smaller.

**The disagreement is about a premise, not about sampling.** That estimate reasons
"~7.3M records survive the transport exclusion; *roughly half* the remainder are
individuals in other categories". Measured outside the mega-days and outside
`finalidad=15`, it is not half: **2025-07-15 is 92.3% masked individuals, 2025-06-30
90.1%, 2025-01-01 61.1%**, around 90% and not 50%. Follow the spec's own path with the
measured share and 7.3M × ~10% ≈ 730k, which lands where the measurements below land.

Population measured: **328,266 records of 2025 received**, from five days paginated end to
end (70 · 4,076 · 26,144 · 57,519 · 200,457) plus four pages of 10,000 from the two mega-days.

| | |
|---|---|
| records received | **328,266** (1.67% of the year) |
| **organisations, what reaches L1** | **14,394 = 4.38%** |
| masked individuals discarded | 313,872 = 95.62% |

| extrapolation | L1 rows for 2025 |
|---|---|
| by organisation share (4.38% × 19.69M) | **≈ 863,000** |
| by organisations per day (mean 2,754 × 365) | **≈ 1,005,000** |
| what `08-measurements.md` said | 3-4M |

**This is an estimate and its sample is stated:** five days chosen by size plus two pages
of each mega-day, not a random sample, direction of bias unknown. The two routes disagree
(863k vs 1,005k) precisely because the organisation share swings hard by day. What is
claimed is the order, **~0.9M, not 3-4M**, and it will move anyway, because 2025 moves
([04](04-sync.md)).

#### Measured end to end, 2026-09-14 — and the share route is refuted at the top

Unit 6 task 6 swept the two mega-days **whole**, so their organisation share no longer
comes from two pages each:

| window | records received | **rows in L0** | **current rows in `concesion`** | `cuarentena` | share reaching L1 |
|---|---|---|---|---|---|
| 2025-11-03 | 2,199,126 | 4,596 | **4,446** | 150 | **0.2022%** |
| 2025-12-01 | 2,147,632 | 4,291 | **4,291** | 0 | **0.1998%** |
| 2025-06-30 | 57,519 | 5,186 | **5,186** | 0 | 9.016% |
| 2025-01-01 | 4,076 | 1,585 | **1,585** | 0 | 38.88% |
| **four days** | **4,408,353** | **15,658** | **15,508** | **150** | **0.3518%** |

Populations, as rule 5 requires: the denominator of every share above is
*records the source declares for that day* (`totalElements` of `concesiones/busqueda`),
**not** records stored; `rows in L0` is *organisations surviving the scope filter*;
`current rows in concesion` is `WHERE valid_to IS NULL` for that `fecha_concesion`.
`paginas_redactadas.cobertura` balanced all four windows: `registros + descartados == totalElements`.

**The 4.38% organisation share is an artefact of sampling mega-days by page, and the
mega-day measurement refutes it where it matters most.** The two mega-days are 4.35M of
the year's 19.69M records (**22.1%**), and applying 4.38% to them predicts ~190,000 L1
rows. Measured: **8,737**. That single correction takes the share route from ~863,000 to
roughly **~680,000**, and the same bias applies, undiminished, to the other large days
that dominate the year (2025-12-19 at 1.51M records, 2025-12-18 at 860k).

**So: ~0.9M should be read as an upper bound, not a centre.** The direction of the error
is now known (the share route runs long on exactly the days that carry the volume), but
the year's L1 count is still **not measured**, because 361 of 365 days have never been
swept (`barrido --completitud 2025-01-01 2025-12-31` says so, and exits non-zero).

One regularity worth recording, offered as an observation and not a model: **the absolute
number of organisations per day barely moves once a day is large.** 57,519 records yield
5,186; 200,457 yield 4,917; 2,147,632 yield 4,291; 2,199,126 yield 4,596. It is the share
that collapses, not the count. If that holds across the year it puts L1 well below 0.9M,
but seven days chosen by size do not establish it.
