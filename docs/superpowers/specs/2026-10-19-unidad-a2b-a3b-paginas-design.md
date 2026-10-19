# A2b + A3b: what was bought (CPV) and the winner's SME mark, on the pages only. Design, 2026-10-19

`pendientes.md` §2 rows A2 and A3. Unit A2 stored the Common Procurement Vocabulary (CPV) codes
of each contract announcement, and unit A3 stored whether the BOE marks the winner as a small or
medium-sized enterprise (SME, `PYME` in Spanish), both on `contrato` by `0034` (design
[`2026-10-16-unidad-a2-a3-cpv-pyme-design.md`](2026-10-16-unidad-a2-a3-cpv-pyme-design.md)).
Nothing serves them yet. A2b and A3b are the `pendientes.md` names for serving them.

The owner asked on 2026-10-19: *"Yes, build A2b and A3b on the pages now, leaving the chat
untouched."* So this unit serves CPV and the SME mark in `metricas`, `/metricas`, `ficha` and
`/ficha`, and the chat sees none of it. The chat's prompt fingerprint stays `27f0f04ff1fd`:
`v_adjudicacion`, `v_cobertura`, every relation in `pregunta/esquema.RELACIONES_CHAT`, the prompt
and `datos/ejemplos_prompt.csv` do not change. One migration, `0039`, written and tested and not
applied. No parser change, no re-projection, no live request.

## 1. Measured

Read-only `SELECT`s on 5433 (`0001` to `0038` applied), 2026-10-19, each inside `BEGIN READ ONLY;
… ROLLBACK;` through `docker exec -i boe-agent-db-1 psql -U boe -d boe`. "Current" means
`valid_to IS NULL`. Euros are `importe_lote` on `representa_al_lote` rows of `v_adjudicacion`.

### CPV

- 1,648 current `contrato` rows (1,655 with history). `cpv_codigos` is non-empty on all 1,648;
  `cpv_raw` is never `NULL`. The line count of `cpv_raw` equals `cardinality(cpv_codigos)` on
  every row, and no row repeats a code.
- Codes per row: 1 in 1,359 rows, 2 in 205, 3 in 25, 4 in 22, 5 in 19, 7 in 18. All 2,153 code
  occurrences match `^\d{8}$`; none carries a check digit or a `-N` suffix.
- 49 distinct codes in 40 divisions (the first two digits). 1,779 occurrences are division-level
  (`NN000000`), 374 group-level (`NNN00000`), none finer.
- CPV belongs to the announcement: `GROUP BY documento_id HAVING count(DISTINCT
  cpv_codigos::text) > 1` returns no announcement, and the same holds for `cpv_raw`. Codes per
  announcement: 1 in 1,086, 2 in 116, 3 in 21, 4 in 9, 5 in 4, 7 in 2. That gives 1,451 distinct
  (announcement, code) pairs over 1,238 announcements.
- Grain: 1,238 announcements, 1,541 lots, 1,648 rows. 1,123 announcements have one lot and 115
  have more (the largest has 28). No lot table exists; a lot is `(documento_id, coalesce(lote,
  '-'))`.
- Lots without a readable CPV list: 0 of 1,541.
- No CPV taxonomy table is loaded (`information_schema.tables` matching `cpv|taxo|codig|nomenc`
  is empty), and `storage/04-taxonomias.md` keeps CPV "stored verbatim, never mapped to
  `finalidad`". The only labels are BOE's own, one per line of `cpv_raw` (`NNNNNNNN etiqueta`).
  Each of the 49 codes has exactly one label. Nothing in the data names the 40 divisions.
- Double counting by division: 272 rows touch 2 to 7 divisions, so euros per division add up to
  more than the real total of €2,029,756,308.06 over 1,541 lots. By division (lots /
  announcements / euros): 50 is 270 / 217 / €264.8M; 45 is 126 / 106 / €439.2M; 30 has the most
  money, €467.3M over 49 lots.

### The SME mark (`es_pyme`)

- Rows: `true` 882, `NULL` 766, `false` 0 (the CHECK forbids it). Every row has an awardee.
- Announcements: 683 have at least one marked awardee, 555 have none, 29 mix both. Lots: 11 mix
  marked and unmarked awardees.
