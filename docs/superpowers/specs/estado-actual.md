# Current state

What is built, what is not, and the two exceptions to the storage rules. This page
was carved out of `AGENTS.md` when that file was cut to under 100 lines, with the
substance unchanged. Each area's `IMPLEMENTATION-ORDER.md` holds the build sequence
and the done-when criteria. What waits, and every open owner decision, is in
[`pendientes.md`](pendientes.md).

## Now

This section is the one place for the project's current state; `AGENTS.md` points here
(its own current-state block moved here on 2026-10-25). A change that moves the state
updates this section together with its `PROGRESS.md` section.

- Built: every unit of the three `IMPLEMENTATION-ORDER.md` files except P6 (the owner's
  call) and the loads, plus the local demo (`web/`, `pregunta/`) and its guardrails (G1). Some
  done-when clauses are still unmet, among them S2's `finalidad` and S6's deserted lots; they
  are listed with the review's A items in `pendientes.md`. What each unit added: the table under
  *Built* below.
- Model-call traces (unit trazas-phoenix, §85): with `BOE_TRAZAS_ENDPOINT` set,
  `comandos/trazas.py` wraps the traductor and sends one OpenInference span per call
  (prompt, raw answer, token counts) to a local Phoenix; `web` and `evaluar_preguntas`
  wire it. Development and evaluation only, never where visitors type
  ([the design's §4](2026-10-28-trazas-phoenix-design.md)). New `trazas` extra, inside `dev`.
- The AWS demo's database moves to RDS (unit aws-rds, §86, merged into `main` on 2026-10-30): a
  `db.t4g.micro` that `demo.sh` starts and stops with the instance, a watchdog that stops it again
  when AWS restarts it after 7 days, and a first boot that restores the dump only when its hash
  changed ([the design](2026-10-29-demo-aws-rds-design.md)). On RDS the role script's 40
  `pg_catalog` revokes do not apply, so `guarda.comprobar` now refuses those 29 functions and
  `ts_stat` and `ts_rewrite` by name, on the Mac too. Built and tested without AWS; deploying it
  and the design's six first-deploy checks are the owner's (O-11). The code review left one owner
  decision: a single query that builds a 1 GB value restarted a local PostgreSQL with the micro's
  1 GiB, and may do the same on RDS, which has not been tried (O-14).
- The AWS demo's web log in CloudWatch (unit registro-cloudwatch, §87, merged into `main` on
  2026-11-02, on top of aws-rds): Pulumi adds the group `/boe-demo/web` (90 days), a write policy
  and five saved queries; `despliegue/aws/compose.sh` is the instance's one compose command and
  reads the switch `demo.sh cloudwatch si|no`; `demo.sh eventos` follows the group. Nothing ran
  on AWS: it deploys with O-11, then the live checks of
  [the design's §10](2026-10-29-registro-cloudwatch-design.md).
- The chat's log line masks contact details (§88, merged into `main` on 2026-11-04): before
  `chat.pregunta` is written, an email, a Spanish phone number or an IBAN in the question or the
  SQL becomes `[correo]`, `[teléfono]` or `[IBAN]`, on top of the NIF mask. The screen and the
  database keep the NIF-only mask. Whether the production log should keep the question's text
  at all is O-15.
- The web starts on the first try after the demo database has been idle (§89, merged into `main` on
  2026-11-04): `esquema.listas_cerradas` reads under its own
  5-minute limit, only inside its transaction, and the model's SQL keeps the chat role's 10 s. Checked
  on 5434 and on a throttled copy, never on RDS; O-11 says what the first boot there should check.
- `web.listo` says how long the boot took (§91, merged into `main` on 2026-11-04):
  `arranque_s` and `listas_s`, both in the saved query `boe-demo/arranques`, and `periodo_lineas` in
  place of the period block, so the event holds no text from `v_cobertura`. Checked on 5434, never on AWS.
- Eight small faults found by the review of 2026-12-29 are fixed (§138), before the repository is shown to anyone. A
  line break in a search can no longer draw an invented figure on `/buscar` or `/ficha`, `--help` works on every
  command without touching a database, the client asks once for a request the source refuses, and the suite skips
  its database tests when there is no Docker. The demo's web and the pipeline image run it since 2026-12-29
  (O-31). What comes next is the [plan](../plans/2026-12-29-repo-para-ensenar.md).
- 5433 holds BOE for the whole of 2025 and for 2026-01-01..2026-12-20, and BDNS for the whole of 2025 and for
  2026-01-01..2026-12-20 (1,684,100 current grants, 23,820 contracts, 927 grants and 35 announcements quarantined).
  January and February 2025 came first (§38, §40–§41), March–June on 2026-10-25 (§76), July–December on 2026-10-26
  (§78), January–October 2026 on 2026-10-27 (§81), 2026-10-27..2026-11-09 on 2026-11-10 (§95),
  2026-11-10..2026-11-29 on 2026-11-30 (§121), 2026-11-30..2026-12-20 on 2026-12-21 and 2026-12-22 (§126), BDNS
  2026-12-01..2026-12-05 on 2026-12-22 (§129), BDNS 2026-12-06..2026-12-20 on 2026-12-23 (§131) and the BDNS
  re-sweep of 2026-06-27..2026-10-31 on 2026-12-27 (§132), each at the owner's word; measured in
  [`hechos-medidos.md`](hechos-medidos.md). Loading or re-sweeping months follows
  [`carga-de-meses.md`](carga-de-meses.md). On 2026-12-02, at the owner's word, Claude re-swept the 45 days that
  held a stale copy of a re-dated grant and 2026-11-10..2026-11-29 (§122). BDNS answered with its WAF page after 15,
  7 and 18 requests (§126, §129). At the owner's word one more retry ran on 2026-12-23, newest days first, and got
  58 days in 186 requests before a fourth block (§131). On 2026-12-27 a fifth got the other 113 days in 522 requests
  with no block, so every BDNS day of 2025-01-01..2026-12-20 is `hecho` at the 180-day depth (§132). `ventanas de L0
  sin reflejo en L1` reads 35/716: every cut reconciles, and each window holds the old copy of one to four grants
  BDNS re-dated into a later day. All 35 are older than 180 days and wait for the weekly deep pass (§132). Money
  without an entity type is 1.575% with the curated `Q` list at 271 rows and 7 left out (§132). The database is
  2,667 MB (before `0048`; unmeasured since, as 5433 is stopped). On 5434, freshly restored, the database is
  2,613 MB and the 16 stored views take 102 MB (§136). The demo copy on 5434 and `boe_demo.dump` were rebuilt on 2026-12-28 from 5433 with `0048` applied, so
  they match 5433 (O-30, §136). The web runs on them as the compose container `boe-demo-web-1`, on port 8000 with
  the model of §128, built from `main` at `45ea4e7` since 2026-12-29 (§138) and at `1b9adf8` the day before (§136). On that copy, at load average 4 to 34, every page answered
  200, `/metricas` in 2.4 to 3.0 s and `/cobertura` in 0.13 to 0.20 s without a period, and both chat questions
  answered with rows (§136). Before, the web was built from `main` at `96c7085` (§133). The build before it, of `849c840`, passed
  `carga-de-meses.md` step 10 on this copy: at load average 7 every page answered 200, `/` in 0.6 s, `/buscar` in
  1.9 s, the other pages in 18.8–38.9 s and `/metricas` in 53.4 and 61.8 s. 5433 was stopped while 5434's cache warmed, and no page answered 503 (§132). After the rebuild of
  2026-12-24, with the Mac busy and 5433 running, `/cobertura` answered 503 twice, `/metricas` and `/retrasos` once
  each, and one grants answer came without its quality lines (§131). `/cobertura`, `/metricas`, `/retrasos` and
  `/ficha` also answer 503 when the Mac runs out of memory, as when Ollama holds another model (§130). On 2026-12-27
  `/metricas` took 27 to 28 s on a quiet machine and answered 503 at load average 57 (O-28).
- Migrations: `0001`–`0040` are applied and frozen on 5433, pinned offline by sha256 in
  `tests/db/test_migraciones_congeladas.py`. `0032` (the review fixes of §52) and `0033` (the
  metrics' period) were both applied 2026-10-16, §55. The owner applied `0034` (A2 + A3: CPV
  and `es_pyme` on `contrato`, §58), `0035` (A5: three contract metric views, §60), `0036`
  (A8b: `v_cobertura` with a period, §61) and `0037` (the twelve metric views read the period
  once, §62) on 2026-10-19 with `proyeccion_boe 2025-01-01 2025-02-28` (O-7, §65). Claude
  applied `0038` (A6: `v_retraso_convocante`, the delay per granting body, §68) on 2026-10-19
  at the owner's word, with `migraciones.aplicar` (O-8). Claude applied `0039` (A2b and A3b:
  five pages-only views that put the CPV and the SME mark in `metricas` and `ficha`, §71) on
  2026-10-20 at the owner's word, the same way (O-9). Claude applied `0040` (a cheaper `v_cobertura` and the index
  `concesion_por_codigo_idx`, CH-2, §79) on 5433 and 5434 on 2026-10-26 at the owner's word, with
  `migraciones.aplicar`. Claude applied `0041` (the seven grants metric views with the two-arm
  period predicate, and `v_metrica_ruta` reading the rollup once, unit metricas-paralelas, §83)
  on 5433 and 5434 on 2026-10-28 at the owner's word, the same way (O-10): `/metricas` on the
  demo copy went from 49-57 s to 27.3 s warm. `0001`–`0048` are frozen. Claude applied `0042` (the runs table, unit T2a), `0043` (unit B6:
  `v_cobertura` reads the same L0 cut as the code) and `0044` (unit B6: the last projected cut of each window and a
  person's acceptances) on 5433 on 2026-11-14 at the owner's word, with `migraciones.aplicar` from `main` at
  `7474829` after a full backup (O-18), and the three are pinned in `tests/db/test_migraciones_congeladas.py`. The
  full projection that anchors every window ran on 5433 on 2026-11-18 at the owner's word (O-18,
  §116), and every loaded window has its anchor in `recorte_proyectado`. Claude applied `0045` (a BDNS day counts as swept only when its L0 cut adds up, ALM-1) and `0046`
  (the grant metrics key a recipient as `entidad` does, and the overlap needs a current grant, ALM-2 and ALM-3)
  on 5433 on 2026-11-18 at the owner's word (O-20, §114), with `migraciones.aplicar` from `main` at `b542d46` after a
  full backup (`despliegue/datos/boe-5433-antes-de-0045-0046.dump`), and the two are pinned in
  `tests/db/test_migraciones_congeladas.py`. The pipeline image `boe-tuberia:fijada` was `b542d46` until 2026-12-22, `a0aed09` until 2026-12-27 (§128), `98894ed` until 2026-12-28 (§134), `1b9adf8` until 2026-12-29 (§136) and is `45ea4e7` since (§138). The same day Claude
  re-projected the BOE days that hold an escaped name (O-19, ING-2): 0 current contracts keep `&amp;` in
  `adjudicatario_raw`. 52 name-only awardees changed key, and no award was withdrawn. The demo copy on 5434 and
  `boe_demo.dump` were rebuilt the same day (§116) and hold `0001`–`0046` and the unescaped names. The launchd job `es.boe-agent.tuberia` is not installed on
  this Mac. Claude applied `0047` (a tab or a line break in a payer's name no longer stops its dimension, §134) on 5433
  on 2026-12-27 at the owner's word (O-29), after a full backup (`despliegue/datos/boe-5433-antes-de-0047.dump`). Claude
  applied `0048` (stored figures for the demo's pages, O-28, §136) on 5433 on 2026-12-28 at the owner's word (O-30),
  from `main` at `1b9adf8` after a full backup (`despliegue/datos/boe-5433-antes-de-0048.dump`), and the demo copy on
  5434 got `0047` and `0048` with that day's rebuild. `0048` is the last one applied on 5433. The next migration is `0049`. Since §79 `db/conexion.conectar` starts every
  connection with `-c jit=off`.
- Periods: the twelve `v_metrica_*` views (fourteen with `0039`'s two) take a month period
  through two transaction-local settings (`0033`; `metricas [AAAA-MM [AAAA-MM]]`,
  `/metricas?desde=&hasta=`); grants are dated by award day, contracts by BOE publication day.
  Since `0036` `v_cobertura` takes the same period (`cobertura [AAAA-MM [AAAA-MM]]`,
  `/cobertura?desde=&hasta=`); its rows that followed it end their `poblacion` in `, del periodo`.
  `buscar` has none (`pendientes.md` A8c), and the chat cannot set a period. Since §62 its prompt
  names no period; the answer card prints the loaded months from data, and the baked model is
  `boe-demo-gemma4:a4e4116658fd` since 2026-12-22 (§128, which took `content_hash` and `fila_hash` out of the
  chat's `concesion`; `27f0f04ff1fd` before, §63). The copy on 5434 has those roles since the same day.
- The demo's copy on 5434 was last rebuilt on 2026-12-28 from a 417 MB dump of 5433 with `0048` (§136), restored in
  about 350 s. Before that it was rebuilt on 2026-12-27 from a 417 MB dump of 5433 holding BDNS and BOE through
  2026-12-20 with §132's re-sweep, and its chat coverage read took 19.1 s and then 14.6 s for grants. Before that it
  was rebuilt on 2026-12-24 from a 392 MB dump (§131), when that read took 24.0, 14.6 and 8.4 s as the cache warmed.
  Before that it was rebuilt on 2026-12-22 from a 374 MB dump holding
  BDNS through 2026-12-05 (§129), when that read took 5.6–7.1 s. Before that it was rebuilt twice on 2026-12-22
  (§126, §127, the second with `VACUUM (ANALYZE)`), and on 2026-12-02 from a 366 MB dump of 5433 taken after the
  BDNS re-sweep (§122), whose pages took 8.0–19.7 s, `/metricas` 30.1 s, a grants answer about 10.9 s warm, its
  coverage read about 11.8 s warm. Before that it was rebuilt on 2026-11-30 from a 356 MB dump of 5433 holding 2025
  and 2026-01-01..2026-11-29 (§121): pages 8.7–22.8 s, `/metricas` 32.3 s, a grants answer about 10.2 s. Before that
  it was rebuilt on 2026-11-18 (§116), the first copy with `0042`–`0046`. Right after a rebuild, with the machine
  loaded, `/` and `/cobertura` can answer 503 for a few minutes (since §130 only `/cobertura` does that read; CH-3;
  on 2026-12-22 §127 found the restore left no visibility map, and `VACUUM (ANALYZE)` after it fixed that). Before
  that it was rebuilt on 2026-11-11 from a 351 MB dump of 5433 holding 2025 and 2026-01-01..2026-11-09 (§95). The
  pages take 9.0–19.3 s, `/metricas` 33.1 s, and a grants answer about 9.4 s, its coverage read about 10 s. Before
  that it was rebuilt on 2026-10-27 from a 348 MB dump holding 2025 and January–October 2026 (§81): pages 9.6–28.3
  s, `/metricas` 49.0 s, a grants answer about 13 s, its coverage read 6–7 s once the copy had its statistics.
  Before that it was rebuilt on 2026-10-26 with `down -v` and `up -d db` from a dump of 5433 holding the whole of
  2025 (§78), with the roles of `roles_demo.sql` on `main` and the web on `boe-demo-gemma4:27f0f04ff1fd`. Since
  `0040` (applied there too, §79) the pages take 6–12 s, `/metricas` 27.6 s, and a grants answer about 7 s, its
  coverage read 3–5 s. The copy before it held January–June (2026-10-25, §76), and before that January–February
  (§65).
- The chat since §77 (2026-10-25, branch `chat-vacias-y-fallos`, not merged): an answer that
  found nothing is marked `vacia` on the card and in the log, the revision's warnings reach the
  card when attempt 2 runs them anyway, a retry that gives no query keeps attempt 1 with its
  cause, and the SQL revision also sends back a closed-list value that does not exist or a NIF
  the question did not give (the lists are read from the copy at startup). The prompt is
  unchanged.
- The scheduled pipeline's first unit, T1a (§96, 2026-11-12, merged into `main` as pull request 2):
  a WAF block page or a request cap stops the HTTP client for good, and both sweeps stop with it;
  a day whose sweep fails no longer stays `en_curso` (only an interrupt or a database failure while
  recording it leaves the row to its lease), and `cola procesar` exits 1 when anything is left open; eleven hard stops derive from `ParadaDura`; `encolar`, `rebarrer` and `reabrir`
  refuse a range that ends today or later in Madrid. No migration.
- Its second half, T1b (§98, 2026-11-12, merged into `main` as pull request 4): every
  writing command takes one session lock per database and exits 3 when another holds it, so the
  two fills of a load run one after the other; `BOE_AGENT_DSN` is required (`DsnAusente`);
  `migraciones.estado` reads the schema's difference without applying it; a buyer or payer
  whose codes conflict is written unmapped instead of stopping its dimension (B12); and the
  readers T2 will call ship with their tests. No migration. Both halves implement
  [the design](2026-11-11-unidad-t1-endurecimiento-design.md).
- The scheduled pipeline on the Mac, T2: designed on 2026-11-12
  ([the design](2026-11-12-unidad-t2-tuberia-mac-design.md)), with migration `0042` (the runs table)
  and the owner's six answers of 2026-11-13 in its §9. It is built as T2a, T2b and T2c, in that
  order. T2a, the run against 5433, was built on 2026-11-13 (`PROGRESS.md` §99) and merged into
  `main` as pull request 5; `0042` is applied on 5433, and it runs once the owner creates the role. T2b, the
  Mac around the run (a checked backup, the publication of `boe_demo.dump` and of the copy on
  5434, the `tuberia` image target and the launchd job), was built on 2026-11-13 (`PROGRESS.md`
  §101) and merged as pull request 8; since T2b the run by hand goes through the image. T2c, the
  web that sees the runs, was built on 2026-11-14 (`PROGRESS.md` §102, design §12) and merged into `main`
  as pull request 9 (`11e951f`): `/` and `/cobertura` say when the last run ended, its result and the day the data is
  complete up to, and the web reloads its period block, closed lists and `organo` NIFs when the
  copy changes, checked at most once a minute in a thread of its own. No migration: the pages
  role gets four columns of `corrida` from `roles_demo.sql`, only where the table exists.
  T2d, the loose ends before the run goes unattended, was built on 2026-11-14 (`PROGRESS.md` §104,
  design §13) on branch `claude/t2d`, not merged. The wrapper bounds the run at 21,600 one-second
  steps of awake time and every Docker call it makes, stops the container with `docker stop` when the
  bound runs out or it gets a signal, and exits 124 or 128 plus the signal with a notice; `pg_dump` and
  `pg_restore` get 1,800 s each and the run's sessions a 5-minute `lock_timeout`; the line on `/` and
  `/cobertura` says when the data is more than two days behind; and the projection events no longer
  carry an exception's message. No migration.
- The day that shrinks and the grant seen under two days, unit B6 with RV-3 and R-2: built on
  2026-11-14 (`PROGRESS.md` §103, [the design](2026-11-14-unidad-b6-dia-menguante-design.md)) and
  merged into `main` as pull request 10 (`7474829`). A BDNS day that loses a page reconciles. A shrink past a fifth
  of a window, or to an empty batch, is applied once a complete observation at least 12 h after
  the walk confirms it (the next daily run within 180 days, the weekly deep re-sweep beyond),
  within the records the source dropped since the window was last projected. What that rule
  refuses, a person accepts for one day with `proyeccion --aceptar-merma`. A re-dated grant is
  held by its newer L0 copy, and the older copy counts as `desplazada` and writes nothing.
  Migration `0043` makes `v_cobertura` read the same cut, and `0044` stores the last projected cut
  of each window and the acceptances. On 5433 no day was stuck, and 31 grants sit under two days
  in 27 windows, which are the 27 of `ventanas de L0 sin reflejo en L1`. Its ten owner questions
  were answered by default (`pendientes.md`, B6-Q1 to B6-Q10).
- What waits, and every open owner decision: [`pendientes.md`](pendientes.md), the one
  register. The 2026-10-15 review's spec gaps (its A items: BDNS convocatorias and
  `finalidad`, awardees in `entidad`, …) are not built and wait there for the owner's ranking;
  A2 and A3 (CPV, `es_pyme`) are stored on `contrato` since §58 and served on the pages by
  `0039` (§71, applied 2026-10-20: O-9); the chat does not see them.
- Labels: the award-route labels (200 in January, 197 in February) are Claude's, at the
  owner's delegation, not a person's (`PROGRESS.md` §34, §39).
- Also on `main`, outside the table below: the test pruning (§47, §48, §51) and ruff and
  mypy (§50).

> *`AGENTS.md`'s state sentence, moved here on 2026-10-15 when `AGENTS.md` got a current-state
> block, as it stood:* "Current state: phase 1, ingestion units 2-5 and the BOE units 7-9 are
> built; unit 6 (the 2025 backfill) is in progress and **no year has been backfilled**; the dev
> database on 5433 holds `0001`-`0015`, frozen on 2026-09-22 by the first real run (one BOE
> day, 2025-01-15); `0016` (P1, `tipo_entidad`) was applied and frozen there on 2026-09-23;
> `0017` (P2), `0018` (P3), `0019` (P7) and `0020` (the buyerless-contract companion) were
> applied and frozen there on 2026-09-23, and `0021` (O1, the work queue) the same day, and
> `0022` (the withdrawn-record companions, D6-3), and `0023` (S8b, `descartes de L0` counts
> each page once), `0024` (P3b, `buscar_adjudicatarios`) and `0025` (P7b, awardee NIF in two
> metric views) were applied and frozen there on 2026-09-24 at the owner's request, then
> `0026` (S6b, the award procedure on `contrato` and `v_metrica_procedimiento`) and `0027`
> (P5b, `ruta_convocatoria` and the award-route bracket `v_metrica_ruta`) on 2026-09-25,
> `0028` (S9b, 0,00-euro awards) on 2026-09-30, `0029` (S9c, every winner of a shared lot) on
> 2026-10-01, and `0030` (S9e) and `0031` (S9f) on 2026-10-02, so **0001–0031 are frozen**, and
> pinned offline by sha256 in `tests/db/test_migraciones_congeladas.py`; the next migration is
> `0032`; P4's labelled set shipped with 0 of 200 labels and was labelled 200/200 on 2026-09-24
> by Claude at the owner's delegation (a written guide, a blind second reading agreeing
> 199/200; not a person's labels, `PROGRESS.md` §34)." *The dates are the record of when each
> migration froze; "unit 6 is in progress … no year has been backfilled" was true of the year
> and misleading about the months.*

## Built

Phase 1: HTTP client, migration runner, BDNS source module, and the eight
taxonomy dimension tables. Then units 2, 3, 4 and 5 of the ingestion order:

| Unit | What it added | Where |
|---|---|---|
| 2 | fetch + L0 for a single BDNS day | `db/paginas_redactadas.py`, `l0_paginas` |
| 3 | count ledger and day sweep | `db/conteos.py`, `conteos_dia`; `barrido.py` |
| 4 | BDNS parse to L1 | `parseo/concesiones.py`, `db/concesiones_versionadas.py`, `proyeccion.py`; `concesion`/`cuarentena` |
| 5 | the entity dimension | `dominio/nif.py`, `db/entidades.py`, migration `0008`; `entidad`/`entidad_nombre` |
| 7 | a BOE day's announcements into L0 | `fuentes/boe.py`, `db/documentos_integros.py`, `comandos/recogida_boe.py`, migration `0009`; `l0_documentos` |
| 8 | BOE parse to L1 | `parseo/anuncios.py`, `db/contratos.py`, `comandos/proyeccion_boe.py`, migration `0010`; `contrato`/`contrato_cuarentena` |
| 9 | the BOE range sweep | `comandos/barrido_boe.py`, migration `0011`; `observaciones_boe` |
| S5 | the payer dimension | `dominio/convocante.py`, `db/convocantes.py`, `comandos/convocantes.py`, migration `0012`; `convocante`/`convocante_grafia` |
| S7 | the BOE buyer dimension and `dominio_politica` | the buyer's five columns on `contrato`, `dominio/dominio_politica.py` + `datos/dominio_politica.csv`, `db/organos.py`, `comandos/organos.py`, migration `0013`; `organo`/`organo_grafia` |
| S8 | the three serving views | migration `0014`; `v_concesion_rollup` (no `importe`), `v_adjudicacion` (drops no award), `v_cobertura` (pairs and a population, never a rate), plus `comandos/cobertura.py`, the read-only reporter |
| P1 | `tipo_entidad` and the curated Q list | `dominio/tipo_entidad.py` + `datos/tipo_entidad_prefijos.csv` + `datos/tipo_entidad_excepciones.csv`, migration `0016`; `entidad.tipo_entidad`, three more `v_cobertura` rows |
| P2 | `retraso_publicacion` | generated column on `concesion`, `v_retraso_publicacion`, two `v_cobertura` rows, `comandos/retrasos.py` (read-only), migration `0017` |
| P3 | full-text search | migration `0018`: `normalizar_busqueda`, six GIN expression indexes, `buscar_entidades`/`buscar_convocantes`/`buscar_organos`/`buscar_convocatorias`; `comandos/buscar.py` (read-only); `db/lectura.py` shared reader |
| P7 | metric views | migration `0019`: seven `v_metrica_*` views (`libro` first, pairs not rates); `comandos/metricas.py` (read-only, companions after every metric, caveat before composition) |
| P4 | the labelled evaluation set (scaffold) | `dominio/ruta_concesion.py`, `datos/ruta_concesion_etiquetas.csv` (200 rows, 0 labels; labelled 200/200 on 2026-09-24, §34), `tests/fixtures/muestrear_ruta_concesion.py`; no migration |
| O1 | the work queue (decision 21) | migration `0021`: `cola_de_trabajo (fuente, ventana)` + `v_cobertura` `dias en dead_letter`; `db/cola.py` (`encolar/reclamar/completar/fallar/reparto`, backoff, 3 h lease); `comandos/cola.py` (`encolar|procesar|estado|reabrir`, sixteenth entry point) |
| F1 | the entity dossier | `dominio/entrada_ficha.py`, `db/lectura.leer_varias`, `db/ficha.py`, `comandos/ficha.py` (read-only, seventeenth entry point); no migration |
| P3b | the awardee search | migration `0024`: `buscar_adjudicatarios`; a fifth corpus in `comandos/buscar.py`; `ficha <texto>` across both ledgers (`db/ficha.resolver`) |
| P7b | one awardee identity in the metric views | migration `0025`: `v_metrica_concentracion_organo` and `v_metrica_solapamiento` read `upper(nif_adjudicatario)` |
| P5 | the award-route classifier, scored once | `dominio/clasificador_ruta.py` (`regex-v1`, `evaluar`), `datos/ruta_concesion_prueba.csv` (174 held-out), `comandos/evaluar_ruta.py` (read-only, eighteenth entry point, no database); no migration |
| S6b | the award procedure and contract type | migration `0026`: four raw columns on `contrato`, `v_adjudicacion` carries them, `v_metrica_procedimiento`, the `v_cobertura` row `lote sin procedimiento`; `parseo/anuncios.py` at `anuncios_l1/4`; `proyeccion_boe` reports `reparseados` |
| P5c | `regex-v1` scored on February | `datos/ruta_concesion_prueba_febrero.csv` (197 held-out, labelled blind), `ruta_concesion.cargar_prueba_febrero`, a February block in `evaluar_ruta`, one held-out error block per month in `metricas`; the `--febrero` mode of the draw script; no migration |
| P5b | the award route, stored and served as a bracket | migration `0027`: `ruta_convocatoria`, `v_ruta_convocatoria`, `v_metrica_ruta`, two `v_cobertura` rows; `db/rutas.py`; `comandos/rutas.py` (nineteenth entry point, writes, no request); the bracket and its held-out error in `comandos/metricas.py` |
| S8b | `descartes de L0` counts each page once | migration `0023` (§30) |
| S9b | awards published at 0,00 euros, stored as published; a rejected lot quarantines its announcement | migration `0028`, `parseo/anuncios.py` (§40) |
| S9c | every winner of a shared lot; a shared lot's money counted once | migration `0029`, `clave_adjudicatario` (§40) |
| S9d | winners naming the same contract share a lot | `parseo/anuncios.py` at `anuncios_l1/6`; no migration (§41) |
| S9e | the contracts quarantine share counts each announcement once | migration `0030` (§42) |
| S9f | `dinero retirado` breaks a tie by `version_id`; deferred minors | migration `0031` (§43) |
| demo | the local web demo: search, dossier, metrics, coverage, delays, and a text-to-SQL chat over a copy on 5434 | `web/`, `pregunta/`, `comandos/web.py`, `evaluar_preguntas.py`, `modelfile.py` (entry points 20–22), `despliegue/` (§44, §45) |
| G1 | the chat's first guardrails: cost gate, rate limits, role limits, masked echo | `pregunta/`, `web/cupo.py`, `despliegue/roles_demo.sql` (§46) |
| DEM-1 | `/buscar` and `/ficha?q=` refuse, before connecting, input that could match a natural person's NIF the page shows masked, so a guessed NIF is never confirmed (the owner's stop-gap of 2026-11-17) | `web/enlaces.es_busqueda_de_persona`, `web/app.py` (§112) |
| review | the 2026-10-15 review fixes: the queue re-arms done days (`cola rebarrer`); the BDNS quarantine counts each record once; two rows say whether L1 holds what L0 holds; the person guard no longer stores the person | migration `0032` (written, not applied), `db/cola.py`, `comandos/proyeccion.py`, `db/concesiones_versionadas.py`, `db/paginas_redactadas.py` (§52) |
| A8 | the metrics take a month period (`metricas [AAAA-MM [AAAA-MM]]`, `/metricas?desde=&hasta=`); every report states its period from data; `metricas` reads in one transaction | migration `0033`, `comandos/metricas.py`, `comandos/cobertura.py`, `web/` (§55) |
| A9, B11, B13 | the "compromisos, no pagos" label on every money report and page; `proyeccion_boe` no longer counts a day the BOE left empty (`sin_edicion`, `sin_5a`) as a failure; `metricas` lists the largest amounts first | `dominio/compromisos.py`, `comandos/proyeccion_boe.py`, `comandos/metricas.py`, `web/plantillas/base.html` (§57) |
| A2, A3 | what was bought (`<materias_cpv>`: `cpv_codigos`, `cpv_raw`) and whether the winner is an SME (`es_pyme`, `true` or `NULL`) stored on `contrato`; parser `anuncios_l1/7`; not served yet (`v_adjudicacion` is the chat's) | migration `0034` (written, not applied), `parseo/anuncios.py`, `db/contratos.py` (§58) |
| A2b, A3b | the CPV and the SME mark on the pages: `metricas` and `/metricas` print `v_metrica_cpv` (one row per published code, 49 on 5433) and `v_metrica_pyme` (one row per buyer) after the procedure mix, each with its companion (`lote sin CPV legible`, `adjudicatario sin marca PYME`); `ficha` and `/ficha` add what was bought per code, the SME-mark count and, when the marks disagree, a list per award, and their coverage block gains the two companion lines; the chat sees none of it (fingerprint `27f0f04ff1fd`); on a base without `0039`, `metricas` and `ficha` exit 2 and the pages answer 503 | migration `0039` (written, applied 2026-10-20: O-9), `comandos/metricas.py`, `comandos/ficha.py`, `db/migraciones.py`, `despliegue/roles_demo.sql`, `web/` (§71) |
| A5 | the contract metrics the grants side had: top-3 per órgano, each awardee's dependency on its main buyer, repeat órgano→awardee pairs with announcements and publication months; printed by `metricas` and `/metricas`, not seen by the chat | migration `0035` (written, not applied), `comandos/metricas.py`, `pregunta/esquema.py`, `despliegue/roles_demo.sql` (§60) |
| A8b | the coverage companions take the metrics' month period: 31 of `v_cobertura`'s 33 rows without `ventana` follow it and say so (`, del periodo`), the windowed rows return the period's windows, two lookup-table figures stay of everything loaded; a new companion `contrato sin fecha de publicación`; `cobertura [AAAA-MM [AAAA-MM]]`, `/cobertura?desde=&hasta=`, and split companion blocks in `metricas` | migration `0036` (written, not applied), `dominio/periodo.py`, `comandos/cobertura.py`, `comandos/metricas.py`, `web/app.py` (§61) |
| A6 | the publication delay per granting body and award month (`percentile_disc` quantiles, the month's horizon and censoring mark in each row); `retrasos` and `/retrasos` print it after the month lines, at most 20 bodies per month by number of grants, then the grants companions; not seen by the chat; no legal deadline (A6b) | migration `0038` (applied 2026-10-19, O-8), `comandos/retrasos.py`, `pregunta/esquema.py`, `despliegue/roles_demo.sql`, `web/forma.py` (§68) |
| chat bundle | C1–C8, B8's chat half and B10: the evaluator fails a grants+contracts sum and has an unseen slice; the chat cannot name `importe` or `importe_adjudicacion`; awardees matched by normalised text; the prompt names every `v_cobertura` figure, no period, and the date of each ledger; pages mask natural-person NIFs; the model re-baked as `boe-demo-gemma4:6e4150687978` and scored once (lower than the old prompt, C9), then, after C9's four prompt changes, as `boe-demo-gemma4:27f0f04ff1fd` (dev 15/22, held-out unchanged) | `pregunta/`, `web/`, `comandos/evaluar_preguntas.py`, `despliegue/`, migration `0037` (§62, §63) |
| chat-vacias-y-fallos | the chat marks a result with no row or only zeros and NULLs as `vacia` (a notice on the card, an amber dot, WARNING in the log), prints on the card what the SQL revision sent back and the second attempt ran anyway, keeps the first attempt when the retry gives no query and names the cause, and sends back a closed-list value that does not exist or a NIF the question did not give, with the lists read from the copy at startup; the prompt and the fingerprint `27f0f04ff1fd` unchanged (§77, 2026-10-25, not merged) | `pregunta/flujo.py`, `pregunta/revision.py`, `pregunta/esquema.py`, `web/`, `comandos/web.py`, `comandos/evaluar_preguntas.py` |
| T1a | the client and the queue run unattended: a WAF block page or a request cap stops the client (`ClienteParado`, `http.parada`), and both sweeps stop with it; a claimed queue day ends `hecho`, `fallido`, or back to `pendiente` without an attempt (`devolver`), unless an interrupt or a database failure while recording it leaves it to its lease; eleven hard stops derive from `ParadaDura`; `encolar`, `rebarrer` and `reabrir` refuse a range ending today or later in Madrid; `reabrir_temporales` for T2; RV-1 closed; no migration (§96, 2026-11-12, merged as pull request 2) | `red/cliente.py`, `dominio/errores.py`, `dominio/calendario.py`, `db/cola.py`, `comandos/cola.py`, `comandos/barrido.py`, `comandos/barrido_boe.py`, `comandos/recogida_boe.py` |
| T1b | one writer per database: `escritura.abrir` takes a session advisory lock (`cerrojo`, key `50_000_0001`) before applying migrations, the twelve writing commands open with it, and a hand command that finds it taken exits 3; `BOE_AGENT_DSN` required (`DsnAusente`); `migraciones.estado` reads the schema's difference without applying it; `motivos_de_fallo` in both projections' `resumen`; `ventanas_tocadas`, `causas_abiertas` and `organismos_q_sin_clasificar` for T2; a conflicting buyer or payer is written unmapped (B12 closed); no migration (§98, 2026-11-12, merged as pull request 4) | `db/migraciones.py`, `db/cerrojo.py`, `db/escritura.py`, `db/conexion.py`, `comandos/registro.py`, the twelve writing commands, `comandos/proyeccion.py`, `comandos/proyeccion_boe.py`, `db/paginas_redactadas.py`, `db/documentos_integros.py`, `db/concesiones_versionadas.py`, `db/contratos.py`, `db/organos.py`, `db/convocantes.py`, `db/entidades.py` |
| T2a | the scheduled run against 5433, by hand until T2b: `python -m boe_agent.comandos.tuberia` refuses on a schema it does not expect (exit 2), charges an attempt to days a dead process left `en_curso`, queues the new days, re-sweeps BDNS's last 120 (180 since O-2, 2026-12-21, §126), fills both sources in passes of 1,000 requests that repeat while they close days, stops a source after three failed days in a row, runs the weekly phases once a week (reopen temporary dead letters, taxonomies, the deep re-sweep), projects only the days L0 moved and carries the ones it could not, recomputes the dimensions, judges the run (`al_dia`, `incompleta`, `fallida`, `parada_dura`, `rechazada`) and writes it to `0042`'s runs table with its report items and `aviso.txt`; the role `boe_tuberia` (`despliegue/rol_tuberia.sql`) writes rows and no schema; migration `0042`, not applied (§99, 2026-11-13, merged as pull request 5) | `migraciones/0042_corridas.sql`, `db/corridas.py`, `db/cola.py`, `comandos/cola.py`, `comandos/tuberia.py`, `comandos/proyeccion_de_corrida.py`, `comandos/avisos_de_corrida.py`, `dominio/tipo_entidad.py`, `despliegue/rol_tuberia.sql` |
| T2b | the Mac around the run: before it writes, the run backs up 5433 whole, reads the file back in full and keeps seven; when the gate holds it publishes `boe_demo.dump` (without `chunk` and without privileges) and rebuilds the copy on 5434 beside it, compares counts and migrations, and switches names under the run lock; a switch a crash left half done is repaired at the next run; 5434 counts as stopped only when nothing listens on its port; the `tuberia` image target with the PostgreSQL 16 client; the wrapper `despliegue/mac/tuberia.sh` and the launchd job `es.boe-agent.tuberia` at 09:00 and at login, with a macOS notification; the `AGENTS.md` exception; no migration (§101, 2026-11-13, merged as pull request 8) | `db/volcados.py`, `red/sonda.py`, `comandos/copias_de_corrida.py`, `comandos/lecturas_de_corrida.py`, `comandos/tuberia.py`, `db/corridas.py`, `despliegue/Dockerfile`, `despliegue/mac/` |
| T2c | the web sees the runs: a line on `/` and `/cobertura` with the last run's end in Madrid time, its result and the day the data is complete up to (the day before `hoy` of the newest `al_dia` run), or that the copy records no run or does not let the web read them; the web reloads the chat's period block, the closed lists and the `organo` NIFs when the copy's `sello` (server start, database oid, newest run) changes, checked at most once a minute in a daemon thread; `web.recarga` and `web.recarga_fallida`; the pages role reads four columns of `corrida`, granted only where the table exists; no migration (§102, 2026-11-14, merged as pull request 9) | `db/corridas.py`, `pregunta/esquema.py`, `despliegue/roles_demo.sql`, `web/recarga.py`, `web/frescura.py`, `web/app.py`, `web/plantillas/`, `comandos/web.py` |
| B6 | the day that shrinks and the grant seen under two days: the L0 cut ends where the newest observation's declared total ends, so a day that loses a page reconciles; `VentanaMenguada` and `LoteVacio` let a shrink through, all or nothing, once a complete ledger observation 12 h after the walk confirms it, within the records the source dropped since the last projection (`recorte_proyectado`, `proyeccion.lapidas_consentidas`); a person accepts what that refuses (`proyeccion --aceptar-merma`, `merma_aceptada`); a grant under two days is held by its newer L0 copy and the older one counts as `desplazada`; `0043` makes `v_cobertura`'s three L0 branches read the same cut (§103, 2026-11-14, merged as pull request 10) | `db/paginas_redactadas.py`, `db/conteos.py`, `db/mermas.py`, `db/concesiones_versionadas.py`, `comandos/proyeccion.py`, `comandos/barrido.py`, `migraciones/0043_recorte_de_l0.sql`, `migraciones/0044_merma_anclada.sql` |
| T2d | the loose ends before the run goes unattended: the wrapper bounds every Docker call and the run (21,600 one-second steps of awake time, `BOE_TUBERIA_PLAZO`), stops the container with `docker stop -t` on the bound or on its own `TERM`, `INT` or `HUP`, and exits 124 or 128 plus the signal with a notice; the plist sets `ExitTimeOut` 300; `pg_dump` and `pg_restore` are killed after 1,800 s as `VolcadoIlegible`; the run's sessions carry `lock_timeout` 5 min, `client_connection_check_interval` 10 s (it frees the run lock when a killed client's statement would keep it) and `connect_timeout` 10 s; the freshness line says when "data up to" is more than two days behind Madrid's today, by the database's clock; `proyeccion.ventana_fallida`, `proyeccion.rango` and `proyeccion.parada` no longer carry an exception's message; no migration (§104, 2026-11-14, not merged) | `despliegue/mac/`, `db/volcados.py`, `comandos/tuberia.py`, `db/corridas.py`, `web/frescura.py`, `comandos/proyeccion.py`, `comandos/proyeccion_boe.py` |
| RV-2, R-9 | a BOE announcement whose latest L0 observation has a modality that says it awards nothing (`anuncios.MODALIDADES_SIN_ADJUDICACION`: `Licitación`) retires its current contracts, counted in `retirados` (R-9), then closes its quarantine rows that were pending when the pass started, counted in `resueltas` (RV-2); a missing, empty or unknown modality closes nothing, and so does `Otros`; `NoEsUnaFormalizacion` carries the modality it read; no migration (§106, 2026-11-16, not merged) | `parseo/anuncios.py`, `comandos/proyeccion_boe.py`, `db/contratos.py` |

P5 (the award-route classifier) waits on P4's labels: the file ships with 0 of 200, and they are the owner's.

> *2026-09-24: Claude labelled the 200 at the owner's delegation, following a written guide; a blind second reading agreed on 199/200. P5 is unblocked, on the condition in `PROGRESS.md` §34.*

> *2026-09-25: P5 is built and scored once (`PROGRESS.md` §35): held-out 159/174, direct-award recall 29/43 and uneven (ESTADO 3/9, LOCAL 24/31). Nothing on the award route is publishable; adequacy and P6 are the owner's call.*

> *2026-09-25, the owner's decisions (`PROGRESS.md` §35): `regex-v1` is adequate to build on; P6 waits for more months. The award route will be served as a bracket of four routes, never one share (P5b, migration `0027`). S6b (the award procedure on `contrato`, migration `0026`) is built now, before the BOE backfill. The labelling guide's R2 list stays as it is for January, and a 30-row sheet with hidden labels is prepared for the owner's check.*

> *2026-09-25: P5b is built (`PROGRESS.md` §37). `0027` is unapplied on 5433; running `rutas` there is the owner's call, and until `0026` and `0027` are both applied there, `metricas` exits 2 on 5433. The order there: first `proyeccion_boe 2025-01-15`, which applies `0026` and re-projects the day (S6b, §36); then `rutas`, which fills `ruta_convocatoria`. Every writing command applies every pending migration, so from a checkout with P5b the first of the two also applies `0027`.*

> *2026-09-28: **February 2025 is loaded on 5433** (`PROGRESS.md` §38): 28/28 days through the queue, 50,058 grants, 0 quarantined, 91,236 current grants in all. The curated `Q` list grows from 20 to 32 NIFs (every untyped `Q` with at least €1M), which takes money without a type from 17.589% to 1.190% once `entidades` runs there. The owner will work with January and February before loading more.*

> *2026-09-28: P5c is built (`PROGRESS.md` §39). `regex-v1`, unchanged, scored once on February: 174/197, direct-award precision 53/53, recall 53/76; the lowest stratum recall is LOCAL (25/41), where in January it was ESTADO (3/9); at these n that difference cannot be told from chance. The months are printed separately, never summed. Nothing on the award route is publishable; P6 is the owner's call.*

> *2026-10-01: **BOE January and February 2025 are loaded on 5433** (`PROGRESS.md` §40): 1,815 documents, 1,648 contracts in 1,542 lots, 0 quarantined. Two units came out of it, both applied there: S9b (`0028`) stores awards published at 0,00 euros as published, and a lot the database rejects quarantines its announcement instead of dropping its day; S9c (`0029`) keeps one current contract per announcement, lot and winner (`clave_adjudicatario`: the NIF, else the name; a masked NIF is not a NIF) and counts a shared lot's money once: €2,031,773,482.06 in all, €703,215,000.00 shared, €305,883,832.99 without a key. `0001`–`0029` are applied and frozen there.*

> *2026-10-01, later: S9d (`PROGRESS.md` §41). A lot-less announcement whose winners name the same contract now files them in one lot (`anuncios_l1/6`): only `BOE-B-2025-385`, whose €2,017,174.00 counted twice. The day was re-projected on 5433 and the one row left by its old reading deleted: €2,029,756,308.06 once per lot, 1,541 lots, 21 shared. `ficha` and `metricas` exit 2 naming `0029` on a base without it. Merged locally; pushed by the owner 2026-10-02.*

> *2026-10-02: S9e (`PROGRESS.md` §42). `0030` makes the contracts quarantine share in `v_cobertura` count each announcement once and adds `cuarentena con contrato vigente`; `proyeccion_boe` reports `parciales`, the day guard ignores them and the range guard keeps counting them. Applied on 5433, where no contract quarantine row exists: `0/1238`, companion `0/0`. Merged locally; pushed by the owner 2026-10-02.*

> *2026-10-02, later: S9f (`PROGRESS.md` §43). `0031` makes both `dinero retirado` rows of `v_cobertura` break a `valid_from` tie by `version_id`; `buscar` reports a missing migration like `ficha` and `metricas`; deferred test minors closed. Applied on 5433; no figure moved. Merged locally, not pushed.* *(Pushed by the owner 2026-10-02, `d69827e`.)*

> *2026-10-05: the demo is built on branch `demo-web-propuesta`, not merged, not pushed (merged and pushed 2026-10-07, see below; `PROGRESS.md` §44; design [`2026-10-01-demo-web-design.md`](2026-10-01-demo-web-design.md)). It is for the owner's Mac only, read-only, and serves a **copy** of what 5433 holds (January and February 2025, 91,236 current grants, 1,648 contracts, `chunk` excluded) on 127.0.0.1:5434, restored from a dump by `docker compose`; 5433 is never written. It reaches the copy through **two roles that close PUBLIC**: `boe_demo_paginas` (the pages: search, dossier, metrics, coverage, delays) and `boe_demo_chat` (the model's SQL: an allowlist of 32 relations, a 10 s statement timeout, no `l0_paginas`, no write to the WAL, no way into `postgres` or `template1`). The chat is text-to-SQL against a local Ollama; the SQL is checked, run read-only through a named cursor and shown with its rows and the ledgers it read, and a natural person's NIF is masked in the answer (DW-16). `comandos.web` and `comandos.evaluar_preguntas` are the twentieth and twenty-first entry points. **The model is not picked:** only `gemma4:latest` has been scored (30 questions: 20 development, 10 held-out), 13/20 on development at the first attempt and 5/10 held-out, and the pick is the owner's; the qwen models were not pulled. **AWS is not started** (DW-12): its own design, in its own session, whose first step is measuring CPU latency.*

> *2026-10-06: **qwen compared, latency measured, prompt baked** (`PROGRESS.md` §44; [`2026-10-06-demo-latencia.md`](2026-10-06-demo-latencia.md)). Both qwen models were pulled and scored on the frozen prompt, below gemma4 on both slices (development 1st attempt / with retry: gemma4 13/20 / 14/20, qwen2.5-coder:7b 9/20 / 11/20, 3b 6/20 / 6/20; held-out: 5/10 / 5/10, 3/10 / 4/10, 4/10 / 4/10); the pick is still the owner's. **Correction:** gemma4 is not 3.2 GB resident: `/api/ps` reports 3.24 GB, all VRAM, on the GPU (the M1 Pro's integrated one), but 9.58 GB on the CPU; its real footprint is about 9.6 GB. The prefill (about 4,500 tokens: 15 s on the GPU, 45 s on the CPU) is already cached in memory while the model stays loaded, a Modelfile does not persist it, and only llama.cpp's slot restore carries it across restarts (works for qwen, not for Ollama's gemma4 file); warm latency is generation. CPU latency is now measured on the Mac: at 2 threads the cold first answer is 103.0 s (qwen 3b), 143.1 s (gemma4) and 213.2 s (qwen 7b) against the 120 s budget. `comandos.modelfile` is the twenty-second entry point (DW-19, A17: `num_predict` 512). The AWS design is still not started.*

