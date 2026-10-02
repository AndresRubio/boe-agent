# The demo — a web dashboard, search and a text-to-SQL chat, local first, AWS last. Design, 2026-10-01

A read-only web app over the data already loaded: search, one recipient's dossier, the
metrics with their coverage, coverage itself, and a chat where a visitor asks in natural
language, **a model writes the SQL**, the app runs it and shows the SQL, the rows and the
ledger coverage. It runs on the owner's Mac first; only when it works there is it packaged
and moved to one AWS instance, which is the **last** phase.

**Zero live requests were spent on this document**, and none are needed to build it: the
demo serves a copy of what 5433 holds today. Everything measured below is read-only SQL on
5433 or code read by line, on 2026-10-01.

Chosen with the owner in a brainstorming session, 2026-09-28 to 2026-10-01:

| # | Decision | By |
|---|---|---|
| DW-1 | Dashboard + search **and** a chat panel, in one app; chat answers link back to the pages | owner |
| DW-2 | Data: what 5433 holds now (January and February 2025, both ledgers); no backfill first | owner |
| DW-3 | New runtime dependencies are allowed for this | owner |
| DW-4 | Audience: the owner alone, on a screen share; the app runs only while demoing | owner |
| DW-5 | Spanish interface; the chat answers in the language it is asked in | owner |
| DW-6 | The chat is **text-to-SQL**: the model translates the question into a query | owner |
| DW-7 | The model is **local, Ollama**, "by now": the model sits behind one interface so Bedrock or the Anthropic API can replace it by configuration | owner |
| DW-8 | AWS account type unknown: design for both free-tier kinds, instance size is one setting | owner |
| DW-9 | One instance, three containers, **no inbound port**, reached through SSM port forwarding; FastAPI + Jinja2 + HTMX | owner (approach 1 of 3) |
| DW-10 | Order: local works first; packaging next; AWS last | owner |

The rest of this document is the design those decisions leave open; every choice in it is
reversible by an edit. Nothing here writes a migration.

## 1. What exists, measured (read-only, 5433, 2026-10-01; re-measured 2026-10-02)

*(2026-10-02: re-measured after S9d–S9f landed on `main`. Only three figures moved:
`migracion` 29 → 31 rows (`0030`, `0031`), `v_cobertura` 145 → 146 rows (S9e's
`cuarentena con contrato vigente`), and the 15 views are the same 15. Sizes, row counts,
tables, functions and extensions are unchanged.)*

- **Size: 190 MB.** 91,236 current `concesion` rows, 1,648 current `contrato` rows,
  31 rows in `migracion` (`0001`–`0031`), 146 rows in `v_cobertura`. Largest tables:
  `concesion` 92 MB, `entidad_nombre` 35 MB, `entidad` 33 MB, `l0_documentos` 8.1 MB,
  `l0_paginas` 8.0 MB, `contrato` 1.3 MB.
- **15 views**: `v_adjudicacion`, `v_cobertura`, `v_concesion_rollup`,
  `v_metrica_composicion`, `v_metrica_concentracion_convocante`,
  `v_metrica_concentracion_organo`, `v_metrica_dependencia_beneficiario`,
  `v_metrica_fin_de_mes`, `v_metrica_pares_repetidos`, `v_metrica_procedimiento`,
  `v_metrica_ruta`, `v_metrica_solapamiento`, `v_retraso_publicacion`,
  `v_ruta_convocatoria`, `v_ventanas_barridas`.
- **26 base tables**, of which the domain ones are `concesion`, `cuarentena`, `contrato`,
  `contrato_cuarentena`, `entidad`, `entidad_nombre`, `convocante`, `convocante_grafia`,
  `organo`, `organo_grafia`, `ruta_convocatoria` and the eight taxonomies; the rest are
  L0, ledgers and machinery (`l0_paginas`, `l0_documentos`, `conteos_dia`,
  `observaciones_boe`, `cola_de_trabajo`, `migracion`) plus `chunk`.
- **Five search functions**: `buscar_entidades(text)`, `buscar_convocantes(text)`,
  `buscar_organos(text)`, `buscar_convocatorias(text)`, `buscar_adjudicatarios(text)`.
- **Extensions: `plpgsql` and `vector`.** `chunk` holds 73 rows and **no migration
  creates it** (`grep -rn chunk migraciones/` is empty): it and `vector` are leftovers of the
  abandoned project whose image `docker-compose.yml` inherited (its own comment says so).
