# Unit A8b: a period for `v_cobertura`. Design, 2026-10-17

`pendientes.md` A8, what A8 left: *"**A8b** `v_cobertura` has no period, so a filtered report's
companions cover everything loaded (and say so)"*. Today `metricas 2025-02` prints each metric of
February followed by `compañeras [<libro>] (de todo lo cargado, no sólo del periodo):` and the
figures of January and February together (A8 design DA8-4, `NOTA_COMPANERAS_CON_PERIODO`). This
unit gives `v_cobertura` the month period that `0033` gave the `v_metrica_*` views, through the
same two settings and the same `v_periodo`, so that a filtered report's companions describe the
rows the metric above them aggregated.

Zero live requests were spent on this document. Every figure is a read-only `SELECT` on 5433
(`0001`–`0033` applied; `0034` and `0035` written, not applied, O-7), taken 2026-10-17 inside
`SET default_transaction_read_only = on; BEGIN READ ONLY; … ROLLBACK`. The per-month figures are
CTE reconstructions of `0032`'s branches with a month `GROUP BY`; every unfiltered total they
give equals the live `v_cobertura` row, which is how the reconstructions were checked.

---

## 1. Measured

### 1.1 What `v_cobertura` is today

`0032`'s body (the full current definition; `0033` did not touch it): 35 (`libro`, `figura`)
pairs, 149 rows. 33 rows have no `ventana` (the companions every reporter prints); 116 have one:
62 `descartes de L0` days, 3 `ventanas del mes barridas` months, 51 `completitud del sumario`
BOE days. `descartes de L0` is the only figure with both kinds.

Readers, and whether they can set the period:

| reader | what it reads | settings |
|---|---|---|
| `metricas`, `/metricas` | the 33 rows without `ventana` (`CONSULTA_COMPANERAS`) and the windowed rows of `FIGURAS_DE_PERIODO` (`CONSULTA_PERIODO`), in one `leer_varias` transaction | sets both under a period |
| `cobertura`, `/cobertura` | every row, `ORDER BY libro, figura, ventana NULLS FIRST` (`leer`) | none today |
| `/` (home) | every row, keeps `FIGURAS_DE_PERIODO` *(since 2026-12-23, PROGRESS.md §130: only `CONSULTA_PERIODO`)* | none |
| `ficha`, `/ficha` | rows without `ventana`, and `CONSULTA_PERIODO` | none |
| `cola estado` | `dias en dead_letter` of one book | none |
| the chat's companion card (`ejecucion.cobertura_de`) | rows without `ventana` of the books read, under the role's `statement_timeout = '10s'` | cannot: its guard admits a `SELECT` only, and `roles_demo.sql` revokes `set_config` |
| the chat's model SQL | anything; the prompt names the figures (C8) and examples p07, p27 and prompt example 7 filter by `figura` and `ventana IS NULL` | cannot |

### 1.2 Inventory of every figure

"Rows" is how many rows the figure has without (−) and with (w) `ventana`. The date column is the
event that would place a row in a period; where it is a window day, that day is the award day for
BDNS (`guardar_concesiones` refuses a lot whose `fecha_concesion` is not its window's,
`VentanaAjena`) and the publication day for the BOE, so every dated figure follows the same rule
`metricas` already prints in `LINEA_DE_FECHAS`.