> *2026-10-07: **the owner decided; NIFs masked in the database** (`PROGRESS.md` §44). gemma4 is the model (DW-20, baked as `boe-demo-gemma4:3ef39f777eb8`, the compose default); `explicacion` stays (DW-21); the baked qwen models are removed. The chat role now reads only the schema `demo_chat` (DW-22): views that pass every text column through a SQL copy of the page masking, and search wrappers that match only the masked text through their own GIN indexes, so neither a guessed NIF nor its timing is confirmed. The chat role has lost `public`; the pages role still reads raw values; the prompt and its huella `3ef39f777eb8` are unchanged, and gemma4 scores the same (13/20, 14/20). Suite 3,930. Merged into `main` with the owner's approval. The cloud runtime is its own session.*

> *2026-10-09: **the demo's interface, redesigned** (`PROGRESS.md` §45; [`2026-10-07-demo-interfaz-design.md`](2026-10-07-demo-interfaz-design.md)). The owner chose "lines with shape" in a light, institutional style: each page still renders exactly the lines its command prints, one `.ln` element per line, now drawn as headings, cards, tables, bars and lists by a pure `web/forma.py`; figures are not reformatted. The chat answers in a card (explanation, folded SQL with copy, table, data-quality companions) with three example questions. Masking unchanged. Suite 4,100.*

