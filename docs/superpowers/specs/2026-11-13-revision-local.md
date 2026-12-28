# Local review, 2026-11-13: seven findings

The owner asked to try UnvibeCode (`github.com/FinanceFlash/unvibecode`) on this repository. Its client
uploads the source to a third-party server, so the owner chose a local review instead. Four Opus agents worked
on `main` `490b4f9` on 2026-11-13. One mapped the business workflows, and three looked for defects: in
ingestion, in storage and analytics, and in the demo with its chat. A finding had to name its trigger, the code
path, the rule it breaks and the consequence, and each one was reproduced by a scratch test on testcontainers or
an offline script. The lead re-ran every reproduction at `490b4f9`, and again at `86b72df` on 2026-11-16, where
all seven still hold. Line numbers below are at `86b72df`. The register rows are in
[`pendientes.md`](pendientes.md) §3, under "The local review of 2026-11-13".

The scratch tests are not in the repository. Each finding says what to seed and what came back, which is enough
to rebuild its test.

| id | severity | finding |
|---|---|---|
| ALM-1 | medium | A BDNS day whose sweep stopped part-way counts as a swept day |
| ING-1 | medium | A day whose pages overlap is accepted as complete, and the sweep never re-pages it |
| DEM-1 | medium, low while the demo is private | `/buscar` and `/ficha?q=` confirm a guessed natural-person NIF |
| DEM-2 | medium | A `libro` column in a chat result hides the two-ledger warning |
| ALM-2 | low | Without a period, the overlap view lists NIFs with no current grant |
| ALM-3 | low | The grant metrics split one organisation that the dimension and the ficha merge |
| ING-2 | low | BOE awardee and buyer names are stored with XML escapes (`&amp;`) |

## Why UnvibeCode was not run

The 0.4.0 client (PyPI wheel sha256 `aa632c9c…5711`) zips the repository's text files and posts the zip to
`https://shipready-api.alphashots.ai/analysis/jobs` with a bearer token written into `client.py`. The workflow
map, the code graph and the risk review are all made on that server. Its documentation says scanning and graph
building run locally and that the client replaces credentials with placeholders before sending; the client does
neither, and only skips files whose names match patterns such as `.env*`, `*secret*` and `*token*`. It ignores
`.gitignore`: its dry run on this checkout listed 22,181 files, 18,899 of them under `.claude/` (worktree copies),
against 693 committed files. No retention period or terms are published for the service.

## ALM-1. A BDNS day whose sweep stopped part-way counts as a swept day (medium)

`guardar_pagina` (`db/paginas_redactadas.py:279`) commits each page on its own (`:461`). A sweep that stops
part-way through a day, on `PaginacionIncompleta`, a WAF block, the per-run request cap or a network error, leaves
the day's first pages in `l0_paginas`. `v_ventanas_barridas` (`0017_retraso_publicacion.sql:131`) counts a day as
swept when it has any page fetched on or after the day (`:139`) and never checks that the stored pages add up to
`total_elements`. `v_cobertura` publishes that count as `ventanas del mes barridas` (last defined at
`0043_recorte_de_l0.sql:445`), and `cobertura.lineas_periodo` (`comandos/cobertura.py:191`) prints it in the
`periodo barrido [concesiones]` block of `cobertura`, `metricas`, `ficha` and their pages. The projection refuses
the same day: `leer_ventana` (`db/paginas_redactadas.py:964`) raises `CoberturaIrreconciliable`.

Comment (d) of `0017` says `ventanas_barridas / dias_del_mes` tells whether the month was swept whole, and
AGENTS.md says a partial result is an error state. A month missing part of a day prints 28/28 swept, so its grant
figures read as if coverage were complete. Since `0043`, the same block's `ventanas de L0 sin reflejo en L1` counts
the day, because its cut does not add up, so the two lines of one block disagree. The state lasts until a later
pass completes the day; a day that ends in `dead_letter` keeps it. CO-1 is the opposite error: a day the source
declares empty reads as not swept.