- Awardees by `clave_adjudicatario(nif, raw)`: 1,065; 616 always marked, 423 never, 26 marked
  in one announcement and not in another. The mark belongs to the (awardee, lot) pair.
- Money by lot: every awardee marked, 845 lots and €349.8M; mixed, 11 lots and €488.3M; none
  marked, 685 lots and €1,191.7M. Summing `importe_adjudicacion` over rows instead counts a
  shared lot once per awardee: one lot with 26 awardees gives €4.94bn on rows against €190M for
  the lot.
- The source wording is `12.13) El adjudicatario es una PYME.` inside each awardee's group.
  683 of the 1,238 current contract announcements in `l0_documentos` contain it, exactly the 683
  with a `true` row, and a case-insensitive `es una pyme` finds no other wording. Of the 555
  announcements with no mark, 509 contain "pyme", and every hit is the bidders' count label
  `Número de ofertas recibidas de PYMEs:` (bid data that storage decision 16 drops). With that
  label removed, 0 of the 555 mention PYME, and "pequeña y mediana" appears in none. The 766
  `NULL` rows are announcements that say nothing about it.

## 2. Decisions

"Reversible" means a later migration or a reporter change can undo it without touching data.
`0039` itself becomes irreversible when it is applied to 5433 (§3).

### DAb-1 One migration, five pages-only relations; nothing existing changes (irreversible once `0039` is applied)

`0039_cpv_pyme_paginas.sql` creates five views. None is in `pregunta/esquema.VISTAS` or
`TABLAS_DEL_CHAT`, so `texto_del_esquema` never lists them and the fingerprint stays, as A5 did
with its three views (DA5-1) and A6 with `v_retraso_convocante` (DA6-1). The pages role reads them
through `RELACIONES_PAGINAS` and the generated block of `despliegue/roles_demo.sql`.

| relation | grain | columns | read by |
|---|---|---|---|
| `v_cpv_anuncio` | one row per current announcement and published code | `documento_id, cpv_codigo, cpv_etiqueta` | the two views below, `ficha` |
| `v_adjudicacion_pyme` | one row per `v_adjudicacion` row | every `v_adjudicacion` column, then `es_pyme` | `v_metrica_pyme`, `v_cobertura_paginas`, `ficha` |
| `v_metrica_cpv` | one row per published code, plus one for lots with no readable code | `libro, cpv_codigo, cpv_etiquetas, anuncios, lotes, euros` | `metricas`, `/metricas` |
| `v_metrica_pyme` | one row per buyer (`nif_organo`) | `libro, nif_organo, contratos, contratos_pyme, lotes, lotes_pyme, euros, euros_lotes_pyme, euros_lotes_mixtos` | `metricas`, `/metricas` |
| `v_cobertura_paginas` | one row per companion figure | `libro, figura, ventana, numerador, denominador, poblacion` (the columns and types of `v_cobertura`) | `metricas`, `ficha` and their pages |

`v_adjudicacion`, `v_cobertura`, `v_periodo`, `v_anuncio_publicado` and `contrato` are read and
never altered. The chat-blindness test of this unit (`TestElChatNoVeLoQueAnade0039`) compares the
chat's schema text before and after `0039`, in the shape of A5's and A6's tests.

The two helper views exist so that each join has one definition. Three readers need the SME
mark per award (the metric, its companion and `ficha`), and three need an announcement's codes
and labels. Written inline, each would carry its own copy of the join key or of the label rule,
and copies diverge silently.

### DAb-2 The companions live in `v_cobertura_paginas`, outside `v_cobertura` (reversible)

The A2/A3 design (DA-4) requires two companions whenever CPV or the SME mark is served: `lote sin
CPV legible` and `adjudicatario sin marca PYME`. They cannot go in `v_cobertura`:
`tests/pregunta/test_figuras_de_cobertura.py` pins its figures to `FIGURAS_DE_COBERTURA`, which
the prompt interpolates, so a new figure there moves the fingerprint. They cannot go inside the
metric views either: `tests/db/test_definiciones_vigentes.py::TestNingunaMetricaDefineCobertura`
forbids a metric from defining a coverage figure (`FILTER (WHERE … IS NULL)` among others), and
the rule is right, because a coverage share has one definition.