> *2026-10-09: **unit G1, the chat's first batch of guardrails** (`PROGRESS.md` §46; [`2026-10-09-unidad-g1-guardrails-chat-design.md`](2026-10-09-unidad-g1-guardrails-chat-design.md), from the research [`2026-10-08-guardrails-chat-investigacion.md`](2026-10-08-guardrails-chat-investigacion.md)). The `EXPLAIN` now runs before the cursor and a plan over 10,000,000 cost units does not run (the reference queries plan under 145,514; a cross join over 70,000,000); the error text a retry sees is cut at 400 characters; per address at most 6 questions a minute and 500 a day in all, one question at a time at the model (429 and 503 with `Retry-After`, no queue); the chat role has `CONNECTION LIMIT 4`, `lock_timeout 2s` and no parallel workers; every view and function of `demo_chat` belongs to `boe_demo_definidor`, which cannot log in, instead of the superuser; the typed question comes back masked and is not logged raw. Prompt, huella and scores unchanged; 5434 keeps the old roles until re-rolled. Not merged. Open for the owner: K, AST validation, unanswerable evaluation questions, captcha, `POST`.* *(Merged 2026-10-13 as `0bbd506` (§46) and pushed; 5434 re-rolled with G1's roles the same day.)*

> *2026-10-13: **the demo on AWS** (`PROGRESS.md` §72; [`2026-10-13-demo-aws-design.md`](2026-10-13-demo-aws-design.md)). A Pulumi project in `despliegue/aws/` creates one free-plan `m7i-flex.large` with no inbound port; its first boot runs the demo with qwen2.5-coder 3b baked, and the owner reaches it through an SSM tunnel. Built and tested without AWS; deploying it is the owner's.*