Reproduced by seeding February 2025 through `guardar_pagina`: 27 days stored whole (`total_elements` 2, one page)
and 2025-02-14 with page 0 of 2 only (`total_elements` 4). `v_cobertura` returned `('2025-02', 28, 28)` for
`ventanas del mes barridas`, while `leer_ventana('2025-02-14')` raised `CoberturaIrreconciliable`.

The fix is a new migration, numbered above the last frozen one, that re-creates `v_ventanas_barridas` with the
same columns and counts only windows whose cut adds up, the rule `recorte_l0` already applies inside `v_cobertura`
since `0043`. Counting days from the `conteos_dia` ledger instead would settle CO-1 as well. The test that fails
today is the reproduction with its expectation reversed: 27/28, then 28/28 once page 1 of 2025-02-14 is stored.

## ING-1. A day whose pages overlap is accepted as complete (medium)

`recorrer_dia` (`fuentes/bdns.py:619`) compares only the first id of each page with the first ids of earlier pages
(`:749`) and the sum of page lengths with `totalElements`. Suppose BDNS registers a late grant for the day (a new
highest id, so it lands at the front of the id-descending order) and withdraws another one further down, both
during one pass. `totalElements` does not move, but every later page shifts by one record, so the next page starts
with the last record of the page before. That record is not a repeated first id, the lengths still add up, and the
pass ends cleanly. L0 then holds one id twice and lacks the new grant, and `cobertura` declares the window complete
(`db/paginas_redactadas.py:874` compares counts only).