| # | libro | figura | rows | numerator / denominator | reads | date | under a period |
|---|---|---|---|---|---|---|---|
| 1 | concesiones | `cuarentena` | 1 − | distinct BDNS records with open quarantine / distinct records with a current grant or open quarantine (`0032`, B3) | `cuarentena`, `concesion` | the record's window (`cuarentena.ventana`; `fecha_concesion` for grants) | records of the windows in the period; the window is part of the record key, so each record has one month |
| 2 | concesiones | `cuarentena con concesion vigente` | 1 − | records of row 1's numerator that also have a current grant / row 1's numerator | `cuarentena`, `concesion` | window | same as row 1 |
| 3 | concesiones | `no atribuidos` | 1 − | current grants with NULL `nif_beneficiario` / current grants | `concesion` | award day | grants awarded in the period |
| 4 | concesiones | `dinero no atribuido` | 1 − | euros of row 3's numerator / euros of current grants | `concesion` | award day | same |
| 5 | concesiones | `bandera blanda` | 1 − | current grants with `ayuda_supera_importe` / current grants | `concesion` | award day | same |
| 6 | concesiones | `descartes de L0` | 1 − | discarded records / received records, latest cut of every window | `l0_paginas` | window | windows in the period |
| 7 | concesiones | `descartes de L0` | 62 w | the same, one row per window day | `l0_paginas` | window | only the windows in the period are returned |
| 8 | concesiones | `ventanas de L0 sin reflejo en L1` | 1 − | windows whose L0 cut count differs from L1's / windows with pages in L0 (`0032`, B4) | `l0_paginas`, `concesion`, `cuarentena` | window | windows in the period |
| 9 | concesiones | `sin convocante en la dimension` | 1 − | current grants with NULL `convocante_id` / current grants | `v_concesion_rollup` | award day | grants awarded in the period |
| 10 | concesiones | `beneficiario sin tipo de entidad` | 1 − | entities with NIF and `tipo_entidad = 'sin_clasificar'` / entities with NIF | `entidad` | none | not periodised: a property of the payee dimension, which has no date; its money, row 11, carries the period |
| 11 | concesiones | `dinero de beneficiario sin tipo` | 1 − | euros of current grants whose entity is `sin_clasificar` / euros of current grants with an entity row | `concesion`, `entidad` | award day | grants awarded in the period |
| 12 | concesiones | `beneficiario sin fila en entidad` | 1 − | current grants with a NIF and no `entidad` row / current grants with a NIF | `concesion`, `entidad` | award day | same |
| 13 | concesiones | `retraso negativo` | 1 − | current grants with `retraso_publicacion < 0` / current grants | `concesion` | award day | same |
| 14 | concesiones | `ventanas del mes barridas` | 3 w | swept windows / days of the month, one row per month | `v_ventanas_barridas` (`l0_paginas`) | month | only the months in the period are returned |
| 15 | concesiones | `dias en dead_letter` | 1 − | BDNS queue days in `dead_letter` / BDNS queue days | `cola_de_trabajo` | queue day (`ventana`, the BDNS window) | queue days in the period |
| 16 | concesiones | `registros retirados` | 1 − | `cod_concesion` with no current version / `cod_concesion` ever seen | `concesion` | award day of the record's last version | records whose last version was awarded in the period |
| 17 | concesiones | `dinero retirado` | 1 − | euros of the last version of withdrawn records / euros of the last version of every record seen (`0031` tie-break) | `concesion` | award day of the last version | same as row 16 |
| 18 | concesiones | `convocatoria sin ruta clasificada` | 1 − | (convocatoria, `nivel1`) groups with no `regex-v1` class / groups with current grants | `v_ruta_convocatoria` | award day of the grants | groups with a grant awarded in the period, regrouped after filtering (as `0033`'s `v_metrica_ruta`) |
| 19 | concesiones | `dinero de convocatoria sin ruta` | 1 − | euros of those groups / euros of current grants | `v_ruta_convocatoria` | award day | euros of grants awarded in the period |
| 20 | contratos | `cuarentena` | 1 − | distinct announcements with open quarantine / distinct announcements with a current contract or open quarantine (`0030`) | `contrato_cuarentena`, `contrato` | publication day (`v_anuncio_publicado`) | announcements published in the period |
| 21 | contratos | `cuarentena con contrato vigente` | 1 − | row 20's numerator that also has a current contract / row 20's numerator | same | publication day | same |
| 22 | contratos | `formalizaciones de L0 sin contrato ni cuarentena` | 1 − | announcements whose latest L0 copy is a formalización and that have no contract nor open quarantine / those announcements (`0032`, B4) | `l0_documentos`, `contrato`, `contrato_cuarentena` | publication day | same |
| 23 | contratos | `adjudicatario sin clave` | 1 − | current contract rows with no awardee key / current contract rows | `v_adjudicacion` | publication day | contracts published in the period; a lot is whole (the date is per announcement) |
| 24 | contratos | `dinero sin clave` | 1 − | euros once per lot of keyless lots / euros once per lot | `v_adjudicacion` | publication day | same |
| 25 | contratos | `comprador sin dominio mapeado` | 1 − | buyers with current contracts and `dominio_politica = 0` / buyers with current contracts | `organo` | none | not periodised: a property of the buyer dimension and its policy map (DP-map) |
| 26 | contratos | `completitud del sumario` | 51 w | stored / declared 5A announcements, one row per BOE day with a sumario | `observaciones_boe` | BOE day | only the days in the period are returned |
| 27 | contratos | `ventanas cuya última observación es fallo` | 1 − | BOE days whose last observation failed / BOE days observed | `observaciones_boe` | BOE day | days in the period |
| 28 | contratos | `comprador sin fila en organo` | 1 − | current contract rows with a buyer NIF and no `organo` row / current contract rows | `v_adjudicacion` | publication day | contracts published in the period |
| 29 | contratos | `contrato sin comprador` | 1 − | current contract rows with NULL `nif_organo` / current contract rows | `v_adjudicacion` | publication day | same |
| 30 | contratos | `dias en dead_letter` | 1 − | BOE queue days in `dead_letter` / BOE queue days | `cola_de_trabajo` | queue day (the BOE day) | queue days in the period |
| 31 | contratos | `registros retirados` | 1 − | (announcement, lot, awardee) keys with no current version / keys ever seen (`0029`) | `contrato` | publication day | keys of announcements published in the period |
| 32 | contratos | `dinero retirado` | 1 − | last-version euros of withdrawn lots / that plus current euros once per lot | `contrato`, `v_adjudicacion` | publication day | both terms filtered |
| 33 | contratos | `lote sin procedimiento` | 1 − | current lots with no procedure code / current lots | `v_adjudicacion` | publication day | contracts published in the period |
| 34 | contratos | `lote adjudicado en 0,00 euros` | 1 − | current lots at 0,00 / current lots | `v_adjudicacion` | publication day | same |
| 35 | contratos | `lote con varios adjudicatarios` | 1 − | current lots with more than one awardee / current lots | `v_adjudicacion` | publication day | same |
| 36 | contratos | `dinero en lotes compartidos` | 1 − | euros of shared lots with a key / euros once per lot | `v_adjudicacion` | publication day | same |

So 31 of the 33 rows without `ventana` get a period, two stay of everything loaded, and the three
windowed families return only the windows inside the period.

The two left out could be given one ("entities that received a grant in the period", "buyers
with a contract in the period"), and that would be a different population with the same name.
Measured, they would not add up either: entities with a current grant 27,346 in January and
35,144 in February, 62,490 together against 58,582 distinct (58,584 entities with NIF in the
dimension); buyers with a current contract 138 and 124, 262 together against 185.

### 1.3 Per month on 5433

Each figure split by the date of §1.2. "Adds" says whether January + February (+ the other months
with data) equals the unfiltered row.

| figura | 2025-01 | 2025-02 | other | unfiltered | adds |
|---|---|---|---|---|---|
| concesiones `cuarentena` | 0/41,178 | 0/50,058 | | 0/91,236 | yes |
| concesiones `cuarentena con concesion vigente` | 0/0 | 0/0 | | 0/0 | yes |
| `no atribuidos` | 2,943/41,178 | 439/50,058 | | 3,382/91,236 | yes |
| `dinero no atribuido` | €182,354.99 / €733,556,691.83 | €89,843,851.53 / €4,111,535,424.01 | | €90,026,206.52 / €4,845,092,115.84 | yes |
| `bandera blanda` | 0/41,178 | 0/50,058 | | 0/91,236 | yes |
| `descartes de L0` | 2,427,384/2,468,562 | 1,534,664/1,584,722 | 2026-09: 733/1,313 | 3,962,781/4,054,597 | yes, with 2026-09 |
| `ventanas de L0 sin reflejo en L1` | 0/31 | 0/28 | 2026-09: 3/3 | 3/62 | yes, with 2026-09 |
| `sin convocante en la dimension` | 0/41,178 | 0/50,058 | | 0/91,236 | yes |
| `dinero de beneficiario sin tipo` | €27,576,708.65 / €733,374,336.84 | €28,996,793.98 / €4,021,691,572.48 | | €56,573,502.63 / €4,755,065,909.32 | yes |
| `beneficiario sin fila en entidad` | 0/38,235 | 0/49,619 | | 0/87,854 | yes |
| `retraso negativo` | 0/41,178 | 0/50,058 | | 0/91,236 | yes |
| `ventanas del mes barridas` | 31/31 | 28/28 | 2026-09: 3/30 | (one row per month) | rows partition |
| concesiones `dias en dead_letter` | 0/31 | 0/28 | | 0/59 | yes |
| concesiones `registros retirados` | 2/41,180 | 0/50,058 | | 2/91,238 | yes |
| concesiones `dinero retirado` | €208,462 / €733,765,153.83 | 0 / €4,111,535,424.01 | | €208,462 / €4,845,300,577.84 | yes |
| `convocatoria sin ruta clasificada` | 0/1,135 | 0/2,240 | | 0/3,163 | no: 212 convocatorias have grants in both months (3,375 − 212 = 3,163) |
| `dinero de convocatoria sin ruta` | 0 / €733,556,691.83 | 0 / €4,111,535,424.01 | | 0 / €4,845,092,115.84 | yes |
| contratos `cuarentena` | 0/635 | 0/603 | | 0/1,238 | yes |
| contratos `cuarentena con contrato vigente` | 0/0 | 0/0 | | 0/0 | yes |
| `formalizaciones de L0 sin contrato ni cuarentena` | 0/635 | 0/603 | | 0/1,238 | yes |
| `adjudicatario sin clave` | 71/825 | 94/823 | | 165/1,648 | yes |
| `dinero sin clave` | €232,869,062.66 / €1,059,115,831.20 | €73,014,770.33 / €970,640,476.86 | | €305,883,832.99 / €2,029,756,308.06 | yes |
| `completitud del sumario` | 27 days, 905/905 | 24 days, 859/859 | | 51 days, 1,764/1,764 | rows partition |
| `ventanas cuya última observación es fallo` | 0/31 | 0/28 | | 0/59 | yes |
| `comprador sin fila en organo` | 0/825 | 0/823 | | 0/1,648 | yes |
| `contrato sin comprador` | 0/825 | 0/823 | | 0/1,648 | yes |
| contratos `dias en dead_letter` | 0/31 | 0/28 | | 0/59 | yes |
| contratos `registros retirados` | 0/825 | 0/823 | | 0/1,648 | yes |
| contratos `dinero retirado` | 0 / €1,059,115,831.20 | 0 / €970,640,476.86 | | 0 / €2,029,756,308.06 | yes |
| `lote sin procedimiento` | 144/784 | 102/757 | | 246/1,541 | yes |
| `lote adjudicado en 0,00 euros` | 20/784 | 13/757 | | 33/1,541 | yes |
| `lote con varios adjudicatarios` | 15/784 | 6/757 | | 21/1,541 | yes |
| `dinero en lotes compartidos` | €245,232,174.00 / €1,059,115,831.20 | €460,000,000.00 / €970,640,476.86 | | €705,232,174.00 / €2,029,756,308.06 | yes |

Where they must not add, and why:

- `convocatoria sin ruta clasificada` counts distinct groups, and a convocatoria awards in several
  months. Its money row adds; its count row is computed inside the period, like `0033`'s
  `meses_distintos` and HHI.
- The two quarantine figures count distinct records (or announcements). They add because the
  window (or the publication day) is part of what makes a record, but both quarantine tables are
  empty on 5433 (0 rows in `cuarentena`, 0 in `contrato_cuarentena`), so additivity of their
  numerators is only checkable on a seeded fixture.
- `descartes de L0`, `ventanas de L0 sin reflejo en L1` and `ventanas del mes barridas` add only
  when 2026-09 is included: the three development windows (L0-dev) fall outside any 2025 period,
  which is the right reading and, today, the only way to keep them out of a 2025 report.

Other facts the design rests on: 0 announcements in `v_anuncio_publicado` with more than one day
(1,764 announcements, one day each); 0 contract documents, current or past, without a row there;
every `ventana` column read here (`cuarentena`, `contrato_cuarentena`, `l0_paginas`,
`l0_documentos`, `observaciones_boe`, `cola_de_trabajo`) has a CHECK `ventana ~
'^\d{4}-\d{2}-\d{2}$'`, a check of shape and not of calendar (as `0017` (g) says of
`l0_paginas`). Each queue holds 59 days (31 + 28), with 0 in `dead_letter`.

### 1.4 Cost (R-3)

Timings on 5433, PostgreSQL 16.15, warm cache, each repeated three times or more:

| read | time |
|---|---|
| `EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM v_cobertura` | execution 1,690.9 ms, planning 11.1 ms |
| `cobertura`'s query (every row, ordered) | 1,441–1,610 ms |
| `metricas`' `CONSULTA_COMPANERAS` | 1,458–1,471 ms |
| the chat's card, both books | 1,437–1,512 ms |
| the chat's card, concesiones only | 1,311–1,419 ms |
| the chat's card, contratos only | 82–90 ms |
| `CONSULTA_PERIODO` (the period block) | 3.3–3.5 ms |

Per figure (a `WHERE libro = … AND figura = …` makes PostgreSQL skip every other branch), the
three heaviest are all grants: `dinero retirado` 328–366 ms (a `DISTINCT ON` over all 91,271
versions), `cuarentena` 241–251 ms and `ventanas de L0 sin reflejo en L1` 243–245 ms (the
three-way dedupe R-3 names). Every contracts figure is under 50 ms; the heaviest is
`formalizaciones de L0 sin contrato ni cuarentena` at 48–49 ms (the regex over the latest copy of
1,764 announcements).

What a period predicate adds, measured on the `no atribuidos` branch (91,236 current grants) and
the `lote sin procedimiento` branch (1,648 contract rows):

| predicate form | nothing set | 2025-02 set |
|---|---|---|
| none (`0032`) | 19.8–21.4 ms | |
| `0033`'s, `CROSS JOIN v_periodo AS p` with `p.desde IS NULL OR …` | 16.8–18.0 ms | 37.6–39.9 ms |
| scalar subqueries, `fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity')` and the same for `hasta` | 19.8–20.1 ms | 8.8–12.9 ms |
| contracts, `0033`'s `IN (v_anuncio_publicado)` form | 3.9–4.7 ms (base 3.7–3.9) | 6.8–7.5 ms |

With nothing set, neither form costs anything measurable, so the chat's card stays where `0032`
put it. With a period set, `0033`'s form is twice the unfiltered cost: `v_periodo` is inlined, and
the plan's `Filter` evaluates `current_setting(…)::date` for every row of a parallel sequential
scan. The scalar-subquery form evaluates the setting once (an InitPlan) and its range lets the
planner use `concesion_fecha_concesion_actual_idx`, so a one-month period reads only that month's
rows. That finding reaches beyond this unit: `0033`'s twelve views pay the same per-row cost under
a period (§2, DA8b-7).

Estimate for twelve months, before O-2: the grants branches are about 1.35 s of the 1.45 s, and
they scale with grant rows; at about six times the rows the full read and the chat's two-book
card would be near 8–9 s, inside the chat's 10 s by little. A8b does not change that number (the
chat never sets a period); R-3 still needs its `EXPLAIN ANALYZE` on a clone with a full year.
Under a period the pages (30 s timeout) read less for the simple branches; `registros retirados`
and `dinero retirado` cannot filter before their `DISTINCT ON` (the date belongs to the last
version), so they keep their unfiltered cost.

---

## 2. Decisions

### DA8b-1 The same view, re-created in place, with the same columns

Migration
`0036_cobertura_periodo.sql` re-creates `v_cobertura` with `0032`'s body plus only the period
predicate on the branches §1.2 periodises, and nothing else. Columns, names, types and order do
not change (`CREATE OR REPLACE VIEW` allows nothing else), so `texto_del_esquema` and the prompt
fingerprint `3ef39f777eb8` do not change. With nothing set, every row of `0032` comes back byte for byte,
`poblacion` included, and the only addition is DA8b-5's one new row: the chat, `cola estado`, `ficha`, the home page, prompt example 7 and the
evaluation questions p07 and p27 read what they read today, plus that row (the chat's card and every unfiltered contracts
companion block print one more line). That is the property the tests pin first.

The alternatives weighed:

- A separate `v_cobertura_periodo` read by the reporters, with `v_cobertura` kept for the chat.
  It keeps the chat's view untouched, which DA8b-1 already does for every reader that sets no
  period. Its costs are real: a second copy of a 456-line body that every later figure would have
  to be added to twice, a new relation in `RELACIONES_PAGINAS` and therefore a new `GRANT` in
  `roles_demo.sql`'s generated block (and one more re-run on 5434), and two answers to "what is
  the quarantine rate" in one schema.
- A figure-name convention (`cuarentena (del periodo)`). The prompt lists the figure names (C8),
  and p07, p27 and example 7 filter by them; one figure would have two names, and a figure the
  prompt names would vanish from a filtered read.
- Marking the periodised rows through `ventana` (the period instead of NULL). Every reader picks
  companions with `ventana IS NULL`; under a period they would silently lose 31 of 33 rows, the
  failure `lineas_informe`'s one-loop rule exists to prevent.

### DA8b-2 A reader tells which rows followed the period from `poblacion`

With a period set, the
`poblacion` of every periodised row without `ventana` gets one fixed suffix, `, del periodo`
(`'concesiones vigentes, del periodo'`); with nothing set the suffix is the empty string. The two
dimension rows never carry it. Windowed rows never carry it either: each already names its day or
month in `ventana`, and under a period only the windows inside it come back. So the rule a reader
applies is: a row with `ventana` belongs to that window; a row without one followed the period if
and only if its `poblacion` ends in `, del periodo`.

The suffix is written once in SQL: `v_periodo` gains a third column, `marca` (`''` when neither
setting is set, `', del periodo'` otherwise), appended after `desde` and `hasta`, which `CREATE OR
REPLACE VIEW` permits, and each periodised branch writes `'<0032 text>' || (SELECT marca FROM
v_periodo)`. Python holds one copy, `cobertura.MARCA_DEL_PERIODO`, tied to the SQL by a text test
in the manner of `test_cobertura_texto.py`. Self-describing data was chosen over a Python list of
periodised figures because every printer of `v_cobertura` (`cobertura`, `/cobertura`, psql) then
shows the period on each line without code of its own, and a figure added later cannot be
mis-sorted by a list that forgot it.

### DA8b-3 What "in the period" means per figure

The last column of §1.2. The filter goes on the rows before they are deduplicated or aggregated wherever the date is known per row, so distinct
counts and the regrouped convocatorias are computed inside the period. Three details:

- Grants are dated by `fecha_concesion`; a record in `cuarentena` by its `ventana`, which is the
  same day.
- Withdrawn grants (`registros retirados`, `dinero retirado`) are dated by the last version's
  `fecha_concesion`, the same version `0031`'s tie-break already picks for the money, so a record
  whose award day the source corrected falls in exactly one month. `registros retirados` moves to
  the same `DISTINCT ON` as `dinero retirado` to get that date; with nothing set its count is the
  same.
- `convocatoria sin ruta clasificada` and `dinero de convocatoria sin ruta` regroup
  `v_concesion_rollup`'s grants of the period by (`id_convocatoria`, `nivel1`) and take only
  `clase` from `v_ruta_convocatoria` (one class per convocatoria, `DISTINCT`), the way `0033`'s
  `v_metrica_ruta` does, so the `'regex-v1'` literal stays in `v_ruta_convocatoria` alone (`0027`
  (c), `test_ruta_convocatoria_texto.py`). `v_ruta_convocatoria` itself keeps no period: the chat
  reads it.

### DA8b-4 The predicate's form

For grants, the scalar-subquery form of §1.4,
`fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date) AND
fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)` (the column is
`NOT NULL`, so nothing set keeps every row). For the text windows, a text comparison against
`to_char(…, 'YYYY-MM-DD')` of the same bounds (and the month for `ventanas del mes barridas`):
ISO strings sort as dates, and the comparison never casts a `ventana` the CHECK lets through but
the calendar does not. For contracts, `0033` (c)'s two arms with the first arm as a scalar
subquery, `(SELECT desde IS NULL AND hasta IS NULL FROM v_periodo) OR documento_id IN (SELECT
documento_id FROM v_anuncio_publicado WHERE …)`, so that with nothing set a contract whose
announcement is missing from L0 is never dropped, and with a period the subquery is hashed once.
This is Claude's to settle in the plan; the only fixed requirement is DA8b-1's byte identity.

### DA8b-5 A new companion, `contrato sin fecha de publicación`

Current contract rows whose
`documento_id` has no row in `v_anuncio_publicado`, over current contract rows, never periodised,
with a `poblacion` that says such rows leave every period (`'contratos vigentes (sin anuncio en
L0: fuera de todo periodo)'`). Today 0/1,648. A period drops these rows from every contracts
metric and companion without a trace; this row is the trace, the companion `0035` (c) already
deferred to A8b. Grants need none: `fecha_concesion` is `NOT NULL`. It adds a row (not a column),
so the fingerprint stays, but it is one more figure the prompt's list does not name, which widens
C8's gap by one.

### DA8b-6 The reporters

- `metricas` and `/metricas`: the companions' block of each book is split by DA8b-2's rule only
  when a period is set: `compañeras [<libro>] (del periodo):` with the rows that carry the suffix,
  then `compañeras [<libro>] (de todo lo cargado, no tienen fecha):` with the rest (today
  `beneficiario sin tipo de entidad` for grants; `comprador sin dominio mapeado` and DA8b-5's row
  for contracts). Both headers fit `web/forma.py`'s `_GRUPO` (a parenthesised note with no nested
  parentheses), so the page needs no change. The lines print `poblacion` as the view gives it,
  suffix included. Unfiltered, one block per book under today's header, byte for byte.
  `NOTA_COMPANERAS_CON_PERIODO` and `lineas_companeras`' `con_periodo` go: the split is read from
  the rows, so the chat's card, which calls `lineas_companeras` without a period, prints what it
  prints today. Under a period, if no row without `ventana` carries the suffix, the base predates
  `0036` and the command exits 2 naming it (the pages role cannot read `v_periodo` directly, and a
  grant for it would be a `roles_demo.sql` change).
