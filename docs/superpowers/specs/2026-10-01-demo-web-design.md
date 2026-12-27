# The demo — a web dashboard, search and a text-to-SQL chat, local. Design, 2026-10-01, revised 2026-10-02

*(2026-10-05: built on branch `demo-web-propuesta`, Tasks 1–16; not merged, not pushed.
`PROGRESS.md` §44 records what was built and measured. The plan's refinements of 2026-10-03
(`instrucciones.py` and the stylesheet inlined from `plantillas/`, `initdb/`, `/` reading the
period rows, `decimales` and no `empates`, `--host` and only `comandos/web.py` importing
`web/`, the context check's known limit) were already in the text below; the deviations the
build made from it are the notes that follow.)*

*(2026-10-05, Task 15: the premise in §6 that gemma4 at 9.6 GB sits near the GPU limit is
wrong. `gemma4:latest` is 9.61 GB on disk (`/api/tags`) but 3.2 GB resident, 100% GPU, at
`num_ctx = 8192` (`ollama ps`; `/api/ps` `size` = `size_vram` = 3,237,478,399). The model is
8.0B, Q4_K_M. §8's sizing line, which says gemma4 does not fit on a free instance, is left as
written for the AWS session (DW-12); the resident size measured on the Mac is 3.2 GB.)*
*(2026-10-06: the 3.2 GB is wrong as a footprint. `/api/ps` reports 3.24 GB, all of it VRAM, when gemma4 runs on the GPU (the M1 Pro's
integrated 14-core one, through Metal), and 9.58 GB when it runs on the CPU. Its real footprint is about 9.6 GB: the GPU figure
leaves out what stays in CPU memory. "100% GPU" is right as the processor; "3.2 GB resident" is not. §8's sizing line, "gemma4 does not
fit", therefore stands. Measured in `2026-10-06-demo-latencia.md`.)*

*(2026-10-05, Task 14, §7: the base image is `ghcr.io/astral-sh/uv:0.11-python3.12-trixie-slim`.
The plan's tag, `bookworm-slim`, was only in the plan, never in this text, and does not exist:
uv 0.11 ships on trixie only. The image pull was the owner's approval.)*

*(2026-10-05, Task 13, §6: `comandos.evaluar_preguntas` does three things the text above does
not say. It warms the model before the first question and prints the load-and-warm-up time
and the prompt's size against `num_ctx`; it reads every reference of the slice first and
exits 2, before warming and before spending a run, if one cannot be read (`referencia
ilegible`), so an unreadable reference is never charged to the model; and it unloads the
model at the end (A10: `keep_alive: 0`, then it checks that `/api/ps` is empty). The
reference pre-flight is a controller ruling on a plan-mandated behaviour (a failing reference
read counting as a model miss); it is open for the owner in `PROGRESS.md` §44.)*

*(2026-10-05, Task 15, §6: the model is **not picked**. `gemma4:latest` is the only candidate
scored, by the owner's decision of 2026-10-05: gemma4 first, the two qwen models pulled only if
it falls short. They were not pulled; `nimble:9b-q4_K_M` is not a candidate (its capability is
"decision" and it answered "G" to a one-line prompt). §12 item 2 stays open; the scores are in
`PROGRESS.md` §44. *2026-10-06: both qwen models were pulled and scored at the owner's request; see §6.*)*

A read-only web app over the data already loaded: search, one recipient's dossier, the
metrics with their coverage, coverage itself, and a chat where a visitor asks in natural
language, a model writes the SQL, the app runs it and shows the SQL, the rows and the
ledger coverage. **This design covers the owner's Mac only**, up to a packaged
`docker compose` run there. Moving it to AWS is a separate, later design, written in its
own session (DW-12); §8 keeps what is already known for it.

**Zero live requests were spent on this document**, and none are needed to build it: the
demo serves a copy of what 5433 holds today. Everything measured below is read-only SQL on
5433, code read by line, or a command on the Mac, on 2026-10-01 and 2026-10-02.

*(2026-10-02 revision: an adversarial Opus review of the 2026-10-01 text found 2 critical
and 11 important problems: contract money summed 5.2× too high, no contract date in the
allowlist, a function revoke that did nothing, a row cap that capped nothing, ledger
detection wrong both ways, a prompt Ollama would silently truncate, personal NIFs turned
into dossiers. Its review is not committed; every fix it led to is folded into the
sections below, and the owner decided DW-11 to DW-22.)*

| # | Decision | By |
|---|---|---|
| DW-1 | Dashboard + search and a chat panel, in one app; chat answers link back to the pages | owner |
| DW-2 | Data: what 5433 holds now (January and February 2025, both ledgers); no backfill first | owner |
| DW-3 | New runtime dependencies are allowed for this | owner |
| DW-4 | Audience: the owner alone, on a screen share; the app runs only while demoing | owner |
| DW-5 | Spanish interface; the chat answers in the language it is asked in | owner |
| DW-6 | The chat is text-to-SQL: the model translates the question into a query | owner |
| DW-7 | The model is local, Ollama, "by now": the model sits behind one interface so Bedrock or the Anthropic API can replace it by configuration | owner |
| DW-8 | AWS account type unknown: design for both free-tier kinds, instance size is one setting (*superseded by DW-13*) | owner |
| DW-9 | One instance, three containers, no inbound port, reached through SSM port forwarding; FastAPI + Jinja2 + HTMX | owner (approach 1 of 3) |
| DW-10 | Order: local works first; packaging next; AWS last | owner |
| DW-11 | A NIF with the form of a natural person (DNI, NIE, `K`/`L`/`M`) is shown as text, never a link, and `/ficha` builds no dossier for it | owner, 2026-10-02 |
| DW-12 | This design and its plan stop at the local packaged run; AWS is the last step, designed and run in a different session | owner, 2026-10-02 |
| DW-13 | The AWS account is on the new credit-based free plan (largest free type: `m7i-flex.large`, 8 GiB) | owner, 2026-10-02 |
| DW-14 | `chunk` (73 rows, created by no migration) stays out of the demo copy | owner, 2026-10-02 |
| DW-15 | No HTMX (amends DW-9): the chat is a plain `GET` form whose answer is a full page, plus a few lines of inline JavaScript that show *pensando…*; nothing is vendored or downloaded | owner, 2026-10-02 |
| DW-16 | In chat answers (rows and explanation), a natural person's NIF is masked the way BDNS masks it (`****` + its 5th–8th characters + `*`), so the model cannot list or total money by a person's NIF on screen (names are not masked, §4.2); the pages keep DW-11 (text, no link) | owner, 2026-10-05 |
| DW-17 | A buying body's NIF (`organo.nif_organo`) is shown as text, never a link, on the pages and in the chat: its dossier would show what it *won*, and 179 of 185 have nothing there | owner, 2026-10-05 |
| DW-18 | A grant beneficiary with no NIF (an `idp:N` key: BDNS withheld the NIF, which it does for natural persons; 85 on 5433, all `sin_clasificar`) gets no dossier, like a natural person's NIF (DW-11) | owner, 2026-10-05 |
| DW-19 | The frozen prompt can be baked into an Ollama model with a Modelfile (`SYSTEM`, the few-shot as `MESSAGE` lines, `PARAMETER num_ctx/temperature/num_predict`); the app then sends only the question. A Modelfile stores no KV cache: the prefill is still paid once per model load (§5.4) | owner, 2026-10-06 |
| DW-20 | The demo's model is gemma4 (`gemma4:latest`, served baked as `boe-demo-gemma4:3ef39f777eb8`): it scored best on both slices (dev 13/20, 14/20 with retry; held-out 5/10) against qwen2.5-coder 7b and 3b. The comparison and its raw outputs are kept in `2026-10-06-demo-latencia.md` and the folder beside it | owner, 2026-10-07 |
| DW-21 | The model keeps writing `explicacion`. Dropping it cut warm latency 26–45% with no measured accuracy cost on dev, but: with about half the answers wrong, the explanation is how a viewer tells a wrong query from a right one; it is the whole answer when `sql` is null; on the Mac GPU it costs about 1 s on a 2–4 s answer; and changing the prompt now would retire the frozen huella, the baked model and the held-out comparison. Revisit in the AWS session, where CPU generation makes it cost more (a capped one-sentence explanation is the middle option) | delegated by the owner to Claude, 2026-10-07 |
| DW-22 | The chat role reads natural-person NIFs already masked in the database: it sees only views in a schema `demo_chat` that mask them, never the base relations (§4.2, *Masking in the database*). The pages keep DW-11 | owner, 2026-10-07 |
| — | The 30 evaluation questions (`datos/preguntas_demo.csv`, 2026-10-05) are approved | owner, 2026-10-05 |

Everything else in this document is reversible by an edit. Nothing here writes a migration.

## 1. What exists, measured (read-only, 5433, 2026-10-01; re-measured 2026-10-02)

*(2026-10-02: re-measured after S9d–S9f landed on `main`. Only three figures moved:
`migracion` 29 → 31 rows (`0030`, `0031`), `v_cobertura` 145 → 146 rows (S9e's
`cuarentena con contrato vigente`), and the 15 views are the same 15. Sizes, row counts,
tables, functions and extensions are unchanged.)*

- Size: 190 MB. 91,236 current `concesion` rows, 1,648 current `contrato` rows,
  31 rows in `migracion` (`0001`–`0031`), 146 rows in `v_cobertura`. Largest tables:
  `concesion` 92 MB, `entidad_nombre` 35 MB, `entidad` 33 MB, `l0_documentos` 8.1 MB,
  `l0_paginas` 8.0 MB, `contrato` 1.3 MB.
- 15 views: `v_adjudicacion`, `v_cobertura`, `v_concesion_rollup`,
  `v_metrica_composicion`, `v_metrica_concentracion_convocante`,
  `v_metrica_concentracion_organo`, `v_metrica_dependencia_beneficiario`,
  `v_metrica_fin_de_mes`, `v_metrica_pares_repetidos`, `v_metrica_procedimiento`,
  `v_metrica_ruta`, `v_metrica_solapamiento`, `v_retraso_publicacion`,
  `v_ruta_convocatoria`, `v_ventanas_barridas`.
- 26 base tables, of which the domain ones are `concesion`, `cuarentena`, `contrato`,
  `contrato_cuarentena`, `entidad`, `entidad_nombre`, `convocante`, `convocante_grafia`,
  `organo`, `organo_grafia`, `ruta_convocatoria` and the eight taxonomies (`actividades`,
  `beneficiarios`, `finalidades`, `instrumentos`, `objetivos`, `regiones`, `reglamentos`,
  `sectores`); the rest are L0, ledgers and machinery (`l0_paginas`, `l0_documentos`,
  `conteos_dia`, `observaciones_boe`, `cola_de_trabajo`, `migracion`) plus `chunk`.
  `cuarentena` and `contrato_cuarentena` hold 0 rows.
- Functions. Five search functions, `buscar_entidades(text)`, `buscar_convocantes(text)`,
  `buscar_organos(text)`, `buscar_convocatorias(text)`, `buscar_adjudicatarios(text)`, plus
  `normalizar_busqueda(text)` and `clave_adjudicatario(text,text)` (`0029`), which
  `v_adjudicacion` and `v_cobertura` call, and through them every metric view that reads
  contracts. 125 functions in `public` in all, counting `vector`'s. **Every one has
  `proacl = NULL`: PUBLIC can EXECUTE all of them**, and `pg_database.datacl` is NULL, so
  PUBLIC has `CONNECT` and `TEMP`.
- Extensions: `plpgsql` and `vector`. `chunk` holds 73 rows and no migration
  creates it (`grep -rn chunk migraciones/` is empty): it and `vector` are leftovers of the
  abandoned project whose image `docker-compose.yml` inherited (its own comment says so).
- **Contract money is a trap for a naive query.** Over current contracts,
  `sum(contrato.importe_adjudicacion)` is €10,466,428,207.06; counted once per lot
  (`sum(importe_lote) FILTER (WHERE representa_al_lote)` on `v_adjudicacion`) it is
  €2,029,756,308.06, 5.2× less; each awardee's own share (`sum(importe_propio)`, what
  `db/ficha.py` uses) is €1,324,524,134.06. The rule is S9c's (`0029`) and lives in
  `v_adjudicacion`; `contrato` alone cannot apply it.
- A contract has no date column. `contrato` carries only `valid_from`, `valid_to` and
  `ingested_at` (ingestion times, 2026-09). The BOE publication day is
  `l0_documentos.ventana`, one per `documento_id` (all 1,238 current documents, 2025-01-02
  to 2025-02-28). `v_adjudicacion` has every `contrato` column a question needs except those
  seven bookkeeping ones, and adds `importe_lote`, `representa_al_lote`, `importe_propio`,
  `dominio_politica`, `adjudicatarios_del_lote`.
- Personal NIFs exist unmasked. 7 distinct current `nif_adjudicatario` are DNI-shaped;
  current `concesion` has 1 DNI-shaped and 1 NIE-shaped `nif_beneficiario`. F1's design
  assumed a sole trader's NIF is always masked at source; on today's data it is not (DW-11).
- `v_ventanas_barridas` has three months: `2025-01` 31/31, `2025-02` 28/28, and
  `2026-09` 3/30: three BDNS windows (2026-09-03 to 05) fetched on 2026-09-12 by the
  first units' live runs. `v_cobertura` carries the same `2026-09` rows (`ventanas del mes
  barridas`, `descartes de L0`), so `/` and `/cobertura` show them as the commands do.
- `v_cobertura` is the slow read: 4.8 s cold, then 1.7–2.0 s, on the M1 Pro; filtered by
  `libro` it is 0.05 s.
- The readers. `db/lectura.leer` and `db/lectura.leer_varias` (one `REPEATABLE READ,
  READ ONLY` snapshot, rollback always; `leer_varias` raises `ValueError` on a connection
  with a transaction open) and `db/ficha.resolver` / `db/ficha.leer_ficha` return data.
  The reports print: `comandos/metricas._informar` (lines 431–464, pure in
  `(filas, companeras, medidas)`), `comandos/cobertura.informar` (54–71, pure in `filas`),
  `comandos/ficha.informar`, `comandos/buscar._informar`, `comandos/retrasos._informar`:
  the headers, caveats, the award-route bracket with its measured error, and the companions
  exist only as `print` calls. `metricas`' read path (`exigir_funciones`, the per-view
  queries, `CONSULTA_COMPANERAS`, `_medir`) sits in `_main` (480–517).
- Masked input. `comandos/ficha._main` refuses an `Enmascarado` input before connecting
  (`dominio/entrada_ficha.clasificar`, `MENSAJE_ENMASCARADO`).
- The default DSN is `localhost:5432` (`db/conexion.py`) while the compose database is on
  `5433`; the mismatch is documented in `docker-compose.yml` and stays.
- The owner's Mac: Apple M1 Pro, 16 GB. Ollama 0.35.0 with two models:
  `gemma4:latest` (9.6 GB) and `nimble:9b-q4_K_M` (5.6 GB). Docker 29.7.2, its VM 7.75 GiB.

## 2. Architecture

```
src/boe_agent/
  web/              the app: FastAPI routes, Jinja2 templates — only comandos/web.py imports it
    app.py          routes and the page assembly
    enlaces.py      NIF tokens → links (§4.2)
    plantillas/     *.html (Spanish)
    plantillas/demo.css  the one stylesheet, inlined by base.html (no static route)
  pregunta/         text-to-SQL, no FastAPI in it
    esquema.py      the allowlist, the schema text the model reads, the GRANT block
    traductor.py    Traductor (protocol) + Ollama implementation over httpx
    instrucciones.py  the rules, the few-shot loader, the prompt, its huella (hash)
    guarda.py       the cheap pre-check of the SQL text
    lexico.py       how PostgreSQL writes a string, a quoted name and a comment; `libros.py` and `revision.py` share it
    libros.py       which ledgers an answer read (§5.1 step 7)
    ejecucion.py    runs the SQL as the chat role, capped at 201 rows on the server
    flujo.py        one question end to end, under one time budget
    evaluacion.py   result-set comparison for §6
  datos/preguntas_demo.csv    the evaluation questions with reference SQL (package data)
  datos/ejemplos_prompt.csv   the few-shot examples, disjoint from the above (package data)
  comandos/web.py              20th entry point: `python -m boe_agent.comandos.web [--host H]`
  comandos/evaluar_preguntas.py  21st: scores a model on the demo questions
despliegue/                 roles_demo.{sql,sh}, initdb/ (restore, roles), Dockerfile, docker-compose.demo.yml
```

- `web/` sits at the same height as `comandos/`: it may import `db/`, `dominio/`, `pregunta/`
  and the pure line-builders and readers of `comandos/` (§4.3); only its entry point,
  `comandos/web.py`, imports `web/`.
  `pregunta/` sits beside `db/` and imports only `db/` and `dominio/`. **AGENTS.md's
  layering paragraph is amended** to say so: `web/` is the first importer of `comandos/`.
- HTTP outside `red/`: `pregunta/traductor.py` talks to a local Ollama with plain
  `httpx`. `red.Cliente` exists for public administration APIs (pacing, WAF, retries) and is
  not the right client for localhost; AGENTS.md names this exception.
- Sync, not async: AGENTS.md says no async; every FastAPI endpoint is a plain `def`
  (FastAPI runs them in its thread pool).
- Dependencies go in a new extra, `[project.optional-dependencies] web = ["fastapi",
  "uvicorn", "jinja2"]`, and `dev` gains `"boe-agent[web]"`, so the documented
  `uv sync --extra dev` still installs everything `uv run pytest` imports. The pipeline's
  runtime stays `httpx` + `psycopg`. The chat uses `GET` (§5.1), so `python-multipart` is
  not needed.
- `AGENTS.md`'s entry-point list grows to **twenty-one**, and its read-only list adds
  `web` and `evaluar_preguntas`; neither applies a migration. `tests/apoyo/
  test_puntos_de_entrada.py` changes with it: `NUMEROS` stops at `"nineteen"` and its
  `\*\*(\w+) entry points\*\*` pattern cannot match "Twenty-one". *(Nineteen today, at
  `d69827e`, 2026-10-02; re-counted at merge.)*
- Configuration is environment variables, as `BOE_AGENT_DSN` already is:
  `BOE_DEMO_DSN_PAGINAS` and `BOE_DEMO_DSN_CHAT` (one per role, §3), `BOE_DEMO_MODELO_URL`
  (default `http://localhost:11434`), `BOE_DEMO_MODELO` (the Ollama model name). No config
  file.

## 3. Phase 1 — a demo copy of the database, local

The app never reads 5433. It reads a copy in a second container, which is what a later
deployment would hold, so the local run rehearses it.

1. `pg_dump -Fc --exclude-table=chunk` of 5433, read-only on 5433 (DW-14). `vector` is
   still dumped as `CREATE EXTENSION`, so the copy uses the same `pgvector/pgvector:pg16`
   image and the restore cannot fail on it. The dump is not committed (`.gitignore`).
2. Restored into the demo's own `db` container (port 5434, bound to `127.0.0.1`, its own
   volume) by `despliegue/initdb/10-restaurar.sh`, on the first start of an empty volume;
   `initdb/20-roles.sh` then runs step 3.
3. `despliegue/roles_demo.sh` runs `psql -v` over `despliegue/roles_demo.sql` (the
   passwords come from the environment, which a plain `.sql` cannot read). It is
   idempotent (`CREATE ROLE` inside `DO` blocks, `GRANT`/`REVOKE` repeatable), and it is
   **not** under `migraciones/`: it is cluster configuration of a disposable copy, not
   schema. It does:
   - Close PUBLIC first: `REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC`;
     `REVOKE CONNECT, TEMP ON DATABASE boe FROM PUBLIC`; `REVOKE EXECUTE` on
     `set_config(text,text,boolean)` and `pg_terminate_backend(integer,bigint)` and
     `pg_cancel_backend(integer)` from PUBLIC. Then, by a `DO` loop over `pg_proc` (every
     overload, in `pg_catalog`), `REVOKE EXECUTE … FROM PUBLIC` on three more families
     (plan amendments A2, A3, A16):
     - the `*_to_xml`, `*_to_xmlschema` and `*_to_xml_and_xmlschema` functions
       (`proname LIKE '%\_to\_xml'`, `'%\_to\_xmlschema'`, `'%\_to\_xml\_and\_xmlschema'`),
       which dump tables or the whole database to XML in memory: one read-only
       `SELECT database_to_xml(...)` exhausted memory and took the copy down (A2);
     - `pg_logical_emit_message`, which writes to the WAL: about 1 GB from a `SELECT`, so the
       read-only chat role could fill the disk (A3);
     - `pg_advisory%` and `pg_try_advisory%`, the advisory locks: a session lock survives
       `ROLLBACK` and blocks whoever asks for the same number (harmless with one connection
       per question, closed after; revoked all the same) (A16).
   - Two roles, both `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`, `CONNECT` on
     the database, `USAGE` on `public`:
     - `boe_demo_paginas`: the pages. `SELECT` on the page allowlist,
       `esquema.RELACIONES_PAGINAS`: the union of the `TABLAS_EXIGIDAS` of the five commands
       the pages reuse (the pages run fixed code, never the model's SQL);
       `statement_timeout = '30s'`.
     - `boe_demo_chat`: the chat and the evaluator. `SELECT` on the chat allowlist
       (§5.2), on `contrato` (the five `buscar_*` are `SECURITY INVOKER` SQL functions and
       `buscar_adjudicatarios` reads it; it stays out of the schema text the model reads)
       and `SELECT (documento_id, ventana) ON l0_documentos` (a column grant: the contract's
       date, never its text); `statement_timeout = '10s'`,
       `temp_file_limit = '256MB'` (`SUSET`: a session cannot raise it), `work_mem = '16MB'`.
     - Both: `EXECUTE` on the functions the allowlisted views and the pages call (the five
       `buscar_*`, `normalizar_busqueda`, `clave_adjudicatario(text,text)`), a list a test
       derives from `pg_depend`, so a function a later view calls cannot be missed;
       `default_transaction_read_only = on`; `idle_in_transaction_session_timeout = '30s'`.
   - The `GRANT SELECT` lines are generated by `pregunta/esquema.py` (one source) and a test
     asserts the committed file equals what it generates.
   - *(2026-10-07, Task 18, DW-22: the chat role no longer reads `public`. It has `USAGE` on
     `demo_chat` only, `SELECT` on its views, `EXECUTE` on every `demo_chat` function (the
     seven wrappers and the two mask functions the views call), and
     `search_path = demo_chat`. `USAGE` on `public` is revoked from it and from PUBLIC (PG15+
     gives PUBLIC that `USAGE`, so revoking it from the role alone did nothing). It keeps one
     privilege in `public`: `EXECUTE` on `clave_adjudicatario(text,text)`, because
     `v_adjudicacion` calls it and PostgreSQL checks `EXECUTE` as the querying user even
     inside a view; the function is pure, and without `USAGE` the role cannot name it. The
     list of chat relations reaches the view generator through the generated block. The
     pages role is as above. See §4.2, *Masking in the database*.)*
4. The app holds no shared connection: one connection per page request, autocommit off,
   closed after; one fresh connection per chat *attempt*, closed before the model is called
   again (§5.1). The role settings are defaults a session could change with `SET` or
   `set_config`: the chat's text cannot be a `SET` (the pre-check, and a prepared statement
   holds one command), and neither role can call `set_config`.

**Done when** (each a test on a testcontainers base with the roles applied, §10):
- *Allowed*: every relation of each allowlist is readable by its role, including
  `v_adjudicacion.representa_al_lote` (which calls `clave_adjudicatario`) and every row of `v_cobertura`;
  each `buscar_*` is executable by both roles; `l0_documentos(documento_id, ventana)` is
  readable by the chat role.
- *Refused, as the chat role*: `INSERT`, `UPDATE`, `DELETE`, a data-modifying CTE
  (`WITH d AS (DELETE … RETURNING *) SELECT …`), `SELECT … FOR UPDATE`, `CREATE TABLE`,
  `CREATE TEMP TABLE`; `SELECT` on `l0_paginas`, `l0_documentos.contenido`, `conteos_dia`,
  `observaciones_boe`, `cola_de_trabajo`, `migracion`; `pg_read_file`;
  `set_config('statement_timeout','0',false)`; `pg_terminate_backend` on a page
  connection, and `pg_terminate_backend` / `pg_cancel_backend` on another chat connection
  (a role may signal its own role's backends by default); the chat role's
  `statement_timeout` is 10 s (`TestLosAjustes` logs in as the role and reads it) and a
  statement over a limit is cancelled (`test_el_tiempo`, with a 200 ms session limit; no test
  waits out the real 10 s, the owner's choice on 2026-11-05, PROGRESS §94); a fetch over
  `temp_file_limit` is an error the app reports, never a
  connection left in a failed transaction; `database_to_xml(true, true, '')` and the
  rest of the `*_to_xml` family (`query_to_xml`, `table_to_xml`, `schema_to_xml`,
  `database_to_xmlschema`) (A2); `pg_logical_emit_message` (A3); `pg_advisory_lock`,
  `pg_try_advisory_lock` and `pg_advisory_xact_lock` (A16): each *permission denied*.

**Known limit (final review, 2026-10-05).** Memory exhaustion through ordinary aggregates is
a class that grants cannot close. Measured on 5434: `SELECT length(string_agg(repeat('x',
1000),'')) FROM generate_series(1,300000)` builds 300 MB of backend memory in 0.67 s, which is
past `work_mem` and `temp_file_limit` (neither bounds it). About five such aggregates in one
`SELECT` would pass the copy's `mem_limit: 2g` within the 10 s timeout, and the OOM killer
would restart the copy. The likelihood is low: the owner types the questions, at
temperature 0. AWS needs a decision on it (§8, DW-12; §12).
- *Nothing else*: PUBLIC executes no function of `public` and has neither `CONNECT` nor
  `TEMPORARY` on the database; no relation outside its role's allowlist carries a table or a
  column grant. `roles_demo.sh` also revokes `CONNECT, TEMPORARY` on the cluster's
  `postgres` and `template1` (the copy's cluster only; the tests' cluster is shared).
- The copy holds 91,236 current `concesion` and 1,648 current `contrato` (re-measured on the
  dump day, not copied from here).
- The mutation rule of §10 applies to the refusals that depend on a line of the file
  (each GRANT, each REVOKE from PUBLIC, the timeouts, `temp_file_limit`, read-only);
  refusals that PostgreSQL's defaults already give (`pg_read_file`, `CREATE TABLE` on PG16,
  no grant at all) are pinned without a mutation, and the *allowed* list is what proves the
  file grants anything.

## 4. Phase 2 — the pages, local

Server-rendered HTML, Spanish, one stylesheet, no JavaScript framework and no HTMX (DW-15). Every page has its
own URL, and every figure keeps the CLI's form: **`numerador/denominador [poblacion]`, never a
bare rate**, and every metric is followed by its companions.

| URL | Shows | Reads |
|---|---|---|
| `/` | what is loaded: `v_cobertura`'s period rows (the figures `ficha` prints as its period), links to everything | `comandos.cobertura`'s reader and line-builder *(since 2026-12-23, PROGRESS.md §130: `db.ficha.CONSULTA_PERIODO` and the same line-builder)* |
| `/buscar?q=` | the five corpora, each hit linking to its page | `comandos.buscar`'s reader and line-builder |
| `/ficha/{nif}` and `/ficha?q=` | one recipient: grants and contracts in two blocks, never summed, coverage at the end; candidates when the text is ambiguous | `db/ficha.resolver`, `db/ficha.leer_ficha`, `comandos.ficha`'s line-builder |
| `/metricas` | every `v_metrica_*` block, its caveat, its companions; the award-route bracket with its measured error | `comandos.metricas`' reader and line-builder |
| `/cobertura` | every `v_cobertura` row | `comandos.cobertura`'s line-builder |
| `/retrasos` | publication delay per award month | `comandos.retrasos`' line-builder |
| `/preguntar?q=` | the chat (§5) | `pregunta/` |

### 4.1 One rule carried over

A page never shows a figure that the matching command would not print, and never omits a
caveat or companion the command prints. **This holds by construction for every page** (§4.3):
each page renders the same lines its command prints.

### 4.2 NIF links and personal NIFs

`web/enlaces.py` scans rendered text and result cells for NIF-shaped tokens. A token is a
link to `/ficha/{nif}` when `dominio/entrada_ficha.clasificar` gives `Nif` and
`dominio/nif.tiene_forma_de_persona_fisica` is false. Anything else is rendered as the text
it is: a masked value, an invalid one, a natural person's NIF (DW-11). Nothing is
unmasked. `clave` values carry a `nif:` prefix (`v_metrica_dependencia_beneficiario`); the
token after the prefix is what is tested. A token counts as a natural person's NIF only if
it also contains a digit: the K/L/M forms accept a body of letters, so `MOVILIDAD` would
otherwise count (amendment A1, 2026-10-05). A buying body's NIF (`organo.nif_organo`) is
never a link (DW-17): its dossier would show what it *won*, not what it awarded, and most
buying bodies have nothing there (A12). The app reads the set once from `organo` and passes
it to `enlazar`. A key `idp:N` (a grant beneficiary whose NIF BDNS withheld) gets no
dossier (DW-18): `/ficha` answers it with the natural-person message.

In chat answers (§5.1 step 8) the rule is stricter (DW-16): a natural person's NIF is
masked before rendering (`12345678Z` shows as `****5678*`, `nif:X1234567L` as
`nif:****4567*`), and a masked value is never a link. The rows the evaluator compares (§6)
are the database's, unmasked; only the page masks. Everything the chat page prints from
the model or from Postgres is masked the same way: the SQL, an error message (Postgres
repeats the offending value) and the model's raw output (A5). The limit: masking covers
NIFs, not names, so a sole trader's name in `adjudicatario_raw` is shown as published. A
second limit (Task 11's review, 2026-10-05): masking matches NIF-shaped tokens as they are
rendered, so a query that transforms a person's NIF (`reverse(nif)`, `left`/`right` across
two cells, digits spaced out, `'ES' || nif`) shows it unmasked. Closing that needs the
database to give the chat role only masked natural-person NIFs; it is open for the owner
(§12). *(2026-10-07: closed by DW-22, below.)*

**Masking in the database (DW-22, 2026-10-07).** Measured on 5434 before the change, as the
chat role: 9 natural persons' NIFs were readable unmasked: 7 sole traders in
`v_adjudicacion.nif_adjudicatario` and 2 grant beneficiaries in `concesion.nif_beneficiario`,
the same two in `entidad.nif`/`entidad.clave`/`entidad_nombre.entidad_clave`/the `clave` of
`v_metrica_dependencia_beneficiario` and `v_metrica_pares_repetidos`, and a NIF written inside
the name text of 6 `beneficiario_raw` and 4 `nombre_preferido`/`nombre_raw` rows. The only string
types in the chat relations are `text` and `character`. The design:
- `roles_demo.sql` creates a schema `demo_chat`, owned by the admin, and in it
  `demo_chat.enmascarar(text) RETURNS text`, `IMMUTABLE`: it rewrites every natural-person NIF
  inside the text the way `web/enlaces.py` does (`12345678Z` → `****5678*`, `nif:X1234567L` →
  `nif:****4567*`, also `12.345.678-Z` and `X-1234567-L`), case-insensitively, as a whole token
  (not next to `[0-9A-Za-z*]`), and leaves everything else alone: a CIF, a masked value, a word
  such as `MOVILIDAD` (A1). A masked NIF keeps its length, so a `character(n)` column still fits.
- For each relation the chat reads (`RELACIONES_CHAT`), a view `demo_chat.<name>` with the
  same columns in the same order and with the same types: each `text` or `character` column is
  `demo_chat.enmascarar(col)` cast back to its type, every other column passes through.
  `demo_chat.l0_documentos` has only `documento_id` and `ventana`. The views are generated by a
  `DO` block from the catalog, so a new column is covered without editing the file.
  *(Added 2026-12-22, PROGRESS.md §128: `demo_chat.concesion` also leaves out `content_hash` and
  `fila_hash`. They are computed over the unmasked record, so the mask cannot cover them. The generator lets
  a new digest column through. `test_solo_los_catalogos_tienen_una_columna_hash_en_el_chat` catches one with
  `hash` in its name; one with another name goes into `esquema.COLUMNAS_FUERA_DEL_CHAT` by hand.)*
- The seven functions the chat may call (`FUNCIONES`) get wrappers `demo_chat.<f>` with the
  same signature and result columns, `SECURITY DEFINER`, `SET search_path = public, pg_temp`,
  that mask every text result column.
- The chat role loses every privilege on `public` (its relations, `contrato` included, and its
  functions) and gets `USAGE` on `demo_chat`, `SELECT` on its views and `EXECUTE` on its
  functions; `ALTER ROLE boe_demo_chat SET search_path = demo_chat`. The model's SQL is unchanged:
  `FROM concesion` now resolves to the masked view. A raw natural-person NIF never reaches the
  chat role, so a transformed one (reverse, substrings, concatenation) is a transformed mask.
- The prompt does not change: `texto_del_esquema` reads the columns of `demo_chat`, which
  have the same names, order and `information_schema` types, so the huella stays `3ef39f777eb8`
  and the baked model stays valid. A test pins that the text read from `demo_chat` equals the
  text read from `public`.
- The page masking of DW-16 stays as a second layer. The pages role is untouched (DW-11).
- Costs, accepted: a `GROUP BY` or join on a masked key merges two natural persons whose 5th–8th
  characters match (measured: the 9 persons give 9 distinct masks, and none equals one of the 87
  values the BOE already publishes masked, in the same `****9999*` and in `***9999**` forms); a
  filter on a NIF column cannot use an index, so it scans (the reference queries are re-timed
  under the 10 s limit).
- *Built (Task 18, 2026-10-07).* As above, with these details:
  - `demo_chat` is dropped and recreated on every run of the script. The view generator stops
    the script on a column type the mask cannot cover (jsonb, arrays, tsvector).
  - A helper, `demo_chat.enmascarar_rgat`, covers the K/L/M form, whose letters the mask
    upper-cases (`regexp_replace` cannot).
  - Parity with `enmascarar_personas` is tested on every string of `test_enlaces.py` and on
    random strings.
  - The searches match only the masked text. At first the five `buscar_*` wrappers
    called `public.buscar_*`, which match raw text, and masked only what came back. A NIF
    written inside a name was then confirmed by guessing it whole: the mask leaves 10,000
    candidates, and a `generate_series` covers them in about ten statements.
    - *First fix (rejected by the re-review):* match raw, then recheck on the masked text.
      The rows no longer revealed anything, but the timing did: only a right guess did the
      recheck's work, and `clock_timestamp()` ranked the right guess in the top three of
      2,000 candidates in a single statement.
    - *What is built:* each wrapper carries its public function's body (0018, 0024; copied,
      because migrations are frozen) and matches only
      `to_tsvector('spanish', normalizar_busqueda(demo_chat.enmascarar(<raw expr>)))`.
      `roles_demo.sql` creates the six GIN indexes of 0018 again over those masked
      expressions: in `public`, next to their tables, dropped with `demo_chat` and rebuilt
      on every run. The masked text holds neither the hidden digits nor the check letter, so
      neither the result nor its cost depends on them.
    - *Tests:*
      - a right guess and a wrong guess return the same rows, for five forms in all five
        searches;
      - every `to_tsvector` in each wrapper's body wraps `demo_chat.enmascarar`;
      - for searches without digits, each wrapper returns its public function's result,
        masked, which catches drift from a later migration on the tested paths.
    - *Search behaviour changes slightly:* a search for the visible digits of a mask
      (`5678`) now finds the row, and a token that exists only raw (the `X` of
      `X-1234567-L`) no longer does. Neither depends on the hidden digits.
    - *Measured on 5434:* see PROGRESS §44, *2026-10-07*.
  - The wrappers re-sort by masked values, so the public functions' order by raw keys does
    not come through.
  - Residual, accepted:
    - These break ties or group on raw keys:
      - within a group, the order of a view's rows;
      - two derived columns: `v_adjudicacion.representa_al_lote` (0029) and
        `v_metrica_concentracion_convocante.puesto` (0019);
      - in `buscar_adjudicatarios`, the `preferida` name (ties broken on the raw name);
      - the searches' grouping by raw key: `buscar_adjudicatarios` by NIF,
        `buscar_organos` by `nif_organo`, `buscar_convocantes` by the raw levels,
        `buscar_convocatorias` by the raw title, `buscar_entidades` by the raw key. Two
        persons with the same mask give two rows.
    - Each reveals how two NIFs compare or whether they differ, never a digit, and no
      sequence of them rebuilds a NIF.
    - The wrappers run as the script's runner, a superuser. Their bodies name everything with
      its schema, `search_path` is pinned, and the chat role can create nothing a wrapper
      could pick up.

`/ficha` runs its input through `clasificar` first, as `comandos.ficha` does: an
`Enmascarado` input gets `MENSAJE_ENMASCARADO` and no query. Whenever the NIF it would show
(typed, or resolved from text by `resolver`) has the form of a natural person, the page says
*la demo no muestra fichas de personas físicas* and reads nothing more.

*(2026-11-17, DEM-1, the owner's stop-gap; the C1-C8 design's OD-1 has the decision.)* The pages
search raw text (`public.buscar_*`), and the mask of OD-1 (b) covers only what they print, so a
guess at the hidden digits of a NIF shown masked found a row when right and none when wrong. Before
they connect, `/buscar` and `/ficha?q=` (and `/ficha/{texto}`) now ask
`enlaces.es_busqueda_de_persona`. It flags an input when some piece between spaces, with every
character that is not an ASCII letter or digit removed, holds seven digits in a row, unless the piece
as typed is exactly an organisation NIF (`B84840685` searches, `B-84840685` does not). A lexeme never
crosses a space, so a lexeme that carries seven or more of a NIF's digits comes from one such piece,
whatever the parser makes of it (`1234567l.domicilio`, `d.n.i.23456789`, `1.234.567`). Two older
checks stay for NIFs without seven digits in a row: the whole input a natural person's NIF as
`clasificar` reads it (`12 345 678 Z`), and a token the page mask would hide, which covers a `K`, `L`
or `M` with letters in its body; for those two a non-ASCII letter counts as the ASCII one the search
folds it to (`á`, `ı`, `ſ`, the kelvin sign), a test checks that fold against the database for every
character of the basic plane, and `Ã‰`, the one sequence `normalizar_busqueda` replaces by an ASCII
letter, is replaced first. `/buscar` then prints *la demo no busca NIF de personas físicas, ni nada con
siete cifras seguidas, que pueden ser parte de uno*, and `/ficha` its natural-person message, both
with status 200 and the same lines for a right and a wrong guess. The commands are unchanged. The rule
also refuses phone numbers, school years and dates (`2024-2025`, `01/01/2025`), millions, IBANs and long
reference numbers. Left open, because refusing them would refuse years and short numbers: a NIF stored
so that no lexeme holds seven of its digits (digit groups such as `1234 5678Z`, which gives `1234`)
and a check letter written apart. The owner accepted both on 2026-11-17; `pendientes.md` DEM-3 has
the measurement.

### 4.3 Readers and line-builders out of `_main` and `print`

Each command keeps its output byte-identical; its existing tests pass unchanged, which is
the test of the extraction. The new functions return `list[str]`; the old printing
functions become loops over them.

| Command | Line-builder | Reader extracted beside it |
|---|---|---|
| `comandos.metricas` | `lineas_informe(filas, companeras, medidas)`, `lineas_companeras(libro, companeras)` | `leer_metricas(conn) -> (filas, companeras)`, and `medidas()` (through `medir(mes, fichero, cargar)`) raising `MedidaImposible` instead of printing to stderr and `SystemExit(2)` |
| `comandos.cobertura` | `lineas(filas)` | — (callers already read) |
| `comandos.ficha` | `lineas_ficha(f, *, aviso_sin_ficha)` | — (`db/ficha` already reads) |
| `comandos.buscar` | `lineas_busqueda(texto, resultados)` | `leer_busqueda(conn, texto)` |
| `comandos.retrasos` | `lineas_retrasos(filas)` | `leer_retrasos(conn)` |

`cobertura.informar` keeps its name (called from `comandos/cola.py` and `comandos/ficha.py`).
Pages render the lines in one monospace block each, HTML-escaped, with §4.2's links applied;
prettier tables are a later change, after the content is known to be the same.

**Done when:** each page renders against a testcontainers base built by the suite's existing
helpers, and on the demo copy; each page contains its command's lines, in order (a test per
page, against the command's own line-builder on the same base); a natural person's NIF is
never a link and never gets a dossier; a missing table gives a 503 page naming it
(`db.migraciones.EsquemaIncompleto`), never a stack trace.

## 5. Phase 3 — the chat (text-to-SQL), local

### 5.1 The flow

Each question runs under one budget of 120 s (`flujo.py`): each model call gets
`timeout = budget − elapsed`, and nothing starts once it is spent.

1. `GET /preguntar?q=<question>` from a plain form; the answer is a full page. An inline
   `onsubmit` shows *pensando…* while the browser waits (DW-15). `GET` makes an answer
   re-runnable and linkable during the demo.
2. The prompt: the schema text (§5.2), the rules (§5.3), the few-shot examples from
   `datos/ejemplos_prompt.csv`, the question. The model must answer JSON
   `{"sql": "..." | null, "explicacion": "..."}`, Ollama's structured output (`format` with a
   JSON schema), `temperature: 0`. `sql: null` means the data cannot answer; the page then
   shows the explanation only.
3. `explicacion` describes the query, not the result. It is written before any row
   exists. The page labels it *lo que hace la consulta, según el modelo*. **Every number on
   screen that is labelled as a result comes from the database.**
4. The pre-check (`guarda.py`), case-insensitive, after stripping leading whitespace and
   comments: exactly one statement (a trailing `;` is stripped, any other `;` refuses, even
   inside a literal), starting with `SELECT`, `WITH` or `(`. It is a courtesy that gives a
   clear message; the role is the guard (§3): a data-modifying CTE passes the pre-check
   and the role refuses it. Behind it, every statement built from the model's text runs as a
   prepared statement, which Postgres refuses to fill with two commands: the named cursor
   of step 5 is one, and `EXPLAIN` (step 7) runs with `prepare=True`. **Every future path that
   runs the model's text must keep this**: the role's timeout and read-only default are
   defaults a plain-cursor `SET` or `BEGIN READ WRITE` could lift (measured, 2026-10-03), and
   only the missing grants would then stand. A plain psycopg cursor
   without parameters would run both commands (measured, psycopg 3.3.5, 2026-10-02).
5. Execution on a fresh connection as `boe_demo_chat`, autocommit off, in a `READ ONLY`
   transaction, through a server-side (named) cursor, `fetchmany(201)`: at most 201 rows
   ever leave Postgres; up to 200 are shown, and *más de 200 filas* when the 201st exists.
   The transaction is rolled back before any model call (so `idle_in_transaction` never
   fires during a retry) and the connection closed at the end.
6. At most two model calls per question, and the retry is shared: one retry after
   invalid JSON, *or* after Postgres rejects the SQL (syntax, unknown column, permission),
   *or* after the 10 s statement timeout (*la consulta tardó más de 10 s; escribe una más
   barata*), with the failed SQL and the error. A second failure is shown as such, SQL and
   error included.
7. Which ledgers it read (`libros.py`), in three layers, joined by union (DEM-2: a column
   the query writes itself never narrows what the SQL names):
   1. the result has a column `libro`: its values are ledgers;
   2. the relations named in the SQL text, by a small tokenizer, mapped with
      `comandos.metricas.LIBROS` plus a hand-written entry for every other allowlisted
      relation (`v_ventanas_barridas` → concesiones, `v_cobertura` → by `libro` filter or
      both, `v_adjudicacion`/`organo*`/`l0_documentos` → contratos, `concesion`/`entidad*`/
      `convocante*`/`ruta_convocatoria`/`v_concesion_rollup` → concesiones, `buscar_*`
      by function);
   3. when layer 2 finds no relation, the base relations of `EXPLAIN (FORMAT JSON)`.

   *(Added 2026-12-27, PROGRESS.md §133: the tokenizer also skips `E'…'`, where a backslash escapes the
   quote, and `$tag$…$tag$`, and it reads a quoted name as one token whose text counts. The three
   forms come from `pregunta/lexico.py`, which `revision.py` uses too.)*

   The ledgers are layer 1's values joined with layer 2's, or layer 3's when layer 2 is
   empty. `v_metrica_solapamiento` is both ledgers whatever its column says.
   Known cost: `v_metrica_composicion` is both ledgers and only `v_cobertura` has the
   `libro = '…'` filter rule, so a composicion query filtered to one ledger shows the
   two-ledger warning and both coverage blocks (before DEM-2 its column gave one ledger,
   and with no `libro` column it already gave both). Extending the `v_cobertura` filter
   rule to it is the owner's option if the false warning bothers them, at the cost of a
   forgeable narrowing (`WHERE (libro = 'concesiones') <= true` passes the negation check).

   The answer ends with that ledger's coverage rows from `v_cobertura` (the same rows
   `metricas` prints as companions), read filtered by `libro`. If both ledgers were read, a
   banner says *esta consulta leyó tablas de los dos libros; los dos libros nunca se suman*.