> *The unit-8 row read "`anuncio`/`lote`" from 2026-09-17 to 2026-09-22. **Neither table
> has ever existed**: unit 8 built `contrato` and `contrato_cuarentena`, decision 16 having
> collapsed the pair into one row per award. The error mattered: the buyer columns went
> missing along with the bid fields that decision named, and this table went on crediting a
> unit with tables that would have carried them. S7's design found it on 2026-09-22 while
> looking for the L1 its dimension was meant to derive from, and `0013` put the buyer back.
> `storage/01-model.md` and `storage/00-decisions.md` carry the full amendment.*

Grant records now reach disk, as organisations only apart from the bounded
exception in `AGENTS.md` under Conventions. A swept day's coverage is either
current or explicitly flagged unreconciled. Each grant has a versioned
`concesion` row with an append-only history, and anything the parser or the store
could not normalise sits in `cuarentena`, reprocessable from L0 alone with no
network call. Every current `concesion` rolls up into one `entidad` per NIF (or per
`idPersona` where the source published no NIF) carrying every observed grafía of
its name.

## Unit 6, the 2025 backfill: built, with January and February loaded

*Headed "In progress — unit 6" until 2026-10-15. The command side is built; the year is
loaded for January and February only, and the rest is the owner's to launch (see Now).*