- **The readers.** `db/lectura.leer` and `db/lectura.leer_varias` (one `REPEATABLE READ,
  READ ONLY` snapshot, rollback always) and `db/ficha.resolver` / `db/ficha.leer_ficha`
  return data. **`comandos/metricas._informar` and `comandos/cobertura.informar` print**:
  the metric report — its headers, the composition caveat, the award-route bracket with its
  measured error, the companions after every metric — exists only as `print` calls.
- **The default DSN is `localhost:5432`** (`db/conexion.py`) while the compose database is on
  `5433`; the mismatch is documented in `docker-compose.yml` and stays.
- **`v_ventanas_barridas` has three months**: `2025-01` 31/31, `2025-02` 28/28, and
  `2026-09` 3/30 — three BDNS windows (2026-09-03 to 05) fetched on 2026-09-12 by the
  first units' live runs. `v_cobertura` carries the same `2026-09` rows (`ventanas del mes
  barridas`, `descartes de L0`), so `/` and `/cobertura` show them as the commands do.
- **The owner's Mac**: Apple M1 Pro, 16 GB; Ollama installed, one model pulled
  (`gemma4:latest`, 9.6 GB on disk). Docker 29.7.2.

## 2. Architecture

```
src/boe_agent/
  web/              the app: FastAPI routes, Jinja2 templates, static HTMX — nothing imports it
    app.py          routes and the page assembly
    plantillas/     *.html (Spanish)
    estatico/       htmx.min.js (vendored, one file), one stylesheet
  pregunta/         text-to-SQL, no FastAPI in it
    esquema.py      the allowlist and the schema text the model reads
    traductor.py    Traductor (protocol) + Ollama implementation over httpx
    guarda.py       the cheap pre-check of the SQL text
    ejecucion.py    runs the SQL as the demo role; ledger detection via EXPLAIN
  comandos/web.py           20th entry point: `python -m boe_agent.comandos.web` (uvicorn)
  comandos/evaluar_preguntas.py  21st: scores a model on the demo questions
datos/preguntas_demo.csv    the evaluation questions with reference SQL
datos/ejemplos_prompt.csv   the few-shot examples, disjoint from the above
despliegue/                 rol_demo.sql, Dockerfile, docker-compose.demo.yml, AWS scripts
```

- `web/` sits at the same height as `comandos/`: it may import `db/`, `pregunta/` and the
  pure line-builders of `comandos/metricas` and `comandos/cobertura` (§4.3); nothing imports
  `web/`. `pregunta/` sits beside `db/` and imports only `db/` and `dominio/`.
- **Dependencies** go in a new extra, `[project.optional-dependencies] web = ["fastapi",
  "uvicorn", "jinja2"]`, installed with `uv sync --extra web`. The pipeline's runtime stays
  `httpx` + `psycopg`; the Ollama client uses `httpx`, which is already there. The chat uses
  `GET` (§5.1), so `python-multipart` is not needed.
- `AGENTS.md`'s entry-point list grows to 21; `comandos.web` and `comandos.evaluar_preguntas`
  are read-only towards the database and apply no migration. *(Nineteen today, at
  `d69827e`, 2026-10-02; re-counted at merge.)*
- Configuration is environment variables, as `BOE_AGENT_DSN` already is:
  `BOE_DEMO_DSN` (the app's connection, as the demo role), `BOE_DEMO_MODELO_URL`
  (default `http://localhost:11434`), `BOE_DEMO_MODELO` (the Ollama model name). No config
  file.

## 3. Phase 1 — a demo copy of the database, local

The app never reads 5433. It reads **a copy** in a second container, which is exactly what
the AWS instance will hold, so the local run rehearses the deployment.

1. `pg_dump -Fc --exclude-table=chunk` of 5433 — read-only on 5433. `chunk` is not the
   project's data; `vector` is still dumped as `CREATE EXTENSION`, so the copy uses the same
   `pgvector/pgvector:pg16` image and the restore cannot fail on it.
2. Restored into `boe-demo-db` (port **5434**, its own volume) by
   `despliegue/restaurar_demo.sh`.