8. The answer shows: the question, the explanation, the SQL, the rows (links per
   §4.2; natural persons' NIFs masked in the rows and the explanation, DW-16), the coverage block, the latency, the model name, and which attempt produced it. A cell
   is cut at 500 characters on screen, with `…`, and masked before and after the cut (cutting
   first could split a NIF so that the mask misses it; Task 11, amendment A14).
   *(Added 2026-12-27, PROGRESS.md §133: `/ficha` follows the same order. `comandos/ficha.py` cuts each value at
   100 characters, and the page gives `lineas_salida` the mask as `tapar`, which runs before the cut. The
   terminal masks nothing, as before.)*

### 5.2 What the model sees

`esquema.py` holds the chat allowlist: the 15 views; the base tables `concesion`,
`entidad`, `entidad_nombre`, `convocante`, `convocante_grafia`, `organo`, `organo_grafia`,
`ruta_convocatoria` and the eight taxonomies; and the column pair
`l0_documentos(documento_id, ventana)`. `contrato` is not in it: `v_adjudicacion`
carries every column a question needs and the lot rule (§1); the role can still read
`contrato`, because `buscar_adjudicatarios` runs with the caller's rights, so a model that
names it anyway gets the naive sum: the rule of §5.3 and an evaluation question guard that,
not the grant. Not in it either: `cuarentena`
and `contrato_cuarentena` (0 rows), L0 text, `conteos_dia`, `observaciones_boe`,
`cola_de_trabajo`, `migracion`, and `chunk` (not copied).
*(2026-10-07, Task 18, DW-22: the role can no longer read `contrato`. It reads only the
masked views of `demo_chat`, and `demo_chat.buscar_adjudicatarios` runs with its owner's
rights. A model that names `contrato` now gets an error, not the naive sum. The list above
is what `demo_chat` holds, and the schema text is read from there, byte-identical to the
text read from `public`.)*

It builds the schema text from the catalogue (`information_schema.columns` on the copy,
at startup), so a column added later appears without an edit. Each relation carries one
hand-written line in Spanish saying what one row is; `l0_documentos` says *el día de
publicación en el BOE de un anuncio de contratos (ventana, texto YYYY-MM-DD): únelo por
`documento_id`*.

### 5.3 The rules in the prompt

Taken from `AGENTS.md` and the views, each one line:
- current rows are `valid_to IS NULL` (the views already apply it);
- grant money is `ayuda_equivalente`, never `importe`;
- **an awardee's contract money is `importe_propio`; the money of a set of lots is
  `importe_lote` where `representa_al_lote`; never sum `importe_adjudicacion`**;
- **a contract's date is `l0_documentos.ventana::date`** (stored as text, `YYYY-MM-DD`),
  joined by `documento_id`; a grant's dates are its `fecha_*` columns;
- grants and contracts are never added together;
- the metric views already apply their own rules, prefer them;
- limit lists to what was asked; answer `sql: null` when the data cannot answer.

### 5.4 The interface and the model runtime

```python
class Traductor(Protocol):
    nombre: str
    def traducir(self, mensajes: list[Mensaje], *, timeout: float) -> Traduccion: ...
```

`TraductorOllama` posts to `{BOE_DEMO_MODELO_URL}/api/chat` with `httpx`, with
`options.num_ctx = 8192`, `keep_alive = -1` (the model stays loaded while the demo runs) and
`temperature = 0`. At startup the app makes one warm-up call with the fixed prefix and
**fails to start if Ollama's `prompt_eval_count` plus a margin of 1,024 tokens (room for the
question and the answer) exceeds `num_ctx`**. Ollama truncates an
over-long prompt silently, from the start, which is the schema. A Bedrock or Anthropic
implementation is a second class and a value of an environment variable; nothing else
changes. **Neither is built now** (DW-7). *(2026-10-06: the "known limit" this paragraph
stated (that Ollama's prefix cache may make `prompt_eval_count` count only what changed) does
not hold on Ollama 0.35.1: the count stays whole and only `prompt_eval_duration` drops, so the
context check measures on every start.)*

**Output cap (A17, 2026-10-06).** Every request also sends `options.num_predict = 512`. Without
it, qwen2.5-coder:3b once generated 28,212 tokens for one question (10 min 45 s), stopped only
by the client's 120 s budget. The longest legitimate answer measured is 175 tokens (gemma4, with
the explanation), so 512 clips none.