- `metricas`' period block: unchanged in code and in bytes. `CONSULTA_PERIODO` runs inside the
  transaction that holds the settings, so the windowed rows now arrive already restricted to the
  period; `lineas_periodo` filters them by month again (harmless) and still prints a requested
  month with no rows as `no hay ceros, hay datos sin mirar`.
- `cobertura` takes the same arguments as `metricas` (`cobertura [AAAA-MM [AAAA-MM]]`, exit 2 and
  the usage on a malformed or inverted period) and `/cobertura` the same `?desde=&hasta=` as
  `/metricas`. With a period it prints first `## periodo: <rótulo>` and `LINEA_DE_FECHAS`, then
  the rows; without one, exactly today's lines. It moves from `leer` to `leer_varias` to set the
  two settings. `Periodo`, `leer_periodo`, `PeriodoNoValido` and the two setting names move out of
  `comandos/metricas.py`, since `cobertura` cannot import `metricas` (which imports it): to
  `dominio/periodo.py` (they use only `re` and `datetime`), with `metricas` re-exporting what
  `web/app.py` names today. *(Settled 2026-10-17 by the controller: `dominio/periodo.py`.)*
- `ficha` and `/ficha`: no period. They set nothing, so their companions and period lines are
  today's. A period for one entity's file is a separate request.