3. `despliegue/rol_demo.sql` (idempotent, **not** under `migraciones/`: it is cluster
   configuration of a disposable copy, not schema) creates the role `boe_demo`:
   `LOGIN`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`; `REVOKE ALL` on schema `public`
   and on every table, view and function; `GRANT USAGE` on the schema; `GRANT SELECT` on
   **the allowlist only** (§5.2); `GRANT EXECUTE` on the five `buscar_*` functions and on
   `normalizar_busqueda`; `ALTER ROLE boe_demo SET default_transaction_read_only = on`,
   `statement_timeout = '10s'`, `work_mem = '16MB'`, `idle_in_transaction_session_timeout
   = '30s'`. The app connects as `boe_demo` for everything, pages included.

**Done when:** the copy holds 91,236 current `concesion` and 1,648 current `contrato`
(re-measured on the dump day, not copied from here); as `boe_demo`, an `INSERT`, an
`UPDATE`, a `CREATE TABLE`, a `SELECT` on `l0_paginas` and on `migracion`, and
`pg_read_file('/etc/passwd')` are each refused; `SELECT pg_sleep(11)` is cancelled.

## 4. Phase 2 — the pages, local

Server-rendered HTML, Spanish, one stylesheet, no JavaScript framework. Every page has its
own URL, and every figure keeps the CLI's form: **`numerador/denominador [poblacion]`, never a
bare rate**, and every metric is followed by its companions.

| URL | Shows | Reads |
|---|---|---|
| `/` | what is loaded: periods swept per ledger, row counts, links to everything | `v_ventanas_barridas`, `v_cobertura` |
| `/buscar?q=` | the five corpora, each hit linking to its page | the five `buscar_*` |
| `/ficha/{nif}` and `/ficha?q=` | one recipient: grants and contracts in two blocks, never summed, coverage at the end; candidates when the text is ambiguous | `db/ficha.resolver`, `db/ficha.leer_ficha` |
| `/metricas` | every `v_metrica_*` block, its caveat, its companions; the award-route bracket with its measured error | the same line-builders as `comandos.metricas` |
| `/cobertura` | every `v_cobertura` row | the same line-builder as `comandos.cobertura` |
| `/retrasos` | publication delay per award month | `v_retraso_publicacion` |
| `/preguntar?q=` | the chat (§5) | `pregunta/` |

### 4.1 One rule carried over

A page never shows a figure that the matching command would not print, and never omits a
caveat or companion the command prints. For `/metricas` and `/cobertura` this is enforced by
construction (§4.3); for `/ficha` and `/buscar` by tests that compare the page's figures
with the command's output on the same base.

### 4.2 NIF links

Any value in a column named `nif`, `nif_adjudicatario` or `clave_adjudicatario` that
`dominio/nif.py` accepts is rendered as a link to `/ficha/{nif}`, on every page and in the
chat results. A masked or invalid value is rendered as text. Nothing is unmasked.

### 4.3 Line-builders out of `print`

`comandos/metricas._informar` becomes `lineas_informe(filas, companeras, medidas) ->
list[str]` plus a three-line `_informar` that prints them; `comandos/cobertura.informar`
likewise gets `lineas(filas) -> list[str]`. **The commands' output stays byte-identical**,
and their existing tests pass unchanged — that is the test of the extraction. `/metricas`
and `/cobertura` render those lines (headings as headings, table rows as monospace rows).
Prettier tables are a later change, after the content is known to be the same.

**Done when:** each page renders against a testcontainers base built by the suite's existing
helpers, and on the demo copy; `/metricas` and `/cobertura` contain the commands' lines in
order; the `/ficha` figures match `comandos.ficha` for the same NIF; a missing table gives a
503 page naming it (`EsquemaIncompleto`), never a stack trace.

## 5. Phase 3 — the chat (text-to-SQL), local

### 5.1 The flow

1. `GET /preguntar?q=<question>`. HTMX swaps the answer in; the page shows *pensando…* while
   it waits. `GET` makes an answer re-runnable and linkable during the demo.
2. **The prompt**: the schema text (§5.2), the rules (§5.3), the few-shot examples from
   `datos/ejemplos_prompt.csv`, the question. The model must answer JSON
   `{"sql": "...", "explicacion": "..."}` — Ollama's structured output (`format` with a JSON
   schema), `temperature: 0`.
3. **`explicacion` describes the query, not the result.** It is written before any row
   exists, so the model never states a figure. The page labels it *lo que hace la consulta,
   según el modelo*. **Every number on screen comes from the database.**
4. **The pre-check** (`guarda.py`): exactly one statement (a trailing `;` is stripped, any
   other `;` refuses), starting with `SELECT` or `WITH`. It is a courtesy that gives a clear
   message; **the role is the guard** (§3), and the design does not depend on parsing SQL.
5. **Execution** as `boe_demo`, in a `READ ONLY` transaction, rolled back always,
   `fetchmany(201)`: up to 200 rows shown, and *más de 200 filas* when the 201st exists.
6. **One retry**: if Postgres rejects the SQL (syntax, unknown column, permission), the error
   text goes back to the model once, with the failed SQL. A second failure is shown as such,
   SQL and error included. At most two model calls per question.
7. **Which ledgers it read**: `EXPLAIN (FORMAT JSON)` of the final SQL, run before it, lists
   the base relations; `concesion`/`cuarentena`/`entidad*`/`convocante*`/`ruta_convocatoria`
   map to `concesiones`, `contrato*`/`organo*` to `contratos`. The answer ends with **that
   ledger's coverage rows** from `v_cobertura` (the same rows `metricas` prints as
   companions). If both ledgers are read, a banner says the two ledgers are never added
   together, whatever the query did.
8. **The answer shows**: the question, the explanation, **the SQL**, the rows (NIF links per
   §4.2), the coverage block, the latency, the model name.

### 5.2 What the model sees

`esquema.py` holds the allowlist — the 15 views, the domain base tables of §1 and the eight
taxonomies — and builds the schema text **from the catalogue** (`information_schema.columns`
on the copy, at startup), so a column added later appears without an edit. Each relation
carries one hand-written line in Spanish saying what one row is. The same list feeds
`rol_demo.sql`'s grants, and a test asserts the two are equal.

Not in the allowlist: L0 (`l0_paginas`, `l0_documentos`), `conteos_dia`,
`observaciones_boe`, `cola_de_trabajo`, `migracion`, and `chunk` (not copied).

### 5.3 The rules in the prompt

Taken from `AGENTS.md`, each one line: current rows are `valid_to IS NULL`; grant money is
`ayuda_equivalente`, never `importe`; grants and contracts are never added together; the
metric views already apply their own rules, prefer them; dates are `fecha_*` columns; limit
lists to what was asked.

### 5.4 The interface

```python
class Traductor(Protocol):
    nombre: str
    def traducir(self, mensajes: list[Mensaje]) -> Traduccion: ...