**The prefill and the baked model (DW-19, 2026-10-06).** Measured on the M1 Pro: the fixed
prefix (about 4,500 tokens) costs 15 s on the GPU and 45 s on the CPU the first time after a
model load, then about 0.2 s, because Ollama reuses the KV cache of the shared prefix while the
model stays loaded; the warm-up at startup pays it, and `keep_alive = -1` keeps it. Once warm,
an answer's latency is its generation (about 31 tokens/s on the GPU, 20 on the CPU, for gemma4).
A Modelfile does not keep the prefill across a reload: it bakes the prompt and the options
into a model (`boe-demo-<base>:<huella>`), which buys three things: the client sends only the
question (so a request cannot carry a different prompt), the options cannot drift into a
reload, and the prompt is versioned by name. `python -m boe_agent.comandos.modelfile <base>`
prints the Modelfile from the live schema; `ollama create` builds it. At startup, `comandos.web`
and `comandos.evaluar_preguntas` read the model's `system` and `messages` (`/api/show`):
- no baked `messages`: the app sends the whole prompt, as before;
- `system` and `messages` equal to the prompt the app would send (same huella): the app sends
  only the question and what follows it (the retry);
- baked, but different: the app refuses to start (exit 2) and names the huella it expected (a
  baked model's own huella cannot be recomputed from `/api/show`). A stale model must be
  re-baked, never served.
Measured (Task 15 follow-up, 2026-10-06): through the baked model, all 20 development questions
give byte-identical outputs for gemma4 and qwen2.5-coder:3b. What *does* keep a prefill across
restarts is llama.cpp's slot save/restore (`--slot-save-path`), which Ollama does not expose:
measured with the `llama-server` bundled in Ollama.app, qwen2.5-coder:3b on the CPU, a 168 MB
slot file restores in 19 ms and the first answer after a restart takes about 1 s instead of
29 s; Ollama's gemma4 file loads only as multimodal, for which llama-server disables cache reuse,
so it does not work there. Adopting llama-server is for the AWS design (§8, DW-12).

**Done when:** with a fake `Traductor`, tests cover a correct answer, `sql: null`, a refused
statement, a Postgres error followed by a good retry, invalid JSON followed by a good retry,
two failures, a statement timeout, the budget running out, a model timeout, more than 200
rows (through a named cursor, so at most 201 rows leave the server), each row of §5.1 step 7's layers, both
ledgers read, and an unreachable model (*el modelo no responde en <url>*); with Ollama on
the Mac, the owner asks five questions on screen and gets answers.

## 6. Phase 4 — choosing the model, measured on the Mac

`datos/preguntas_demo.csv` holds about 30 questions a demo would ask, in Spanish and a few
in English: lookups (*¿cuánto recibió Cruz Roja en enero?*), rankings, a contract-money
question (the lot rule), a contract-date question, a cross-ledger question that must not be
summed, a question about coverage, and two the data cannot answer. Each has reference SQL
whose result is the right answer (or `—` for unanswerable), run as `boe_demo_chat` so no
reference needs more than the model is allowed.

**Protocol** (P5's discipline):
- The questions are split once into a development slice (~20) and a held-out slice
  (~10). Prompt work (rules, schema lines, few-shot) may look at the development slice
  only.
- Before the first held-out run the prompt is frozen: the evaluator prints a hash of the
  rules, the schema lines and `ejemplos_prompt.csv`, and the held-out score is reported with
  it. Each model is scored on the held-out slice once per frozen prompt.
- Few-shot examples and evaluation questions are disjoint on the text *and* on the SQL
  with literals replaced by placeholders; a test asserts both.

`comandos.evaluar_preguntas <modelo>` sends each question through the real flow (§5.1) and
compares the result sets, with the evaluator's own uncapped read of both SQLs:
- a candidate is right when, for some assignment of the reference's columns to distinct
  candidate columns, the rows match as multisets; extra candidate columns are allowed;
- numbers compare after quantising to the question's `decimales` (default 2); dates compare
  as dates (a midnight timestamp is its date); text exactly;
- order is compared only where the question's `orden` field is *sí*. No top-N question may
  have a tie at its cut: that is checked on the copy when the questions are drafted, so the
  comparator needs no tie rule;
- `sql: null` is right only for an unanswerable question.

It prints `aciertos_primer_intento/total` and `aciertos_con_reintento/total` per slice, the
misses with both SQLs, and median and maximum latency. **The owner adjudicates misses that
are only a matter of format.**

- Candidates, measured, not chosen here: `qwen2.5-coder:7b`, `qwen2.5-coder:3b`, and the
  already-pulled `gemma4:latest` and `nimble:9b-q4_K_M`. For each, `ollama ps` at
  `num_ctx = 8192` gives the resident size and the `PROCESSOR` column (gemma4 at 9.6 GB is
  near macOS's GPU working-set limit on 16 GB; a CPU/GPU split must be seen, not assumed).
  *(2026-10-05: measured, `gemma4:latest` is 3.2 GB resident and 100% GPU; see the note at the top.
  2026-10-06: the 3.2 GB is VRAM only; the footprint is about 9.6 GB, and 9.58 GB on the CPU.)*
- These are Mac measurements for the local demo. A cloud instance runs on CPU (DW-13: at
  most 8 GiB free); measuring CPU latency is the first step of the AWS design (§8), and the
  model it picks may differ.
- **The questions and their reference answers are Claude's draft; the owner reviews them**
  before any model is scored, as the owner reviewed P4's guide.

**Three models measured (2026-10-06).** The owner asked for the qwen comparison. On the frozen prompt `3ef39f777eb8` (tuned on
gemma4; 4,558 tokens for qwen, 4,524 for gemma4), on the M1 Pro:

| model | dev 1st/retry | held-out 1st/retry | median/max s | load and warm-up s |
|---|---|---|---|---|
| gemma4 | 13/20 / 14/20 | 5/10 / 5/10 | 4.0/12.9 · 5.8/13.0 | 20.7–23.5 |
| qwen2.5-coder:7b | 9/20 / 11/20 | 3/10 / 4/10 | 4.9/13.4 · 5.0/24.2 | 26.6–28.2 |
| qwen2.5-coder:3b | 6/20 / 6/20 | 4/10 / 4/10 | 2.8/120.0 · 3.2/6.4 | 12.6–12.8 |

(Median/max are dev · held-out. The 3b's 120.0 s is one runaway, p11, which ran to the 120 s budget before A17's cap.) The numbers
favour gemma4 locally; the pick stays the owner's (§12). Latency on the CPU, the prefill cache, slot restore, the effect of dropping
`explicacion` and the memory per model are in [`2026-10-06-demo-latencia.md`](2026-10-06-demo-latencia.md); §5.4 holds the decisions
(DW-19, A17) and is not repeated.

**Done when:** each candidate has a printed score per slice, resident size, processor split
and latencies on the Mac, recorded in `PROGRESS.md`; the owner has picked one for the local
demo.

## 7. Phase 5 — packaging, local

- `despliegue/Dockerfile`: astral's `uv` image on Python 3.12 slim (it carries `uv`, which a
  bare `python:3.12-slim` does not), `uv sync --frozen --extra web` (`dev` is an extra, so
  leaving it out is what keeps it out), runs `python -m boe_agent.comandos.web --host 0.0.0.0`
  on port 8000 inside the container.
- `despliegue/docker-compose.demo.yml`, two services:
  - `db`: `pgvector/pgvector:pg16`, a `mem_limit`, port `127.0.0.1:5434:5432`. On an empty
    volume its `/docker-entrypoint-initdb.d` runs, in name order, `10-restaurar.sh`
    (`pg_restore` of the mounted dump; the entrypoint does not run a `.dump` by itself) and
    `20-roles.sh` (§3).
  - `web`: the image above, port `127.0.0.1:8000:8000`, given only the two demo DSNs and
    the model settings, never `POSTGRES_PASSWORD`. It points at the host's Ollama
    (`http://host.docker.internal:11434`): Docker on macOS has no access to the GPU, so a
    containerised model there would measure something the local demo never uses.
- No `ollama` service in this design: that belongs to the AWS design (DW-12).

**Done when:** `docker compose -f despliegue/docker-compose.demo.yml up` on the Mac, from an
empty volume and the dump file, serves every page and the chat at `http://localhost:8000`.

## 8. AWS — not in this design (DW-12)

A different session designs and runs it, against AWS's documentation of that day, and every
step that creates resources or spends money is the owner's. Known now, so that session starts
from it:

- Free plan (DW-13): free types include `t3/t4g.micro` (1 GiB), `t3/t4g.small` (2 GiB),
  `c7i-flex.large` (4 GiB) and `m7i-flex.large` (8 GiB, 2 vCPU), to be re-checked in the
  console. Under "RAM ≥ resident model + ~2 GB", only `m7i-flex.large` holds a coding model:
  a 3B fits, a 7B is borderline, `gemma4` and `nimble:9b` do not. *(2026-10-05: the resident
  size of `gemma4:latest` measured on the Mac is 3.2 GB at `num_ctx` 8192, Task 15; the sizing
  is the AWS session's to redo. 2026-10-06: the 3.2 GB is VRAM only; the real footprint is about 9.6 GB, so the line above stands.)* No GPU type is free, and a
  new account has a zero vCPU quota for G instances.
- CPU latency is unmeasured and probably the deciding number: estimated ~10–20 prompt
  tokens/s for 7B on two vCPUs, so a cold 5–7k-token prompt could take minutes, above the
  120 s budget. Its first step is to measure each candidate CPU-only (Docker's Ollama on the
  Mac, or `num_gpu: 0`), cold and warm. If a warm 7B exceeds ~60 s, the cheaper path is
  DW-7's switch to Bedrock or the Anthropic API, not a GPU instance. *(2026-10-06: measured on the M1 Pro, CPU-only, at 2 threads:
  cold first answer 213.2 s for the 7b, 143.1 s for gemma4 and 103.0 s for the 3b, against the 120 s budget; warm 11.5–15.1 s, 9.5–9.7 s and
  5.3–6.6 s. The warm 7B is nowhere near 60 s; the cold prefill is the problem, and slot restore (qwen only) or the warm-up before the first
  visitor answers it. The cloud figures are estimates; see `2026-10-06-demo-latencia.md`.)*
- Networking: the default VPC with an auto-assigned public IPv4 (billed hourly) and a
  security group with no inbound rules gives SSM, S3 and the pulls their outbound route; VPC
  interface endpoints cost more. T3/T4g default to *unlimited* credits; set *standard*.
- Code and data: a `git bundle` (or the built image as a tarball) and the dump in one
  private S3 bucket; a clone would need credentials on the instance. `ollama/ollama` does
  not pull a model on start; one command does, once, onto its volume.
- Access: `aws ssm start-session … AWS-StartPortForwardingSession` to port 8000; stop the
  instance between demos; teardown deletes the instance, volume, bucket and role.

## 9. Error handling, in one place

| Situation | What the visitor sees |
|---|---|
| a table or view missing on the copy | a 503 page naming it (`EsquemaIncompleto`) |
| the copy is down, refuses the connection or a page query hits its timeout | a 503 page "la base de la demo no responde", naming only the error's class. True for the pages, and for the chat when the copy is down before the question is asked |
| the copy answers with any other psycopg error, such as a permission, a column or a function that is missing while it is rebuilt | a 503 page "la base de la demo no puede contestar", naming only the error's class. *(Added 2026-12-27, PROGRESS.md §133.)* |
| the copy is lost while a question is being answered | the chat page answers 200, not 503, with "la base de la demo no responde" as the error of the answer; the attempt is not retried |
| a masked `/ficha` input | `MENSAJE_ENMASCARADO`, no query |
| a natural person's NIF on `/ficha` | *la demo no muestra fichas de personas físicas* |
| the model unreachable | *el modelo no responde en <url>*, no SQL run |
| the budget spent before the retry | the first attempt as it ended (its SQL and error), with *no quedó tiempo para reintentar: el presupuesto de 120 s se acabó* |
| the model's output is not the JSON asked for | the shared retry; then the raw output, labelled |
| `sql: null` | the explanation: the data cannot answer |
| the pre-check refuses the SQL | the SQL, and which rule refused it |
| Postgres refuses it (permission, syntax) | the shared retry; then SQL + error |
| the query exceeds 10 s | the shared retry; then *la consulta tardó más de 10 s*, the SQL |
| more than 200 rows | 200 rows and *más de 200 filas* |
| a question over 500 characters | *la pregunta es demasiado larga: como mucho 500 caracteres*; no model call and no query, since a longer question could push the schema out of the model's context (§5.4) |

Every outcome of `flujo.preguntar` is logged as one line to stdout: question, SQL, outcome,
rows (their number), latency, model, attempt. Two paths are not logged, because the flow never
runs: the over-long question and a demo started without a model. Nothing is written to the
database.
*(2026-10-20: the line moved to stderr as the event `chat.pregunta`, and the two paths that were
not logged now leave a `chat.rechazo`; see
[`2026-10-20-registro-design.md`](2026-10-20-registro-design.md).)*

## 10. Testing

The suite's conventions hold (`tests/` mirrors `src/`; `db` tests on testcontainers).

- `tests/web/`: every route through FastAPI's `TestClient` (it uses `httpx`) on a
  testcontainers base with the roles applied; each page's lines against its command's
  line-builder (§4.3); the NIF-link rule including personal NIFs and the `nif:` prefix; the
  masked and personal `/ficha` refusals; the 503 path.
- `tests/pregunta/`: the pre-check; the flow with a fake `Traductor` (§5.4's list); the ledger
  layers (one test per row of §5.1 step 7, including a target-list `buscar_*` call and
  `v_cobertura` filtered by `libro`); the server-side cap (a 10⁵-row query returns 200
  rows with `hay_mas`, and the execution goes through a named cursor, which is what keeps
  the transfer at 201 rows); the evaluator's comparison rules; few-shot ∩ evaluation = ∅ on text and
  on normalised SQL; the generated GRANT block equals the committed file.
- `tests/db/test_roles_demo.py`: the roles applied to a testcontainers base, then §3's
  *allowed* and *refused* lists, one test each; each refusal that depends on a line of the
  file carries its mutation (drop the line, watch it go green-to-red); every function
  `pg_depend` says the allowlisted views call is in the EXECUTE list (the list also holds
  the `buscar_*`, which the pages call and no view does).
- The extracted readers and line-builders: the existing command tests, unchanged.
- A `modelo` marker, deselected by default like `red`, for the one test that talks to a real
  local Ollama.

## 11. What this does not do

- No writes, no ingestion, no scheduler: the demo is a snapshot of 5433 on the dump day.
  Refreshing it is a new dump.
- No login, no rate limit, no HTTPS: it listens on `127.0.0.1` only (DW-4).
  **If the demo ever becomes a public URL, all three come back as a new design.**
  *(2026-10-09, unit G1: a quota per address and per day, one question at a time at the
  model, a cost gate on the plan and an unprivileged owner for `demo_chat` are built:
  [`2026-10-09-unidad-g1-guardrails-chat-design.md`](2026-10-09-unidad-g1-guardrails-chat-design.md).
  Login, HTTPS, captcha and `POST` are still not.)*
- No AWS (DW-12), no `ollama` container, no Bedrock or Anthropic client (DW-7).
- No chat memory across questions; each question stands alone.
- No charts in this version; pairs and tables first.
- No dossiers of natural persons (DW-11).

## 12. Open for the owner

1. ~~Review the ~30 demo questions, their reference answers and the slice split (§6) before
   any scoring.~~ Approved, 2026-10-05.
2. Adjudicate format-only misses and pick the model from the measured scores (§6). *(2026-10-05: open. No
   miss of the one model scored is format-only; only `gemma4:latest` has been scored, the pick is
   the owner's. 2026-10-06: all three are scored (§6); the numbers favour gemma4 locally; the pick is still the owner's.)* Decided 2026-10-07: gemma4 (DW-20).
3. Later, in its own session: the AWS design (§8). *(2026-10-06, two choices for it: the explanation, below; and the runtime,
   below.)*
4. ~~Whether render-time masking (DW-16) is enough, given its second limit in §4.2, or the
   chat role should read natural-person NIFs already masked in the database.~~ Decided 2026-10-07: mask in the database (DW-22).
5. Memory exhaustion through ordinary aggregates (final review, 2026-10-05; the known limit in
   §3): grants cannot close it, and about five `string_agg(repeat(...))` in one `SELECT` would
   pass the copy's `mem_limit: 2g` inside the 10 s timeout. Low likelihood locally (the owner
   types the questions, at temperature 0); AWS needs a decision (§8, DW-12).
6. **The explanation (2026-10-06).** Keep `explicacion` in the model's output, or drop it. Dropping it measured −26% to −45% of warm
   latency (gemma4 on the GPU, 3.02 s to 2.24 s) and no loss on the development slice (gemma4 12/20 and 15/20 against 13/20 and 14/20; qwen 3b
   8/20 and 8/20 against 6/20 and 6/20). It changes the prompt and the huella, voids the held-out comparison, and a `sql: null` answer would
   need a fixed sentence in place of the model's. Not adopted; the owner's (`2026-10-06-demo-latencia.md`, E5 and E12). Decided 2026-10-07, delegated to Claude: keep it (DW-21).
7. **The runtime for AWS (2026-10-06).** Ollama keeps a prefill only while the model stays loaded and offers no slot persistence;
   llama.cpp's `llama-server` does, for qwen (19 ms restore, first answer about 1 s instead of 29 s on a CPU) and not for Ollama's gemma4
   file. The choice, for the AWS session (DW-12, DW-7): a self-hosted `llama-server` with slot restore for a qwen model, behind a second
   `Traductor`; or Bedrock behind the same second `Traductor`; or Ollama with a warm-up before the first visitor, whose cold first answer
   on 2 vCPU is at or over the 120 s budget for every model measured. Whether to wait for Ollama's open PR 17953 is part of it.