So `0039` adds `v_cobertura_paginas`, a second coverage view with exactly `v_cobertura`'s
columns and types, read only by the pages:

| figura | numerador / denominador | poblacion |
|---|---|---|
| `lote sin CPV legible` | lots whose announcement has no row in `v_cpv_anuncio` / all lots | `lotes vigentes` |
| `adjudicatario sin marca PYME` | `v_adjudicacion_pyme` rows with `es_pyme IS NULL` / all rows | `contratos vigentes` |

Both follow the period like `v_cobertura`'s contract rows (`0036`): the same two-arm predicate on
`documento_id`, and `(SELECT marca FROM v_periodo)` appended to the population, so
`metricas.lineas_companeras` files them under `(del periodo)` with no new code. `contratos
vigentes` is the population of the other per-row figures (`adjudicatario sin clave`), and
`lotes vigentes` that of the per-lot ones (`lote sin procedimiento`).

The figure name says "sin marca" and never "no PYME": the source prints no negative, and the
§1 search found no other wording. The `metricas` warning for `v_metrica_pyme` and the `ficha`
note (DAb-4) repeat it in words.

`metricas` prints each figure only after its own block: `lote sin CPV legible` after
`v_metrica_cpv`, `adjudicatario sin marca PYME` after `v_metrica_pyme`, appended to the usual
`compañeras [contratos]:` lines. A map `COMPANERAS_PROPIAS` (view → figures) decides it, and a test
requires that every figure of `v_cobertura_paginas` appears in that map, so a later figure cannot
be left unprinted. The twelve older blocks print the same bytes as today. `ficha` prints both
figures at the end of its coverage block, after the `v_cobertura` rows.

`cobertura` and `/cobertura` keep printing `v_cobertura` only. They are the coverage pages the
chat card mirrors, and adding a second source there is a separate choice; it is listed in §6.

On the web page, the measure bar of `adjudicatario sin marca PYME` is neutral
(`web/forma.ETIQUETAS_NEUTRAS` gains `marca PYME`, which also covers the `ficha` line of DAb-4).
A high share there means the BOE said nothing about those awards, and the alarm colour would
read as "46% wrong". `lote sin CPV legible` keeps the alarm colour: an unreadable
list is a parse defect.

### DAb-3 The `metricas` report (reversible)

- `VISTAS` gains `v_metrica_cpv` and `v_metrica_pyme`, in that order, right after
  `v_metrica_procedimiento` and before `v_metrica_ruta`: they describe contracts by an attribute
  of the announcement or award, as the procedure mix does. Both have `LIBROS` `("contratos",)`
  and the same entries in `pregunta/libros.LIBRO_DE` (its test requires it).
- `COLUMNAS`: the columns of DAb-1 after `libro`, ordered `euros DESC NULLS LAST` then the key.
- `PARES` for `v_metrica_pyme`: `pyme = contratos_pyme/contratos`, `lotes_pyme =
  lotes_pyme/lotes`, `euros_pyme = euros_lotes_pyme/euros`, `mixtos = euros_lotes_mixtos/euros`.
  `v_metrica_cpv` has no pair: a share of one code over all lots would invite a sum to 100%,
  and the codes overlap.
