# Pending: next steps and open owner decisions

**The one register of what waits.** Every item has an id, the question in one line, and where
its detail lives. A change that settles an item, or opens one, updates this page in the same
commit. Nothing else in the repository is the list: the "Open for the owner" subsections of
`PROGRESS.md` record when each item was raised, and they keep their wording.

Updated 2026-10-17, with branch `chat-c1-c8` (PROGRESS §62). *(Updated 2026-10-17, with `a8b-cobertura-periodo`, §61, with `a5-metricas-contratos`, §60; 2026-10-16, with `a2-a3`, §58, with
`arreglos-baratos`, §57, `a8-periodo`, §55, `e13-citas-corregidas`, §54, and `e9-notas-citadas`, §53, and before that 2026-10-15, with `revision-correcciones`, §52.)*

## 1. Actions only the owner takes

| id | Action | Detail |
|---|---|---|
| O-1 | ~~Apply `0032` on 5433.~~ **Done 2026-10-16** by Claude at the owner's word ("do it yourself"): design §6's query first, inside a transaction rolled back (quarantine 0/91,236 and 0/1,238, companion 0/0, and 3 of 62 windows unreflected: the three 2026-09 development windows, L0-dev), then a `pg_dump` and `migraciones.aplicar`; `cobertura` and `metricas` exit 0. | [design](2026-10-15-revision-correcciones-design.md) §5–§6; PROGRESS §55 |
| O-2 | *(2026-10-16, the owner: finish the whole app on January–February first, then load; deferred until then.)* **Load the rest of 2025**: BDNS March to December (~2,400–2,700 requests, ~4 h plus ~65–73 min of local work, ~14 GB for the whole year) and BOE March onwards. Unit 6's clauses 1 and 3 and unit 9's quarantine rate wait on it. Since §52 the BDNS daily re-sweep is `cola rebarrer bdns <hoy-N> <hoy>`, `cola procesar bdns`, then `proyeccion <hoy-N> <hoy>` and the recomputes (`entidades`, `convocantes`, `rutas`); the queue fills L0 only. N is the owner's. | [estado-actual](estado-actual.md); `ingestion/IMPLEMENTATION-ORDER.md` §6, §9 |
| O-3 | **`conciliacion 2025` over January and February** (~15 live requests). It has run once, with January alone (PROGRESS §16). | PROGRESS §16, §38 |
| O-4 | ~~Merge and push `revision-correcciones`.~~ **Done 2026-10-15** (`main` `1e08733`, pushed). | PROGRESS §52 |
| O-5 | **The 30-row human spot-check** of the award-route labels (hidden-label sheet). Not done for either month. | PROGRESS §34, §39; `2026-09-25-p4-hoja-revision-humana.csv` |
| O-6 | **Branch `aws-demo`** (out of this register's scope): unmerged; its Task 6 (`pulumi up`) is the owner's; its PROGRESS section becomes §49. | branch `aws-demo` |
| O-7 | *(Done 2026-10-19, §65: the owner ran the four steps; 5433 and 5434 at `0037`, the web on `boe-demo-gemma4:27f0f04ff1fd`.)* **Apply `0034` to `0037` on 5433, then `proyeccion_boe 2025-01-01 2025-02-28`** (`[writes]`, no network), **then switch the demo** (§62): a fresh dump into `despliegue/datos/`, 5434 rebuilt (`down -v`, `up -d db`) with the branch's `roles_demo.sql`, and the web on `boe-demo-gemma4:27f0f04ff1fd`; until then the chat bundle's code cannot serve on today's 5434 (at `0031`). Any writing command applies all four; since §61, `metricas`, `cobertura` and their pages, asked for a period, exit 2 (or 503) on a base without `0036` and name it; since §60, `metricas` and `/metricas` exit 2 on a base without `0035` and name its three views, as they did before `0026` and `0027` were applied. The projection re-versions all 1,648 current rows as `reparseados` (parser `anuncios_l1/7`); until it runs, `0034`'s three columns are `NULL` and say nothing. On a clone: exit 0, `es_pyme` true 882 / `NULL` 766, CPV 1,648/1,648, `metricas` and `cobertura` unchanged. Then the `CONGELADAS` lines of the three. `0036`'s read-only check (its body inside a rolled-back transaction on 5433) was run in §61: 149 rows identical with no period, plus the new one. On a clone with both applied (§60), `metricas` exits 0 and its nine older blocks print the same bytes. The demo copy on 5434 also needs a fresh dump and `roles_demo.sh`: its generated block now grants on the three views, and the script stops at the first missing one. | [design](2026-10-16-unidad-a2-a3-cpv-pyme-design.md) §3 DA-6, §4; [A5 design](2026-10-17-unidad-a5-metricas-contratos-design.md) §3; [A8b design](2026-10-17-unidad-a8b-cobertura-periodo-design.md) §3, §5; PROGRESS §58, §60, §61 |

## 2. The review of 2026-10-15: spec gaps, for the owner to rank (A)

Found by the whole-project review at `main` `2b84fd5`. Each is in a spec and has no unit.

| id | Gap | Where the spec says it |
|---|---|---|
| A1 | BDNS convocatorias are never ingested, so grants have no `finalidad`; money by policy area prints "no computable". | storage decision 13 and S2's done-when; `ingestion/01-sources.md`, `07-layers.md` |
| A2 | ~~CPV (what was bought) is not stored; it is in L0, so a parser bump and a migration re-version without a fetch.~~ **Stored 2026-10-16** (§58, `0034`, not applied: O-7): `contrato.cpv_codigos` and `cpv_raw`, from `<materias_cpv>` (100%, coarse codes). Left: **A2b** serving it (`v_adjudicacion`, `ficha`, a CPV mix by `anuncios` and `lotes`, with a `lote sin CPV legible` companion) changes the chat's fingerprint, so it goes with C8; the detailed codes of the free-text block (90.6%, per lot in 257) are not stored. | storage decision 12; `storage/04-taxonomias.md`; [design](2026-10-16-unidad-a2-a3-cpv-pyme-design.md) |
| A3 | ~~`es_pyme` is not stored, though decision 16 keeps it.~~ **Stored 2026-10-16** (§58, `0034`, not applied: O-7): `true` when the announcement prints «El adjudicatario es una PYME.», `NULL` otherwise, never `false` (the owner's decision). Left: **A3b** serving it, with an `adjudicatario sin marca PYME` companion, goes with A2b and C8; that companion should also count unlabelled awardee pairs that are not the sentence, since a change in its wording would otherwise read as `NULL` (§58's review). | `storage/00-decisions.md` (16); `0010`'s header |
| A4 | Contract awardees are not in `entidad` (no `forma_juridica`, `tipo_entidad`, `es_ute`); P3b decided against it and the storage spec was not amended. | `storage/03-entidades.md`; P3b design |
| A5 | ~~Contract metrics lack top-3, funder dependency and repeat buyer→winner pairs; none is listed as "no computable".~~ **Built 2026-10-17** (§60, `0035`, not applied: O-7): `v_metrica_concentracion_organo_top3`, `v_metrica_dependencia_adjudicatario` and `v_metrica_pares_organo_adjudicatario`, printed by `metricas` and `/metricas`. The chat does not see them, so its fingerprint stays. Left with C8: when the chat is re-baked, `euros_top3` can move into `v_metrica_concentracion_organo` and the separate top-3 view can go. | `postproceso/04-metricas.md`; [design](2026-10-17-unidad-a5-metricas-contratos-design.md) |
| A6 | Publication delay per body against the legal (LGS) deadline is not built; `retrasos` prints no companions. | `postproceso/01-derivadas.md`, `04-metricas.md` |
| A7 | Deserted lots: S6's done-when (`BOE-B-2026-24087`, 22 lots, 13 awards) cannot be met; `adjudicatario_raw` is `NOT NULL`. | storage decision 11, S6 |
| A8 | ~~No period filters, and the metric views have no period grain.~~ **Done for the metrics 2026-10-16** (§55, `0033`): `metricas [AAAA-MM [AAAA-MM]]` and `/metricas?desde=&hasta=`. Left: ~~**A8b** `v_cobertura` has no period, so a filtered report's companions cover everything loaded (and say so)~~ **done 2026-10-17** (§61, `0036`, not applied: O-7): 31 of its 33 rows without `ventana` follow the period and say so in `poblacion` (`, del periodo`), the windowed rows return only the period's windows, and two lookup-table figures stay of everything loaded; `cobertura [AAAA-MM [AAAA-MM]]` and `/cobertura?desde=&hasta=`; **A8c** `buscar` has no period (four of its five corpora are dimensions; the other two need new function signatures, which reach the chat's wrappers). | [design](2026-10-16-unidad-a8-periodo-design.md); `postproceso/02-busqueda.md`, `04-metricas.md` |
| A9 | ~~The "commitments, not disbursements" label every figure must carry is printed nowhere.~~ **Done 2026-10-16** (§57): `dominio/compromisos.py`, printed by `metricas`, `ficha` and `conciliacion` and on every web page; not in the chat's prompt (its fingerprint). | `ingestion/00-decisions.md` |
| A10 | Excluded natural persons are a record count, with no money beside the organisations' total. *(2026-10-17, §60: not computable from what is stored. L0 keeps BDNS pages with the natural persons already removed and only their count in `l0_paginas.registros_descartados`, so their money needs a new column filled at ingest and a re-fetch of January–February: live requests, the owner's word.)* | `ingestion/05-scope-rules.md`; decision 9 |
| A11 | No CI; the differential-filter tests run only under `-m red`; `db` tests skip without Docker. | `ingestion/06-validation.md` |
| A12 | "Quarantine above threshold pages a human": no notifier, only an exit code. | `ingestion/06-validation.md` |

## 3. The review of 2026-10-15: the other items, not chosen yet

Done in §52: **B1, B3, B4, B7, F1**, and the documents pass **E1–E6, F2, F3**. Done in §53: **E9**. Done in §54: **E13**. Done in §57: **B11**, **B13** (and A9 above). Done in §55: **D5** (`metricas` reads its nine views, companions and period rows in one transaction; the `0029` function check keeps its own) and half of **B8**.

- **Logic.** B2: no periodic full re-sweep for in-place corrections (`ingesta_de_un_dia`, one day at a time). B5: the per-window quarantine threshold `0.995` was set by a development fixture. B6: a day that shrinks gets stuck (last page lost, `VentanaMenguada`, `LoteVacio`, probe 0) and its withdrawn grants stay current. B8: `metricas` and the chat never state their period; the prompt and the header hard-code *enero y febrero de 2025*. *(Half done 2026-10-16, §55: `metricas` and `/metricas` print the period from data, and the page header no longer names one. The chat's prompt still says *enero y febrero de 2025*: any edit to it changes the fingerprint, so it goes with C8's re-bake, the owner's call.)* B9: `/metricas` prints only contracts companions under the overlap view. B10: the chat dates a contract by its publication day, a grant by its award day. B11: `proyeccion_boe` counts Sundays and days without 5A as failures, so every range exits 1. *(Done 2026-10-16, §57: they are `vacias_por_la_fuente` when the day's last observation is `sin_edicion` or `sin_5a`.)* B12: one conflicting code aborts the whole payer or buyer dimension. B13: `/metricas` shows the first 20 rows by key, not by money. *(Done 2026-10-16, §57: by money, the key breaking ties.)* B14: soft flag global, delay p90 over-censored, 0,00 lots coloured as a defect, `parcial` never filled.
- **Chat.** C1: a grants+contracts total passes the evaluator (p10). C2: the chat role reaches `importe` and `importe_adjudicacion`; the `importe` guard test misses `DISTINCT`, `coalesce`, `CASE`. C3: awardees matched by `ILIKE '%texto%'`. C4: pages show natural-person NIFs (DW-11) while the chat masks them (DW-16/22). C5: `v_metrica_composicion` mixes ledgers in one `euros` column; p29 asks for a bare rate. C6: G1's open list: K threshold, AST validation, abstention scoring, a second revise turn, captcha / Prompt Guard, `POST`. C7: the compose file omits G1's overrides; the mask misses `ES`-prefixed and spaced NIFs. C8 (found in §52): the prompt rule that names `v_cobertura`'s figures lacks the three `0032` adds; adding them changes the fingerprint `3ef39f777eb8`, so the model is re-baked and re-scored. With that re-bake, A5's `euros_top3` can join `v_metrica_concentracion_organo` (§60). Since §61 the list is four figures short: `0036` adds `contrato sin fecha de publicación`. *(2026-10-17, §62, branch `chat-c1-c8`: C1, C2, C3, C5, C7, C8, B8's chat half and B10 built, C4 settled by the owner as OD-1 (b), pages mask person NIFs; C6 settled as OD-3, none of G1's list; the model re-baked as `6e4150687978` and scored once, lower than `3ef39f777eb8`: see C9.)*
- **C9** (§62) A second prompt round, the owner's call. The bundle's prompt scored dev 12/22 (10/18 like for like against the old prompt's 13/18 on the same data), held-out 4/10 (seen; was 5/10), unseen `inedito` 4/10 (4/9 without i10, which B8 made unanswerable). The review's likely causes, each a prompt change and so a new fingerprint: example 5's positional `GROUP BY 1` (copied into p01, i07, i10); `v_anuncio_publicado`'s description, which does not say it holds announcements without a contract (p06, p24); no stated format for text month columns (p08); and a rule that `importe_lote` is summed only under `representa_al_lote` (p11, both prompts). A new round needs a new unseen slice: `inedito` is now seen. *(2026-10-18, §63, branch `chat-r2`: the four changes made, a second unseen slice `inedito2` written first, the model re-baked as `27f0f04ff1fd` and scored once: dev 15/22, held-out 4/10, `inedito` 4/10, `inedito2` 3/10. The month fix took, the positional group only in p01, the lot rule not at all. Keep or merge is the owner's.)*
- **C10** (§62) Typed NIF forms the masks still let through, listed in `web/enlaces.py`; none occurs in the data (a broad scan of every text column on the scoring copy).
- **C11** (§62) The answer card's period block shows `2026-09: 3/30`, the three L0-dev windows; it goes with L0-dev.
- **C12** (§63) Two mechanical errors the prompt wording did not fix: `GROUP BY 1` over a select list of aggregates (p12, i07, i10, i19), which Postgres rejects, and `sum(importe_lote)` with no `representa_al_lote` filter (p11, i14). A check in `pregunta/` after the model answers could rewrite the first and send the second back for revision; either changes the flow, not the fingerprint. *(Built 2026-10-18, §64, branch `chat-c12`, not merged: the positional `GROUP BY` is removed, the lot sum and a name compared with `=` or `LIKE` go back to the model on the first attempt, and the fingerprint stays `27f0f04ff1fd`. With retry: desarrollo 15 to 18 of 22, reservado 4 to 5 of 10, inedito 4 and inedito2 3 of 10 unchanged. Left for the owner: i19's awardee predicate against its reference, i10's rewritten query over an unloaded month, and `ILIKE` on names.)*
- **Code not needed.** D1: about 300 lines called only by tests. D2: duplicated rules (four figure types, four `0.8` thresholds, six copies of the latest-observation order). D3: defensive code for unobserved inputs. D4: `web/forma.py` re-parses CLI text. D5: `metricas` reads ten views in ten transactions.
- **Documents.** E7: `arquitectura.md` counts (nineteen entry points, four leaves). E9: `PLAN.md` ids (D1, O1.3, I-6, m-14) resolve only in the gitignored `.superpowers/`. *(Done 2026-10-16, §53: what tracked files cite there is copied in [`../notas-citadas/`](../notas-citadas/README.md). m-14 is a branch-review id, not a `PLAN.md` one.)* E10: `hechos-medidos.md` stops at 2026-09-25. E11: `AGENTS.md`'s "nothing is ever DELETEd" against `registros/`. E12: smaller drift across specs. E13 (found by E9, 2026-10-16): ten citations name the wrong note or a figure their note does not hold: "`PLAN.md` D-1" as an open decision when the open question is `_medido.md`'s, D-7 called open, 23,922 placed in «La muestra», «en la duda, persona» quoted as `_constraints.md` 1, and six more; each is in [`../notas-citadas/README.md`](../notas-citadas/README.md) under «Citations the copies show to be wrong». *(Done 2026-10-16, §54: items 1–3 and 5–10 annotated where they stand, old wording kept, and two more "`PLAN.md` D-1" sites with them. Left, with the reason: item 4 and `0007`'s half of item 8, frozen migrations; two of item 5's three sites, which cite `_constraints.md` 1 for the premise that note does hold.)*
- **Readability.** F4: half of `estado-actual.md` is history. F5: `PROGRESS.md` (542 KB) has no index. F6: counts stated in several docs. F7: an English↔Spanish glossary. F8: a spec index with each file's status. F9: one convention for amended docs. F10: commit subjects over 200 characters. F11: local `launch.json` entry for a deleted worktree.

### Left by §52 (found by its adversarial review, not fixed)

- **R-1** A quarantine row closed as superseded whose exact grain breaks again (a parser rolled
  back, or the verify skill's old-tree run on the same clone) is reopened and counted as
  `reabiertas`, and loses its note, though nothing had been fixed.
- **R-2** `ventanas de L0 sin reflejo en L1` sums a window's cut even when
  `paginas_redactadas._recorte_vigente` refuses it (the shrinking day of B6); such a window can
  read as reflected or not by coincidence, and no test covers it.
- **R-3** `0032` makes every read of `v_cobertura` dedupe current `concesion` three times and
  scan every latest BOE announcement with a regex, including the chat's companion card under its
  10 s timeout. Fine at two months; measure `EXPLAIN ANALYZE` on a clone with a full year before
  loading it (O-2).
- **R-4** `marcar_sustituida`'s `AND resuelta_en IS NULL` closes a race between two overlapping
  projections of one window; no test reaches the race.

### Left by §52's code review (judged, not fixed)

- **R-5** The smells: `marcar_sustituida` repeats `marcar_resuelta`; the quarantine record key
  (a `coalesce`) is written six times; `_en_la_celda_de_su_vigente` reads another row's fields;
  `_proyectar_sin_transaccion` returns a 7-tuple; `sustituidas` is threaded by hand through the
  window result, the report and `reprocesar_cuarentena`; a few docstrings say less than the code.
- **R-7** (§55's review, suspected, not measured) `0033`'s `v_metrica_ruta` reads
  `v_ruta_convocatoria` (a full aggregate over `v_concesion_rollup`) and then the rollup again,
  about twice the work of `0027`'s. Harmless at two months; with R-3, measure `EXPLAIN ANALYZE`
  under the chat's 10 s timeout once a full year is loaded.
- **R-8** (§61's design, measured on 5433) `0033`'s period predicate calls `current_setting()`
  on every row through `v_periodo`: under a period the `no atribuidos` branch took 38–40 ms
  against 17–18 ms unset, and the scalar-subquery form `0036` uses took 9–13 ms. The twelve
  `v_metrica_*` views (`0033`, `0035`) keep the per-row form; re-creating them changes no figure,
  so it is worth it only if R-7's measurement at a full year asks for it.
- **R-6** A window whose current cut holds no organisation closes every open quarantine row of the
  window as superseded. L0's CHECK `registros + registros_descartados > 0` makes such a cut a
  real observation in which every record was a natural person, so the old rows' records are not
  in it; superseded is the right reading as long as that CHECK holds.

## 4. Older open decisions

| id | Question | Detail |
|---|---|---|
| D-1 | What `tipo_entidad` a `V` NIF gets. Today `sin_clasificar`, by an explicit row; a curated list does not work for `V` (420 distinct NIFs in 12 days, 16 repeating, 71.1% of the money in single-film companies). Its original text is in a local, untracked `PLAN.md`. *(2026-10-16: the question and its four options are unit 5's `_medido.md` D-1, the plan's D-1 only refutes the curation premise; both are copied in [`../notas-citadas/unidad-5-entidades/`](../notas-citadas/unidad-5-entidades/), §53.)* | `storage/03-entidades.md` §Mapping; `postproceso/IMPLEMENTATION-ORDER.md` P1 |
| P6 | A local-model award-route classifier, or not. `regex-v1` held-out: 159/174 (January), 174/197 (February); direct-award recall 29/43 and 53/76, precision 29/29 and 53/53. | PROGRESS §35, §39 |
| P5-v2 | A `regex-v2` (R6, abbreviations, the "sense conveni" bug). It needs a third, unseen month to be scored. | PROGRESS §39 |
| D6-3 | What a record the source withdraws means: represent, ignore or escalate. Published as `registros retirados` / `dinero retirado` since `0022`. | PROGRESS §14b, §29 |
| D6-5 | Retry granularity on a four-hour run: resumption cannot absorb `PaginacionIncompleta`. | PROGRESS §14b |
| D6-6 | `ERR_MANTENIMIENTO_BBDD`: make `exige_advertencia` mandatory for enveloped endpoints? Retry it at 60 s a go? | PROGRESS §14b |
| D6-7 | The mega-day fixture (1.57 GB): which cut, and how its natural persons are fabricated. | PROGRESS §14b |
| D6-9 | 150 quarantined rows with corporate NIFs and an asterisk (2025-11-03): narrow the CHECK with a two-part rule, or keep quarantining. | PROGRESS §14b |
| DS9c-2 | Decided 2026-10-01: a shared lot's money counts once, at its largest printed amount. The 2026-10-15 review asks whether that holds for `BOE-B-2025-1075` lot 1, whose two contracts print €26,174,725 and €26,255,000 (a pre-commercial procurement may be two real contracts). Keep or revisit. | PROGRESS §40; S9c design §DS9c-2 |
| L0-dev | The three 2026-09 development windows in `l0_paginas`: delete them (a one-off, recorded in `registros/`) or keep them. *(Since §55 they show: `metricas`' period block prints `2026-09: 3/30` among the swept months, and `0032`'s `ventanas de L0 sin reflejo en L1` reads 3 of 62.)* | PROGRESS §38, §55 |
| DP-map | The buyer → policy-domain map has 7 rows against 185 buyers loaded: fill it or record the absence. | `postproceso/IMPLEMENTATION-ORDER.md` P1 |
| DW-T13 | Task 13's ruling (a pre-flight of the reference queries) and Task 15's two false prompt rules, left so the held-out score stays valid; the held-out slice is no longer unseen. *(2026-10-17, §62: the two false rules are gone with C8, and a new unseen slice `inedito` of ten was written by an agent that never saw the new prompt and scored once; it is now seen too. The owner reviews its ten questions.)* | PROGRESS §44, §62 |
| T-1.9 | About 130 pure tests under file-level `db` marks. | PROGRESS §47, §48 |
| T-gaps | Test gaps kept: `ContratoIncoherente`'s message, a natural-person entity's name, `test_un_nif_vacio_es_el_formulario`, a `CREATE TABLE` cut at the first `)`, `test_ninguna_fila_trae_porcentaje`'s name, two bindings that name their migration file. | PROGRESS §48, §51 |

## 5. Next

Nothing is queued. The next unit is whichever item above the owner ranks first.