```

`TraductorOllama` posts to `{BOE_DEMO_MODELO_URL}/api/chat` with `httpx`, timeout 180 s.
A Bedrock or Anthropic implementation is a second class and a value of an environment
variable; nothing else changes. **Neither is built now** (DW-7).

**Done when:** with a fake `Traductor`, tests cover a correct answer, a refused statement, a
Postgres error followed by a good retry, two failures, a timeout, more than 200 rows, both
ledgers read, and an unreachable model (*el modelo no responde en <url>*); with Ollama on the
Mac, the owner asks five questions on screen and gets answers.

## 6. Phase 4 — choosing the model, measured on the Mac

`datos/preguntas_demo.csv` holds about **25 questions** a demo would ask, in Spanish and a few
in English: lookups (*¿cuánto recibió Cruz Roja en enero?*), rankings, a cross-ledger
question that must not be summed, a question about coverage, one the data cannot answer.
Each has **reference SQL** whose result is the right answer.

`comandos.evaluar_preguntas <modelo>` sends each question through the real flow (§5.1), runs
the reference SQL, and compares the two **result sets** — rows as multisets, numbers to the
cent, column names ignored, order compared only where the question asks for an order. It
prints `aciertos/total`, the misses with both SQLs, and median and maximum latency.

- **Few-shot examples and evaluation questions are disjoint**, and a test asserts it — the same
  rule P5 followed: what is scored must not have been shown to the scorer.
- Candidates, measured, not chosen here: `qwen2.5-coder:7b`, `qwen2.5-coder:3b`, and the
  already-pulled `gemma4:latest`. **The cloud instance needs RAM ≥ the model's resident size +
  ~2 GB** (Postgres and the app), so a 9.6 GB model rules out an 8 GB instance whatever it
  scores.
- **The questions and their reference answers are Claude's draft; the owner reviews them**
  before any model is scored, as the owner reviewed P4's guide.

**Done when:** each candidate has a printed score and latencies on the Mac, recorded in
`PROGRESS.md`; the owner has picked one.

## 7. Phase 5 — packaging, local

- `despliegue/Dockerfile`: `python:3.12-slim`, `uv sync --frozen --extra web --no-dev`,
  runs `python -m boe_agent.comandos.web` on `0.0.0.0:8000`.
- `despliegue/docker-compose.demo.yml`: `db` (`pgvector/pgvector:pg16`; first start restores
  the dump and runs `rol_demo.sql` from `/docker-entrypoint-initdb.d`), `web`, `ollama`
  (`ollama/ollama`, a volume for models, the chosen model pulled on first start).
- **On the Mac the `ollama` service is skipped** and `web` points at the host's Ollama
  (`http://host.docker.internal:11434`): Docker on macOS has no access to the GPU, so a
  containerised model there would measure something the demo will never use. On AWS, the
  container is the only Ollama.
- The dump is not committed (`.gitignore`); it travels separately (§8).