- A warning sits between each new header and its rows, as `AVISO_PRIORIDADES` does for
  `v_metrica_composicion`. A dict `AVISOS` replaces the single `if`, and the composición text
  stays byte-identical. `AVISO_CPV` says that an announcement with several codes counts under
  each, so `anuncios`, `lotes` and `euros` do not add across rows, and that the one-per-lot totals
  are in `v_metrica_procedimiento`. `AVISO_PYME` says that `pyme` counts awards whose
  awardee carries «El adjudicatario es una PYME.» in the announcement, that the BOE prints no
  "no" so for an unmarked award the announcement does not say it of that awardee (the mark is
  each awardee's, and one announcement can mix marked and unmarked awardees), and what
  `lotes_pyme` and `mixtos` mean.
- `Lectura` gains `companeras_paginas`, read in the same `leer_varias` transaction as everything
  else, so the period's `SET LOCAL` reaches it. `lineas_informe` takes it as a required keyword
  argument, as `del_periodo` already is: with a default of `()`, a caller that forgot it would
  print the blocks without their companions.
- `TABLAS_EXIGIDAS` gains `v_metrica_cpv`, `v_metrica_pyme` (through `VISTAS`) and
  `v_cobertura_paginas`. It does not list the two helper views: the metrics read them with their
  owner's rights, and that list is the pages role's grants.
- The money label stays where it is: `_informar` prints `ETIQUETA_COMPROMISOS` once after the
  report, and `/metricas` carries it from `base.html`.

### DAb-4 The `ficha` lines (reversible)

`ficha` keeps every line it prints today, in the same order and with the same bytes, and adds
lines only inside the contracts block of a recipient with at least one current contract, after the
`compartidos` lines, and in the coverage block. For the plan's seeded recipient `A08435356`
(four awards in four announcements, three of them marked):

```
   qué se compró, por código CPV del anuncio (3 filas)
   cpv_codigo · cpv_etiquetas · anuncios · lotes
   45000000 · Trabajos de construcción · 2 · 2
   50700000 · Servicios de reparación y mantenimiento de equipos de edificios · 1 · 1
   71000000 · Servicios de ingeniería · 1 · 1
   un anuncio con varios códigos cuenta en cada código; estas filas no se suman
   adjudicaciones con marca PYME: 3/4 = 75.000%  [sus contratos vigentes]
   sin marca: el anuncio no dice si el adjudicatario es PYME; el BOE no publica un «no»
   marca PYME por adjudicación (4 filas)
   documento_id · lote · marca_pyme
   BOE-B-2025-9303 · 2 · sin marca
   BOE-B-2025-9301 · - · sí
   BOE-B-2025-9307 · - · sí
   BOE-B-2025-9304 · 1 · sí
```

- What was bought: one row per code over the recipient's awards (`v_adjudicacion` joined to
  `v_cpv_anuncio` by `documento_id`), with `anuncios` (distinct announcements) and `lotes`
  (awards: for one recipient, the lots they won; `0034` (d) names per-code counts `anuncios` and
  `lotes`, never "contratos"), ordered by `lotes` then `anuncios`, both descending, then the code. A code with
  two BOE labels prints both, joined by ` | `, as in the metric. Awards whose announcement has no
  readable code fall into a row `- · -`. No euros: the block already prints the recipient's own
  money per announcement, and a per-code sum would repeat it under every code.
- The SME mark: one line pairing the marked awards with all of them, in the house's `n/d = %`
  form, so the page draws it as a measure. The `sin marca:` line follows only when some award is
  unmarked. The per-award list follows only when the awards disagree (some marked, some not):
  when all agree, the pair already says what each award carries. 26 awardees on 5433 are in that
  case (§1). The list is ordered as `por anuncio` is (`importe_propio DESC NULLS LAST`, then
  `documento_id`, `lote`).
- The coverage block gains the two `v_cobertura_paginas` rows after the `v_cobertura` ones, in
  `cobertura.lineas`' form (`contratos/lote sin CPV legible: n/d = %  [lotes vigentes]`).
- `BloqueContratos` gains `por_cpv` (default `()`), `con_marca_pyme` (default `None`) and
  `marca_por_adjudicacion` (default `()`); `Ficha` gains `companeras_paginas` (default `()`).
  With the defaults, `lineas_ficha` prints exactly today's lines; `leer_ficha` always fills them.
  `con_marca_pyme` is `None` by default so that a block built without reading prints no SME line,
  where `0` would print a false `0/n`.
- `ficha.TABLAS_EXIGIDAS` gains `v_adjudicacion_pyme`, `v_cpv_anuncio` and `v_cobertura_paginas`;
  `RELACIONES_PAGINAS` stays the union of the five commands' lists
  (`tests/web/test_app.py::test_la_lista_de_las_paginas_es_la_union_de_sus_comandos`).
  `ficha` remains a pages-only reader: the chat does not run it.

### DAb-5 A base without `0039` stops and names it (reversible)

