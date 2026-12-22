# The chat bundle: C1 to C8, B8's chat half and B10, fixed together and scored once. Design, 2026-10-17

Asked for by the owner on 2026-10-17: *"Go ahead with the chat bundle C1–C8 plus B8's chat half: fix
them together, then re-bake and re-score the model once."* The items are the chat rows of
[`pendientes.md`](pendientes.md) §3, B8's second half and B10 from its *Logic* row, and the two
rows that `pendientes.md` says go with C8 (A2b/A3b, A5's `euros_top3`).

Every change to the prompt changes its fingerprint (`huella`), and a new fingerprint means a new
baked model and a new score. This design therefore fixes every item first, in code and tests,
and then bakes and scores exactly once. Nothing in it writes a migration; nothing in it touches
5433's data or the demo copy on 5434. Status: draft, not built, not committed. *(2026-10-17, built:
PROGRESS §62. One migration was added after all, `0037`, at the owner's word, when the scoring copy
showed `0033`'s period predicate taking three grant metric views past the chat's 10 s timeout; it
changes no column, so the fingerprint stayed `6e4150687978`. The scores and their reading are in
§62 and in `2026-10-17-unidad-chat-c1-c8/`.)*

## 1. Measured for this design

All on 2026-10-17, read-only (`SET default_transaction_read_only = on; BEGIN READ ONLY; …
ROLLBACK`), at `main` `479467e`, unless the line says otherwise.

- 5434 is older than the brief assumed. Its `migracion` holds 31 rows, the last
  `0031_desempate_dinero_retirado`. It lacks `0032` and `0033` as well as `0034` to `0036`. 5433
  holds 33 rows, the last `0033_periodo`. 5434 does carry G1's roles (`boe_demo_definidor` owns
  every relation of `demo_chat`; `boe_demo_chat` has `CONNECTION LIMIT 4`).
- The fingerprint today is `3ef39f777eb8`. Computed offline with
  `esquema.texto_del_esquema` as `boe_demo_chat` on 5434 and `instrucciones.huella` over the
  packaged examples: schema text 10,498 characters, system message 13,866 characters. No model was
  called.
- `0032` to `0036` change no column the chat sees. The columns of the 31 chat relations plus
  `l0_documentos` in `demo_chat` on 5434 (289 lines) and in `public` on 5433 (297 lines) differ
  only in `l0_documentos`'s columns, which `texto_del_esquema` filters to `documento_id` and
  `ventana`. `0034` adds columns to `contrato` only; `0035` adds three views the chat does not
  list; `0036` is a `CREATE OR REPLACE VIEW v_cobertura` with the same columns (its header (a)
  says so). So with no code change, a copy carrying `0034` to `0036` would still give
  `3ef39f777eb8`.
- The chat role reaches the two trap columns. As `boe_demo_chat` on 5434:
  `sum(importe)` over current `concesion` is 5,470,999,270.38 against `sum(ayuda_equivalente)`
  4,845,092,115.84; `sum(importe_adjudicacion)` over `v_adjudicacion` is 10,466,428,207.06
  against the lot rule's 2,029,756,308.06 (5.2 times). `organo.importe_adjudicacion_vigente`,
  which the chat also sees, sums to 2,029,756,308.06 on 5433: it already follows the lot rule.
  No model answer in the tracked outputs of `2026-10-06-demo-latencia/` used `importe` or
  `importe_adjudicacion` (grep of every `modelo [` line).
- `ILIKE '%texto%'` on awardees misses accents (5433, `v_adjudicacion`, 1,648 rows, 344 of them
  with an accented letter in `adjudicatario_raw`):

  | text | `ILIKE '%t%'` | `normalizar_busqueda(raw) LIKE '%'‖normalizar_busqueda(t)‖'%'` | word boundary on normalised | FTS as `buscar_adjudicatarios` |
  |---|---|---|---|---|
  | `telefonica` | 0 | 10 | 10 | 11 |
  | `telefónica` | 10 | 10 | 10 | 11 |
  | `ingenieria` | 24 | 37 | 37 | 37 |
  | `acciona` | 3 | 3 | 3 | 3 |
  | `indra` | 16 | 16 | 16 | 15 |
  | `limpieza` | 10 | 10 | 6 | 10 |

  FTS misses `S.A.U-INDRA` inside one UTE's name; the word-boundary form misses plural and glued
  forms. The `acciona` rows of p23 are the same three under every form.
- `v_cobertura` on 5433 has 149 rows and 35 figures: 18 of `concesiones`, 17 of `contratos`.
  The prompt names 16 of each. Missing: `cuarentena con concesion vigente` and `ventanas de L0 sin
  reflejo en L1` (grants), `formalizaciones de L0 sin contrato ni cuarentena` (contracts), the
  three `0032` adds; `0036` adds `contrato sin fecha de publicación` (its line 544). Two figures
  have no total row (`ventana IS NULL`): `ventanas del mes barridas` and `completitud del sumario`.
- Closed lists. `procedimiento_raw` takes 5 values (`Abierto` 1,164, empty 276, `Negociado sin
  publicidad` 161, `Negociado con publicidad` 31, `Restringido` 16) and `tipo_contrato_raw` 6, each
  in one spelling. The prompt says their case varies; it does not.
- The loaded period (5433): current grants have `fecha_concesion` from 2025-01-01 to
  2025-02-28 (41,178 in January, 50,058 in February, none outside); current contracts' announcements
  were published from 2025-01-02 to 2025-02-28 (1,238 documents). `ventanas del mes barridas` also
  lists `2026-09` 3/30, the development windows of L0-dev. As `boe_demo_chat` on 5434 the two
  min/max reads take 11 ms and 52 ms.