- `cola estado`: unchanged. It reads `dias en dead_letter` with nothing set; its range reparto is
  already the period view of the queue.
- The chat: unchanged, and it still cannot set a period. Its card says "of everything loaded",
  which matches the chat's own answers, also over everything loaded (B8's chat half, C8).

### DA8b-7 Not in this unit, recorded in `pendientes.md`

- R-3 at twelve months (§1.4 estimate) stays a measurement before O-2.
- `0033`'s per-row `current_setting` under a period (§1.4): the twelve `v_metrica_*` views
  (and `0035`'s three) would read faster with the scalar-subquery form. It changes no figure, so
  it is a later re-creation of frozen bodies, worth it only if R-7's measurement at a full year
  asks for it. A new R item.
- R-2 (`ventanas de L0 sin reflejo en L1` sums a refused cut) is untouched; a period only narrows
  which windows it counts.
- `buscar` (A8c), and the prompt's figure list (C8, now four rows short with DA8b-5).

---

## 3. Irreversible, reversible, and whose

| decision | reversible? | whose | recommendation |
|---|---|---|---|
| Applying `0036` on 5433 | no: it freezes when the first writing command runs, with `0034` and `0035` (O-7) | the owner | apply the three together, after A8b merges; the read-only check of §5 first |
| `0036`'s text: the periodised set, each figure's date, the suffix, DA8b-5's row | only by another frozen migration once applied; free until then | Claude (DA8b-1 to DA8b-5) | as above |
| Leaving the two dimension figures unperiodised | as above | Claude, unless the owner wants "entities with a grant in the period" | leave them; their money rows carry the period, and the per-month versions would not add (§1.2) |
| Adding `contrato sin fecha de publicación` | as above | Claude; the owner may prefer to hold every new figure until C8's re-bake | add it: 0 today, and it is the only trace of what a period drops |
| The reporters' headers, `cobertura`'s argument, `/cobertura?desde=&hasta=`, where `Periodo` lives | yes (Python) | Claude | as DA8b-6 |
| The chat following a period | needs a prompt change, so a re-bake and re-score | the owner (C8) | not in this unit |

No owner decision blocks building A8b; the only owner step is O-7's application. *(Settled
2026-10-17 by the controller: the two dimension figures stay unperiodised, and
`contrato sin fecha de publicación` is added.)*

