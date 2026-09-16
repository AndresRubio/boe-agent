# Plan — Construcción fase 1: cliente HTTP, base de datos y dimensiones de taxonomía

Implements ingestion unit **1** and storage unit **S1**, plus the two foundations they
need (an HTTP client that cannot be fooled by an HTTP-200 failure, and a migration
runner).

Specs: [ingestion/02-api-bdns](../specs/ingestion/02-api-bdns.md) ·
[ingestion/06-validation](../specs/ingestion/06-validation.md) ·
[storage/04-taxonomias](../specs/storage/04-taxonomias.md) ·
[storage/05-versionado](../specs/storage/05-versionado.md) ·
[ingestion/IMPLEMENTATION-ORDER](../specs/ingestion/IMPLEMENTATION-ORDER.md) ·
[storage/IMPLEMENTATION-ORDER](../specs/storage/IMPLEMENTATION-ORDER.md)

## Dependency order

```
Task 1 (http)  ─┐
                ├─> Task 3 (fuente BDNS) ─> Task 4 (esquema + carga)
Task 2 (db)    ─┘
```

Tasks 1 and 2 are independent and run in parallel worktrees. Tasks 3 and 4 are serial.

---

## Global Constraints

These bind every task. A violation is a review finding.

1. **TDD is mandatory.** Write the test, run it, paste the failing output into your
   report, then write the minimal code to pass. No production code exists before a
   test that failed for the right reason. Never weaken or delete an existing test to
   make it pass — if a test looks wrong, report it, do not edit it.
2. **Domain field names stay in Spanish and are never translated.** `finalidad`,
   `descripcion`, `importe`, `ayuda_equivalente`, `beneficiario`. Only the lineage /
   system columns are English: `content_hash`, `valid_from`, `valid_to`,
   `ingested_at`, `source_url`, `parser_version`.
3. **Validate content shape before status code.** A body whose first non-whitespace
   bytes are `<html` or `<!doctype html` is a WAF block, whatever the status says.
   This ordering is the whole point of the client; do not reorder it.
4. **A failed count is never folded into a sum.** An unanswered or invalid count is an
   explicit error state that aborts the aggregate. Never coerce it to 0, never
   `except: return 0`, never `.get(key, 0)` on a count.
5. **Nothing is a filter until a differential test proves it.** BDNS silently drops
   unknown parameters and returns the full unfiltered table with HTTP 200.
6. **No personal data.** Only taxonomy reference data is fetched in this plan, so this
   is not yet exercised — but do not add code paths that would store a private
   individual's name or NIF.
7. **No new runtime dependencies** beyond `httpx` and `psycopg[binary]` without asking
   the coordinator first. Dev dependencies already present: `pytest`,
   `pytest-asyncio`, `testcontainers[postgres]`.
8. **Python 3.12, `uv` only.** Run everything as `uv run pytest ...`. Never invoke
   `pip` or a bare `python`.
9. **Commit locally. Never push, never open a PR.** Small commits with Spanish or
   English messages, consistent within a task.
10. **YAGNI.** Build what the task specifies. No config systems, no plugin registries,
    no async variants, no retry policies beyond what a test demands.

---

## Task 1 — Cliente HTTP con validación de forma antes que estado

**Files:** create `src/boe_agent/http.py`. Tests live in the existing
`tests/test_http.py`.

`tests/test_http.py` already exists and already fails (the module it imports is
absent). It is the executable specification for this task. **Run it first and paste
the failing output into your report.** You may add tests; you may not weaken these.

### Contract

Exceptions, all subclasses of a base `ErrorFuente(Exception)`:

| Exception | Meaning |
|---|---|
| `BloqueoWAF` | body is an HTML page — the WAF rejected us, whatever the status |
| `AusenciaEsperada` | the resource legitimately does not exist (BOE Sunday 404) |
| `RespuestaInvalida` | reachable but the payload is not the shape we require |

Class `Cliente`:

```python
Cliente(
    *,
    transport: httpx.BaseTransport | None = None,
    reintentos: int = 3,
    espera_base: float = 0.5,
    timeout: float = 60.0,
)
```