On the next sweep `_resolver_dia` finds the stored total equal to the probe and records `sin_cambios`
(`comandos/barrido.py:281`), and it keeps doing so while the count holds. Nothing re-pages the day. The duplicate is
caught only at projection, where `_ids_del_lote` (`db/concesiones_versionadas.py:808`) raises `IdRepetido` and the
window fails every time it is projected, so its L1 rows stay as the previous projection left them. That docstring
already says the case is reachable by inference, not by measurement ("Que el caso sea alcanzable es inferencia, no
medición", `:817`); this is the mechanism. `--completitud`, the queue
(`hecho`) and `v_cobertura` all read the day as covered. `recorrer_grandes_beneficiarios` (`fuentes/bdns.py:195`)
fingerprints pages the same way, so `conciliacion` can count one entity twice and miss another. The trigger needs
an insert and a withdrawal for the same day during one pass, which is rare, and more likely under the daily
re-sweep of recent days.

Reproduced offline with an `httpx.MockTransport` server: a day of 6 records at page size 3, where between page 0
and page 1 the server adds id 2000 and drops id 996. The pass returned a clean summary (6 received, total 6); L0
got `[1000, 999, 998, 998, 997, 995]`, and id 2000 was missing.

The fix keeps every id received in the pass, in `recorrer_dia` and in `recorrer_grandes_beneficiarios` with its
`(idPersona, ejercicio)` key, and raises `PaginacionIncompleta` on any repeat before `al_recibir` writes. If memory
on the largest days matters, requiring each page's first id to be lower than the previous page's last id is a
cheaper check under the observed order. The test that fails today: that MockTransport day must raise
`PaginacionIncompleta` with only page 0 delivered.

## DEM-1. `/buscar` and `/ficha?q=` confirm a guessed natural-person NIF (medium, low while the demo is private)

The pages search raw text. `pagina_buscar` calls `buscar.leer_busqueda` (`web/app.py:739`), which runs
`public.buscar_*` (`comandos/buscar.py:65`), and `despliegue/roles_demo.sql:415` grants those raw functions to
`boe_demo_paginas`. The pages mask person NIFs only in what they display. A visitor who sees `MARCA ****5678*` can
try the 10,000 candidates that share the visible digits: the right one returns a hit and every wrong one returns
`0 entidades … 0 adjudicatarios`. `/ficha?q=` is a second oracle, answering 200 for the right guess and 404 for a
wrong one (`web/app.py:775`). Pages have no rate limit.

AGENTS.md says never unmask and never re-identify. The demo-web design §4.2 closed this exact oracle for the chat
(Task 18: "A NIF written inside a name was then confirmed by guessing it whole", lines 405-406), and the chat matches
masked text only. The owner's decision OD-1 (b) in the chat C1-C8 design masks person NIFs on the pages at render
time; that design treated option (c), masked views for the pages role, as the same result on screen. The oracle is
where (b) and (c) differ. The C1-C8 design counted 7 sole traders and 2 grant beneficiaries with a full person NIF
on 5433. Today the demo's audience is the owner's screen share and the AWS deploy has no inbound rule, which is why
it rates low until the demo is public. The BOE publishes those sole traders' announcements itself.

Reproduced on a throwaway demo database with an entity `MARCA 12345678Z` and an awardee `TALLERES 12345678Z`:
`/buscar?q=12345678Z` gave 1 entity and 1 awardee, `/buscar?q=98765678Z` gave none, both pages showing the NIF
masked; `/ficha?q=marca 12345678Z` answered 200 and `/ficha?q=marca 98765678Z` 404.

Closing it reopens OD-1, so it is the owner's call. Option (c) gives `boe_demo_paginas` the `demo_chat.buscar_*`
wrappers and a masked text path for `db_ficha.resolver`. A cheaper stop-gap refuses `/buscar` and `/ficha?q=` input
that holds a token shaped like a person NIF, as `/ficha` already does for a bare typed NIF. The test that fails
today: the two searches above must give the same lines, and the two fichas the same status.

## DEM-2. A `libro` column in a chat result hides the two-ledger warning (medium)

`libros_leidos` (`pregunta/libros.py:141`, its `return` at `:152`) tries `por_columna` first and falls back to `por_nombres(sql)` only when
the result has no usable `libro` column; `por_columna` (`:82`) trusts whatever the rows say. `flujo.py:205` stores
that as the answer's ledgers, and the page shows the two-ledger warning only when there are two (`web/app.py:352`),
with coverage cards only for the ledgers it lists. The SQL review flags only a `UNION` across ledgers, so in the live
chat this warning is the only guard on a figure that mixes them.

AGENTS.md says the two ledgers are never summed, and the demo-web design §5.1 step 7 shows the warning and each
ledger's coverage when both were read. `por_nombres`' docstring says an error should lean towards more ledgers,
never fewer. Ten chat relations carry a `libro` column. Two forms reach the bug. The model can be steered into
`SELECT 'concesiones' AS libro, (SELECT sum(ayuda_equivalente) FROM concesion) + (SELECT sum(importe_propio) FROM
v_adjudicacion) AS total`, which shows a grants+contracts sum labelled `concesiones` with no warning and only the
grants coverage. By accident, `SELECT p.*, g.ayuda FROM v_metrica_procedimiento p CROSS JOIN (…grants…) g` puts a
grants total beside contract rows with no warning. The `chat.pregunta` event then logs one ledger.

Reproduced with direct calls to `libros_leidos` and on the chat page of a throwaway demo database: the forged
query showed 2150.00 with no warning and no companions; the cross join showed no warning and no grants companions.

The fix never lets the column narrow below what the SQL names: return the union of `por_columna` and
`por_nombres(sql) or por_plan(plan())`, keeping the `v_metrica_solapamiento` rule. The tests that fail today: the
forged query must give both ledgers in `tests/pregunta/test_libros.py`, and both pages must carry the warning.
`tests/pregunta/test_flujo.py:79` (`SELECT 'contratos' AS libro, 1 AS n`) names no relation and keeps passing.

## ALM-2. Without a period, the overlap view lists NIFs with no current grant (low)

`v_metrica_solapamiento` (`0041_metricas_paralelas.sql:224`) decides "in both ledgers" with an inner join on
`entidad` (`:244`); the grants side is a left join on current rows. With no period its `WHERE` (`:255-256`) is true for
every row. `entidad` keeps a row at zero counts when an entity's grants disappear (`db/entidades.py:11`), so a NIF
whose grants were all tombstoned or corrected away still comes out, with 0 grants and 0 euros. With a period the
same NIF disappears, so the two readings of the view disagree.

The metrics spec (`postproceso/04-metricas.md`) and the P7 design define the view as one row per NIF present in
both ledgers. Counting rows overstates the overlap; a careful reader sees the zeros, the chat may not. How many
such NIFs 5433 holds is unmeasured.

Reproduced by seeding 11 grants, one of them for B84840685, and one contract for B84840685, running
`proyectar_entidades`, tombstoning that grant and running it again (it warned `EntidadHundida` and kept the row).
Without a period the view returned `('B84840685', 1, 1000.00, 0, 0)`; with the period 2025-01 to 2025-12 it
returned nothing.

The fix is a new migration that re-creates the view with the same columns and always requires a current grant,
with the join on `entidad` dropped. The test that fails today: after the tombstone, no row for B84840685, with or
without a period.

## ALM-3. The grant metrics split one organisation that the dimension and the ficha merge (low)

When an organisation has grants with an extractable NIF and others without one under the same BDNS `idPersona`,
`_nif_del_cubo` (`db/entidades.py:412`, used at `:423`) files the NIF-less rows under `nif:X`, and the ficha does the
same (`db/ficha.py:223`). The metric views key each row on its own, `'nif:' || nif_beneficiario` or
`'idp:' || id_persona` (`0041_metricas_paralelas.sql:97`, `:125`, `:147`), so one organisation becomes `nif:X` and
`idp:N`. The `tipo_entidad` axis joins `entidad` on the row's NIF (`:167`), so the NIF-less rows drop out of it.

The metrics spec and P7's DP7-3 say recipients are keyed as `entidad` is. Concentration, top-1 and top-3, HHI,
dependency and repeated pairs then count one recipient twice and understate its money, and the ficha for that NIF
shows a larger total than its metrics row. The F1 design (2026-09-23, §2.3.1) found 0 of 2,943 NIF-less rows in this situation on what
5433 held then, so today the effect may be nil; it has not been measured on the full load.

Reproduced by seeding G28197564 (100 €, `idPersona` 4242) and a NIF-less grant with `idPersona` 4242 (50 €), then
running `proyectar_convocantes` and `proyectar_entidades`. `entidad` held only `nif:G28197564` and the ficha gave 2
grants and 150 €, while `v_metrica_dependencia_beneficiario` gave `idp:4242` 50 and `nif:G28197564` 100.

The fix defines the recipient key once in SQL with the F1 rule (the row's NIF, else the NIF seen with its
`idPersona`, else `idp:N`) and re-creates the grant metric views on it in a new migration. If the owner prefers the
row key, the alternative is to amend `04-metricas.md` and DP7-3 instead. The test that fails today: the dependency
view must give one row `nif:G28197564` at 150, as the ficha does.

## ING-2. BOE awardee and buyer names are stored with XML escapes (low)

`parsear` builds an ElementTree but reads names from the raw XML with `_PAR` (`parseo/anuncios.py:168`), whose
`([^<]*)` capture is never unescaped. The value goes straight into `adjudicatario_raw` (`:441`) and `organo_raw`
(`:222`), while the same row's procedure, contract type and CPV come from the tree and are unescaped. A published
"A & B" is stored as `A &amp; B`. It is already in the data: the saved demo search
`2026-10-19-inedito4/paginas/i45_buscar.txt` line 39 shows `BUSINESS SECURITY &amp; SISTEMS`.

The `_raw` columns hold what was published, and `&amp;` is only the XML transport form. Names display wrong, and
`buscar` does not find "Security & Sistems". For awardees without a usable NIF the raw name is the identity key
(`05-scope-rules.md`), so fixing the parser turns each such row into a key change. The S9c design §2.1 warns that
the extraction of `adjudicatario_raw` must not change, so the change needs a plan.

Reproduced on an in-memory copy of fixture `tests/fixtures/boe/anuncios/BOE-B-2025-8960.xml` whose awardee
`Nombre` was replaced by `BUSINESS SECURITY &amp; SISTEMS S.L.U.`, escaped as XML requires (the copy still parses):
`parsear` stored `BUSINESS SECURITY &amp; SISTEMS S.L.U` where an XML parser reads `BUSINESS SECURITY & SISTEMS
S.L.U.`. The committed fixture has no `&` in a name.

The fix unescapes what the three readers of `_PAR` (`:219`, `:433`, `:467`) take and the department name, bumps
`PARSER_VERSION`, and plans the key change for name-only awardees with the owner. The test that fails today: a
fixture whose names are `A &amp; B, S.L.` must give `adjudicatario_raw == 'A & B, S.L'` and no `&amp;` in `organo_raw`.

## Leads the reviewers could not confirm

These are places to read, not defects. Their line numbers are from `490b4f9` and were not re-checked.

- `comandos/proyeccion_boe.py:486-511` with `db/contratos.py:276-291`: each lot commits on its own and
  `cerrar_ausentes` after them, so a crash in between leaves two current awardee keys in one lot, read as a shared
  lot until the window is projected again. The module docstring's "each window confirms on its own" says more than
  the code does.
- `0040_cobertura_barata.sql`, CTE `retirados`: `registros retirados` and `dinero retirado` key by `cod_concesion`
  while grant versioning keys by `id`. Whether BDNS reuses codes is unmeasured.
- `0033_periodo.sql:131`, `v_anuncio_publicado`: an announcement stored under two ventanas would fall into two
  periods. Not observed.
- `0040_cobertura_barata.sql:416-420`: `beneficiario sin tipo de entidad` divides by every `entidad` row with a NIF,
  zero-count rows included, the same root as ALM-2.
- `web/app.py` and `roles_demo.sql`: the pages role has no slot, quota or connection limit, and `/metricas` takes
  27 to 33 s on the demo copy (O-2, CH-2), so a few parallel requests could saturate the RDS instance.
- `web/cupo.py:26-27`: one address at the allowed rate can hold the single chat slot and use up the 500-a-day cap,
  which follows from G1 §2.3's numbers.
- `web/app.py:487`: no Host-header check and a GET chat endpoint, so while the demo is open on 127.0.0.1:8000 a
  page the owner visits could spend the quota, and DNS rebinding could read answers. Related to C6's open POST item.
- `pregunta/instrucciones.py:74-75`: only a prompt rule keeps numbers out of the model's `explicacion`, which sits
  above the database rows on the card.
- `pregunta/ejecucion.py:85-94`: 200 rows of 1 MB passed and grew the web process by about 375 MB, against the AWS
  web container's 1g limit. Not reproduced as an out-of-memory kill.
- `parseo/anuncios.py:169` (`_IMPORTE`): `26 174 725,00 euros` with space or no-break-space thousands parses as
  725.00, reproduced offline; no fixture uses that form. *(Closed 2026-12-27, PROGRESS.md §133: the whole value
  must be the amount, and any other form goes to quarantine as `sin_importe`.)*
- `fuentes/boe.py:194-203` and `comandos/recogida_boe.py:124`: neither the summary's `fecha_publicacion` nor an
  announcement's identifier is compared with what was requested.
- `dominio/mascara.py:40`: `str.strip()` keeps a leading U+FEFF or U+200B, so such a masked name would pass the
  edge filter. Not observed.
- `comandos/barrido_boe.py:187`: a 5A identifier listed twice in a summary would mark the day
  `sin_respaldo_en_l0` with nothing missing.
- `db/documentos_integros.py:92-97`: the `sin_cambios` path returns without a rollback, so under `--re-observar`
  the next document's `fetched_at` is the transaction start.