---

## 4. What the tests pin

- With nothing set, `v_cobertura` returns the same rows as `0032`'s definition, `poblacion`
  included, plus exactly DA8b-5's row (seeded fixture; the previous rows read from `0032`'s body
  in the same database).
- A period covering everything returns the same numerators and denominators as no period, with
  the suffix on exactly the 31 periodised rows without `ventana` and on no other; the set of rows
  without the suffix is pinned by name (`beneficiario sin tipo de entidad`, `comprador sin dominio
  mapeado`, `contrato sin fecha de publicación`), so a figure added later must choose.
- A period with no data: every periodised row is 0/0 (printed `sin denominador`), no windowed row
  comes back, and the three unperiodised rows are unchanged.
- Additive figures split by month and sum back (numerators and denominators, counts and euros);
  `convocatoria sin ruta clasificada` with a convocatoria awarding in both months counts it under
  each month and once unfiltered.
- A quarantine record with two open rows in one window counts once in its month; a grant record
  whose `fecha_concesion` changed between versions is withdrawn in the month of its last version
  only.
- A shared lot is never split: under a period its winners' lot is in every lot figure or in none.
- A contract whose announcement is absent from `l0_documentos` is in every contracts figure with
  nothing set, in none under any period, and in `contrato sin fecha de publicación` always.