- `reintentos` is the **total number of attempts**, not the number of extra attempts.
  `reintentos=1` means one attempt.
- `espera_base=0` disables sleeping (tests depend on this — a test suite must not sleep).
- `transport` is injected so tests use `httpx.MockTransport`. This is the only seam;
  do not add a mockable HTTP wrapper of your own.

Methods:

- `get_json(url, params=None, *, exige_advertencia=False) -> dict | list`
- `total_elements(url, params=None) -> int`

### Validation order inside `get_json` — this order is the requirement

1. Perform the request and read `response.content` as **raw bytes**.
2. Strip leading ASCII whitespace. If the result, lowercased, starts with `<html` or
   `<!doctype html` → raise `BloqueoWAF`. **This check precedes any status inspection.**
3. If `status_code == 404` → raise `AusenciaEsperada`.
4. If `status_code >= 400` → raise `RespuestaInvalida`.
5. Decode as UTF-8 and parse JSON. Either failing → raise `RespuestaInvalida`.
   (Success bodies are UTF-8; error and block pages are latin-1. Do not "helpfully"
   fall back to latin-1 for a success path — a latin-1 body on a success path is an
   error, and `RespuestaInvalida` is the right answer.)
6. If the parsed value is a `dict` and `exige_advertencia` is true and `advertencia`
   is absent → raise `RespuestaInvalida`. A bare `list` (taxonomy shape) skips this.

`total_elements(url, params)` calls `get_json(..., exige_advertencia=True)` and returns
`d["totalElements"]` as an `int`. A missing or non-integer `totalElements` raises
`RespuestaInvalida`. It never returns 0 as a stand-in for failure (Global Constraint 4).

### Retries

- Retried: `BloqueoWAF`, `RespuestaInvalida`, and `httpx.TransportError`
  (covers timeouts and connection errors).
- **Never retried: `AusenciaEsperada`.** A Sunday does not improve on the second ask.
  `tests/test_http.py::TestReintentos::test_ausencia_esperada_no_se_reintenta` asserts
  exactly one request was made.
- Backoff: `espera_base * (2 ** (attempt - 1))`, skipped entirely when `espera_base` is 0.
- After the last attempt, re-raise the last exception unchanged — the caller must be
  able to tell a WAF block from a bad payload.

### Also required

- A default `User-Agent` identifying the project and a contact, since this hits a public
  government API. Define it as a module constant.
- Add tests of your own for: a `500` being retried and then surfacing as
  `RespuestaInvalida`; an `httpx.TransportError` (e.g. `httpx.ConnectTimeout`) being
  retried; `espera_base=0` producing no sleep. Follow the existing file's style —
  Spanish test names and docstrings, grouped in classes.

### Done when

- `uv run pytest tests/test_http.py -v` is fully green with pristine output.
- Your report quotes the RED output from before you wrote `http.py`.

---

## Task 2 — Conexión a Postgres y ejecutor de migraciones

**Files:** create `src/boe_agent/db/conexion.py`, `src/boe_agent/db/migraciones.py`,
`migraciones/0001_migracion.sql`, `tests/conftest.py`, `tests/test_migraciones.py`.

No other task touches these paths. Do not modify `src/boe_agent/http.py` or
`tests/test_http.py` — another agent owns them concurrently.

### `conexion.py`

- `dsn() -> str` reads `BOE_AGENT_DSN`, defaulting to
  `postgresql://boe:boe@localhost:5432/boe`.
- `conectar(dsn: str | None = None) -> psycopg.Connection` — thin, no pooling, no
  singleton, no global. Callers own the lifetime.

### `migraciones.py`

- Migrations are plain `.sql` files in a `migraciones/` directory at the repo root,
  named `NNNN_nombre.sql`, applied in filename order.
- `aplicar(conn, directorio) -> list[str]` returns the versions applied by **this**
  call (empty on a second run).
- Bookkeeping table, created by `0001_migracion.sql`:

