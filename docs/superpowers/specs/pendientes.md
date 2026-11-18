# Pending: next steps and open owner decisions

**The one register of what waits.** Every item has an id, the question in one line, and where
its detail lives. A change that settles an item, or opens one, updates this page in the same
commit. Nothing else in the repository is the list: the "Open for the owner" subsections of
`PROGRESS.md` record when each item was raised, and they keep their wording.

## 1. Actions only the owner takes

| id | Action | Detail |
|---|---|---|
| O-1 | ~~Apply `0032` on 5433.~~ **Done 2026-10-16** by Claude at the owner's word ("do it yourself"): design §6's query first, inside a transaction rolled back (quarantine 0/91,236 and 0/1,238, companion 0/0, and 3 of 62 windows unreflected: the three 2026-09 development windows, L0-dev), then a `pg_dump` and `migraciones.aplicar`; `cobertura` and `metricas` exit 0. | [design](2026-10-15-revision-correcciones-design.md) §5–§6; PROGRESS §55 |
| O-2 | ~~Load the rest of 2025.~~ **Done 2026-10-26** at the owner's word (§78): *(2026-11-10, §95: **2026-10-27..2026-11-09 loaded** on 5433 at the owner's word, by Claude: both queues 14/14 at the first attempt, 7,517 grants and 378 contracts, 2 and 1 quarantined. 5434 and `boe_demo.dump` were rebuilt with them on 2026-11-11, at the owner's word; `/metricas` takes 33.1 s.)* *(2026-10-27, §81: **January–October 2026 loaded** too, 2026-01-01..2026-10-26, at the owner's word, by Claude: both queues 299/299 at the first attempt, 469,013 grants and 8,929 contracts, 129 and 15 quarantined. 5434 and `boe_demo.dump` were rebuilt the same day with 2026, at the owner's word; `/metricas` now takes 49.0 s.)* July–December loaded by Claude, both queues 184/184 at the first attempt, 573,673 grants and 7,592 contracts, 488 and 7 quarantined; 5434 rebuilt with the year. 5433 now holds 1,007,532 grants and 12,839 contracts for 2025. The daily re-sweep below still applies. *(2026-10-25, §76: **March–June are loaded**, at the owner's word, by Claude: both queues 122/122 at the first attempt, 342,623 grants and 3,599 contracts, 89 and 8 quarantined. What is left is July–December. 5434 was rebuilt with January–June the same day, CH-1.)* *(2026-10-16, the owner: finish the whole app on January–February first, then load; deferred until then.)* **Load the rest of 2025**: BDNS March to December (~2,400–2,700 requests, ~4 h plus ~65–73 min of local work, ~14 GB for the whole year) and BOE March onwards. Unit 6's clauses 1 and 3 and unit 9's quarantine rate wait on it. Since §52 the BDNS daily re-sweep is `cola rebarrer bdns <hoy-N> <hoy>`, `cola procesar bdns`, then `proyeccion <hoy-N> <hoy>` and the recomputes (`entidades`, `convocantes`, `rutas`); the queue fills L0 only. N is the owner's. | [estado-actual](estado-actual.md); `ingestion/IMPLEMENTATION-ORDER.md` §6, §9 |
| O-3 | **`conciliacion 2025` over January and February** (~15 live requests). It has run once, with January alone (PROGRESS §16). | PROGRESS §16, §38 |
| O-4 | ~~Merge and push `revision-correcciones`.~~ **Done 2026-10-15** (`main` `1e08733`, pushed). | PROGRESS §52 |
| O-5 | **The 30-row human spot-check** of the award-route labels (hidden-label sheet). Not done for either month. | PROGRESS §34, §39; `2026-09-25-p4-hoja-revision-humana.csv` |
| O-6 | **Branch `aws-demo`** (out of this register's scope): not merged into `main` (it has `main` `2a8c17b` merged in since 2026-10-20); its Task 6 (`pulumi up`) is the owner's; its PROGRESS section is §72. | branch `aws-demo` |
| O-7 | *(Done 2026-10-19, §65: the owner ran the four steps; 5433 and 5434 at `0037`, the web on `boe-demo-gemma4:27f0f04ff1fd`.)* **Apply `0034` to `0037` on 5433, then `proyeccion_boe 2025-01-01 2025-02-28`** (`[writes]`, no network), **then switch the demo** (§62): a fresh dump into `despliegue/datos/`, 5434 rebuilt (`down -v`, `up -d db`) with the branch's `roles_demo.sql`, and the web on `boe-demo-gemma4:27f0f04ff1fd`; until then the chat bundle's code cannot serve on today's 5434 (at `0031`). Any writing command applies all four; since §61, `metricas`, `cobertura` and their pages, asked for a period, exit 2 (or 503) on a base without `0036` and name it; since §60, `metricas` and `/metricas` exit 2 on a base without `0035` and name its three views, as they did before `0026` and `0027` were applied. The projection re-versions all 1,648 current rows as `reparseados` (parser `anuncios_l1/7`); until it runs, `0034`'s three columns are `NULL` and say nothing. On a clone: exit 0, `es_pyme` true 882 / `NULL` 766, CPV 1,648/1,648, `metricas` and `cobertura` unchanged. Then the `CONGELADAS` lines of the three. `0036`'s read-only check (its body inside a rolled-back transaction on 5433) was run in §61: 149 rows identical with no period, plus the new one. On a clone with both applied (§60), `metricas` exits 0 and its nine older blocks print the same bytes. The demo copy on 5434 also needs a fresh dump and `roles_demo.sh`: its generated block now grants on the three views, and the script stops at the first missing one. | [design](2026-10-16-unidad-a2-a3-cpv-pyme-design.md) §3 DA-6, §4; [A5 design](2026-10-17-unidad-a5-metricas-contratos-design.md) §3; [A8b design](2026-10-17-unidad-a8b-cobertura-periodo-design.md) §3, §5; PROGRESS §58, §60, §61 |
| O-8 | *(Done 2026-10-19, §68: Claude, at the owner's word, took a `pg_dump` of 5433, then applied `0038` with `migraciones.aplicar` on 5433 and on 5434, re-ran the roles on 5434, and froze its line; `retrasos` exits 0 on both with the same 68 lines, the chat's fingerprint is still `27f0f04ff1fd`.)* **Apply `0038` on 5433, then on the demo copy.** Any writing command applies it (or `migraciones.aplicar`, as O-1 did), with no re-projection: it adds one view. Until then `retrasos` exits 2 on 5433 naming `v_retraso_convocante (migración 0038)`, and `/retrasos` answers 503 on 5434 once the web runs this code. On 5434: `0038` applied and `roles_demo.sh` re-run (its generated block now grants on the view, and the script stops at the first missing relation), or a fresh dump as in O-7. Then `0038`'s line in `CONGELADAS`. Its body was run on 5433 inside a rolled-back transaction (§68): 422 and 612 rows, adding to 41,178 and 50,058. | [design](2026-10-19-unidad-a6-retraso-por-convocante-design.md) §3; PROGRESS §68 |
| O-10 | *(Done 2026-10-28, el mismo día: Claude, a la palabra del dueño, con `migraciones.aplicar` tras un `pg_dump` a `despliegue/datos/boe-5433-antes-de-0041.dump`; `metricas` sale con 0 en los dos (35,2 s en 5433 en frío), `/metricas` en 5434 pasa de 49-57 s a 27,3 s en caliente y 10,1 s con `2026-01` (estados de caché distintos; el par controlado es el de la copia del diseño, 34,7 s → 24,6 s), el chat contesta con filas y su huella, recalculada contra el 5434 vivo, sigue siendo `27f0f04ff1fd`; la línea de `0041` está en `CONGELADAS`. La igualdad también está medida sobre los datos del propio 5433: el volcado previo restaurado en un contenedor imprime un `metricas` idéntico byte a byte, 639 líneas, al del 5433 con `0041`.)* **Aplicar `0041` en 5433 y en 5434** (`migraciones.aplicar`, como O-8 y O-9: no añade relaciones, no reproyecta y no escribe datos; hasta entonces las métricas siguen con la forma de `0037`). Después, su línea en `CONGELADAS`. Lo que compra, medido el 2026-10-28 en una copia de `boe_demo.dump` (2025 y enero–octubre de 2026): `metricas` sin periodo 34,7 s → 24,6 s con la salida idéntica byte a byte (las siete vistas de concesiones leen en paralelo; `v_metrica_ruta` 2,9 s → 0,6 s), y `metricas 2026-01` 7,3 s → 8,2 s, el precio del trato. En 5434 la página `/metricas` partía de 49–51 s. | [diseño](2026-10-28-unidad-metricas-paralelas-design.md); PROGRESS §83 |
| O-9 | *(Done 2026-10-20, §71: Claude, at the owner's word, took a `pg_dump` of 5433 into `despliegue/datos/boe-5433-antes-de-0039.dump`, applied `0039` with `migraciones.aplicar` on 5433 and on 5434, re-ran `roles_demo.sh` inside the 5434 container, and froze its line; `metricas` and `ficha` exit 0 on both with identical output, `/metricas` and `/ficha` answer 200, and the chat's fingerprint is still `27f0f04ff1fd`.)* **Apply `0039` on 5433, then on the demo copy.** Five steps, as O-8: (1) a `pg_dump` of 5433 into `despliegue/datos/`, beside the pre-`0038` one; (2) `migraciones.aplicar` on 5433, then on 5434 (it adds five views and needs no re-projection); (3) `despliegue/roles_demo.sh` re-run on 5434, whose generated block now grants on the five views (the script stops at the first missing relation); (4) `metricas`, `ficha`, `/metricas` and `/ficha` checked (exit 0, HTTP 200) and the chat's fingerprint still `27f0f04ff1fd`; (5) `0039`'s line in `CONGELADAS`, with any text check on its SQL deleted in the same change. Until then `metricas` and `ficha` exit 2 on 5433 naming the five relations with `(migración 0039)`, and `/metricas` and `/ficha` answer 503 on 5434 once the web runs this code; `/ficha` is one of the demo's main pages, so merging and applying on the same day avoids the gap, and whether to merge before applying is the owner's call. Checked on a clone (2026-10-20, a `pg_dump` of 5433 with `0039` applied there, `main` `449ebe8` against the branch): `metricas`, `metricas 2025-01` and four `ficha` runs exit 0 in both trees and print 0 changed old lines. | [design](2026-10-19-unidad-a2b-a3b-paginas-design.md) §3, §5; PROGRESS §71 |
| O-11 | **The AWS demo on RDS: the first deploy** (`preparar.sh`, `pulumi up`, `demo.sh encender`). Before that `pulumi up`, the existing `demo` stack needs two settings it lacks (checked 2026-10-30: it holds `limiteMensualUsd` 5 and no `zona`): `limiteMensualUsd` 12, and a `zona` that offers `m7i-flex.large`, chosen with the LEEME's command, since changing it later replaces the database. Then the design's six checks: the full restore with data and its log line `40 de 40`; `set_config('temp_file_limit', …)` refused to the chat, and 3,286 functions in `pg_catalog`; the coverage read, the pages and the 22 development questions on `db.t4g.micro`; a full `apagar`/`encender` cycle; the watchdog, by hand; and a code-only redeploy that skips the restore, then one with a new dump that restores. The results go to `2026-10-29-demo-aws-rds/medicion-primer-despliegue.txt`. The LEEME's *Las seis comprobaciones de la base* has the commands. The first `demo.sh encender` from a stopped database also checks the web's own boot, because `esquema.LIMITE_LISTAS` (5 min) has only run on local stand-ins for a slow disk ([hechos-medidos](hechos-medidos.md)), never on RDS: `web` reaches `web.listo` with `docker inspect` showing `RestartCount` 0, note `arranque_s` and `listas_s` from `web.listo` (`demo.sh registro`, or the saved query `boe-demo/arranques`), and note `EBSByteBalance%`, since AWS publishes 10.88 MB/s for a `t4g.micro` once its burst is spent. A boot that gets close to 5 minutes per read goes to O-12 with the pages. | [design](2026-10-29-demo-aws-rds-design.md) §8; PROGRESS §86, §89, §91 |
| O-12 | **If a page passes the pages role's 30 s on `db.t4g.micro`** (check 3 of O-11): keep the micro, the only RDS class the Free plan allows, or go back to Postgres in Docker on the instance, which keeps every revoke. A local stand-in held to 125 MiB/s and 1 GiB with no swap already sits at that limit (`/`: six 503s and two 200s, in 26.4 s and 28.5 s), and at 11 MiB/s, close to a `t4g.micro` with its burst spent, `/` answered 503 on all 13 tries over six minutes ([hechos-medidos](hechos-medidos.md); [the recipe](../../../.claude/skills/verify/copia-lenta.md) repeats it). `demo.sh` polls `/` with `curl -f` for 20 minutes, so a 503 there keeps `encender` waiting, and with the burst spent it may give up. | [design](2026-10-29-demo-aws-rds-design.md) §12; PROGRESS §89 |
| O-13 | **The RDS-managed secret's rotation while the database sleeps.** Unknown whether a rotation that falls while it is stopped leaves the secret in a bad state; the boot reads the current value each time. Watch it in the first weeks of use. | [design](2026-10-29-demo-aws-rds-design.md) §12 |
| O-14 | **One query can restart a 1 GiB PostgreSQL, the size of the AWS demo's database.** RDS itself has not been tried. A value of 1 GB built by `repeat`, `format` or `string_agg` over `generate_series` passes `guarda.comprobar`; on 1 GiB without swap the kernel kills the backend and the server resets every connection (measured 2026-10-30 on local `postgres:16`). PostgreSQL has no per-query memory cap and no list of names closes it; the old Docker database died the same way with two such values in one query. The cost is a few seconds of outage with no data lost, and only the owner's SSM tunnel reaches the demo. Accept it as it is, or refuse `repeat` and `format` by name too, which narrows it without closing it: refusing `string_agg` too would refuse every query that uses it, an ordinary aggregate that `pregunta/revision.py` already recognises in the model's SQL (`_AGREGADOS`) (Claude's pick: accept, and look again if the demo is ever opened to the public). | [design](2026-10-29-demo-aws-rds-design.md) §12; [hechos-medidos](hechos-medidos.md) |
| O-15 | **The visitor's question in the production log.** `chat.pregunta` keeps the typed question and the model's SQL, masked: a natural person's NIF since G1, and an email, a Spanish phone number or an IBAN since §88. A personal name typed into a question stays as typed, because no pattern tells it from the organisation names the questions are full of. Whether a name-recognition model such as Presidio would blank those too is unmeasured, since none was run here. With §87 the line can reach CloudWatch, kept 90 days. Keep the text as it is now, or log only its length and a hash on AWS. (Claude's pick: keep it while only the owner's SSM tunnel reaches the demo, since the text is what shows what people ask; look again if the demo is ever opened to the public.) | [registro design](2026-10-20-registro-design.md) §2; PROGRESS §88 |
| O-16 | **Whether `PROGRESS.md` merges with `merge=union`.** Two parallel units still conflict where each inserts its section above the newest one. Union takes those conflicts to 0 with every new section whole, in a replay of the three merges of 2026-11-04. The price: sections can land out of order (§91 below §88), and both sides of a real edit to one line stay without a conflict. | PROGRESS §92 |
| O-17 | **Whether a docs-only push skips the suite on CI.** 4 of the 17 updates of `origin/main` up to `57a49d0` in the owner's clone changed only docs and still ran the whole suite (`git reflog show origin/main`, then `git diff --name-only` between neighbours; a fetch step can hold several pushes). `uv run pytest tests/guardas tests/apoyo/test_puntos_de_entrada.py` ran 167 tests in 0.49 s on 2026-11-05, and they include every test that opens a doc except one. A search of `tests/`, `src/` and `despliegue/aws/tests/` for `.md"` and `"docs"` finds two tests outside `tests/guardas` that open a doc: `test_puntos_de_entrada.py`, which that command runs, and `despliegue/aws/tests/test_compose.py`, which reads `despliegue/aws/LEEME.md` and runs only in the `aws` job. If the skip covers that job, a docs-only push can break that test with no run to show it. The price: `pruebas.md` says CI runs the full suite on every pull request and every push to `main`, and that sentence would have to change. | PROGRESS §93, §94 |
| O-18 | **Run the full projection that anchors each window on 5433** (`proyeccion 2025-01-01 $AYER`, `[writes]`). The migrations are done: on 2026-11-14 Claude applied `0042`, `0043` and `0044` on 5433 at the owner's word, with `migraciones.aplicar` after a full backup, and their lines are in `CONGELADAS`; the demo copy on 5434 gets them from the pipeline's next dump. `carga-de-meses.md` (*Applying `0042`, `0043` and `0044`*) says why the projection is not to be skipped and what it printed on a clone of 5433's data: no write to `concesion` where L0 did not move, one `recorte_proyectado` row per window. | [design B6](2026-11-14-unidad-b6-dia-menguante-design.md) §7; `PROGRESS.md` §103 |