`db/migraciones.MIGRACION_DE_RELACION` maps the five relations to `0039`. On a base without it,
`metricas` and `ficha` exit 2 naming each with `(migración 0039)`, and `/metricas` and `/ficha`
answer 503 with the same names. That is what `metricas` did without `0035` (A5) and `retrasos`
without `0038` (A6).

Two partial-base tests of `ficha` stop testing what they say: a base at `0017` or `0028` now
lacks the `0039` relations, and the table check names those before the function check runs. The
plan rewrites them: the `0018` one drops `buscar_entidades(text)` from a full base, as the `0024`
one already does; the `0028` one asserts that the `0039` relations are named; and a direct test
of `lectura.exigir_funciones` on a `0028` base keeps the pin that the `0029` function is named with
its migration. `tests/comandos/test_metricas.py::TestSinLaMigracionDeA8b` can no longer reach its
"no period, the usual report" arm on a base without `0036` (such a base lacks `0039`); it is
rewritten to expect exit 2 with the `0039` names, and `0036`'s period check stays tested through
`cobertura`.

### DA2b-1 An announcement's codes and labels: `v_cpv_anuncio` (reversible until `0039` is applied)

One row per (current announcement, code) from current `contrato` rows:

- The codes come from `cpv_codigos`, the parsed list. An announcement whose list is `NULL` (an
  unreadable line, or no element) has no row, and that absence is what `lote sin CPV legible`
  counts.
- A code repeated inside one list yields one row (`DISTINCT ON (documento_id, cpv_codigo)`):
  `0034` keeps duplicates in `cpv_codigos`, and without this a lot would count twice under one
  code. None today (§1); the parser allows it.
- The label is the text after the first line of `cpv_raw` that starts with the code and a space:
  `substring(cpv_raw FROM '(?n)^' || cpv_codigo || ' (.*)$')`, where `(?n)` makes `^`, `$` and `.`
  work line by line. The code is eight ASCII digits by the parser's rule (`_LINEA_CPV`), so it
  needs no escaping inside the pattern. If two rows of one announcement ever gave two labels for
  a code, `DISTINCT ON` keeps the lowest in `COLLATE "C"`, so the choice never depends on the
  database's collation.
- If an announcement's rows ever disagreed on their lists (0 today), its codes are the union.

### DA2b-2 Group by the published code, not by division (reversible)

`v_metrica_cpv` has one row per code as the BOE published it: 49 rows on 5433. Grouping by
division would merge each group-level code (374 occurrences) into its division and drop the
information the BOE gave. A division row would also need a name, and only the division-level
codes that some announcement published carry one; this repository holds no CPV table, and
storage decision 12 keeps CPV verbatim. A division rollup can come later as a reporter or view
change, labelled only where the data names the division.

### DA2b-3 `v_metrica_cpv`: anuncios, lotes and euros per code, never added across codes (reversible)

The shape of `v_metrica_procedimiento` (S6b): `anuncios` is `count(DISTINCT documento_id)`,
`lotes` is `count(*) FILTER (WHERE representa_al_lote)`, `euros` is `sum(importe_lote) FILTER
(WHERE representa_al_lote)`, over `v_adjudicacion` rows joined to `v_cpv_anuncio` by
`documento_id`. Within one row each lot counts once, because `v_cpv_anuncio` has one row per
(announcement, code). `cpv_etiquetas` is `string_agg(DISTINCT cpv_etiqueta, ' | ' ORDER BY
cpv_etiqueta)`, like `procedimientos_raw`. The lots without a readable code form one row with a
`NULL` code (a `LEFT JOIN`), as `v_metrica_procedimiento` keeps its `NULL` procedure; on 5433 that
row does not exist.

The euros column stays. A reader's first question about CPV is how much went to works,
services or supplies of a kind, and leaving it out sends that reader to add lots by hand, which is
worse. The column is the money of the lots whose announcement lists the code. An announcement with
two codes puts the same lot under both, so `anuncios`, `lotes` and `euros` do not add across
rows: 152 of the 1,238 announcements list more than one code on 5433. The view's header comment,
`AVISO_CPV` and the `COLUMNAS` comment say so. The one-per-lot totals are
`v_metrica_procedimiento`'s. No column sums money across one announcement's codes, which is the
rule of `0034` (d).