```sql
CREATE TABLE migracion (
  version      text PRIMARY KEY,
  checksum     text        NOT NULL,
  aplicada_en  timestamptz NOT NULL DEFAULT now()
);
```

  `version` is the filename stem (`0001_migracion`). `checksum` is the hex sha256 of
  the file's bytes.

- Each migration applies inside its own transaction together with the `migracion` row
  insert. A migration that raises leaves **no** partial schema and **no** row.
- Before applying anything, verify every already-applied migration's checksum against
  the file on disk. A mismatch raises `MigracionAlterada` and applies nothing — an
  edited migration that has already run is a corruption, not a no-op.
- A recorded version whose file is missing raises `MigracionAlterada` too.
- `0001_migracion.sql` must be self-bootstrapping: it creates the `migracion` table,
  and `aplicar` must cope with the table not existing yet on a virgin database.

### `conftest.py`

- A **session-scoped** fixture starting a Postgres container via
  `testcontainers.postgres.PostgresContainer`, yielding the DSN.
- A function-scoped fixture yielding a connection to a **freshly created, uniquely
  named database** per test, so tests cannot see each other's schema. Drop it after.
- Both live behind the `db` marker (already declared in `pyproject.toml`). Tests using
  them carry `@pytest.mark.db`.
- If Docker is unavailable, the fixture should `pytest.skip` with a clear message
  rather than erroring the whole run.

### Tests (write each before its code)

1. Applying to a virgin database creates `migracion` and records `0001_migracion`.
2. A second `aplicar` call returns `[]` and adds no rows.
3. Editing an applied migration file, then calling `aplicar`, raises `MigracionAlterada`
   and applies nothing further.
4. A migration whose SQL raises leaves neither its schema objects nor its `migracion`
   row (write a deliberately broken `.sql` into a `tmp_path` directory for this).
5. Files are applied in filename order, not directory order.

### Done when

- `uv run pytest tests/test_migraciones.py -v` is green against a real Postgres
  container, with the actual output in your report.
- Your report quotes the RED output for at least the first test.

---

## Task 3 — Fuente BDNS: endpoints de taxonomía y prueba diferencial de filtros

**Depends on Task 1.** `src/boe_agent/http.py` exists and is green — use it, do not
reimplement HTTP handling.

**Files:** create `src/boe_agent/fuentes/bdns.py`, `tests/test_bdns.py`,
`tests/test_filtros_diferenciales.py`, and fixtures under `tests/fixtures/`.

### `bdns.py`

```python
BASE = "https://www.infosubvenciones.es/bdnstrans/api/"

TAXONOMIAS = (
    "finalidades", "instrumentos", "actividades", "regiones",
    "beneficiarios", "objetivos", "reglamentos", "sectores",
)
```

- `url_taxonomia(nombre: str) -> str` → `{BASE}{nombre}`, with `vpd=GE` passed as a
  query parameter. An unknown `nombre` raises `ValueError` — the tuple above is the
  whole allowed set.
- `traer_taxonomia(cliente, nombre) -> list[dict]` — taxonomy endpoints return a **bare
  JSON array**, not the paged envelope. If the response is not a list, raise
  `RespuestaInvalida`. Do not pass `exige_advertencia`.
- `aplanar_regiones(arbol: list[dict]) -> list[dict]` — `regiones` is a nested tree
  whose children live under a `children` key. Flatten depth-first to
  `{"id", "descripcion", "id_padre", "nivel"}` where a root has `id_padre=None` and
  `nivel=0`. This is a **pure function** — test it with a hand-written nested fixture,
  no HTTP. A cycle or a repeated id must raise rather than loop forever.
- `contar_concesiones(cliente, **filtros) -> int` — calls
  `{BASE}concesiones/busqueda` with `page=0`, `pageSize=1` plus the filters, and
  returns `cliente.total_elements(...)`. Dates are `dd/mm/yyyy` strings; pass filters
  through verbatim, since inventing a parameter name is exactly the failure mode the
  differential test exists to catch.

### Fixtures

Capture the **real** responses once, so offline tests are faithful rather than
imagined. Write a small throwaway script that fetches
`finalidades`, `instrumentos` and `regiones` and saves the raw bytes to
`tests/fixtures/finalidades.json`, `tests/fixtures/instrumentos.json`,
`tests/fixtures/regiones.json`. Commit the fixtures; do not commit the script.