## 2. The review of 2026-10-15: spec gaps, for the owner to rank (A)

Found by the whole-project review at `main` `2b84fd5`. Each is in a spec and has no unit.

| id | Gap | Where the spec says it |
|---|---|---|
| A1 | BDNS convocatorias are never ingested, so grants have no `finalidad`; money by policy area prints "no computable". | storage decision 13 and S2's done-when; `ingestion/01-sources.md`, `07-layers.md` |
| A2 | ~~CPV (what was bought) is not stored; it is in L0, so a parser bump and a migration re-version without a fetch.~~ **Stored 2026-10-16** (§58, `0034`, not applied: O-7): `contrato.cpv_codigos` and `cpv_raw`, from `<materias_cpv>` (100%, coarse codes). **A2b served on the pages by `0039`** (2026-10-20, §71, applied the same day: O-9): `v_metrica_cpv`, one row per published code with `anuncios`, `lotes` and `euros` that do not add across codes, printed by `metricas` and `/metricas` with the companion `lote sin CPV legible`, and what was bought per code in `ficha` and `/ficha`. The chat does not see it, so its fingerprint stays. Left: the chat (`v_adjudicacion` carrying the CPV changes the fingerprint, so it goes with C8); the detailed codes of the free-text block (90.6%, per lot in 257), not stored. | storage decision 12; `storage/04-taxonomias.md`; [design](2026-10-16-unidad-a2-a3-cpv-pyme-design.md) |
| A3 | ~~`es_pyme` is not stored, though decision 16 keeps it.~~ **Stored 2026-10-16** (§58, `0034`, not applied: O-7): `true` when the announcement prints «El adjudicatario es una PYME.», `NULL` otherwise, never `false` (the owner's decision). **A3b served on the pages by `0039`** (2026-10-20, §71, applied the same day: O-9): `v_metrica_pyme`, one row per buyer, in `metricas` and `/metricas` with the companion `adjudicatario sin marca PYME`, and the mark per award in `ficha` and `/ficha`. A lot counts as SME only when every awardee is marked, and `NULL` is never read as "not an SME". Left: the chat (with C8); the wording-drift guard (DA3b-3): the companion counts `es_pyme IS NULL` rows and cannot tell silence from a change in the BOE's wording, which would need the parser to keep unlabelled pairs or a pass over L0, so it waits for the first load of new months (the wording was checked on everything loaded: 0 of 1,238 announcements word it otherwise). One caveat for that companion: an `es_pyme` `NULL` on a row projected before parser `anuncios_l1/7` means "never read", which the companion would call silence; 5433 is fully re-projected (O-7), so it does not bite today, but a database holding rows from before `anuncios_l1/7` would show a false gap. | `storage/00-decisions.md` (16); `0010`'s header |
| A4 | Contract awardees are not in `entidad` (no `forma_juridica`, `tipo_entidad`, `es_ute`); P3b decided against it and the storage spec was not amended. | `storage/03-entidades.md`; P3b design |
| A5 | ~~Contract metrics lack top-3, funder dependency and repeat buyer→winner pairs; none is listed as "no computable".~~ **Built 2026-10-17** (§60, `0035`, not applied: O-7): `v_metrica_concentracion_organo_top3`, `v_metrica_dependencia_adjudicatario` and `v_metrica_pares_organo_adjudicatario`, printed by `metricas` and `/metricas`. The chat does not see them, so its fingerprint stays. Left with C8: when the chat is re-baked, `euros_top3` can move into `v_metrica_concentracion_organo` and the separate top-3 view can go. | `postproceso/04-metricas.md`; [design](2026-10-17-unidad-a5-metricas-contratos-design.md) |
| A6 | ~~Publication delay per body against the legal (LGS) deadline is not built; `retrasos` prints no companions.~~ **Built 2026-10-19 without the deadline** (§68, `0038`, applied 2026-10-19: O-8): `v_retraso_convocante`, one row per award month and granting body with `percentile_disc` quantiles and the month's censoring mark; `retrasos` and `/retrasos` print it after the month lines (20 bodies per month by number of grants) and then the grants companions. The chat does not see it. Left: **A6b**, the legal benchmark. No file in this repository cites the statutory number of days, the date it runs from or its article, and the owner chose on 2026-10-19 to build the rest first. It needs those three from the owner; until then nothing compares a delay with a deadline. | `postproceso/01-derivadas.md`, `04-metricas.md`; [design](2026-10-19-unidad-a6-retraso-por-convocante-design.md) |
| A7 | Deserted lots: S6's done-when (`BOE-B-2026-24087`, 22 lots, 13 awards) cannot be met; `adjudicatario_raw` is `NOT NULL`. | storage decision 11, S6 |
| A8 | ~~No period filters, and the metric views have no period grain.~~ **Done for the metrics 2026-10-16** (§55, `0033`): `metricas [AAAA-MM [AAAA-MM]]` and `/metricas?desde=&hasta=`. Left: ~~**A8b** `v_cobertura` has no period, so a filtered report's companions cover everything loaded (and say so)~~ **done 2026-10-17** (§61, `0036`, not applied: O-7): 31 of its 33 rows without `ventana` follow the period and say so in `poblacion` (`, del periodo`), the windowed rows return only the period's windows, and two lookup-table figures stay of everything loaded; `cobertura [AAAA-MM [AAAA-MM]]` and `/cobertura?desde=&hasta=`; **A8c** `buscar` has no period (four of its five corpora are dimensions; the other two need new function signatures, which reach the chat's wrappers). | [design](2026-10-16-unidad-a8-periodo-design.md); `postproceso/02-busqueda.md`, `04-metricas.md` |
| A9 | ~~The "commitments, not disbursements" label every figure must carry is printed nowhere.~~ **Done 2026-10-16** (§57): `dominio/compromisos.py`, printed by `metricas`, `ficha` and `conciliacion` and on every web page; not in the chat's prompt (its fingerprint). | `ingestion/00-decisions.md` |
| A10 | Excluded natural persons are a record count, with no money beside the organisations' total. *(2026-10-17, §60: not computable from what is stored. L0 keeps BDNS pages with the natural persons already removed and only their count in `l0_paginas.registros_descartados`, so their money needs a new column filled at ingest and a re-fetch of January–February: live requests, the owner's word.)* | `ingestion/05-scope-rules.md`; decision 9 |
| A11 | No CI; the differential-filter tests run only under `-m red`; `db` tests skip without Docker. | `ingestion/06-validation.md` |
| A12 | "Quarantine above threshold pages a human": no notifier, only an exit code. | `ingestion/06-validation.md` |

## 3. The review of 2026-10-15: the other items, not chosen yet

Done in §52: **B1, B3, B4, B7, F1**, and the documents pass **E1–E6, F2, F3**. Done in §53: **E9**. Done in §54: **E13**. Done in §57: **B11**, **B13** (and A9 above). Done in §55: **D5** (`metricas` reads its nine views, companions and period rows in one transaction; the `0029` function check keeps its own) and half of **B8**.

- **Logic.** B2: no periodic full re-sweep for in-place corrections (`ingesta_de_un_dia`, one day at a time). B5: the per-window quarantine threshold `0.995` was set by a development fixture. B6: a day that shrinks gets stuck (last page lost, `VentanaMenguada`, `LoteVacio`, probe 0) and its withdrawn grants stay current. *(Built 2026-11-14, unit B6, §103, merged as pull request 10: a lost page leaves the cut; a shrink past the threshold or to an empty batch is applied once a complete observation 12 h after the walk confirms it, within the records the source dropped since the last projection (`recorte_proyectado`, `0044`); what that rule refuses, a shrink mixed with additions or a day the source declares empty, a person accepts with `proyeccion --aceptar-merma`. No day was stuck on 5433.)* B8: `metricas` and the chat never state their period; the prompt and the header hard-code *enero y febrero de 2025*. *(Half done 2026-10-16, §55: `metricas` and `/metricas` print the period from data, and the page header no longer names one. The chat's prompt still says *enero y febrero de 2025*: any edit to it changes the fingerprint, so it goes with C8's re-bake, the owner's call.)* B9: `/metricas` prints only contracts companions under the overlap view. B10: the chat dates a contract by its publication day, a grant by its award day. B11: `proyeccion_boe` counts Sundays and days without 5A as failures, so every range exits 1. *(Done 2026-10-16, §57: they are `vacias_por_la_fuente` when the day's last observation is `sin_edicion` or `sin_5a`.)* B12: one conflicting code aborts the whole payer or buyer dimension. *(Done 2026-11-12, unit T1b, §98: a buyer whose codes lead to two domains is written with domain 0 and no department, a payer with two INVENTE codes with none, each listed in `incoherentes`, and the rest of the dimension is written.)* B13: `/metricas` shows the first 20 rows by key, not by money. *(Done 2026-10-16, §57: by money, the key breaking ties.)* B14: soft flag global, delay p90 over-censored, 0,00 lots coloured as a defect, `parcial` never filled.
- **Chat.** C1: a grants+contracts total passes the evaluator (p10). C2: the chat role reaches `importe` and `importe_adjudicacion`; the `importe` guard test misses `DISTINCT`, `coalesce`, `CASE`. C3: awardees matched by `ILIKE '%texto%'`. C4: pages show natural-person NIFs (DW-11) while the chat masks them (DW-16/22). C5: `v_metrica_composicion` mixes ledgers in one `euros` column; p29 asks for a bare rate. C6: G1's open list: K threshold, AST validation, abstention scoring, a second revise turn, captcha / Prompt Guard, `POST`. C7: the compose file omits G1's overrides; the mask misses `ES`-prefixed and spaced NIFs. C8 (found in §52): the prompt rule that names `v_cobertura`'s figures lacks the three `0032` adds; adding them changes the fingerprint `3ef39f777eb8`, so the model is re-baked and re-scored. With that re-bake, A5's `euros_top3` can join `v_metrica_concentracion_organo` (§60). Since §61 the list is four figures short: `0036` adds `contrato sin fecha de publicación`. *(2026-10-17, §62, branch `chat-c1-c8`: C1, C2, C3, C5, C7, C8, B8's chat half and B10 built, C4 settled by the owner as OD-1 (b), pages mask person NIFs; C6 settled as OD-3, none of G1's list; the model re-baked as `6e4150687978` and scored once, lower than `3ef39f777eb8`: see C9.)*
- **C9** (§62) A second prompt round, the owner's call. The bundle's prompt scored dev 12/22 (10/18 like for like against the old prompt's 13/18 on the same data), held-out 4/10 (seen; was 5/10), unseen `inedito` 4/10 (4/9 without i10, which B8 made unanswerable). The review's likely causes, each a prompt change and so a new fingerprint: example 5's positional `GROUP BY 1` (copied into p01, i07, i10); `v_anuncio_publicado`'s description, which does not say it holds announcements without a contract (p06, p24); no stated format for text month columns (p08); and a rule that `importe_lote` is summed only under `representa_al_lote` (p11, both prompts). A new round needs a new unseen slice: `inedito` is now seen. *(2026-10-18, §63, branch `chat-r2`: the four changes made, a second unseen slice `inedito2` written first, the model re-baked as `27f0f04ff1fd` and scored once: dev 15/22, held-out 4/10, `inedito` 4/10, `inedito2` 3/10. The month fix took, the positional group only in p01, the lot rule not at all. Keep or merge is the owner's.)*
- **C10** (§62) Typed NIF forms the masks still let through, listed in `web/enlaces.py`; none occurs in the data (a broad scan of every text column on the scoring copy).
- **C11** (§62) The answer card's period block shows `2026-09: 3/30`, the three L0-dev windows; it goes with L0-dev.
- **C12** (§63) Two mechanical errors the prompt wording did not fix: `GROUP BY 1` over a select list of aggregates (p12, i07, i10, i19), which Postgres rejects, and `sum(importe_lote)` with no `representa_al_lote` filter (p11, i14). A check in `pregunta/` after the model answers could rewrite the first and send the second back for revision; either changes the flow, not the fingerprint. *(Built 2026-10-18, §64, branch `chat-c12`, not merged: the positional `GROUP BY` is removed, the lot sum and a name compared with `=` or `LIKE` go back to the model on the first attempt, and the fingerprint stays `27f0f04ff1fd`. With retry: desarrollo 15 to 18 of 22, reservado 4 to 5 of 10, inedito 4 and inedito2 3 of 10 unchanged. Left for the owner: i19's awardee predicate against its reference, i10's rewritten query over an unloaded month, and `ILIKE` on names.)*
- **C13** (2026-10-19) The chat as a draft query beside the pages. The blind set `inedito3` gave 1 of 7 answerable questions right (§67); the owner chose option 3 of [`2026-10-19-chat-opciones.md`](2026-10-19-chat-opciones.md) on 2026-10-19: "the first one by now, I will go with better later". The page and the home page present the chat's answer as a draft and point to the pages; the prompt and the fingerprint `27f0f04ff1fd` stay. Built on branch `claude/chat-opciones-4f700c` and merged into local `main` (`dc786ba`, through `cefbffc`). Measured on the blind set `inedito4` (§69, [`2026-10-19-inedito4/`](2026-10-19-inedito4/README.md)): the pages give every reference figure for 11 of 20 answerable questions, part for 1 and none for 8, and the chat answers 3 of the 20; the two together reach 13. The pages answer lookups of one organisation (`/ficha`) and the fixed splits and rankings of `/metricas`; they miss rankings by ministry or region and splits by contract type, region or call. Open for the owner: whether that supports C13 as built, or calls for page work on those splits first.
- **C14** (2026-10-19) A stronger model behind the same check (option 1 of the same document), deferred by the owner ("better later"). Before it: a blind set larger than `inedito3`'s seven answerable questions, written before the change. Written 2026-10-19: `inedito4` (§69), 20 answerable and 5 unanswerable, blind, on which `27f0f04ff1fd` scores 3/25 first try and 5/25 with retry (3/20 answerable, 2/5 declined; 2/16 without the 9 repeats of earlier questions). A candidate model is judged on it, scored on the same copy. One caveat for that comparison: i52's reference wants one row where one row per ledger is a fair answer, so a candidate that splits it fails there too. Open with it: whether the chat's questions and prompt may go to a hosted model (DW-7), since the Mac's 16 GB leaves little room for a local model larger than gemma4.
- **C15** (2026-10-25) Two ledgers in one column. On the AWS instance qwen2.5-coder 3b answered p10 with `SELECT sum(ayuda_equivalente) … FROM concesion … UNION SELECT sum(importe_propio) … FROM v_adjudicacion …`: the grant sum and the contract sum as two rows under the header `ayuda_equivalente`. It scored `fallo`, but C1's `suma prohibida` did not flag it, and the card showed only the general two-ledger warning. *(Built 2026-10-25, §75, branch `libros-en-una-columna`, not merged: a `UNION` in a query that names relations of both ledgers goes back to the model on the first attempt as C12's fourth check, runs on the second, gets its own warning on the card, and gets its own line in the evaluator, which leaves the score alone. No reference query and no prompt example fires it; the fingerprint stays `27f0f04ff1fd`. Left for the owner: whether to block such an answer on the second attempt instead of showing it with the warning, which departs from C12's point 5 and would lose a legitimate `UNION` of NIFs; whether a `UNION` with a correct `libro` label per branch should pass; and whether to name `UNION` in the prompt rule, which moves the fingerprint and means re-baking and re-scoring.)*
- **Code not needed.** D1: about 300 lines called only by tests. D2: duplicated rules (four figure types, four `0.8` thresholds, six copies of the latest-observation order). D3: defensive code for unobserved inputs. D4: `web/forma.py` re-parses CLI text. D5: `metricas` reads ten views in ten transactions.
- **C16** (2026-10-25) What the chat says when a query finds nothing or a retry fails. *(Built 2026-10-25, §77, branch `chat-vacias-y-fallos`, not merged: a result with no row or only zeros and NULLs is `vacia` (notice, amber dot, WARNING); the revision's messages that attempt 2 ran anyway go on the card; a retry that gives no query keeps attempt 1 and names the cause; two new revision checks, a closed-list value that does not exist and a NIF the question did not give, with the lists read from the copy at startup. Fingerprint `27f0f04ff1fd` unchanged. Left: whether i26, i39 and i41's references, which search by a NIF their question does not give, should search by name.)*
- **Documents.** E7: `arquitectura.md` counts (nineteen entry points, four leaves). *(Done 2026-10-28, the retro: the list now reaches `comandos.modelfile` (22) with an amendment note, the leaves line counts thirteen dated modules, and `AGENTS.md` keeps only the count and the grep, with the list in one place; `tests/apoyo/test_puntos_de_entrada.py` already held `AGENTS.md`'s count to the real one.)* E9: `PLAN.md` ids (D1, O1.3, I-6, m-14) resolve only in the gitignored `.superpowers/`. *(Done 2026-10-16, §53: what tracked files cite there is copied in [`../notas-citadas/`](../notas-citadas/README.md). m-14 is a branch-review id, not a `PLAN.md` one.)* E10: `hechos-medidos.md` stops at 2026-09-25. E11: `AGENTS.md`'s "nothing is ever DELETEd" against `registros/`. E12: smaller drift across specs. E13 (found by E9, 2026-10-16): ten citations name the wrong note or a figure their note does not hold: "`PLAN.md` D-1" as an open decision when the open question is `_medido.md`'s, D-7 called open, 23,922 placed in «La muestra», «en la duda, persona» quoted as `_constraints.md` 1, and six more; each is in [`../notas-citadas/README.md`](../notas-citadas/README.md) under «Citations the copies show to be wrong». *(Done 2026-10-16, §54: items 1–3 and 5–10 annotated where they stand, old wording kept, and two more "`PLAN.md` D-1" sites with them. Left, with the reason: item 4 and `0007`'s half of item 8, frozen migrations; two of item 5's three sites, which cite `_constraints.md` 1 for the premise that note does hold.)*
- **Readability.** F4: half of `estado-actual.md` is history. F5: `PROGRESS.md` (542 KB) has no index. F6: counts stated in several docs. F7: an English↔Spanish glossary. F8: a spec index with each file's status. F9: one convention for amended docs. F10: commit subjects over 200 characters. F11: local `launch.json` entry for a deleted worktree.

### Left by §52 (found by its adversarial review, not fixed)

- **R-1** A quarantine row closed as superseded whose exact grain breaks again (a parser rolled
  back, or the verify skill's old-tree run on the same clone) is reopened and counted as
  `reabiertas`, and loses its note, though nothing had been fixed.
- **R-2** *(Built 2026-11-14, unit B6, §103, migration `0043`, applied on 5433 on 2026-11-14: the three L0 branches of
  `v_cobertura` read one CTE with the code's cut, and an unreconciled window counts as unreflected.)*
  `ventanas de L0 sin reflejo en L1` sums a window's cut even when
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
  under the chat's 10 s timeout once a full year is loaded. *(2026-10-28: measured and done in
  `0041`, unit metricas-paralelas: `v_metrica_ruta` joins the `ruta_convocatoria` table directly,
  2.9 s → 0.6 s on a copy with everything loaded. Applying it is O-10.)*
- **R-8** (§61's design, measured on 5433) `0033`'s period predicate calls `current_setting()`
  on every row through `v_periodo`: under a period the `no atribuidos` branch took 38–40 ms
  against 17–18 ms unset, and the scalar-subquery form `0036` uses took 9–13 ms. The twelve
  `v_metrica_*` views (`0033`, `0035`) keep the per-row form; re-creating them changes no figure,
  so it is worth it only if R-7's measurement at a full year asks for it. *(Overtaken 2026-10-17 by
  `0037`, which moved the twelve to the once-per-read form. 2026-10-28: that form's estimate kept
  the reads serial at scale; `0041` rewrites the seven grants views again, unit
  metricas-paralelas, O-10. The five contracts views keep `0037`'s form.)*
- **R-6** A window whose current cut holds no organisation closes every open quarantine row of the
  window as superseded. L0's CHECK `registros + registros_descartados > 0` makes such a cut a
  real observation in which every record was a natural person, so the old rows' records are not
  in it; superseded is the right reading as long as that CHECK holds.

### The review of 2026-10-25 (at `main` `14ce5d7`; the chat part built as C16, §77)

| id | Finding | Where |
|---|---|---|
| RV-1 | *(Done 2026-11-12, unit T1a, §96: `recoger_dia` raises `RespuestaInvalida` for a summary that is not JSON, and `cola procesar` fails a day whose sweep raised unexpectedly and claims the next, so that day no longer stays `en_curso`.)* A BOE summary that is not JSON crashes `recogida_boe` (`json.loads` unguarded, ~line 110) and `cola._procesar_uno` catches only `BUGS_QUE_NO_SE_ANOTAN`, so the day's queue row stays `en_curso` with 0 attempts until a person reopens it. Reproduced with a scratch test on testcontainers. | `comandos/recogida_boe.py`, `comandos/cola.py` |
| RV-2 | *(Done 2026-11-16, §106: when an announcement's latest L0 observation has a modality that says it awards nothing (`Licitación`), `proyectar_ventana` retires its current contracts (R-9), then closes its quarantine rows that were pending when the pass started and counts them in `resueltas`; a tender with no pending row costs no statement. A missing, empty or unknown modality closes nothing, and so does `Otros`, which on 5433 holds a formalisation and corrections of formalisations.)* `proyeccion_boe` never resolves a quarantine row once the announcement stops parsing as a formalisation: the `NoEsUnaFormalizacion` branch (~lines 436–444) `continue`s without touching `contrato_cuarentena`. Reproduced. | `comandos/proyeccion_boe.py` |
| RV-3 | *(Built 2026-11-14, unit B6, §103, merged as pull request 10: the newer L0 observation speaks for an `id` seen under two days, and the older copy counts as `desplazada` and writes nothing. On a clone of 5433's data a hand `proyeccion` of every loaded day wrote nothing and counted 31.)* *(2026-11-12, unit T1b, §98: still open. T2 will project only the days whose L0 moved, which avoids the repeat; a hand `proyeccion` over a range still writes the false versions. The fix decides which L0 observation speaks for an `id` seen under two days, and goes with B6 after T3, design T1 §2.10.)* A grant whose `fechaConcesion` moved between two L0 days gets a new `corregida` version on every projection, from unchanged L0: `_planificar` and `_vigentes_por_id` disagree on which row is current. Reproduced. | `db/concesiones_versionadas.py` |
| RV-4 | *(2026-11-12, unit T1b, §98: still open for the hand commands. T2's pipeline never projects a day L0 does not hold, design T1 §2.10.)* Reasoning only, not reproduced: `proyeccion` of a range with never-ingested days exits 0; one `DocumentoInesperado` aborts the rest of a BOE day; a probe-0 day is accepted as `vacia` with no human confirmation. | `comandos/proyeccion.py`, `comandos/recogida_boe.py`, `comandos/barrido.py` |
| RV-5 | *(Done 2026-10-28, unit remates-demo, §84: with a period, `cobertura` and `/cobertura` end with one line per stretch of requested months without data, per book, the same `no hay ceros, hay datos sin mirar` wording as `metricas`' period block, computed from the windowed rows already read.)* `/cobertura?desde=` for an unloaded month prints its `0/0 = sin denominador` rows and never says the month is unloaded; `/metricas` for the same month says it. | `comandos/cobertura.py`, `web/app.py` |
| RV-6 | *(Done 2026-10-28, unit remates-demo, §84: the ficha line-builders take `en_la_web` and the page's next step names the page (the search box, the linked claves) instead of a shell command; a `StarletteHTTPException` handler answers the HTML error page, 404 included, without echoing the typed path; `retrasos.ETIQUETA_RECORTE` is written once and `forma.ETIQUETAS_NEUTRAS` imports it, with a binding test.)* Web pages print a shell command as the next step (`python -m boe_agent.comandos.ficha <NIF>`, `comandos/ficha.py` ~lines 59 and 239); an unknown URL answers JSON `{"detail":"Not Found"}` instead of the HTML error page; `web/forma.py` ~line 99 hard-codes "concesiones en las 20 filas" while `retrasos.MAXIMO_FILAS` builds it, with no binding test. | `web/` |
| RV-7 | *(Done 2026-10-28, unit remates-demo, §84: `leer_busqueda` reads the five corpora in one `leer_varias` snapshot; `/ficha` answers 404 when nothing matches and 200 otherwise, from the code `lineas_salida` already returned; `_main` calls `medidas()` once and `_medir` is gone, so the month-file pairs are written once.)* Small: `buscar.leer_busqueda` reads in five transactions where `ficha` and `metricas` use one snapshot; `metricas._main` calls `medidas()` twice; `ficha`'s status code is dropped by the page. | `comandos/`, `web/app.py` |

### Found by §106 while fixing RV-2

- R-9 *(Done 2026-11-16, §106, at the owner's word: when the modality says the announcement
  awards nothing (`anuncios.MODALIDADES_SIN_ADJUDICACION`), the `NoEsUnaFormalizacion` branch
  calls `cerrar_ausentes` with no keys, so every current contract of the announcement closes and
  counts in `retirados`, and a later reading that awards again writes them back as new versions. A
  missing, empty or unknown modality closes nothing. Nothing bounds these closures: R-10. On 5433,
  0 of the 7,926 announcements that read as non-formalisations had a current contract.)*
  (§106, reproduced with a scratch test on testcontainers) A BOE announcement whose
  contracts were written, and whose latest L0 observation later reads as `NoEsUnaFormalizacion`,
  keeps those contracts current: the `NoEsUnaFormalizacion` branch of
  `proyeccion_boe.proyectar_ventana` never calls `cerrar_ausentes`, so they stay in `contrato`
  with `valid_to` null. Only a parser change or a `--re-observar` that brings different bytes
  leads here: `recogida_boe` skips stored announcements on the premise, stated in its module
  docstring and not measured, that the BOE publishes corrections as new documents. Closing the
  contracts would count them in `retirados`; whether a reading change may retire a contract was
  the owner's call.
- R-10 (§106's second review, read in the code) Whether R-9's closures need a bound. The
  scheduled pipeline's shrink gate (`proyeccion_de_corrida.menguadas`) subtracts `retirados` as
  closures made on purpose (`fuentes_de_corrida.BOE.cerradas_del_resumen`), and no guard of
  `proyeccion_boe` reads it. So a parser change that misread many modalities as `Licitación`
  would retire those contracts, show only in the report's `retirados`, and still publish
  the demo copy. Options: leave it, since a parser change is a reviewed code change and the closures
  are undone by re-projecting with a fixed parser; count R-9's closures apart from `retirados`, so
  the gate sees them as an unexplained shrink and holds the publication for a person; or stop a
  window whose R-9 closures pass a threshold, a number nobody has measured. (Claude's pick: leave
  it; 0 contracts would be retired on 5433 today.)
- R-11 (§106, measured on 5433) 5 BOE announcements carry the modality `Adjudicación` and 4 an
  empty one. `anuncios.parsear` reads all 9 as non-formalisations, so they count in
  `sin_adjudicacion` and are never written; whether an `Adjudicación` announcement awards a
  contract that belongs in `contrato` was not read. The same holds for `Otros` (609), and there
  it was read in part: one is a formalisation (BOE-B-2026-32655), one corrects an awardee
  (BOE-B-2025-20663), both with an `Adjudicatarios` block, and six correct an earlier
  formalisation (`hechos-medidos.md`, *BOE announcement modalities on 5433*). Their contracts
  never reach `contrato`, as before §106.

### Unit B6's questions, answered by default (2026-11-14, `PROGRESS.md` §103)

The owner asked for the most logical answer to each so the loop would not wait. Each can be
overturned before anything runs on 5433; the design's §9 gives the alternatives.

- B6-Q1. A shrink past the threshold, or to an empty batch, is applied once a complete ledger
  observation (`sin_cambios`, `repaginada` or `ingerida`) at least 12 h after the walk declares
  the same total, and only for as many tombstones as the records the source dropped since the
  last projection (all or nothing). *(Rewritten after the lead's review of 2026-11-14: the bound
  used to come from L0's history, and three holes followed.)* Alternative: the biggest total
  ever declared, which can keep the guards off for good.
- B6-Q2. A stale copy of a re-dated grant writes nothing and counts as `desplazada`; the newer
  `fetched_at` speaks. Alternative: the later award date wins.
- B6-Q3. When the old day is re-swept and projected first, its tombstone of a moved grant stays
  (lapida, then nueva). Alternative: search every window before each tombstone (12.5 s for all of
  L0).
- B6-Q4. A day BDNS declares empty after holding grants is applied only when a person accepts a 0
  for it, which needs the ledger to show the source answered 0, and which expires once the source
  is seen again with records. Alternative: let L0 store an empty observation and apply the
  automatic rule.
- B6-Q5. In `0043` an unreconciled window counts as unreflected. Alternative: leave it out of the
  figure.
- B6-Q6. `AGENTS.md`'s empty-batch rule gains one clause for the BDNS exception and points to
  `ingestion/06-validation.md`.
- B6-Q7. The anchor is stored (`recorte_proyectado`, one row per projected cut that changed), and
  a window projected before the unit falls back to the previous L0 total until its next
  projection. Alternative: backfill the table from L0 in the migration.
- B6-Q8. A person's acceptance is a row in `merma_aceptada`, valid while newer than the day's
  newest L0 page, and refused when a newer ledger total contradicts it. At the cut's total it is
  spent by the projection that applies it; at 0 it lasts until a complete observation with
  records. Alternative: a one-run flag that switches the guards off and leaves no record.
- B6-Q9. When the other day's cut cannot be read, a window holding a copy of a grant seen under
  two days waits in `sin_proyectar` (`DiaAjenoIlegible`) and L1 stays as it is. Alternative: let
  the copy that can be read win, as the unit first did.
- B6-Q10. The bound counts natural persons with organisations, as the totals do, so a drop in
  persons opens room an organisation burial could use, and a mixed day waits for a person.
  Alternative: bound by the ids the anchor's cut held that the current cut lacks, rebuilt from L0.

### The local review of 2026-11-13 (at `main` `490b4f9`, re-checked at `86b72df`; `PROGRESS.md` §107)

Seven findings, each reproduced by a scratch test and not fixed. The trigger, the reproduction, the fix and the
test that fails today are in the [review](2026-11-13-revision-local.md), with the leads nobody confirmed.

| id | Finding | Where |
|---|---|---|
| ALM-1 | Medium. A BDNS day whose sweep stopped part-way counts as swept: `v_ventanas_barridas` counts any day with a page and never checks the cut adds up, so `periodo barrido [concesiones]` prints 28/28 for a month with a half-stored day while `leer_ventana` refuses that day and, since `0043`, `ventanas de L0 sin reflejo en L1` counts it. The opposite error of CO-1. The fix is a migration. | `0017_retraso_publicacion.sql`, `0043_recorte_de_l0.sql` |
| ING-1 | Medium. A day whose pages overlap passes as complete: `recorrer_dia` checks only each page's first id, so a grant added and another withdrawn during one pass leave one id twice in L0 and the new one missing. The sweep then records `sin_cambios` while the count holds, and the window fails projection with `IdRepetido` every time. `recorrer_grandes_beneficiarios` has the same check. | `fuentes/bdns.py`, `comandos/barrido.py` |
| DEM-1 | Medium, low while the demo is private. `/buscar` and `/ficha?q=` search raw text, so a guess at the hidden digits of a person NIF shown masked inside a name returns a hit (or 200) only when right: the oracle the chat closed in Task 18. OD-1 (b) masks at render; (c), masked views for the pages role, closes it. Owner's call. | `web/app.py`, `comandos/buscar.py`, `despliegue/roles_demo.sql` |
| DEM-2 | Medium. A `libro` column in a chat result decides which ledgers the answer read before the SQL's own relations do, so a grants+contracts sum labelled `concesiones`, or a `v_metrica_*` row cross-joined to grants, shows no two-ledger warning and one ledger's coverage. | `pregunta/libros.py` |
| ALM-2 | Low. With no period, `v_metrica_solapamiento` lists NIFs whose grants were all withdrawn, since `entidad` keeps them at zero counts; with a period they disappear. How many on 5433 is unmeasured. The fix is a migration. | `0041_metricas_paralelas.sql` |
| ALM-3 | Low. The grant metrics key each row on its own (`nif:` or `idp:`), while `entidad` and the ficha file a NIF-less grant under the NIF seen with its `idPersona`, so one organisation counts twice. F1 found 0 such rows of 2,943 on what 5433 held on 2026-09-23. The fix is a migration, or an amended DP7-3. | `0041_metricas_paralelas.sql`, `db/entidades.py` |
| ING-2 | Low. BOE awardee and buyer names keep the XML escape (`&amp;`) because `_PAR` reads raw XML and nothing unescapes it; the demo's saved search shows one. Name-only awardees are keyed by that text, so the fix changes their keys and needs a plan under S9c §2.1. | `parseo/anuncios.py` |

### Left by §113 (the comment rule, `CODING_STANDARDS.md` "Comments and docstrings")

Not done, for the owner to rank:

- COM-1. `tests/` and `despliegue/` are not under the rule yet. `tests/` holds 19,302 comment and docstring lines
  for 54,171 of code (`tokenize` and `ast`, this branch). The first pass over `src/` cut about 5%, so the gain
  there is cleaner text more than fewer lines.
- COM-2. 1,649 lines still sit in docstrings of 20 lines or more, in 47 modules of `src/`. The next tier by
  size: `parseo/anuncios.py`, `comandos/tuberia.py`, `db/taxonomias.py`, `comandos/recogida_boe.py` and
  `db/volcados.py`. Each move costs a writer and a reviewer, and the reviews of §113 found an error in every one.
  The 36-line comment on the mask's forms in `web/enlaces.py`, the rule's own example of a long comment, is
  still there: its content belongs in the demo's spec.
- COM-3. The humanizer hook does not read comments in `.py` files, so only review enforces the rule. Its check
  for "not X but Y" also rejects the faithful translation of a real contrast, and twice a writer weakened a
  negation to pass it. The hook lives in the plugin repository `AndresRubio/andres-skills`.
- COM-4. §106's comments in `comandos/proyeccion_boe.py` name findings by their code (`# R-9:`, `# RV-2:`), and
  two comments of `parseo/anuncios.py` cite "R-9 y RV-2 de `pendientes.md`". The rule bars unit and review codes
  from comments. The owner decides whether a `pendientes.md` id counts as one.

Docs and code that already disagreed, found by §113's reviews and left as they were:

- COM-5. `arquitectura.md` (~line 99) says `comandos/__init__.py` quotes the grep command in its docstring, and
  (~line 112) points at a story in the docstring of `dominio/mascara.py`. Neither text is there: commit `98556e5`
  removed the second.
- COM-6. `AGENTS.md` lets a command import a sibling command's pure helper. `comandos/barrido_boe.py` imports
  `recogida_boe.recoger_dia`, which does I/O.
- COM-7. `DimensionMenguada` in `db/entidades.py` says it counts "grafías con recuento". The code counts the
  surviving `recuentos` of each entity.
- COM-8. "421 pagadores" in `db/convocantes.py` is a measured value with no date and no source.
- COM-9. The docstring of `_main` in `comandos/conciliacion.py` says the exit is non-zero when coverage is
  incomplete. The code also exits 1 on discrepancies.
- COM-10. `db/__init__.py` promises a transaction line in every function. `vigentes` and `cuarentena_pendiente`
  in `db/contratos.py` have none.
- COM-11. `ingestion/04-sync.md` (~line 37) describes "the active window" and a "stored count". `comandos/barrido.py`
  takes an explicit range and compares against `cobertura()`.
- COM-12. The A8b design, DA8b-6, says the `con_periodo` argument of `lineas_companeras` goes. The code keeps it
  (commit `2324c82`), and no note amends the design.
- COM-13. The B6 design §2.2 says a `fallo` row of the ledger "neither confirms nor blocks" a shrink. In
  `merma_confirmada` (`comandos/proyeccion.py`) the newest row with a total has to declare the cut's total
  whatever its `accion`, so a `fallo` row that carries another total does hold the shrink back.
  `ingestion/07-layers.md`, "When a shrink counts as confirmed", says what the code does; the design has no note.
- COM-14. `tests/comandos/test_barrido.py` (~line 1048) quotes a phrase of the docstring of `guardar_pagina`
  that commit `9a6718a` removed.

## 4. Older open decisions

| id | Question | Detail |
|---|---|---|
| D-1 | What `tipo_entidad` a `V` NIF gets. Today `sin_clasificar`, by an explicit row; a curated list does not work for `V` (420 distinct NIFs in 12 days, 16 repeating, 71.1% of the money in single-film companies). Its original text is in a local, untracked `PLAN.md`. *(2026-10-16: the question and its four options are unit 5's `_medido.md` D-1, the plan's D-1 only refutes the curation premise; both are copied in [`../notas-citadas/unidad-5-entidades/`](../notas-citadas/unidad-5-entidades/), §53.)* | `storage/03-entidades.md` §Mapping; `postproceso/IMPLEMENTATION-ORDER.md` P1 |
| P6 | A local-model award-route classifier, or not. `regex-v1` held-out: 159/174 (January), 174/197 (February); direct-award recall 29/43 and 53/76, precision 29/29 and 53/53. | PROGRESS §35, §39 |
| P5-v2 | A `regex-v2` (R6, abbreviations, the "sense conveni" bug). It needs a third, unseen month to be scored. *(2026-10-25, §76: March is on 5433 and unseen by any regex.)* | PROGRESS §39 |
| D6-3 | What a record the source withdraws means: represent, ignore or escalate. Published as `registros retirados` / `dinero retirado` since `0022`. | PROGRESS §14b, §29 |
| D6-5 | Retry granularity on a four-hour run: resumption cannot absorb `PaginacionIncompleta`. | PROGRESS §14b |
| D6-6 | `ERR_MANTENIMIENTO_BBDD`: make `exige_advertencia` mandatory for enveloped endpoints? Retry it at 60 s a go? | PROGRESS §14b |
| D6-7 | The mega-day fixture (1.57 GB): which cut, and how its natural persons are fabricated. | PROGRESS §14b |
| D6-9 | 150 quarantined rows with corporate NIFs and an asterisk (2025-11-03): narrow the CHECK with a two-part rule, or keep quarantining. *(2026-10-25, §76: 89 more on 5433 from March–May, all `NIF NAME … *`, 80 of them from 4 calls; they stay quarantined.)* *(2026-10-26, §78: 488 more from July–December, all a company NIF and an asterisk, from 33 calls; 577 open in all.)* *(2026-10-27, §81: 129 more from January–October 2026, all a company NIF and an asterisk, from 20 calls; 706 open in all.)* *(2026-11-10, §95: 2 more from 2026-10-29, the same shape; 708 open in all.)* | PROGRESS §14b |
| DS9c-2 | Decided 2026-10-01: a shared lot's money counts once, at its largest printed amount. The 2026-10-15 review asks whether that holds for `BOE-B-2025-1075` lot 1, whose two contracts print €26,174,725 and €26,255,000 (a pre-commercial procurement may be two real contracts). Keep or revisit. | PROGRESS §40; S9c design §DS9c-2 |
| L0-dev | The three 2026-09 development windows in `l0_paginas`: delete them (a one-off, recorded in `registros/`) or keep them. *(Since §55 they show: `metricas`' period block prints `2026-09: 3/30` among the swept months, and `0032`'s `ventanas de L0 sin reflejo en L1` reads 3 of 62.)* | PROGRESS §38, §55 |
| DP-map | The buyer → policy-domain map has 7 rows against 185 buyers loaded: fill it or record the absence. *(2026-10-25, §76: 327 buyers, 220 without a mapped domain.)* *(2026-10-26, §78: 417 buyers, 120 with a domain.)* | `postproceso/IMPLEMENTATION-ORDER.md` P1 |
| DW-T13 | Task 13's ruling (a pre-flight of the reference queries) and Task 15's two false prompt rules, left so the held-out score stays valid; the held-out slice is no longer unseen. *(2026-10-17, §62: the two false rules are gone with C8, and a new unseen slice `inedito` of ten was written by an agent that never saw the new prompt and scored once; it is now seen too. The owner reviews its ten questions.)* | PROGRESS §44, §62 |
| CH-1 | ~~The chat fails on answers that read grants.~~ **Done 2026-10-25** at the owner's word: `cobertura_de` runs its read under `SET LOCAL statement_timeout = '30s'`; the model's SQL keeps 10 s. Grants answers work, in about 13.5 s. | PROGRESS §76 |
| CH-2 | ~~`v_cobertura` is slow.~~ **Done 2026-10-26** (§79): `0040` applied on 5433 and 5434 at the owner's word; on 5434 the grants coverage read takes 3.1–5.2 s as the chat role and a grants answer 7.2 s. `/metricas` (27.6 s) is now the slowest page, from the metric views. *(Built the same day:)* `v_cobertura` reads each source once, same rows, with a new index on `concesion`, and `conectar` starts every connection with JIT off. On a clone of 5433 with 2025, `cobertura` went from 20.95 s to 4.09 s and the chat's grants read from 16.4–20.2 s to 3.2–3.7 s. *(Before:)* **`v_cobertura` is slow and gets slower with each month.** Its 17 `concesiones` figures each scan the whole ledger (0.24–1.62 s each on January–June, 10.3 s together), so every chat answer that reads grants waits about 10 s for its coverage rows and the pages take 7–19 s against their 30 s limit. July–December would roughly double it. A cheaper view is a migration (`0040`). *(2026-10-26, §78: with the whole year the `concesiones` read takes 16.3–17.0 s as the chat role on 5434, the pages 20–38 s, a grants answer 23 s.)* | PROGRESS §76, §78 |
| CO-1 | **A day the source declares empty reads as not swept.** `v_ventanas_barridas` counts only days with a page in `l0_paginas`, and the sweep stores no page for a day BDNS declares empty (`VentanaVacia`). Saturday 2025-08-16 is the first such day, so `ventanas del mes barridas` reads August as 30/31 while both queues and `--completitud` say the year is complete. Keep it, or count the ledger's empty days as swept (a migration). *(2026-10-27, §81: three more in 2026, 2026-01-03, 2026-01-11 and 2026-10-24.)* *(2026-11-10, §95: one more, 2026-11-07.)* | PROGRESS §78 |
| TQ-2 | ~~The curated `Q` list for March–June.~~ **Done 2026-10-25** at the owner's word: 70 of the 73 untyped `Q` NIFs with ≥ €1M typed (CSV 32 → 102 rows), money without a type 5.366% → 1.513%. Three left out because their names do not say what they are (`Q4500488D`, `Q3500398G`, `Q0801897J`, €6,548,716). *(2026-10-26, §78: July–December typed the same way, 108 of 111 (CSV 102 → 210 rows), money without a type 3.652% → 1.654%; `Q0801897J` typed, its name now says *consorci*; left out `Q3500398G`, `Q4500488D` and `Q2812008G`, a postal address.)* | PROGRESS §38, §76, §78 |
| T-1.9 | About 130 pure tests under file-level `db` marks. | PROGRESS §47, §48 |
| T-reloj | ~~Las esperas más largas de la suite son esperas reales de Postgres.~~ **Done 2026-11-04** at the owner's word: los tres tests que dormían con `SELECT pg_sleep(11)` hasta los 10 s del rol del chat (dos en `tests/pregunta/test_flujo.py`, uno en `tests/pregunta/test_ejecucion.py`) bajan el límite a 200 ms en su propia sesión y duermen 0,5 s. Los 10 s los sigue fijando `TestLosAjustes` en `tests/db/test_roles_demo.py`. Ningún test espera ya esos 10 s reales (`git grep pg_sleep -- tests`): la propuesta hecha en el chat el 2026-11-04, antes de escribir §93, no lo dijo, y el dueño lo aceptó el 2026-11-05, con la especificación de la demo corregida. Queda el arranque del contenedor y la plantilla de cada worker (~6–9 s, medido el 2026-10-16), sin arreglo conocido. | PROGRESS §93, §94 |
| T-node20 | ~~The Node 20 warning on every CI run.~~ **Done 2026-11-13** (§100), after the owner pasted the warning into the chat: the workflow uses checkout v7.0.1 and setup-uv v10.3.3, both on Node 24, each pinned to its commit with the version in a comment, and Dependabot proposes newer ones each week. setup-uv installs uv with `latest-known`, so uv changes only with setup-uv. Of the release notes from checkout v5 to v7 and setup-uv v7 to v10, two changes reach this workflow: uv comes from Astral's mirror instead of GitHub Releases, and the cache is no longer pruned (about 0.1 MiB on `main`, 35.8 MiB per ref on pull request 6). The same change runs CI on pull requests, pushes to `main` and by hand, where every push used to run it. *(Before:)* `actions/checkout@v4` and `astral-sh/setup-uv@v6` target Node 20, and GitHub forces them onto Node 24. The latest releases on 2026-11-04, v7.0.1 and v10.3.3, run on Node 24. Their changelogs have not been read, and `test_comprobaciones.py` pins the two lines. It does not affect speed. | PROGRESS §93, §100 |
| T-gaps | Test gaps kept: `ContratoIncoherente`'s message, a natural-person entity's name, `test_un_nif_vacio_es_el_formulario`, a `CREATE TABLE` cut at the first `)`, `test_ninguna_fila_trae_porcentaje`'s name, two bindings that name their migration file. | PROGRESS §48, §51 |
| COL-1 | **¿Se borran de 5433 la tabla `chunk` (73 filas, 768 kB, creada por ninguna migración: DW-14) y la extensión `vector`?** Es lo único accionable que deja la auditoría de columnas de 2026-10-28: quitarlas simplifica el volcado (sobra `--exclude-table=chunk`) y la copia de la demo podría restaurarse en una imagen postgres plana; sólo el dueño sabe si otro proyecto suyo las usa todavía. El resto se queda, con el porqué medido en 5433 con 2025 y enero–octubre de 2026. `url_br` (98 MB, nada lo lee, 46.649 valores basura como `-` o `.`) y `tiene_proyecto` (2.464 verdaderos de 1.476.545 vigentes) entran en `fila_hash`, así que borrarlos re-versiona como `reparseada` cada concesión del primer rebarrido que pase por encima (hasta ~1,5 GB de versiones cerradas por ahorrar 98 MB) y obliga a recrear `v_concesion_rollup` y sus 10 vistas dependientes, el parser, sus tests y la huella del chat. `ayuda_supera_importe` (0 verdaderos) es un cable trampa que `v_cobertura` publica. `source_url` de `concesion` es la única rebaja de espacio sin ese coste (197 MB con 2.405 valores distintos, fuera de `fila_hash`); normalizarla espera a que 2,3 GB aprieten. Seis catálogos del chat (actividades, beneficiarios, finalidades, objetivos, reglamentos, sectores) no se unen a nada, el registro de concesión no trae sus atributos y no salen en ninguna pregunta de `preguntas_demo.csv`: servirían a convocatorias (A1), y quitarlos de `TABLAS_DEL_CHAT` mueve la huella, así que iría con el próximo re-horneado (C9). `regiones` se queda: su árbol NUTS es lo que resuelve i46. | `parseo/concesiones.py` (los hashes); `pregunta/esquema.py`; [demo design](2026-10-01-demo-web-design.md) DW-14; `storage/01-model.md` |

## 5. Next

Merged into `main` on 2026-11-02, waiting for the owner's deploy: the web's log in CloudWatch,
behind a switch ([design](2026-10-29-registro-cloudwatch-design.md), `PROGRESS.md` §87). The
first deploy of the RDS unit (O-11) takes it too: one `preparar.sh`, `pulumi preview` and
`pulumi up`, then the live checks of the design's §10 beside O-11's six. After it, the next unit
is whichever item above the owner ranks first.

The owner ranked the scheduled pipeline next on 2026-11-11
([design](2026-11-11-tuberia-programada-design.md)). T1 hardens the queue, the HTTP client and
the projections for unattended runs ([design](2026-11-11-unidad-t1-endurecimiento-design.md)),
built as T1a and then T1b; it adds no migration. The owner answered its four questions on
2026-11-11 and accepted every proposal: one lock for every writing command, a cap of 1,000
requests per source on a daily run, `FilaIncoherente` and `DimensionIncoherente` among the hard
stops, and the readers shipped in T1b. T2 builds the pipeline on the Mac: the owner applies its
migration `0042` on 5433, then starts and watches its first scheduled run. T3 runs it on the AWS
demo and waits for O-11 and O-12; the owner starts and watches the first AWS run. B6, the
shrinking day, and RV-3 share the unit after T3. *(2026-11-14: built before T3, since T3 waits on
O-11 and O-12, as unit B6 (`PROGRESS.md` §103, [design](2026-11-14-unidad-b6-dia-menguante-design.md)) on
branch `claude/b6`, merged as pull request 10 (`7474829`). It adds `0043` and `0044`, applied on 5433 with `0042` on 2026-11-14
(O-18). Its ten questions were answered by default; they are B6-Q1 to B6-Q10 in §3.)*

T1a, the client and the queue, was built on 2026-11-12 (`PROGRESS.md` §96) and merged into `main` as pull
request 2 the same day. T1b, the session lock, the stated address and the readers, was built on 2026-11-12
(`PROGRESS.md` §98) and merged into `main` as pull request 4 the same day. Since T1b
every writing command exits 3 while another holds the lock, so the two fills of a load run one after the
other. T1a's final review left two points for
T2's run report. `cola procesar` records an unexpected exception as its class and message (a psycopg error as its class and
SQLSTATE), with no traceback, and rerunning that day's `barrido` by hand brings the traceback back. A fault that hits every day
charges one attempt to each claimable day in a single pass, so the report should say when several days of
one pass failed with the same class.

T2's design ([`2026-11-12-unidad-t2-tuberia-mac-design.md`](2026-11-12-unidad-t2-tuberia-mac-design.md)) takes
both notes into its report (§2.6). The owner answered its six questions on 2026-11-13 and accepted every
proposal (§9): T2 is built as three units, T2a (the run against 5433 and `0042`), T2b (backups, the copy on
5434, the image, launchd) and T2c (the freshness line and the web reload); a capped fill pass repeats inside
one run while it closes days; a source stops after three failed days in a row; a day left `en_curso` by a dead
process is charged an attempt; the dump is published when 5434 is stopped; and a missed Sunday's weekly
phases run at the next run.

T2a, the run against 5433, was built on 2026-11-13 (`PROGRESS.md` §99) and merged into `main` as pull
request 5 the same day; `0042` was applied on 5433 on 2026-11-14 (O-18). T2b, the Mac around the run, was built on
2026-11-13 (`PROGRESS.md` §101) and merged into `main` as pull request 8 (`345d66b`). It adds a checked backup before the run writes, publishes `boe_demo.dump` and the copy on 5434 when the
gate holds, and brings the `tuberia` image target, the launchd job and the `AGENTS.md` exception. After the
merge the owner's steps are in `despliegue/LEEME.md`. *La tubería a mano*: a backup by hand, applying `0042` on
5433, creating `boe_tuberia` with `rol_tuberia.sql` as `boe` and setting its password with `\password`, and a
first run by hand, which also does the weekly part (about 560 probes for the deep re-sweep today). Since T2b
that run goes through the image, because the Mac has no `pg_dump` 16, so *La tubería en el Mac* comes first
for the env file and the image built from a chosen commit; installing the launchd job follows. The first
install shows two things no test here could: whether macOS lets a launchd job run a script under `~/Desktop`,
where the repository lives (if not, `/bin/bash` needs Full Disk Access or the repository moves), and whether
the notification appears. If that first run dies before writing its row (its `aviso.txt` says the run did not
finish and `corrida` stays empty), the owner projects by hand the days it fetched, with `proyeccion` and
`proyeccion_boe` over the days its output listed: the next run reads L0 only from its own start, BOE's days
are already `hecho`, and an unchanged BDNS day stores no new page, so nothing else would project them. T2c
(the freshness line and the web reload) was built on 2026-11-14 (`PROGRESS.md` §102) on branch `claude/t2c`
and waits to merge; it adds no migration. Its owner-facing choices are the eleven decisions DT2c-1 to DT2c-11
of the T2 design §12.3, each with the alternative it rejected, for the owner to overturn. Once it merges, the
web and the `tuberia` image should come from the same commit: an image built before T2c restores 5434 with a
`roles_demo.sql` that gives the pages role nothing on `corrida`, and the line then says the copy does not let
the web read its runs. After a migration reaches the copy the web still needs a restart, as before (DT2c-5). One point
binds T3: on a copy whose pages role cannot read `corrida`, the web's `sello` never sees a new run, so
in AWS, where the run writes the database the web serves, only a restore or a restart would reload it;
T3 restores with T2c's `roles_demo.sql` or later.
Three points T2a left: the BDNS event
`proyeccion.ventana_fallida` (and its BOE twin) still carries `str(exc)[:400]` of an `ErrorIngesta`, our own
text but able to quote a source value, and `motivo` already holds the class, so `error` can go *(done
2026-11-14, unit T2d, §104: `error` is gone, and so is `motivos_de_fallo` from `proyeccion.rango` and
`proyeccion.parada`, which repeated the same message; the summary the commands print keeps it)*; two runs on
the same day (login, then 09:00) both re-sweep BDNS's 120 days, about 120 extra probes, which the two weeks
of `dias_repaginados` rows can size; and the `entidades` recompute took 74 s of a 100 s run on a clone of
5433, the step to watch as the data grows.

What T2b leaves, from its final review (2026-11-13). Nothing bounds a run that hangs: `docker info`,
`docker run` and `pg_dump` have no timeout, launchd starts no new run while one is still running, and an
`al_dia` run posts nothing. Since T2c the line on `/` and `/cobertura` shows the last run's end, so a hang
shows there as an old date, but nothing ends the hung run and the line does not judge the date's age. *(Done
2026-11-14, unit T2d, §104, design §13: the wrapper bounds every Docker call and the run, 21,600 one-second
steps of awake time, stops the container with `docker stop` and exits 124 with a notice; `pg_dump` and
`pg_restore` get 1,800 s and the run's sessions a 5-minute `lock_timeout`; the line says when the data is more
than two days behind.)* Two points bind
T3's restore command, which reuses the switch: `volcados.cambiar` does not check that `<base>_nueva` exists
before it closes `<base>` (the run always restores first, and the failure is undone), and `reparar` takes no
lock (nothing but the run switches 5434 today). Unverified: the AWS boot installs `docker.io` and
`docker-compose-v2` without `docker-buildx`, and if compose falls back to the classic builder it builds the
`tuberia` stage before `web`. The web image stays the same, but the boot gains the PostgreSQL apt step and its
network; T3 checks `docker buildx version` on the instance or installs `docker-buildx`. `comandos/tuberia.py`
is 1,241 lines, and the final review proposes moving the run's state and its report into helpers of their own,
as `copias_de_corrida.py` did for the copies. *(2026-11-14, T2d: 1,286 lines after its session bounds; the
split still waits for the owner, DT2d-14.)*

What T2d leaves (2026-11-14, `PROGRESS.md` §104, design §13). Its fourteen decisions, DT2d-1 to DT2d-14, were
taken by default, each with the alternative it rejects, and the owner can overturn any of them. Three are worth
a look:

- DT2d-13, open for the owner: `cola.trabajo` and `barrido.dia` still carry `error`, the text the queue row
  and the ledger store. It holds no psycopg message, but an `ErrorFuente`'s message names our URL with its
  query (the event catalogue, `2026-10-20-registro-design.md` §2, says no query string goes into a line),
  and a `SumarioIlegible` can quote the element it did not understand. Carrying the class only would
  change two dashboards of the event catalogue.
- DT2d-5: a run the bound stops writes no `corrida` row, unless the stop came during the publication, after
  the row was written. The day's log, the notice and the web's late line
  are its record.
- DT2d-6: when Docker does not answer the `docker stop` either, `boe-tuberia` may keep running, and every
  next start fails on its name with code 125 and a notice until the owner stops it. The wrapper never
  removes it, because the run by hand uses the same name.

Unmeasured: that a counted `sleep 1` step really pauses while the Mac sleeps (counting steps leaves the
sleep out either way); a stop through launchd's own `kickstart -k` or `bootout` (the wrapper's `TERM` was
measured from a script, and the plist's `ExitTimeOut` of 300 was not exercised). The wrapper's test file
failed once in 24 runs at `-n 10` after the last fixes, and the failing test was not caught; the earlier
two failures of that kind were the probe minimum and the wait test, both fixed.