The view takes `0037`'s contract period predicate on the `v_adjudicacion` rows (a scalar
subquery on `v_periodo`, never a join), so a lot enters or leaves whole.

### DA3b-1 The mark per award: `v_adjudicacion_pyme` (reversible until `0039` is applied)

`v_adjudicacion` plus `contrato.es_pyme`, joined on the key of `contrato_vigente_unico`:
`documento_id`, `coalesce(lote, '-')` and `clave_adjudicatario(nif_adjudicatario,
adjudicatario_raw)` on both sides, with `k.valid_to IS NULL`. That index makes the match unique,
and `adjudicatario_raw` is `NOT NULL`, so the key is never `NULL` and every `v_adjudicacion` row
finds exactly its own `contrato` row: the view has as many rows as `v_adjudicacion`, a masked or
lower-case NIF included. `clave_adjudicatario` keeps its single definition (`0029`); the mask
predicate stays in `v_adjudicacion` alone (`a.*` carries `adjudicatario_sin_clave`).

### DA3b-2 `v_metrica_pyme`: per buyer, a lot is "PYME" only when every awardee is marked (reversible)

One row per `nif_organo` over rows with a buyer (rows without one are `v_cobertura`'s `contrato
sin comprador`, 0 on 5433), aggregated in two steps: first per lot, then per buyer.

- `contratos` counts awards (rows) and `contratos_pyme` the marked ones (`count(*) FILTER (WHERE
  es_pyme)`). The pair `pyme = contratos_pyme/contratos` is the share of awards the BOE marks.
- `lotes` counts lots; `lotes_pyme` counts lots in which every awardee is marked, written as
  "marked awards = awards of the lot". `bool_and(es_pyme)` would be wrong: `bool_and` skips
  `NULL`, so a lot with one marked and one silent awardee would read as all marked.
- `euros` is the buyer's lot money, each lot once (`sum(importe_lote) FILTER (WHERE
  representa_al_lote)` inside the per-lot step). `euros_lotes_pyme` is the money of the
  all-marked lots and `euros_lotes_mixtos` that of the lots with some marked and some not, each
  `coalesce(…, 0)`: zero there means "looked, none", and `metricas._cuota` would print a `NULL`
  numerator as `sin clave`, which is false here. The rest of `euros` belongs to lots with no
  marked awardee. That remainder is not a column: it would be a share of what is missing, which
  belongs to coverage, and its awards are already counted by `adjudicatario sin marca PYME`.
- A mixed lot's money is neither SME nor non-SME: one lot holds €488.3M of the €2,029.8M on 5433
  (§1), which is why it has its own column and pair.
- `importe_adjudicacion` is never summed over rows: a shared lot repeats it per awardee (§1).
- Every column adds across buyers, since each lot has one buyer.
- `NULL` is never read as "not an SME". The view counts what the source marked and nothing else.

The view takes the same contract period predicate as `v_metrica_cpv`.

### DA3b-3 The SME companion counts silence; the wording-drift guard is not built (reversible)

`pendientes.md` A3 says the companion "should also count unlabelled awardee pairs that are not
the sentence", so that a change in the BOE's wording could not pass as silence (§58's review).
That count needs the parser to keep unlabelled pairs, or a pass over L0: a parser bump and a
re-projection, which this unit excludes. §1 measured the risk on everything loaded: 0
announcements word it otherwise. The companion counts `es_pyme IS NULL` rows, and the guard stays
in `pendientes.md` for the first load of new months.

## 3. Irreversible: `0039` and owner action O-9

`0039` is frozen the first time anything applies it to 5433. It is written here and not applied.
Applying it is a new owner action, O-9 in `pendientes.md`, in the steps O-8 used for `0038`:

1. a `pg_dump` of 5433 into `despliegue/datos/`, kept beside the pre-`0038` one;
2. `migraciones.aplicar` on 5433, then on the demo copy (5434); it adds five views and needs no
   re-projection;
3. `despliegue/roles_demo.sh` re-run on 5434, whose generated block now grants on the five views
   (the script stops at the first missing relation);
4. `metricas`, `ficha`, `/metricas` and `/ficha` checked (exit 0, HTTP 200), and the chat's
   fingerprint still `27f0f04ff1fd`;
5. `0039`'s line added to `CONGELADAS` in `tests/db/test_migraciones_congeladas.py`, with any
   text check on its SQL deleted in the same change.

Until O-9, `metricas` and `ficha` exit 2 on 5433 naming the `0039` relations, and once the web
runs this code `/metricas` and `/ficha` answer 503 on 5434. That gap is longer than A5's or A6's
was, because `/ficha` is one of the demo's main pages. Merging and applying on the same day
avoids it; whether to merge before applying is the owner's call.

## 4. What the tests fix

- Each new view on a seeded database, every figure computed by hand in the plan: codes and labels
  per announcement (a duplicate code once, a label on the second line, an unreadable list absent,
  a closed version absent); one `v_adjudicacion_pyme` row per `v_adjudicacion` row with its own
  mark, a masked NIF included; `v_metrica_cpv` with an announcement under two codes and the `NULL`
  row; `v_metrica_pyme` with an all-marked, a mixed and an unmarked lot, a shared lot, and a row
  without a buyer; both companions; all of it with no period, January and February.
- The monthly figures of `v_metrica_pyme` add up to the figures without a period; those of
  `v_metrica_cpv` do not need to, and the sum of its `lotes` exceeds the real lot count on the
  seed.
- `v_cobertura_paginas` has `v_cobertura`'s column names and types, and every figure in it is in
  `metricas.COMPANERAS_PROPIAS`.
- The catalog rules: fourteen metrics, each reads the period with scalar subqueries, the
  `DISTINCT ON` tie-break of `v_cpv_anuncio` is in `COLLATE "C"`.
- The chat's schema text is identical with and without `0039`, the generated grant block holds
  exactly one line per new relation, and the fingerprint test stays green.
- The report: the two blocks after `v_metrica_procedimiento` with their warnings, pairs and their
  own companion, the twelve older blocks unchanged, the period split of the companions.
- `ficha`: today's lines unchanged when the new fields are at their defaults; the new lines for a
  mixed, an all-marked and an unmarked recipient; the two companions in the coverage block.
- `metricas` and `ficha` without `0039` exit 2 naming each relation with its migration.
- The web pages render the new blocks (tables, measures, warnings) with the pages role.
- Each new test seen red under one mutation, the file restored byte-identical.

## 5. Expected on 5433 after O-9

From §1, to be confirmed on a clone before O-9:

- `v_cpv_anuncio` 1,451 rows over 1,238 announcements and 49 codes; `v_adjudicacion_pyme` 1,648
  rows, `es_pyme` `true` in 882.
- `v_metrica_cpv` 49 rows and no `NULL` row; its `anuncios` add to 1,451; its `lotes` add to at
  least 1,541 and its `euros` to at least €2,029,756,308.06 (by how much was not measured at code
  level).
- `v_metrica_pyme` one row per buyer, 185 of them (A5 design §1, the same 1,648 rows); summed over
  rows, `contratos` 1,648, `contratos_pyme` 882, `lotes` 1,541, `lotes_pyme` 845, `euros`
  €2,029,756,308.06, `euros_lotes_pyme` about €349.8M and `euros_lotes_mixtos` about €488.3M (the
  exact cents go in the PROGRESS entry).
- `v_cobertura_paginas`: `lote sin CPV legible` 0/1,541 `[lotes vigentes]`, `adjudicatario sin
  marca PYME` 766/1,648 `[contratos vigentes]`.
- `metricas` prints fourteen blocks; the twelve older ones match `main`'s output byte for byte.

## 6. Not done here

- The chat: CPV and the SME mark in `v_adjudicacion` or in any chat relation, which moves the
  fingerprint and needs C8 (the re-bake and re-scoring of the chat model, the owner's call).
- `cobertura` and `/cobertura` printing `v_cobertura_paginas`.
- A division-level CPV rollup, and any CPV label not published by the BOE.
- The detailed eight-digit codes of the free-text `Códigos CPV` block (90.6% of announcements,
  per lot in 257): still not stored, as the A2/A3 design left them.
- The wording-drift guard for the SME mark (DA3b-3).
- CPV or the SME mark in `buscar`, in the per-buyer concentration views, or by period in the
  ficha.