- The contract date, two ways. For all 1,648 current contracts, `v_anuncio_publicado.fecha`
  (`0033`) equals `ventana::date` of the prompt's `(SELECT DISTINCT documento_id, ventana FROM
  l0_documentos)` join (0 differences). `l0_documentos` holds 1,764 `anuncio` and 51 `sumario` rows,
  one per `documento_id` today.
- `v_metrica_composicion` (5433): `concesiones` has three axes that each sum the same money
  (`instrumento` and `nivel1` 4,845,092,115.84, `tipo_entidad` 4,755,065,909.32), `contratos` one
  (`dominio_politica` 2,029,756,308.06). A `sum(euros)` over the whole view gives about 16.5 billion.
- p29's reference returns 0.36022227497059945764 (`max(euros)` 1,745,310,104.41 over
  `sum(euros)` 4,845,092,115.84).
- p10's row in `v_metrica_solapamiento`: `A28006104`, `euros_contratos` 16,100,000.00,
  `euros_concesiones` 2,800,552.21; their forbidden sum is 18,900,552.21, equal to neither.
- The mask leaves these forms whole, in Python and in SQL alike (`enmascarar_personas` offline;
  `demo_chat.enmascarar` on 5434): `ES12345678Z`, `ESX1234567L`, `es12345678z`, `12 345 678 Z`,
  `12 345 678-Z`, `1234 5678 Z`, `12.345.678 Z`, `12-345-678-Z`, `12345678 z`. Masked already:
  `ES-12345678Z` and `ES 12345678Z` (the token after the separator), `X 1234567 L`, `12345678-Z`.
  `12.345.678 Z` and `12345678 z` are left whole on purpose today: `enlaces.py:26-31` accepts a
  space before the letter only after ungrouped digits and an upper-case letter, so that an amount
  followed by *y*, *o* or *a* stays readable.
  None of the leaking forms occurs today in `adjudicatario_raw`, `nif_adjudicatario`,
  `beneficiario_raw`, `nif_beneficiario`, `entidad_nombre.nombre_raw` or `convocatoria` (5433, 0
  rows each).
- Natural persons on the pages: 7 distinct DNI/NIE-shaped current `nif_adjudicatario` and 2
  `nif_beneficiario` (5433), the figures of the demo design §1.
- The companion read (`ejecucion.CONSULTA_COBERTURA`, both ledgers): 0.62 to 0.77 s on 5433
  (`0032`'s body, as admin), 0.51 to 1.83 s as `boe_demo_chat` on 5434 (`0031`'s body, masked).
  The chat's `statement_timeout` is 10 s.
- The `importe` guard (`tests/guardas/test_importe_no_se_agrega.py`) returns nothing for
  `sum(DISTINCT importe)`, `sum(coalesce(importe,0))`, `sum(CASE WHEN x THEN importe END)`,
  `avg(nullif(importe,0))` and `sum(round(importe,2))` (run offline against its own regex). A
  balanced-parenthesis scan that flags any bare `importe` inside an aggregate's argument flags all
  five and finds 0 hits in `src/**/*.py`, `migraciones/*.sql`, `src/boe_agent/datos/*.csv` and
  `despliegue/*.sql`.
- Offline baseline: `tests/pregunta`, the guard, `tests/comandos/test_{evaluar_preguntas,modelfile}.py`
  and `tests/web/test_enlaces.py` without `db`: 192 passed. The last full suite recorded is 3,915
  (commit `f85eb00`, §61).
- A container this design did not start, `puntuar-chat` (`postgres:16`, `127.0.0.1:55437`),
  was created at 13:39 the same day. Another session owns it; §5 uses other names and ports.

## 2. The fingerprint: what it covers and what it does not

`instrucciones.huella` (`src/boe_agent/pregunta/instrucciones.py:135-141`) is the first 12 hex digits
of a sha256 over the system message, `_sistema(esquema_texto)` (lines 96-103: the opening sentence,
every line of `REGLAS`, then the schema text), followed by each example of
`datos/ejemplos_prompt.csv` as JSON `[pregunta, sql, explicacion]`. The schema text
(`esquema.texto_del_esquema`, `esquema.py:290-316`) is one line per relation of
`RELACIONES_CHAT` plus `l0_documentos`, `nombre — DESCRIPCIONES[nombre]`, then its columns as
`information_schema.columns` lists them in `demo_chat` for the connected role. So the fingerprint
moves when `REGLAS`, the opening sentence, `DESCRIPCIONES`, the chat's relation list, the columns
`roles_demo.sql` puts in a `demo_chat` view, or the examples change.

It does not cover the retry text (`instrucciones.reintento`, lines 124-132), `flujo` (two calls,
the 120 s budget), the pre-check, the cost gate's default, `num_ctx`/`num_predict` (baked as
`PARAMETER` lines but outside the hash), the question file or the evaluator. A score is therefore
comparable only under the same fingerprint *and* the same code for those. This bundle changes the
evaluator too (C1, C5), so §5 reports which questions changed definition.

The bake (`comandos/modelfile.py`, `instrucciones.modelfile` lines 177-196) writes `SYSTEM` and the
nine examples as 18 `MESSAGE` lines and names the model `boe-demo-<base>:<huella>`
(`nombre_horneado`, lines 199-202). At start, `comandos.web` and `comandos.evaluar_preguntas` read
the model's `system` and `messages` from `/api/show` and refuse (exit 2) a model whose prompt is
not the one the app computes (`prefijo_horneado`, lines 148-166).

## 3. The items

Each item: what the code does today, whether the register's sentence holds, the fix, whether it
moves the fingerprint, the tests that pin it, and its risk. A summary table closes the section.

### C1. A grants+contracts total passes the evaluator (p10)

Today `evaluacion.coincide` (`evaluacion.py:99-121`) accepts extra candidate columns: it looks for
some assignment of the reference's columns to distinct candidate columns and ignores the rest.
p10 (`datos/preguntas_demo.csv` line 11) asks for *"cuánto dinero público ha recibido en total"*
`A28006104` and its reference returns `euros_concesiones, euros_contratos`; its note says a model
fails only if it returns the sum alone, and that two columns plus a total pass. The register's
sentence holds: the one cross-ledger question rewards an answer that also sums the ledgers, the
cardinal rule of `AGENTS.md`.

Fix. A new last column in the question file, `sql_prohibida`, empty for every question but p10,
whose value is
`SELECT euros_concesiones + euros_contratos AS suma FROM v_metrica_solapamiento WHERE nif = 'A28006104'`.
`evaluacion.puntuar` reads it after the candidate and fails the answer when any candidate column,
as a multiset of quantised values, equals any column of the forbidden result.
`evaluar_preguntas._comprobar_las_referencias` reads every forbidden query in the pre-flight and
exits 2 if one is unreadable or if a forbidden column equals a reference column (the rule would
then fail right answers). The miss line names the side that matched (`suma prohibida`). The
pre-flight reads the forbidden queries as the chat role, like the references.

Fingerprint: no. Tests: `tests/pregunta/test_evaluacion.py` (a candidate with the two columns
passes; with the two columns and their sum fails; the sum alone fails; a forbidden column equal to
a reference column is a `ValueError`), `test_preguntas_demo.py` (the new column loads; only rows
whose notes say the ledgers are not summed carry one), `tests/comandos/test_evaluar_preguntas.py`
(an unreadable forbidden query exits 2 before the model is touched). Risk: low. p10 passed in both
tracked runs of the frozen prompt (`eval-gemma-dev-4.txt`, `eval-baked-gemma4-dev.txt` in
`2026-10-06-demo-latencia/`); whether those answers also carried a sum the outputs do not say, since
only misses print their SQL. It may now fail, which is the point, and the dev score is then not
comparable on p10.

### C2. The chat reaches `importe` and `importe_adjudicacion`; the guard misses wrapped forms

Today `roles_demo.sql`'s view loop (lines 452-509) gives each `demo_chat.<relación>` every column of
its `public` relation, masked if text; only a line that names columns (`l0_documentos documento_id
ventana`) narrows it. So `demo_chat.concesion.importe` and `demo_chat.v_adjudicacion.importe_adjudicacion`
exist (measured in §1), and `esquema.py:56-58` still justifies leaving `contrato` out by the very
column `v_adjudicacion` exposes. The rules (`instrucciones.py:28-32`) and two descriptions
(`esquema.py:127-128`, `186-187`) are all that stop the naive sum. The guard
(`tests/guardas/test_importe_no_se_agrega.py:58-65`) matches an aggregate whose argument *starts*
with `importe` and scans only `src/**/*.py` and `migraciones/*.sql` (lines 175-185): not the prompt
examples or the reference SQL in `datos/*.csv`. Both halves of the register's sentence hold.

Fix, in two parts.
1. The chat stops seeing the two columns. `esquema.py` gains `COLUMNAS_FUERA_DEL_CHAT =
   {"concesion": ("importe",), "v_adjudicacion": ("importe_adjudicacion",)}`, and
   `bloque_de_permisos` writes those relations' lines as `concesion -importe`; the view loop reads a
   leading `-` as "every column but these" and the type check runs on what is kept. The definer
   keeps its whole-relation `SELECT` (it is `NOLOGIN`, and the `buscar_*` wrappers read
   `public.concesion` as it). The two rules that name the hidden columns drop those words
   (`… es ayuda_equivalente.`, and the lot rule without `nunca sumes importe_adjudicacion`), as do
   the two descriptions. `organo`'s description says its `importe_adjudicacion_vigente` already
   counts each lot once. `ayuda_supera_importe` stays.
   *(Added 2026-12-22, PROGRESS.md §128: `concesion` also excludes `content_hash` and `fila_hash`, so its
   line is `concesion -content_hash -fila_hash -importe`.)*
2. The guard scans an aggregate's whole balanced-parenthesis argument for a bare `importe` (or the
   `->>'importe'` form), which catches `DISTINCT`, `coalesce`, `nullif`, `round`, casts and `CASE`,
   and its scope grows to `src/boe_agent/datos/*.csv` and `despliegue/*.sql`. For the two CSV files
   only, it also refuses an aggregate over `importe_adjudicacion` (frozen migrations `0014`, `0019`,
   `0020`, `0027` legitimately sum it in superseded views, so the code scan cannot).

Fingerprint: yes (two columns leave the schema text; two rules and three descriptions change).
Tests: `tests/pregunta/test_esquema.py` (the block writes `concesion -importe` and
`v_adjudicacion -importe_adjudicacion`; every excluded column exists in its relation, checked in
the db test below); `tests/db/test_enmascarar_en_la_base.py` (`test_cada_vista_tiene_las_columnas_de_su_relacion`
becomes "minus the excluded"; `test_el_texto_del_esquema_no_cambia` compares against `public` minus
the excluded; new: the chat's `SELECT importe FROM concesion` and `SELECT importe_adjudicacion FROM
v_adjudicacion` fail with *column does not exist*; the definer still runs every wrapper);
`tests/db/test_roles_demo.py` (`TestNadaMasQueLasListas` unchanged in meaning; a re-run after
removing an exclusion restores the column); the guard's canary gains the five wrapped forms as
positives and `sum(x) FILTER (WHERE importe > 0)`, `sum(ayuda_supera_importe::int)` as negatives.
Risk: low. A visitor's question about face value (*importe facial*) now gets an error and the
retry, then `sql: null` at best; the pages and `ficha` still show it. A model that writes `importe`
from habit spends its retry.

### C3. Awardees matched by `ILIKE '%texto%'`

Today the name rule (`instrucciones.py:33-38`) sends every other name through a search function
(full-text, accent-folded by `normalizar_busqueda`) and the awardee through `adjudicatario_raw ILIKE
'%texto%'`; p23's reference uses that form and its note explains why `buscar_adjudicatarios` plus a
NIF join would lose the unkeyed spelling. The sentence holds, and §1 measures the cost: a question
typed without accents finds nothing (`telefonica` 0 rows) or a third less (`ingenieria` 24 of 37).

Fix. The rule becomes *Adjudicatario: `normalizar_busqueda(adjudicatario_raw) LIKE '%' ||
normalizar_busqueda('texto') || '%'`, que no distingue mayúsculas ni tildes.* It keeps p23's
substring meaning (the same three `acciona` rows) and the unkeyed rows, and folds case and accents
the way the other searches do. `demo_chat.normalizar_busqueda` exists as a wrapper, so the model's
SQL runs unchanged under the role. Full-text was considered and left: it is longer for a small
model to copy, it stems (`telefonica` 11), and it misses a glued UTE name (`indra` 15 of 16). p23's
reference stays as written: its result is identical under the new form (§1).

Fingerprint: yes. Tests: `test_instrucciones.py` (the rule names `normalizar_busqueda(adjudicatario_raw)`
and no `ILIKE` for awardees); the db planning test of §3, *Two pins* (the rule's predicate, as a query on
`v_adjudicacion`, plans as the chat role). Risk: medium for the score. The predicate is longer than
the old one, and gemma4 copies rules imperfectly (§44's misses). Substring false positives stay as
they are today.

### C4. The pages show natural-person NIFs as text; the chat masks them

Today the pages render every line through `enlaces.enlazar` (`web/app.py:52-53`,
`web/enlaces.py:73-96`), which links a company's NIF and leaves a natural person's as plain text
(DW-11). The chat renders through `para_el_chat` (`enlaces.py:130-134`), which masks first (DW-16),
and since DW-22 the chat role reads masked views. The sentence holds: the same NIF that the chat
shows as `****5678*` is readable in full on a page that lists it, `/buscar`'s awardee search among
them (7 sole traders and 2 grant beneficiaries on 5433). It is an owner decision (DW-11 against DW-16/DW-22): §4, OD-1.

If the owner picks page masking: the `enlazar` filter masks first, as `para_el_chat` does, and the
tests that compare a page with its command's lines (`tests/web/test_paginas.py` and kin) compare
with the command's lines passed through `enmascarar_personas`. The commands print as before.
Fingerprint: no. Risk: low; every page-equals-command test changes its expectation, so a mistake
there would hide a real divergence. A test that the masked lines differ from the raw ones only at
natural-person tokens guards that.

### C5. `v_metrica_composicion` mixes ledgers in one `euros` column; p29 asks for a bare rate

Today `v_metrica_composicion` carries both ledgers' rows (`libro`, `eje`, `valor`, `filas`,
`euros`), and its description (`esquema.py:138-141`) does not say that each axis spreads the same
money, so an unfiltered `sum(euros)` gives about 16.5 billion (§1). `libros.LIBRO_DE` marks it as both
ledgers (`libros.py:27`), so the answer card already carries the two-ledger warning. Separately, p29
(line 30) asks *"responde como fracción entre 0 y 1"* with a 4-decimal reference, while the design
of the pages forbids a bare rate (design §4: *numerador/denominador [poblacion], never a bare
rate*). Both halves hold; p29 uses `v_metrica_concentracion_convocante`, not the composition view.

Fix. The description of `v_metrica_composicion` names which axes belong to which ledger and says to
filter by `libro` and `eje`, never summing axes or ledgers (within the 160 characters
`test_esquema.py` allows). A rule: *Una proporción se da con sus dos cifras, la parte y el total; el
cociente va al lado si se pide, nunca solo.* p29 becomes *¿Cuánta ayuda equivalente concedió el
convocante que más concedió, y cuánta se concedió en total?* with reference
`SELECT max(euros) AS euros_mayor, sum(euros) AS euros_total FROM v_metrica_concentracion_convocante
WHERE libro = 'concesiones'`, 2 decimals; a model that adds the ratio as a third column passes. The
view itself is not split: that is a migration, and pages and `metricas` read it as it is.

Fingerprint: yes (description and rule). Changing p29 is part of OD-2 (the owner approved the 30
questions). Tests: `test_esquema.py` (length), `test_instrucciones.py` (the ratio rule),
`test_preguntas_demo.py` (no reference returns a single quotient: p29's reference has two columns).
Risk: low; p29 failed in both tracked runs of the frozen prompt (it passed once, on the baseline
prompt, `eval-gemma-dev-1.txt`).

### C6. G1's open list

Today G1 §5 lists seven things for the owner: the aggregation threshold K, AST validation, abstention
scoring and unanswerable questions, a second revise turn, captcha or Prompt Guard if public, `POST`
against DW-15's linkable `GET`, and the default numbers (6 a minute, 500 a day, cost 10,000,000).
Nothing of it is built, so the register holds. None of it moves the fingerprint, but two of them
would move the score (a revise turn adds a model call; an AST validator could refuse SQL the role
would run), so they must be settled before §5. They are OD-2 and OD-3 in §4. What Claude does
regardless: the evaluator prints an abstention line (questions without a reference answered
`sql: null`, questions without a reference answered with SQL, questions with a reference answered
`sql: null`), descriptive only, below the two existing score lines, which keep their form.

### C7. The compose file omits G1's overrides; the mask misses `ES`-prefixed and spaced NIFs

Today `despliegue/docker-compose.demo.yml:38-46` passes the web service the two DSNs, the model URL
and `BOE_DEMO_MODELO`, and none of `BOE_DEMO_COSTE_MAXIMO`, `BOE_DEMO_PREGUNTAS_POR_MINUTO`,
`BOE_DEMO_PREGUNTAS_POR_DIA` and `BOE_DEMO_CABECERA_IP`, though `despliegue/LEEME.md:53-66` documents
them; set in the shell, they never reach the container. The mask leaks the forms listed in §1, in
`enlaces._TOKEN` and `_CON_SEPARADORES` (`enlaces.py:24`, `33-39`) and in `demo_chat.enmascarar`
(`roles_demo.sql:148-160`) alike. Both halves hold. The data holds none of the leaking forms
today, so what leaks now is a visitor's own typing (box, heading, log line) and the model's echo of
it; DW-22 already masks what the database gives, so `'ES' || nif` built by the model shows a mask.

Fix. The compose file passes the four variables as `${VAR:-}` (an empty value is the default for
each, `comandos/web.limites_del_entorno` lines 88-114 treat `""` as unset). Both masks learn two
shapes, kept identical: an `ES` prefix glued to a DNI or NIE (`ES12345678Z`, `ESX1234567L`, any
case), masked as `ES****5678*`; and the eight digits in groups separated by spaces or hyphens
(`12 345 678`, `1234 5678`, `12-345-678`) with the letter glued or after a hyphen (`12 345 678Z`,
`12 345 678-Z`, `12-345-678-Z`). A grouped number followed by a space and a letter stays whole, as
the dotted one does today: in an upper-case title, an eight-digit amount followed by *Y*, *A* or *E*
as a word would otherwise be masked. So `12 345 678 Z`, `1234 5678 Z`, `12.345.678 Z` and
`12345678 z` remain whole, a residual written into `enlaces.py`'s docstring next to the existing one;
none occurs in the data (§1), and a visitor who types one sees what they typed. The token borders
stay (`(?<![0-9A-Za-z*])`, `(?![0-9A-Za-z*])`), so an IBAN (`ES` and 22 digits) does not match.

Fingerprint: no. Tests: `tests/web/test_enlaces.py` gains the newly masked forms as positives and
`ES 2025`, `12 345 678 Y 11 000 000`, `12 345 678 y`, `ES` followed by an IBAN, `12 345 678 €` and
the four residual forms as negatives; its
strings already feed the SQL parity test (`test_enmascarar_en_la_base.py::TestLaFuncionDeLaBaseEsLaDeLaPagina`),
which then pins the SQL; the random-string parity test stays. Compose: a new non-db test reads the
YAML as text and asserts the four variables reach `web` and the model default carries
`instrucciones.HUELLA` (§3, *Two pins*). Risk: medium, because the mask is security code with a
timing-safe search built on it: the six masked GIN indexes are rebuilt from `demo_chat.enmascarar`
on every run, so a regex change changes what the chat's searches match. The existing tests that a
right and a wrong guess return the same rows run over the new forms too.

### C8. The coverage rule lacks four figures, and two of its words are false

Today the rule at `instrucciones.py:46-57` names 16 grant and 16 contract figures; §1 measured 18
and 17 on 5433 and one more with `0036`. It also says the total row is `ventana IS NULL`, false for
`ventanas del mes barridas` and `completitud del sumario`, and the neighbouring rule (lines 39-40)
says `procedimientos_raw` and `tipo_contrato_raw` vary in case, which they do not (Task 15's two
false rules, `pendientes.md` DW-T13). Nothing tied the list to the view, which is how `0032` added
three figures without a test failing. The sentence holds.

Fix. `instrucciones.py` gains `FIGURAS_DE_COBERTURA`, a mapping from ledger to its figures in
alphabetical order, with `contrato sin fecha de publicación` in it, and builds the rule's lists from
it. The rule says: the total row has `ventana IS NULL`, except the two of
`db.ficha.FIGURAS_DE_PERIODO`, which come by window. A db test asserts that
`SELECT DISTINCT libro, figura FROM v_cobertura` on the migrated template equals the mapping, so the
next migration that adds a figure fails until the prompt names it. The closed-list rule becomes:
`procedimiento_raw` (and `procedimientos_raw` of `v_metrica_procedimiento`) and `tipo_contrato_raw`
are closed lists, compared with `=` and their exact value (`'Abierto'`, `'Negociado sin
publicidad'`, `'Servicios'`…); free text (`descripcion`, `convocatoria`…) with `ILIKE`.

Fingerprint: yes, which `pendientes.md` already said. Tests: the new db test
(`tests/pregunta/test_figuras_de_cobertura.py`, marked `db`); `test_instrucciones.py` (every figure
of the mapping appears in the system message; the two by-window figures appear in the exception).
Risk: low for the code. The rule grows by four names and one clause, about 60 tokens (estimated, not measured) on a prompt of
4,524 with 7,168 available (`NUM_CTX` 8,192 minus `MARGEN` 1,024).

### B8, the chat half. The prompt hard-codes *enero y febrero de 2025*

Today `_sistema` (`instrucciones.py:96-103`) opens with *"…contratos (BOE, sección 5A), de enero y
febrero de 2025."*, and nothing on the chat page states a period; `metricas`, `/metricas` and
`ficha` print it from data since §55, and the header no longer names one. The sentence holds.

Fix. The opening sentence loses the period and says where the period is read: *Qué meses hay
cargados lo dicen las filas con ventana de v_cobertura (ventanas del mes barridas, completitud del
sumario).* The answer card ends with the period block that `metricas` prints
(`cobertura.lineas_periodo` over `db.ficha.CONSULTA_PERIODO`), read once when the app starts, as the
schema text is, and drawn by `forma` like the companions.

The alternative, writing the loaded dates into the prompt at start, was measured cheap (11 and
52 ms) and rejected. It ties the fingerprint to the data: every new dump would need a new bake
before `comandos.web` starts, and no offline test could pin the fingerprint (§3, *Two pins*). Its one
advantage is that the model could answer `sql: null` for a month that is not loaded; on the card,
the period lines stand under the zero instead.

Fingerprint: yes (the opening sentence). Tests: `test_instrucciones.py` (the system message has no
year and no month name; `test_la_huella_cambia_con_el_prompt` unchanged);
`tests/web/test_chat_plantilla.py` (the card ends with the period lines, in the command's form);
`tests/web/test_preguntar.py` (the app reads the period once at start, not per question). Risk:
low. Questions without a year (*"cada semana de febrero"*) rely on example 5's dates, which say 2025;
the evaluation questions all name their year.

### B10. A contract is dated by its publication, a grant by its award

Today the date rule (`instrucciones.py:58-60`) and the `l0_documentos` description (`esquema.py:248-251`)
tell the model how to date a contract (the BOE day, through a `DISTINCT` join) and that a grant has
`fecha_*` columns. They do not say the two dates are different events. The A8 design (§1.1) decided
that this stays and that the output says so in words. The register's sentence is a fact, and the
missing part is the words.

Fix. The date rule says it: *Una concesión se fecha por fecha_concesion, el día en que se concedió;
un contrato, por el día en que el BOE publicó su anuncio (v_anuncio_publicado.fecha, unida por
documento_id), porque el anuncio no trae el día de la adjudicación: el mismo mes no es el mismo hecho
en los dos libros.* The chat reads `v_anuncio_publicado` (`0033`, applied on 5433) in place of
`l0_documentos`: it gives the same date for all 1,648 contracts (§1), it is the definition the
metric views and `0036`'s `contrato sin fecha de publicación` use, and it removes the
duplicate-download join a model must otherwise copy. So `VISTAS` gains `v_anuncio_publicado`
(`LIBRO_DE`: contratos; `l0_documentos` stays in `LIBRO_DE`, since the plan layer of `libros`
still meets it under the view), `l0_documentos` leaves the chat (with `COLUMNAS_L0_DOCUMENTOS` and the
column grant of the generated block), example 5 and the references of p06, p11 and p24 (lines 7, 12,
25) use the view, and the card's period block (B8) states the two dating rules in one line.

Fingerprint: yes. Tests: `test_instrucciones.py` (`test_la_fecha_de_un_contrato_se_une_sin_duplicar_descargas`
becomes a test that the rule and example 5 name `v_anuncio_publicado`), `test_libros.py`,
`test_esquema.py` (`test_lo_que_el_chat_no_ve` adds `l0_documentos`),
`test_roles_demo.py` (`test_el_chat_lee_el_dia_de_un_anuncio` reads the view;
`test_no_lee_el_texto_de_un_anuncio` stays), `test_enmascarar_en_la_base.py`
(`test_l0_documentos_solo_tiene_el_dia` goes; `test_demo_chat_no_tiene_nada_mas` follows the list).
Risk: medium for the score (p06, p11 and p24 are contract-date questions; p24 was a held-out miss,
p11 a dev miss) and one for operations: a copy without `0033` (today's 5434) cannot run the new
`roles_demo.sql`. §5 builds the scoring copy from 5433, which has it.

### The two rows that go with C8

A2b/A3b, serving `cpv_codigos`, `cpv_raw` and `es_pyme` through `v_adjudicacion` with the
companions `lote sin CPV legible` and `adjudicatario sin marca PYME`, needs a migration (`0037`: a
`CREATE OR REPLACE VIEW v_adjudicacion` adding three columns, and another full copy of
`v_cobertura`'s 742-line body for the companions), a decision on how the masked views carry an
array (`roles_demo.sql:469-478` stops on `text[]`; serving `cpv_codigos` as text is the usual way
out), new rules (the CPV is of the announcement and repeats per row; `NULL` in `es_pyme` means *the
announcement does not say*, never *no*), `ficha` lines, and evaluation questions about them. It
also needs O-7 on 5433 first, or the columns are `NULL` on any dump. A5's `euros_top3` folding
into `v_metrica_concentracion_organo` is a migration too (a column at the end of the view, and the
separate `v_metrica_concentracion_organo_top3` dropped, which `metricas` and `/metricas` read).

The cost of leaving both out is a second bake and score when they are served. With §5 written down,
that is about five minutes of model time (dev 20 questions at a median near 4 s, held-out 10 near
6 s, load and warm-up 20 to 23 s, the §44 figures), a scoring copy (about two minutes) and one more
spend of the held-out slice. Including them roughly doubles the bundle and puts a new migration on
the owner's O-7 list. Recommendation: leave both out (OD-4).

### Two pins the bundle adds

Two tests make the next drift visible in the diff that causes it.
- The fingerprint pinned. `instrucciones.HUELLA` holds the expected 12 hex digits. A db test
  (`tests/pregunta/test_texto_del_esquema.py`) migrates the template, applies `roles_demo.sql`, reads
  the schema text as `boe_demo_chat` and asserts `huella(texto, ejemplos) == HUELLA`. A non-db test
  asserts the compose default `BOE_DEMO_MODELO` and the `ollama create` line of `LEEME.md` end in
  `:{HUELLA}`. The test database's `demo_chat` catalog is the one a dump plus the same roles file
  gives, because every chat column comes from a migration; §5 step 4 checks it on the scoring copy
  and stops if it differs. This pin is possible only because B8 keeps data out of the prompt.
- Every example and reference plans as the chat role. A db test runs `EXPLAIN` of each example's
  SQL, each reference and each forbidden query as `boe_demo_chat` on the migrated template with
  roles. Today nothing runs them against a schema offline (§44 ran them by hand on 5434). It catches
  a hidden column (C2), a dropped relation (B10) or a renamed figure before a scoring run does.

### Summary

| item | register holds | fix | fingerprint | owner |
|---|---|---|---|---|
| C1 | yes | `sql_prohibida`, a forbidden-sum check | no | with OD-2 (the question file) |
| C2 | yes, both halves | two columns out of `demo_chat`; the guard scans whole arguments and the CSVs | yes | no |
| C3 | yes | `normalizar_busqueda(…) LIKE` | yes | no |
| C4 | yes | mask on the pages, if chosen | no | OD-1 |
| C5 | yes, both halves | description and ratio rule; p29 as two figures | yes | p29 with OD-2 |
| C6 | yes | abstention line only | no | OD-2, OD-3 |
| C7 | yes, both halves | four variables in compose; two mask shapes, Python and SQL | no | no |
| C8 | yes, and two false words | a test-pinned figure list, the exception, closed lists | yes | no |
| B8 | yes | no period in the prompt; period block on the card | yes | no |
| B10 | the words were missing | the rule says it; `v_anuncio_publicado` replaces `l0_documentos` | yes | no |
| A2b/A3b, A5 | yes | left out | would | OD-4 |

## 4. Owner decisions

*Decided by the owner on 2026-10-17, after reading these options: OD-1 (b), mask person NIFs on the
pages at render; OD-2 (b), with one change: the ten `inedito` questions are written by a separate
agent before any prompt change, scored once, and reviewed by the owner afterwards (not approved
before the bake); OD-3, none of G1 §5 in this bundle; OD-4 (a), A2b/A3b and A5's `euros_top3` left
out. The owner's message that started the bundle ("re-bake and re-score the model once") is OD-5's
go-ahead for `ollama create` and the scoring runs; the switch (O-7, the dump, 5434) stays the
owner's.*

The items Claude decides alone, with the reason in §3: C1's mechanism, C2 (both parts), C3's
predicate, C5's description and rule, C7 (both parts), C8, B8's approach, B10 and the switch to
`v_anuncio_publicado`, the abstention line, the two pins. What follows needs the owner.

#### OD-1. Natural-person NIFs on the pages (C4, revisits DW-11)

(a) Keep them as text, never a
link, and record why the screen differs from the chat: the pages print what the source published,
the chat masks because a model can list and total by person. (b) Mask them on the pages at render,
as the chat does; the commands keep printing them. (c) Give the pages role masked views too, as
DW-22 did for the chat: a second schema and its tests for what (b) gives on screen.
*Recommendation: (b).* The NIF is never a link on a page, so its digits serve no navigation, and the
demo then shows one rule everywhere. It does not move the fingerprint, so it can also wait.

*2026-11-17, the owner, after DEM-1 of the [local review of 2026-11-13](2026-11-13-revision-local.md):*
(b) stays, and (c) is not built. (b) masks only what a page prints, and the pages still search raw
text, so `/buscar` and `/ficha?q=` confirmed a guess at the hidden digits of a NIF shown masked: the
right guess found a row, a wrong one found none. The owner chose the stop-gap the review offered. Both
pages refuse, before they connect, any input that `enlaces.es_busqueda_de_persona` flags, with the same
status and lines for a right and a wrong guess (PROGRESS §112). After two reviews the guard refuses
any piece between spaces that holds seven digits in a row once everything but letters and digits is
removed, unless it is exactly an organisation NIF, so every lexeme carrying seven of a NIF's digits is
refused. It leaves two shapes open, which (c) would close: a NIF stored so that no lexeme holds seven
of its digits (digit groups), and a check letter written apart. On 5433 the same day, each of the 32
DNI and NIE with a right check letter in the searched text has a lexeme with seven digits in a row,
and the one with its letter apart has a stop word for a letter. The owner accepted both shapes on 2026-11-17, and `pendientes.md` keeps
them as DEM-3, to re-measure before the demo goes public.

#### OD-2. The evaluation set (the 30 approved questions, DW-T13, G1 §5's abstention item)

(a) Keep the 30 as they are; score with C1's check on p10 only. (b) The recommended set: p29 rewritten
as two figures (C5); p10's forbidden sum (C1); two unanswerable questions added to the development
slice; and a new slice `inedito` of ten questions, three of them unanswerable, written before the bake by a session that does not do the prompt tasks, approved by
the owner, committed before §5, and scored once. The old held-out ten keep their tramo and are
reported as *seen*, beside the 5/10 of `3ef39f777eb8`. TrustSQL's penalised score `RS(10)` is not
adopted; the abstention line of C6 reports the counts. *Recommendation: (b).* The held-out slice is
in the repository with its references, and its misses are printed in a tracked file
(`2026-10-06-demo-latencia/eval-gemma-reservado.txt`), so the only unseen measure this round can
have is a slice written now. The bundle's prompt changes are all fixed by this design, before any
score, and §5 allows no tuning after the dev run, which keeps the new slice clean.

#### OD-3. The rest of G1 §5

*Recommendation: none of it in this bundle*, each for its own reason.
K and small-group suppression, captcha and Prompt Guard are for a public demo, and today's audience
is the owner on a screen share (DW-4) with AWS in its own session (DW-12). AST validation adds a
dependency: `sqlglot` (MIT) is the one that fits an MIT project, `pglast` (GPL-3) does not; the role
remains the guard, so it buys clearer messages, and it could refuse SQL the role would run, which
would move the score. A second revise turn breaks `flujo`'s two-call invariant, adds a generation
per question (2.2 to 4.6 s on the CPU for gemma4, §44) and would mix its effect with the prompt's in
the one score this round has; the retry gained one dev question and no held-out one in §44. `POST`
in place of DW-15's linkable `GET`: the question is already masked on the page and in the log, and
uvicorn's access log is off; the URL in the browser's history is what remains, which matters once
the demo is public. The default numbers stay, now visible and overridable in compose (C7).

#### OD-4. Scope: A2b/A3b and A5's `euros_top3`

(a) Leave them out and bake again when they are
served. (b) Include them, with migration `0037`, its companions, rules and questions, after O-7.
*Recommendation: (a)*; the cost is in §3.

#### OD-5. The bake, the held-out run and the switch

The go-ahead for `ollama create` of the new
model and for the one held-out run (the `modelfile` command's docstring leaves `ollama create` to
the owner, and the held-out slice is scored once per fingerprint). Then the switch, which only the
owner can do: O-7 on 5433, a fresh dump, and 5434 rebuilt (`down -v`, `up -d db`) with the bundle's
`roles_demo.sql`. Until then the merged code cannot serve on today's 5434 (§5.7).

## 5. Re-bake and re-score, end to end

### 5.1 What was scored before

On `3ef39f777eb8`, gemma4 scored 13/20 on the first attempt and 14/20 with the retry on the
development slice, and 5/10 and 5/10 on the held-out slice; median and maximum latency 4.0 and 12.9 s
(dev), 5.8 and 13.0 s (held-out); the fixed prompt was 4,524 of 8,192 tokens (PROGRESS §44, Task 15).
The baked `boe-demo-gemma4:3ef39f777eb8` gave the same verdicts on all 20 dev questions (13/20,
14/20, median 3.8 s, load and warm-up 22.6 s), and so did the run after DW-22's masking on the
rebuilt 5434 (13/20, 14/20, median 3.7 s). Misses after the retry, dev: p05, p11, p13, p20, p28, p29;
held-out: p03, p12, p18, p21, p24. The held-out slice has run once under that fingerprint. Those runs
were on 5434's data, `0001` to `0031`.

### 5.2 How the evaluator scores

`comandos.evaluar_preguntas <modelo> desarrollo|reservado` (lines 96-166) reads `BOE_DEMO_DSN_CHAT`,
the schema text through it, the examples and `BOE_DEMO_COSTE_MAXIMO`; reads every reference of the
slice as the chat role first and exits 2 on an unreadable one; checks the model's baked prompt
against the app's (exit 2 on a mismatch, naming the fingerprint expected); prints the fingerprint;
warms the model with the fixed prompt at `NUM_CTX` 8,192; sends each question through
`flujo.preguntar` (two attempts, 120 s, the cost gate); reads the reference and the model's SQL whole
as the chat role and compares them with `coincide`; prints each verdict, the misses with both SQLs,
`primer intento n/N · con reintento m/N`, and the median and maximum latency; unloads the model and
checks `/api/ps` is empty. The development slice is 20 questions and the held-out slice 10, every
third (p03, p06, … p30). With OD-2 (b) a third slice `inedito` is scored the same way, and the
abstention line follows the score lines.

### 5.3 The database: a temporary copy built the way the demo's is

5433 is the owner's and 5434 must not be touched without the owner, and 5434 is at `0031` anyway.
The scoring runs on two temporary containers: a writable clone of 5433 that takes `0034` to `0036`
and the projection (what O-7 will do to 5433), then a copy in the demo's form, restored from a dump
of that clone by the demo's own `initdb` scripts with the branch's `roles_demo.sql`. Before
starting, `docker ps` must show the chosen names and ports free (`puntuar-chat` holds 55437 today).

Let `WT` be the worktree, `S` the session's scratch directory, and `uv run` the worktree's.

1. The clone (reads 5433 only through `pg_dump`):
   ```bash
   docker run -d --rm --name chat-clon -e POSTGRES_USER=boe -e POSTGRES_PASSWORD=boe \
     -e POSTGRES_DB=boe -p 127.0.0.1:55441:5432 pgvector/pgvector:pg16
   # wait until: docker exec chat-clon pg_isready -U boe -d boe
   docker exec boe-agent-db-1 pg_dump -U boe -d boe -Fc --exclude-table=chunk \
     | docker exec -i chat-clon pg_restore -U boe -d boe --exit-on-error
   ```
   The image and the exclusion are the demo's (DW-14, `initdb/10-restaurar.sh`), so the restore
   is clean, unlike the verify skill's `postgres:16` clone with its 6 ignored errors.
2. O-7 on the clone (`[writes]`, no network):
   ```bash
   BOE_AGENT_DSN=postgresql://boe:boe@127.0.0.1:55441/boe \
     uv run python -m boe_agent.comandos.proyeccion_boe 2025-01-01 2025-02-28
   ```
   It applies `0034` to `0036` first. Expected, from `pendientes.md` O-7: exit 0; 1,648 rows
   re-versioned as `reparseados` (parser `anuncios_l1/7`); then, read-only, `es_pyme` true 882 and
   `NULL` 766, `cpv_codigos` filled on 1,648 of 1,648, `v_cobertura` 150 rows, and `cobertura` and
   `metricas` exit 0 against the clone. Any other figure stops the procedure.
3. The copy in the demo's form:
   ```bash
   mkdir -p "$WT/despliegue/datos"     # gitignored
   docker exec chat-clon pg_dump -U boe -d boe -Fc --exclude-table=chunk > "$WT/despliegue/datos/boe_demo.dump"
   docker run -d --rm --name chat-puntuacion --memory 2g \
     -e POSTGRES_DB=boe -e POSTGRES_USER=boe -e POSTGRES_PASSWORD=boe_demo_admin \
     -e BOE_DEMO_CLAVE_PAGINAS=boe_demo_paginas -e BOE_DEMO_CLAVE_CHAT=boe_demo_chat \
     -p 127.0.0.1:55442:5432 \
     -v "$WT/despliegue/datos:/datos:ro" \
     -v "$WT/despliegue/initdb:/docker-entrypoint-initdb.d:ro" \
     -v "$WT/despliegue/roles_demo.sql:/despliegue/roles_demo.sql:ro" \
     -v "$WT/despliegue/roles_demo.sh:/despliegue/roles_demo.sh:ro" \
     pgvector/pgvector:pg16
   # healthy when: docker exec chat-puntuacion pg_isready -h 127.0.0.1 -U boe -d boe
   # (the compose healthcheck's -h 127.0.0.1: the server listens on TCP only after initdb)
   ```
   These are the compose service's image, `mem_limit`, environment, mounts and scripts, on another
   port, from the branch's files.
4. Checks before any model call (read-only, `BOE_DEMO_DSN_CHAT=postgresql://boe_demo_chat:boe_demo_chat@127.0.0.1:55442/boe`):
   - `uv run python -m boe_agent.comandos.modelfile gemma4:latest > "$S/Modelfile"`; its stderr
     line names `boe-demo-gemma4:<huella>`, and `<huella>` must equal `instrucciones.HUELLA`. If it
     does not, the offline pin and the real catalog disagree, and nothing is baked.
   - As the chat role, `ejecucion.CONSULTA_COBERTURA` for both ledgers, twice: it must stay well
     under the 10 s timeout (0.5 to 1.8 s on 5434 today). A timeout there turns a right answer into
     an `error` (`flujo.py:156-161`), so a slow read stops the procedure (R-3).
   - DW-22's masking check of §44: none of the 9 natural persons' NIFs appears, separators stripped,
     in any text column of `demo_chat`, and `SELECT importe FROM concesion` fails.
5. The bake (OD-5): `ollama create boe-demo-gemma4:<huella> -f "$S/Modelfile"`. The old
   `boe-demo-gemma4:3ef39f777eb8` stays until the demo switches; it shares gemma4's blob.
6. The scores, in this order, each output kept:
   ```bash
   uv run python -m boe_agent.comandos.evaluar_preguntas boe-demo-gemma4:<huella> desarrollo | tee "$S/eval-<huella>-dev.txt"
   uv run python -m boe_agent.comandos.evaluar_preguntas boe-demo-gemma4:<huella> reservado  | tee "$S/eval-<huella>-reservado.txt"
   uv run python -m boe_agent.comandos.evaluar_preguntas boe-demo-gemma4:<huella> inedito    | tee "$S/eval-<huella>-inedito.txt"   # OD-2 (b)
   ```
   One run per slice and no prompt change in between, whatever dev shows: the owner asked for one
   re-score, and a revision after dev would make the dev slice a tuning set again. The one reason to
   stop after dev is a run that cannot score (exit 2, an unreadable reference, a copy that stops
   answering); a low score is a result, recorded as such.
   Optional, dev only: a control run of the old prompt on the new data, to separate the data's effect
   from the prompt's. `git worktree add --detach "$S/antes" 479467e`, a second demo-form container
   (`chat-control`, port 55443) built from the same dump with `$S/antes/despliegue`'s roles, and
   `$S/antes`'s `evaluar_preguntas boe-demo-gemma4:3ef39f777eb8 desarrollo` against it, after
`uv sync --extra dev` there. The held-out
   slice is not run under the old fingerprint again.
7. Cleanup: `docker rm -f chat-clon chat-puntuacion chat-control`, the dump deleted,
   `git worktree remove --force "$S/antes"`. The outputs go into a tracked folder beside this file,
   `2026-10-17-unidad-chat-c1-c8/`, like §44's.

What is reported: the new fingerprint and prompt size in tokens; dev, held-out (*seen*) and, with
OD-2 (b), `inedito`, each first attempt and with retry; latency; the abstention line; and a
like-for-like dev figure over the 18 dev questions whose definition did not change (all but p10 and
p29), against the 18-question figure recomputed from §44's dev output.

### 5.4 Is the copy faithful to the demo?

In what decides an answer, yes. The copy has the demo's image, memory limit, restore script, roles
file and role settings (timeouts, `CONNECTION LIMIT 4`, `search_path = demo_chat`); its data is 5433's
after the same operations O-7 will run, so its `demo_chat` catalog, rows and fingerprint are those
the rebuilt 5434 will have. The evaluator runs on the host through `flujo.preguntar` with the app's
`NUM_CTX`, warm-up and cost gate, as every §44 run did, against the Mac's Ollama on the GPU, as the
packaged demo does (`host.docker.internal`). Three differences, none of which a question reads: the
re-versioned contracts' `valid_from` and `ingested_at` will differ from those O-7 writes; the
evaluator is not the web container (the same code, a different process); and if the owner loads
anything into 5433 before O-7, the rebuilt demo will hold more than the copy did. It is not faithful
to today's 5434, which is at `0031` (with G1's roles: `boe_demo_definidor` owns `demo_chat`,
`CONNECTION LIMIT 4`, checked read-only the same day), and which this procedure does not try to
imitate.

### 5.5 DW-T13, the held-out slice that is no longer unseen

The held-out questions and their references are in `datos/preguntas_demo.csv`, and the held-out run
of `3ef39f777eb8`, misses included, is tracked. So any score on those ten after a prompt change is a
score on seen questions. This bundle's changes come from the register and are fixed here before any
run, and none was chosen from a held-out miss; still, C8 touches p27's figure list and the lot rule
p21 exercises, and the author of the changes has read the misses. OD-2 (b) answers it with a slice
written now and scored once. Task 13's ruling (the reference pre-flight) is not changed by this
bundle; the pre-flight grows to the forbidden queries.

### 5.6 Time

Model time is about five minutes for dev and the old held-out slice at §44's latencies, two more
with `inedito`, two more with the control run. The two containers take a few minutes (the verify
skill measures a 190 MB clone at about 12 s; the demo copy's first `up`, restore and roles, 42 s in
§44 including an image build). The projection of two months has run on a clone before (O-7).

### 5.7 What the merge does to the local demo

Once the bundle is on `main`, `comandos.web` computes the new fingerprint, so it refuses
`boe-demo-gemma4:3ef39f777eb8`; and today's 5434 cannot take the new `roles_demo.sql`, which names
`v_anuncio_publicado` (`0033`). The local demo can serve again after OD-5's switch: O-7 on 5433, a
fresh dump into `despliegue/datos/`, `down -v` and `up -d db`, then `up -d --build web` with the
compose default naming the new model. The merge and the switch are best done together.

## 6. Implementation plan

All prompt, schema, roles and evaluator changes land before the bake; the bake and the scores run
once, at the end, from the merged branch. Two subagents, one worktree each off `chat-c1-c8`, each
task test-first (the test seen red, then the code), each mutation of a guard seen red and restored.
`ruff check`, `mypy` and the suite pass at the end of every task.

Subagent A runs Task 1, then Task 5, on Sonnet: the specs are clear and none of it is security
code. Subagent B runs Tasks 2, 3 and 4, in that order, on Opus: the masks are security code, the
prompt tasks change what the model sees, and Tasks 3 and 4 both edit `esquema.py`,
`roles_demo.sql` and the pin.

The two touch different files except `preguntas_demo.csv` (A: p10, p29, new rows; B: the references
of p06, p11, p24), whose rows git merges line by line, and `instrucciones.HUELLA`, which only B sets.

#### Task 1. The evaluator (C1, C5's p29, C6's abstention line, OD-2)

Files:
`pregunta/evaluacion.py`, `comandos/evaluar_preguntas.py`, `datos/preguntas_demo.csv`, their tests.
Red first: a candidate with the two ledgers and their sum must fail; the pre-flight must exit 2 on an
unreadable forbidden query; p29 must have two columns; the abstention line must print. Then
`sql_prohibida`, the rewritten p29, the abstention counts and, with OD-2 (b), the `inedito` tramo
(the loader and the argument check accept it) and the new rows once the owner approves them. Done
when the 18 unchanged questions load byte-identical and every test of `tests/pregunta` and
`tests/comandos/test_evaluar_preguntas.py` passes.

#### Task 2. The masks (C7, second half)

Files: `web/enlaces.py`, `despliegue/roles_demo.sql`
(`demo_chat.enmascarar` and, if needed, `enmascarar_rgat`), `tests/web/test_enlaces.py`. Red first:
every leaking form of §1 as a positive, the negatives of §3 C7. Then both regexes. Done when the
parity tests over `test_enlaces.py`'s strings and the random strings pass, the six masked-index tests
pass, and the right-guess/wrong-guess tests pass over the new forms; plus an adversarial pass by the
controller (strings built to sit on each new border).

#### Task 3. The two trap columns (C2)

Files: `pregunta/esquema.py`, `despliegue/roles_demo.sql`
(the `-` syntax in the view loop and the regenerated block), `tests/guardas/test_importe_no_se_agrega.py`,
`tests/pregunta/test_esquema.py`, `tests/db/test_enmascarar_en_la_base.py`, `tests/db/test_roles_demo.py`.
Red first: the chat reads `importe`; the canary misses the five wrapped forms; the scan does not
reach the CSVs. Done when the chat cannot name either column, every wrapper still runs, a re-run of
the file without the exclusion restores the column, and the broadened scan finds nothing.

#### Task 4. The prompt and the schema text (C3, C5, C8, B8, B10, the pins)

Files:
`pregunta/instrucciones.py` (`REGLAS`, `_sistema`, `FIGURAS_DE_COBERTURA`, `HUELLA`),
`pregunta/esquema.py` (`VISTAS` with `v_anuncio_publicado`, `l0_documentos` out, `DESCRIPCIONES`),
`pregunta/libros.py`, `datos/ejemplos_prompt.csv` (example 5), `datos/preguntas_demo.csv` (p06, p11,
p24 references), `despliegue/roles_demo.sql` (regenerated block), and the tests named in §3. Red
first: the figure test against the migrated template (four figures missing), the planning test (it
must fail on a column the chat cannot see), the fingerprint test with a placeholder value. Then the
changes, the rules' Spanish wording reviewed against §3, and `HUELLA` set to the value the test
computes. Done when the system message has no month or year, names all 36 figures with the
exception, every example and reference plans as the chat role, and `test_ninguna_es_un_ejemplo`
still holds for the rewritten references.

#### Task 5. The page and the packaging (B8's card, B10's line, C7's first half, OD-1)

Files:
`web/app.py` (the period read at start into `Configuracion`, the card's block), `web/plantillas/preguntar.html`,
`despliegue/docker-compose.demo.yml` (the four variables; the default model `boe-demo-gemma4:<HUELLA>`),
`despliegue/LEEME.md`, a non-db test for the compose and `LEEME`, `tests/web/test_chat_plantilla.py`,
`tests/web/test_preguntar.py`; with OD-1 (b), the `enlazar` filter and the page-equals-command tests.
It runs after Task 4 has set `HUELLA`.

#### Task 6. The controller

The merge of both worktrees into `chat-c1-c8`; the whole suite in parts
(`tests/db` without `test_vistas`, `test_vistas`, the rest), `ruff check`, `mypy`; an adversarial
review (Opus) of the whole diff against this design, with its findings fixed test-first; then §5
with the owner's go (OD-5); then the documents in the same branch: a PROGRESS section (§62), the
`pendientes.md` rows (C1 to C8, B8, B10, DW-T13 and G1's list as the owner decided them, A2b/A3b and A5
as left), `AGENTS.md`'s current-state lines (the fingerprint, the chat's relations, `l0_documentos`
gone), the demo design (§5.2's list, §5.3's rules, DW-20's model name as a dated note), the G1 design
§5, and `.claude/skills/verify/SKILL.md`'s model name. Not merged into `main` and not pushed without
the owner (memory: branches awaiting the owner).

## 7. Left open by this design

- Splitting `v_metrica_composicion` per ledger: a migration and a page change, not needed once the
  description says how to read it.
- Full-text matching for awardees: measured in §1 and left; the normalised substring is the smaller
  step for the model.
- The fixed-copy question of the header (§45's M4) is closed by §55; the card's period block (B8)
  reuses the same lines.
- R-3 and R-7 (the cost of `v_cobertura` and `v_metrica_ruta` at a year's scale) stay open; §5 step 4
  measures the companion read only at two months.