Added so far: range completeness (`barrido.py --completitud`, which answers
*which days of a range were never attempted* rather than counting the
invocation) and `conciliacion.py`, which compares per-entity totals against
`grandesbeneficiarios` summing `ayuda_equivalente` and publishes its coverage
with a denominator.

**No year has been backfilled.** *(2026-10-25: January–June 2025 are loaded, §76; the whole database is 666 MB.)* The 2025 run is the owner's to launch, costed at
**~2,400-2,700 requests, ~4 h and ~14 GB** against a public service. *(Still true of the whole year on 2026-10-15: January and February are loaded, §16 and §38. The same estimate adds ~65–73 min of local work, `PROGRESS.md` §14b, O6-2.)*

**Contracts are no longer untouched, and contracts are now parsed.** Unit 7
(2026-09-16) added `migraciones/0009_l0_documentos.sql`, `fuentes/boe.py`,
`db/documentos_integros.py` and the seventh entry point,
`comandos.recogida_boe`: a day's 5A summary and its announcements stored whole
and verbatim in `l0_documentos`. Unit 8 (2026-09-17) added
`migraciones/0010_l1_contratos.sql`, `parseo/anuncios.py`, `db/contratos.py` and
the eighth entry point, `comandos.proyeccion_boe`: L0 in, one `contrato` row per
awardee and lot out, no network. Unit 9 (2026-09-17/22) added
`migraciones/0011_observaciones_boe.sql` and the ninth entry point,
`comandos.barrido_boe`, so the range sweep now exists. *This paragraph said
"**no range has been swept** (unit 9)" until 2026-09-22; the command is built and
tested, and **no range has been swept against a persistent database**, which is
the narrower claim that is still true.* Unit S5 (2026-09-22) added
`migraciones/0012_convocantes.sql`, `dominio/convocante.py`, `db/convocantes.py`
and the tenth entry point, `comandos.convocantes`, the BDNS payer dimension,
derived from current `concesion` by upsert, no network (`PROGRESS.md` §20). Unit S7
(2026-09-22) added `migraciones/0013_organos.sql`, the buyer's five columns on `contrato`,
`dominio/dominio_politica.py` with `datos/dominio_politica.csv`, `db/organos.py` and the
eleventh entry point, `comandos.organos`, the BOE buyer dimension, derived from current
`contrato` by upsert, no network (`PROGRESS.md` §21). Unit S8 (2026-09-22) added
`migraciones/0014_vistas.sql` (`v_concesion_rollup`, `v_adjudicacion` and `v_cobertura`)
and the twelfth entry point, `comandos.cobertura`, which prints every `v_cobertura` row
as `numerador/denominador [poblacion]`, applies no migration and always exits 0
(`PROGRESS.md` §22).

