# AGENTS.md

Guidance for coding agents working in this repository.

## What this is

`boe-agent` audits Spanish public spending. It ingests two ledgers that are
never cross-summed:

- **Subvenciones** (grants) from BDNS/SNPSAP — `infosubvenciones.es`, unauthenticated JSON REST
- **Contratos** (contracts) from BOE section 5A — XML per announcement

They have near-opposite coverage: BOE contracts are 99.5% state-level, BDNS
covers all three administrative tiers. Keep them in separate tables and separate
counts.

**Current state:** phase 1 is built — HTTP client, migration runner, BDNS source
module, and the eight taxonomy dimension tables. Grant and contract records
themselves are not ingested yet.

## Commands

```bash
uv sync --extra dev                       # set up (Python 3.12, uv only — never pip)
uv run pytest                             # offline suite; `red` tests deselected by default
uv run pytest tests/test_bdns.py -v       # one file
uv run pytest tests/test_http.py::TestBloqueoWAF::test_html_con_200_no_es_dato   # one test
uv run pytest -m red                      # live API tests — hits a public government service
uv run python -m boe_agent.db.taxonomias  # apply migrations, then load the 8 taxonomies
```

There is no linter or formatter configured. Database tests start a real Postgres
via testcontainers (`postgres:16-alpine`, overridable with `BOE_AGENT_TEST_IMAGE`);
they skip cleanly if Docker is unavailable. `BOE_AGENT_DSN` selects the target
database and **defaults silently** to `postgresql://boe:boe@localhost:5432/boe` —
set it explicitly before running the loader, or you may write to the wrong place.

### Bringing up the dev database

```bash
docker compose up -d                                          # starts db on host port 5433
export BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe   # required: default DSN assumes 5432
```

`docker-compose.yml` publishes Postgres on `5433`, not `5432`, so the DSN
default above does not match it — export `BOE_AGENT_DSN` before running the
loader or anything else that talks to this database.

## The thing that shapes everything

**The BDNS API has three distinct failure modes that all return HTTP 200:**

1. A WAF block arrives as a latin-1 HTML page titled *"Página Rechazada"*.
2. An unrecognised query parameter is **silently dropped** and the full
   unfiltered table comes back. `ZZZbogus=1` returns the same count as no filter.
3. Error bodies are latin-1 where success bodies are UTF-8.

Two rules follow, and most of the code exists to enforce them:

- **Validate content shape before status code.** A body starting `<html` is a
  block, whatever the status says. The ladder in `src/boe_agent/http.py` is
  numbered and ordered deliberately — do not reorder it.
- **Nothing is a filter until a differential test proves it.** A bogus value must
  return 0 and a valid one strictly fewer than unfiltered. See
  `tests/test_filtros_diferenciales.py`. Never add a query parameter to a request
  without proving it filters.

Two sibling invariants, both learned from real incidents:

- **A failed count is never folded into a sum.** An unanswered request is an
  error that aborts the aggregate, never a zero. Summing over `finalidad` once
  produced "62.99% uncoded" because the largest slice had timed out; the true
  figure is 0.000%.
- **A suspiciously empty result is an error state, not data.** An empty batch is
  refused, never applied — otherwise it tombstones an entire dimension and
  reports success.

## Architecture

Layered, and the layering is load-bearing:

```
boe_agent/errores.py     ErrorIngesta — the one base every expected failure derives from
boe_agent/http.py        Cliente: fetch + validate. Knows no source.
boe_agent/fuentes/       BDNS-specific knowledge: URLs, endpoints, response shapes
boe_agent/db/            conexion · migraciones · taxonomias
migraciones/NNNN_*.sql   applied in filename order, checksum-verified
```

`http.py` must not learn about BDNS or BOE; `fuentes/` must not do HTTP handling,
retries, or status branching. (One known violation, deliberately parked: the
`advertencia`/`totalElements` envelope vocabulary lives in `http.py`. Resolve it
when a second source arrives, not piecemeal.)

**Migrations** are plain SQL applied in filename order. Each file's DDL and its
`migracion` bookkeeping row commit together or not at all, and `aplicar` requires
`conn.autocommit is False`. Editing an already-applied migration raises
`MigracionAlterada` — that is the runner working; add a new numbered file instead.

**The store is append-only.** BDNS says its data is *"sometidos a correcciones"*
and exposes no modification timestamp, so content hashing is the only way to
detect a correction. Every table carries `content_hash`, `valid_from`,
`valid_to`, `ingested_at`, `source_url`, `parser_version`. Current state is
`WHERE valid_to IS NULL`, enforced by a partial unique index. A record that
disappears gets a tombstone; **nothing is ever `DELETE`d**. An unchanged record
must issue *zero* SQL, so its `ingested_at` cannot move.

`source_url` must reproduce the fetch — record the URL actually requested,
query parameters included, never one reassembled afterwards.

## Conventions

- **Domain names are Spanish and never translated**: `finalidad`, `descripcion`,
  `importe`, `ayuda_equivalente`, `beneficiario`, `concesion`, `anuncio`, `lote`.
  Only the six lineage columns above are English. Comments and docstrings in the
  Spanish-domain modules are in Spanish; match the file you are editing.
- **No private individuals anywhere, including raw storage.** Only organisations.
  This is a data-minimisation rule, not a filter to apply later.
- **`ayuda_equivalente` is authoritative for money, not `importe`.** For
  GARANTÍA instruments `importe` overstates by up to 16.7×.
- Store what the source said. Server artefacts are preserved verbatim, including
  the trailing space in `"ES - ESPAÑA "`.
- Runtime dependencies are `httpx` and `psycopg[binary]`. Ask before adding one.
- YAGNI is enforced in review: no ORM, no CLI framework, no async, no caching
  layer, no config system.

## Facts worth not re-deriving

- `regiones` is **not** just the NUTS tree: 153 nodes, **30 top-level roots**,
  depth 3. `ES - ESPAÑA` is one root; the other 29 are country-level roots for
  cross-border grants.
- Taxonomy endpoints return a **bare JSON array**, not the paged envelope.
- 2025 grants: 19.7M records, of which `finalidad=15` (transport) is 63% —
  ~100% individuals at a median of €88.50, excluded by the individual rule.
- Publication lag runs 21–221 days with nothing inside 20, which is why sync uses
  a trailing re-sweep with a per-day count ledger, never a forward watermark.
- `pageSize=10000` is honoured and cuts the worst day from 2,148 pages to 215.

## Specs

`docs/superpowers/specs/` is the source of truth, organised as
`ingestion/`, `storage/`, `postproceso/`, each with a `README`, numbered topic
files, and an `IMPLEMENTATION-ORDER.md` giving the build sequence and the
done-when criteria. Read the relevant `00-decisions.md` before changing
behaviour — decisions are numbered and reasoned there.

Plans live in `docs/superpowers/plans/`. The phase-1 plan ends with a post-mortem
of its own defects; most were **seam defects**, where each unit did what it was
told and the gap was between the instructions. When writing a plan, name the
owner of every shared value — a lineage column, a URL, an envelope.