- Queue days and BOE observation days follow their `ventana`; the three 2026-09-style windows of a
  later month leave a period that ends before it.
- After a `SET LOCAL` transaction ends, the next transaction on the same connection sees no
  period and `0032`'s rows (the `''` case of `0033` (a)).
- `MARCA_DEL_PERIODO` equals `v_periodo.marca`'s literal in the latest migration that defines it
  (a text test without a database).
- The rules in `test_definiciones_vigentes.py` hold on `0036`'s definition with no edit (in
  particular `TestLasFilasPorContratoVigente`, which reads each contracts branch's `'contratos
  vigentes'` literal), and `test_cobertura_texto.py` and `test_ventanas_barridas_texto.py` pass
  against `0036` as the latest definition.
- The chat: `texto_del_esquema` is unchanged and `cobertura_de` returns the same rows (no
  setting), so the fingerprint test stays green with no edit.
- `metricas`: unfiltered output byte for byte as today; under a period, the two companion blocks
  per book with their headers, the period block's bytes unchanged, every query in one
  transaction, and exit 2 naming `0036` on a base without it.
- `cobertura`: argument forms, exit 2 on a malformed or inverted period, the two leading lines
  under a period, today's bytes without one; `/cobertura?desde=&hasta=` and its 400 page.
- `0036` joins `CONGELADAS` in the change that records the owner applying it (O-7), as `0032`
  and `0033` did.

---

## 5. Verification on 5433 (read-only, before `0036` is applied there)

As for `0032` (O-1) and `0033`: run `0036`'s body inside a transaction that rolls back, read
`v_cobertura` with nothing set and compare every row with today's 149, then set 2025-01 and
2025-02 in turn and compare each row with §1.3. Time `SELECT * FROM v_cobertura` and the chat's
two-book card with nothing set against §1.4's 1.44–1.61 s and 1.44–1.51 s.