**`0009` through `0014` are applied and frozen since 2026-09-22.** The first real run
(`recogida_boe 2025-01-15` → `proyeccion_boe` → `convocantes` → `organos` → `cobertura`, all
against 5433, `PROGRESS.md` §23) applied the six together; their checksums are now what
`migracion` says they are, and a correction to any of them is a `0015`-or-later. The first
such was `0015_l0_paginas_ventana_iso.sql`, written the same day and applied hours later by a
second `organos` run: `0001`–`0015` are frozen on 5433.

**`0016_tipo_entidad.sql` (P1) was written 2026-09-22 and is unapplied on 5433.** The next
command there that applies migrations (the intended one is the owner's
`python -m boe_agent.comandos.entidades`) applies and freezes it, and the same run writes
`tipo_entidad` on the 27,374 `entidad` rows (the column's `DEFAULT 'sin_clasificar'` is what
lets them gain it first). Until then its CHECK and its view body are still editable in place.

> *Applied 2026-09-23 by exactly that command: `0001`–`0016` are now frozen on 5433. The
> run updated 27,374 entidades and printed `sin tipo de entidad: 1199/27339 = 4.386%` and
> `dinero sin tipo de entidad: 27,602,658.65 / 733,546,980.84 = 3.763%`. The 1,234
> `sin_clasificar` rows are `V` 685 · `Q` 476 · `N` 32 · `W` 5 · `Y` 1 (plus 35 without a
> NIF). Cruz Roja reads `sin_animo_lucro`. PROGRESS.md §24.*