**Done when:** `docker compose -f despliegue/docker-compose.demo.yml up` on the Mac, from an
empty volume, serves every page and the chat at `http://localhost:8000`.

## 8. Phase 6 — AWS, last

Written as an outline here; **the step-by-step runbook is written when this phase starts**,
against AWS's documentation of that day (free-tier terms changed in 2025 and may change
again), and every step is the owner's to run — they create resources and spend money.

1. **Account safety**: MFA on root, an admin user through IAM Identity Center, a **budget
   with an alert** at a few euros, free-tier usage alerts on.
2. **Which free tier**: *Billing → Free Tier* says whether the account is on the credit-based
   free plan or the legacy 12-month tier; the EC2 console's *free tier eligible* filter gives
   today's instance list. The instance size is then the smallest with RAM ≥ the chosen
   model + ~2 GB (§6); if none is eligible, it is an hourly cost paid only while running.
3. **Region**: `eu-south-2` (Spain) or `eu-west-1`, whichever offers the chosen type.
4. **Network**: a security group with **no inbound rules**. No Elastic IP, no domain, no
   certificate.
5. **Instance role**: `AmazonSSMManagedInstanceCore`, plus read access to one private S3
   bucket holding the dump.
6. **Instance**: Ubuntu 24.04 or Amazon Linux 2023, gp3 disk of 30 GB, user data that installs
   Docker and the compose plugin.
7. **Data and code**: the dump uploaded to the private bucket; the repository cloned at a
   tag; `docker compose up -d`; the model pulled once onto the volume.
8. **Access from the Mac**: AWS CLI + the Session Manager plugin, then
   `aws ssm start-session --target <instance-id> --document-name
   AWS-StartPortForwardingSession --parameters portNumber=8000,localPortNumber=8000`, and
   `http://localhost:8000` in the browser that is screen-shared.
9. **Between demos**: stop the instance (only the disk is billed); start it before the next.
10. **Teardown**: terminate the instance, delete the volume, the bucket and the role.

**Done when:** the owner, from the Mac, opens the demo through the tunnel, asks the five
questions of §5, and stops the instance afterwards.

## 9. Error handling, in one place

| Situation | What the visitor sees |
|---|---|
| a table or view missing on the copy | a 503 page naming it (`EsquemaIncompleto`) |
| the model unreachable or too slow (180 s) | *el modelo no responde en <url>*, no SQL run |
| the model's output is not the JSON asked for | one retry; then the raw output, labelled |
| the pre-check refuses the SQL | the SQL, and which rule refused it |
| Postgres refuses it (permission, syntax) | one retry with the error; then SQL + error |
| the query exceeds 10 s | *la consulta tardó más de 10 s*, the SQL |
| more than 200 rows | 200 rows and *más de 200 filas* |

Every chat outcome is logged as one line to stdout: question, SQL, outcome, rows, latency,
model. Nothing is written to the database.

## 10. Testing

The suite's conventions hold (`tests/` mirrors `src/`; `db` tests on testcontainers).

- `tests/web/`: every route through FastAPI's `TestClient` (it uses `httpx`) on a
  testcontainers base; the figure-equality tests of §4.1; the 503 path.
- `tests/pregunta/`: the pre-check; the flow with a fake `Traductor` (§5.4's list); the
  ledger mapping from an `EXPLAIN` plan; allowlist equals grants; few-shot ∩ evaluation = ∅.
- `tests/db/test_rol_demo.py`: `rol_demo.sql` applied to a testcontainers base, then §3's
  refusals, one test each, each with its mutation (drop the line that makes it pass, watch
  it go green-to-red).
- The two extracted line-builders: the existing `metricas`/`cobertura` tests, unchanged.
- A `modelo` marker, deselected by default like `red`, for the one test that talks to a real
  local Ollama.

## 11. What this does not do

- No writes, no ingestion, no scheduler in the cloud: the demo is a snapshot of 5433 on the
  dump day. Refreshing it is a new dump.
- No login, no rate limit, no HTTPS: there is no inbound port (DW-4, DW-9). **If the demo
  ever becomes a public URL, all three come back as a new design.**
- No chat memory across questions; each question stands alone.
- No charts in this version; pairs and tables first.
- No Bedrock or Anthropic client yet (DW-7).

## 12. Open for the owner

1. Review the ~25 demo questions and their reference answers (§6) before scoring.
2. Pick the model from the measured scores (§6).
3. Agree that `chunk` (73 rows, created by no migration) stays out of the demo copy (§3).
4. When phase 6 starts: the account's free-tier kind and the region (§8).