### `tests/test_bdns.py` — all offline, `httpx.MockTransport` over the fixtures

- `finalidades` parses to 21 entries and `instrumentos` to 6.
- A paged-envelope body returned from a taxonomy URL raises `RespuestaInvalida`
  (the endpoint changing shape must break loudly).
- `aplanar_regiones` on the real `regiones` fixture yields every node exactly once,
  every non-root `id_padre` refers to a node present in the output, and root nodes have
  `nivel=0`.
- `aplanar_regiones` on a hand-built two-level fixture yields the exact expected list.
- `url_taxonomia("inventada")` raises `ValueError`.

### `tests/test_filtros_diferenciales.py` — marked `@pytest.mark.red` (live API)

This is the mechanism that catches a filter silently ceasing to filter. For the 2025
window (`fechaDesde=01/01/2025`, `fechaHasta=31/12/2025`):

- baseline with no `finalidad` filter → record it
- `finalidad=999` → **exactly 0**
- `finalidad=12` → strictly greater than 0 **and** strictly less than the baseline

Use a client with a generous timeout and `reintentos=3`. If a count request fails, the
test **fails** — it never treats the failure as 0 (Global Constraint 4).

Known values for orientation only; assert the relationships, not these numbers, since
the source is dynamic: 2025 unfiltered ≈ 19,692,438 and `finalidad=12` ≈ 2,555,645.

### Done when

- `uv run pytest tests/test_bdns.py -v` green offline.
- `uv run pytest tests/test_filtros_diferenciales.py -v -m red` green against the live
  API, with the three observed counts quoted in your report.
- Your report quotes RED output from before `bdns.py` existed.

---

## Task 4 — Esquema y carga de las 8 dimensiones de taxonomía

**Depends on Tasks 2 and 3.**

**Files:** create `migraciones/0002_taxonomias.sql`, `src/boe_agent/db/taxonomias.py`,
`tests/test_taxonomias.py`.

### Schema — `0002_taxonomias.sql`

Eight tables, named exactly as the spec names them:
`finalidades`, `instrumentos`, `actividades`, `regiones`, `beneficiarios`,
`objetivos`, `reglamentos`, `sectores`.

Every one carries the same shape:

```sql
CREATE TABLE <nombre> (
  id             integer     NOT NULL,
  descripcion    text        NOT NULL,
  content_hash   text        NOT NULL,
  valid_from     timestamptz NOT NULL DEFAULT now(),
  valid_to       timestamptz,
  ingested_at    timestamptz NOT NULL DEFAULT now(),
  source_url     text        NOT NULL,
  parser_version text        NOT NULL
);
```

- `id` is **not** a primary key: the store is append-only, so one `id` may hold several
  versions. Enforce instead a partial unique index giving at most one current row per id:
  `CREATE UNIQUE INDEX ... ON <nombre> (id) WHERE valid_to IS NULL;`
- `regiones` additionally carries `id_padre integer` and `nivel integer NOT NULL`.
  **No foreign key** on `id_padre` — with multiple versions per id there is no single
  row to point at. Say so in a SQL comment so the omission reads as deliberate.

### `taxonomias.py`

- `PARSER_VERSION` module constant, e.g. `"taxonomias/1"`.
- `hash_contenido(registro: dict) -> str` — hex sha256 over a canonical JSON encoding
  (`sort_keys=True`, `ensure_ascii=False`, no incidental whitespace). The same record
  must hash identically across runs and processes.
- `cargar(conn, tabla, registros, source_url) -> dict` applying append-only versioning
  per [storage/05-versionado](../specs/storage/05-versionado.md):
  - id absent → insert a current row
  - id present with the **same** `content_hash` → leave completely untouched, including
    `ingested_at`
  - id present with a **different** `content_hash` → set the current row's `valid_to`
    to `now()` and insert a new current row
  - current id **absent** from the incoming batch → set its `valid_to` (tombstone).
    Never `DELETE`.
  - returns counts: `{"nuevos": n, "modificados": n, "sin_cambios": n, "tombstones": n}`
  - the whole batch applies in one transaction