**`0001`–`0025` are applied and frozen on 5433 as of 2026-09-24**, per `migracion.aplicada_en`
(UTC): `0017`–`0020` on 2026-09-23 at 07:38, `0021` at 10:58, and `0022` at 16:05; `0023`–`0025` on
2026-09-24 at 09:57, at the owner's request, by calling `migraciones.aplicar` directly, so no
command ran and no request went to BDNS or BOE. Any schema change is now `0026` or later. *(Since 2026-10-02 `0031` is the last frozen, and
`0032` was written on 2026-10-15 and is not applied: a new one is `0033`.)* *(2026-10-16: `0032` and `0033` applied, §55; a new one is `0034`.)* *(2026-10-17: `0034` to `0037` written, not applied; a new one is `0038`.)* *(2026-10-19: `0034` to `0037` applied, §65.)*
Checked read-only afterwards: `buscar getinsa` → `nif:B84840685`, `ficha telefonica` →
`nif:A78053147` (1 contract, 2157000.00), and the two views `0025` re-created serve 7 and 0
rows, as before.

> *The six paragraphs below ("five" until 2026-10-15; `0026`'s is the sixth) were written while each migration was still unapplied and are
> kept as they stood.*

**`0017_retraso_publicacion.sql` (P2) was written 2026-09-23 and is unapplied on 5433** until
a writing command runs there (the intended one is `entidades` or any projection;
`retrasos` itself applies nothing and exits 2 until then). Until then its column and both
view bodies are still editable in place. PROGRESS.md §25.

**`0018_busqueda.sql` (P3) was written 2026-09-23 and is unapplied on 5433** as well: `0017`
and `0018` are both written and unapplied there, and the next writing command applies and
freezes the two together. `0018` adds a normaliser, six indexes and four search functions and
writes no row, so applying it changes no stored value; until then its normaliser — the six mojibake
families and the accent list — and the four function bodies are still editable in place.
`buscar` applies nothing and exits 2 on a base without the four functions. PROGRESS.md §26.

**`0019_metricas.sql` (P7) was written 2026-09-23 and is unapplied on 5433** too: `0017`,
`0018` and `0019` are written and unapplied there, and the next writing command applies and
freezes the three together. `0019` adds seven views and writes no row; until then their
bodies are still editable in place. `metricas` applies nothing and exits 2 on a base
without them. PROGRESS.md §27.

**`0024_buscar_adjudicatarios.sql` (P3b) was written 2026-09-24 and is unapplied on 5433**,
like `0023`: the next writing command applies and freezes both. It adds one function and
writes no row. Until then `buscar` and `ficha <texto>` exit 2 there naming `0024`; `ficha
<NIF>` is unaffected. PROGRESS.md §32.

**`0025_metricas_nif_adjudicatario.sql` (P7b) was written 2026-09-24 and is unapplied on
5433**, like `0023` and `0024`: the next writing command freezes `0023`–`0025` together. It
re-creates `v_metrica_concentracion_organo` and `v_metrica_solapamiento` with
`upper(nif_adjudicatario)` and writes no row, so applying it adds no row and changes no
figure served today (0 lowercase NIFs, measured read-only). Until then both view bodies are
still editable in place. PROGRESS.md §33.

**`0026_procedimiento.sql` (S6b) was written 2026-09-25 and is unapplied on 5433.** The first
writing command there applies and freezes it (the intended one is `proyeccion_boe
2025-01-15`, which is expected to re-version the 7 current contracts as `reparseados`).
Until then `metricas` exits 2 there, naming `v_metrica_procedimiento`. Rows written before
`anuncios_l1/4` keep the four new columns `NULL` until their day is re-projected, so that
run must follow the apply: until it does, `lote sin procedimiento` would read 7/7 there and
the metric's `NULL` row would hold all €2,491,588.51. `PROGRESS.md` §36.

> *Until P7 the paragraph above read "`0017` and `0018` are both written and unapplied
> there, and the next writing command applies and freezes the two together".*

> *The paragraph below was true until that run and is kept as it stood:*
>
> **`0009` through `0014` have never been applied to a persistent database** — which is the
reason `0010` could still be edited in place on 2026-09-17 when `ofertas_recibidas` came
out of it (storage decision 16), the reason `0013` itself could be edited on 2026-09-22
after its own first commit (`organo_grafia.organo_raw` made nullable, `5353d4c`), and the
reason all six are still editable today. After the first real run, never again.
*(This caveat named `0009`–`0013` and set `0014` aside in a parenthesis, for the hours
between S8's Task 1 and its documents task on 2026-09-22. `0014` is not a special case: the
same runner applies it, on the same first command, and it freezes with the rest. Because it
holds the **bodies of three views**, a correction to one of them is a `0015` with
`DROP VIEW` + `CREATE VIEW` in it, since `CREATE OR REPLACE VIEW` can only append columns.
That is the most expensive kind of freeze in the stream, so it is named in the same sentence
as the others. `PROGRESS.md` §22.)*

> *The paragraph below stood until 2026-10-15 and is kept as it stood. Since 2026-09-30 5433
> holds BOE January and February 2025; see Now at the top.*

**The dev database on 5433 holds one BOE day**: 2025-01-15, 18 announcements declared and
stored, 7 formalisations projected to `contrato` (0 quarantined), 7 `organo` rows, and
`observaciones_boe` with one row (`completo`, 18) from a `barrido_boe` of the same day.
`convocante` holds 421 rows from the January 2025 grants. `PROGRESS.md` §23 has the printed
figures.

> *Until 2026-09-22 this said: "the dev database on 5433 holds no BOE data at all — no
> `l0_documentos`, no `contrato`, because `0009`–`0013` are unapplied there", and gave the
> order `recogida_boe` → `proyeccion_boe` → `organos` as the first run's shape. That order
> was followed.*

> *This paragraph, and the one above it, said `0007` and `0008` had never been
> applied either, and carried that from 2026-09-13 until 2026-09-22. **It stopped
> being true on 2026-09-14**, when unit 6 loaded January 2025: queried read-only on
> 2026-09-22, the dev database on 5433 holds `migracion` rows for `0001` through
> `0008`, `0007_l1_concesiones` and `0008_entidades` both stamped 2026-09-14
> 21:32 UTC, and 41,170 current `concesion` rows. `PROGRESS.md` §16 recorded the
> load; this page, which `AGENTS.md` sends every reader to first, went on saying
> the opposite for eight days. The caveat was right about the wrong migrations,
> which is worse than being stale because it reads as current.*

Everything units 7, 8 and S7
know about BOE they learned from **three declared fixture days**, 2025-03-12 (46
announcements), 2025-08-15 (1) and 2025-03-09 (`sin_edicion`, a Sunday with no edition),
plus one template-B regression file held outside the day corpus; neither `recogida_boe` nor
`proyeccion_boe` has been run end to end against a live database. *(False since 2026-09-22,
when the first real run took 2025-01-15 through both (§23); January and February followed on
2026-09-30 (§40). The fixture corpus is still what the tests know.)*

> *This said "**four cached days** (2025-01-01, 2025-03-12, 2025-06-11, 2025-08-15)" until
> 2026-09-22. Read against `tests/fixtures/boe/manifiesto.json`, which declares exactly
> `2025-03-12`, `2025-03-09` and `2025-08-15`, with summaries on disk for the two published
> ones, **two of the four named days are not in the repository**, and the third is a day
> with no edition, not a cached day of announcements in the sense the sentence implies.
> Every BOE figure this project publishes rests on that corpus, so overstating its size by
> a third is not a detail.*

*This paragraph said "no contract has been parsed … nothing is parsed to L1" and
named the `0009` caveat alone, for the whole of 2026-09-17. AGENTS.md sends every
reader here first, so it is the one page where a stale "what exists" costs the
most, and the justification for editing `0010` rested on a fact this page did
not carry.*

## `entidad` is derived, not versioned

`entidad` and `entidad_nombre` are the one place that is **derived and
recomputable rather than versioned**: a `GROUP BY` over current `concesion`
(`PLAN.md` decision D1, `migraciones/0008_entidades.sql`). Their history is
already held in full by `concesion`, which *is* versioned; versioning them again
would store it twice, with two copies free to diverge.

Recomputing deletes nothing: the recompute is an upsert and never
`TRUNCATE`/`DELETE`, and a grafía that stops appearing is
retained with `veces = 0`. The projection **never touches the network and never
re-extracts a NIF**. It aggregates current `concesion` and reads
`entidad`/`entidad_nombre` back so it can upsert and keep spellings instead of
rewriting them.

> *This last property read "the projection reads `concesion` alone" in `AGENTS.md`
> until 2026-09-13. That was false as written, since `entidades.py` reads both
> dimension tables; what it meant to say, and what is true, is the no-network,
> no-re-extraction property.*

## Read-only modes and migrations

Every command applies pending migrations before doing its work **except the twelve
read-only modes**, `--completitud`, `conciliacion`, `cobertura`, `retrasos`, `buscar`,
`metricas`, `cola estado`, `ficha`, `evaluar_ruta`, `web`, `evaluar_preguntas` and
`modelfile`, which apply none. `tuberia` applies none either, though it writes: it refuses a
schema it does not expect (exit 2), so [`comandos.md`](comandos.md) lists thirteen commands that
apply no migrations. `comandos.md` tags each command. Since T1b (§98)
a command that applies them first takes the run lock through `escritura.abrir`, one writing
session per database, and exits 3 when another session holds it; the read-only modes take no
lock.

> *Until 2026-10-15 this said "the eight read-only modes" and stopped at `ficha`; P5 and the
> demo added the other four (`evaluar_ruta` reads no database at all), and `AGENTS.md` listed
> twelve from then on.*

> *Corrected 2026-09-23, unit F1's final review: this paragraph said "the seven
> read-only modes" and left `cola estado` off the list: O1 had added it, uncounted,
> earlier the same day. `ficha` is the eighth read-only mode, not the seventh.*

> *Later on 2026-09-23 this paragraph read, as it stood: "Every command applies pending
> migrations before doing its work **except the six read-only modes**, `--completitud`,
> `conciliacion`, `cobertura`, `retrasos`, `buscar` and `metricas`, which apply none." Unit
> F1 added `comandos.ficha`, the seventh.*

> *Later still on 2026-09-23 this paragraph read, as it stood: "Every command applies pending
> migrations before doing its work **except the five read-only modes**, `--completitud`,
> `conciliacion`, `cobertura`, `retrasos` and `buscar`, which apply none." Unit P7 added
> `comandos.metricas`, the sixth.*

> *Later on 2026-09-23 this paragraph read, as it stood: "Every command applies pending
> migrations before doing its work **except the four read-only modes**, `--completitud`,
> `conciliacion`, `cobertura` and `retrasos`, which apply none." Unit P3 added
> `comandos.buscar`, the fifth.*

> *This paragraph read "the three read-only modes, `--completitud`, `conciliacion` and
> `cobertura`" until 2026-09-23, when unit P2 added `comandos.retrasos`, the fourth.*

> *`AGENTS.md` said `--completitud` was "the only read-only mode" until unit 6's
> task 5 added the second one. It read "the two read-only modes" until 2026-09-22,
> when unit S8 added `comandos.cobertura`, the third, and the one with the
> sharpest reason to be one: a reporter whose whole purpose is to answer "how much
> is missing?" must not freeze six migrations' checksums on the way to printing a
> number.*

Read-only is about the **database**. `conciliacion` still paginates the
aggregate, so it costs the public service ~15 requests, paced, while
`--completitud` costs it nothing. **A command's "no network" is not a
claim that it changes nothing.**

Why the exemption: applying a migration freezes its checksum (whole file,
comments included) forever, so it is the least reversible thing this project
does. A mode whose whole point is to answer a question must not do it in
passing. Instead each read-only mode *checks* that what it reads is present and
refuses with a non-zero exit if it is not (see `migraciones.exigir_tablas`):

- `--completitud` requires `conteos_dia` and `l0_paginas`.
- `conciliacion` requires `concesion`, `cuarentena` and `l0_paginas`
  (`TABLAS_EXIGIDAS`).
- `cobertura` requires `v_cobertura` itself plus the eight base tables it reads
  (`concesion`, `cuarentena`, `l0_paginas`, `contrato`, `contrato_cuarentena`, `organo`,
  `observaciones_boe`, `entidad`), because a half-migrated schema otherwise fails later and with a
  worse error. `exigir_tablas` resolves a view through `to_regclass`, so a view name is a
  legal entry in that tuple; S8 made it one.
- `buscar` requires the seven tables its four functions read (`entidad`, `entidad_nombre`,
  `convocante`, `convocante_grafia`, `organo`, `organo_grafia`, `concesion`) **and the four
  functions themselves**, checked with `to_regprocedure`: a base migrated through `0017` has
  every table and no function, so `exigir_tablas` alone would let it through to an
  `UndefinedFunction`. It exits 2 naming what is missing.

> *`0014` is applied on 5433 since 2026-09-22 and `cobertura` reads there. Before that it
> refused with `EsquemaIncompleto` and a non-zero exit, by design: the exemption means the
> reporter never applies the migration that would let it read. `0015` does not affect it:
> `cobertura` requires tables and views, not a migration level.*

> *The list read "seven base tables", without `entidad`, until 2026-09-22, when P1 added
> `entidad` to `TABLAS_EXIGIDAS` because `0016`'s rows read it. `entidad` exists on 5433 since
> `0008`, so `cobertura` does **not** start refusing there: it keeps running, and until `0016`
> is applied the `v_cobertura` it reads is `0014`'s, without the three P1 rows. It checks
> tables, not a migration level, so it cannot tell the two apart.*

> *That said "with `concesion`" until 2026-09-14. It became three tables when the
> reconciliation learnt to separate what BDNS did not publish from what **we**
> withheld, and the euros of the second come from a join against L0. Corrected
> because the fix's own author flagged it and declined to touch a file that was
> not theirs, which is how a figure survives a sweep.*