- `cargar_todas(conn, cliente) -> dict[str, dict]` loops `bdns.TAXONOMIAS`, flattening
  `regiones` through `bdns.aplanar_regiones` first.
- A `python -m boe_agent.comandos.taxonomias` entry point that runs migrations then
  `cargar_todas`, printing one line per table. Keep it to a handful of lines — this is
  a script, not a CLI framework.

### Tests — `tests/test_taxonomias.py`, marked `db`, fed from `tests/fixtures/`

1. Loading the `finalidades` fixture into an empty database produces 21 current rows.
2. Loading the identical batch again reports `sin_cambios=21`, `nuevos=0`, and **no**
   row's `ingested_at` changed.
3. Changing one record's `descripcion` and reloading produces two rows for that id —
   one with `valid_to` set, one current — and the current one carries the new
   description. (This is the spec's "simulated in-place edit produces two versions".)
4. Dropping a record from the batch tombstones it: the row still exists, `valid_to` is
   set, and the current-row count falls by one.
5. The partial unique index rejects a second current row for the same id.
6. `regiones` loads from the real fixture with `id_padre` and `nivel` populated, and
   every non-null `id_padre` matches some loaded id.
7. `hash_contenido` is stable across key ordering — `{"a":1,"b":2}` and `{"b":2,"a":1}`
   hash equal.

### Done when

- `uv run pytest tests/test_taxonomias.py -v` green against a real container.
- `uv run pytest` green overall excluding `-m red`.
- A live run of `uv run python -m boe_agent.comandos.taxonomias` loads all 8 tables; quote
  the per-table row counts in your report. Spec expects `finalidades` 21,
  `instrumentos` 6, `actividades` 22, `beneficiarios` 5, `objetivos` 186,
  `reglamentos` 9, `sectores` 24, `regiones` a tree. Report any count that differs
  rather than adjusting the expectation silently.
- Running the loader a second time reports only `sin_cambios`.

---

## Post-mortem — plan defects found by the final review

Recorded because the plan was wrong in ways the implementations then inherited.
Six defects, all in this document rather than in the code written from it:

1. **BDNS envelope vocabulary was specified into the generic HTTP client.**
   `exige_advertencia` and `totalElements` are BDNS's envelope, but the plan put
   them in `http.py` while also casting that module as source-agnostic. The
   consequence is live: a `RespuestaInvalida` raised inside `Cliente` is retried,
   while the same exception raised in `bdns.py` is not, and a caller cannot tell
   which it received. **Parked deliberately** — this wants resolving when phase 2
   adds a second source, not as a late patch.
2. **`url_taxonomia`'s handling of `vpd=GE` was ambiguous, and its second
   consumer was never named.** Task 3 reasonably left the parameter to the
   caller; task 4 then used the same function's output as the `source_url`
   lineage column. Nobody owned the join, so every stored row recorded a URL
   that would not reproduce the fetch.
3. **`cargar_todas` was specified without a test** — the single function joining
   two independently built units was the one seam left uncovered.
4. **Fixtures were specified for three of the eight taxonomies**, leaving five
   tables' record shape resting on one live run.
5. **The live-API test was introduced without deciding marker deselection**, so
   a bare `pytest` fired at a public government API behind a WAF.
6. **Global Constraint 4 stopped at counts.** "A failed count is never folded
   into a sum" was never extended to a degenerate *batch*, which is the same
   failure family one layer down — and that omission is exactly the Critical
   finding the final review caught. Now generalised in
   [06-validation](../specs/ingestion/06-validation.md).

Two smaller factual errors: the plan described `regiones` as having "a root"
when it has 30, and specified a `User-Agent` containing a personal email
address, which would have been sent to a third-party government service on
every request.

**The pattern.** Five of the six are seam defects — each unit did what it was
told, and the gap was between the instructions. Parallel construction does not
create those gaps, it makes them visible late. Naming the owner of each shared
value (a lineage column, a URL, an envelope) is what the plan should have done.
