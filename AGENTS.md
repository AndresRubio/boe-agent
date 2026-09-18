# AGENTS.md

Read this, then the spec for what you are changing: `docs/superpowers/specs/` is
the source of truth (`ingestion/`, `storage/`, `postproceso/`, each with a
`README`, numbered topics and an `IMPLEMENTATION-ORDER.md`; decisions numbered in
each `00-decisions.md`).

`boe-agent` audits Spanish public spending from two ledgers that are **never
cross-summed**: **subvenciones** from BDNS/SNPSAP (`infosubvenciones.es`,
unauthenticated JSON REST) and **contratos** from BOE section 5A (XML per
announcement). Coverage is near-opposite — BOE is 99.5% state-level, BDNS covers
all three administrative tiers — so they keep separate tables and separate counts.
Phase 1 and ingestion units 2-5 are built; unit 6 (the 2025 backfill) is in
progress and **no year has been backfilled**. What exists, what the backfill
costs, the two exceptions to the storage rules:
[`estado-actual.md`](docs/superpowers/specs/estado-actual.md).

## Commands

```bash
uv sync --extra dev                                                              # Python 3.12, uv only -- never pip
uv run pytest                                                                    # offline suite; `red` deselected by default
uv run pytest -m red                                                             # live API -- hits a public government service
uv run python -m boe_agent.comandos.taxonomias                                   # load the 8 taxonomies
uv run python -m boe_agent.comandos.ingesta_de_un_dia 2026-09-03                 # ingest one day into L0
uv run python -m boe_agent.comandos.barrido 2026-09-01 2026-09-12                # sweep a day range
uv run python -m boe_agent.comandos.barrido --completitud 2025-01-01 2025-12-31  # which days were never attempted
uv run python -m boe_agent.comandos.proyeccion 2026-09-01 2026-09-12             # project L0 -> L1
uv run python -m boe_agent.comandos.proyeccion --reprocesar-cuarentena           # reprocess cuarentena from L0
uv run python -m boe_agent.comandos.entidades                                    # recompute the entity dimension
uv run python -m boe_agent.comandos.conciliacion 2025                            # totals vs `grandesbeneficiarios`
uv run python -m boe_agent.comandos.recogida_boe 2025-03-12                      # BOE: one day's 5A announcements into L0
uv run python -m boe_agent.comandos.recogida_boe --re-observar 2025-03-12        # …re-asking BOE for the ones already stored
uv run python -m boe_agent.comandos.barrido_boe 2025-01-01 2025-01-31          # BOE: a range of days, one ledger row each
uv run python -m boe_agent.comandos.barrido_boe --completitud 2025-01-01 2025-01-31  # which BOE days were never attempted
uv run python -m boe_agent.comandos.proyeccion_boe 2025-03-12                    # BOE: project one day L0 -> L1
uv run python -m boe_agent.comandos.proyeccion_boe 2025-01-01 2025-01-31         # …a range, under the three quarantine guards
```

Every one **applies pending migrations first, except `--completitud` and
`conciliacion`** — read-only means *the database*, and `conciliacion` still costs
BDNS ~15 requests ([`estado-actual.md`](docs/superpowers/specs/estado-actual.md)).
No linter or formatter. **`tests/` is a package and mirrors the packages above**
(`tests/db/test_entidades.py`, `tests/apoyo/` for what several files share,
`tests/bdd/` for the Gherkin gates). That, the dev database on port **5433**, the
silently defaulting `BOE_AGENT_DSN`, mutation testing, and the map from the test
paths frozen in the migrations' comments to where those files live now:
[`pruebas.md`](docs/superpowers/specs/pruebas.md).

## The thing that shapes everything

**BDNS has six known ways of not giving a clean answer; most arrive as HTTP 200.**

1. A WAF block arrives as a latin-1 HTML page titled *"Página Rechazada"* — 200.
2. An unrecognised query parameter is **silently dropped** and the full unfiltered table comes back — 200. `ZZZbogus=1` returns the same count as no filter.
3. Error bodies are latin-1 where success bodies are UTF-8.
4. `204 No Content` with an empty body — a success status, so `raise_for_status()` never fires. `red/cliente.py`'s `_get_json_una_vez` has a rung for it, keyed on the stripped body, raising `RespuestaInvalida` naming the status.
5. **An impossible date does not error.** `fechaDesde=fechaHasta=32/13/2025` returns 200 with 7 records all dated 2026-02-01 — month 13 and day 32 roll forward silently. This is why `bdns.contar_dia` takes a `date`, never a string assembled by hand.
6. **An expensive query answers 200 with valid JSON saying the database is down**: `ERR_MANTENIMIENTO_BBDD`, after 60.2 s, UTF-8, a `dict`. It passes every rung of `red/cliente.py` **except `exige_advertencia`, which is an optional parameter**, and costs ~180 s because `RespuestaInvalida` is retryable. `total_elements` and `recorrer_dia` pass it, so the project is covered; a caller using `get_json` at its default would eat it as data.

Full characterisation: [`02-api-bdns.md`](docs/superpowers/specs/ingestion/02-api-bdns.md)
and [`06-validation.md`](docs/superpowers/specs/ingestion/06-validation.md). Four rules
follow, and most of the code exists to enforce them:

- **Validate content shape before status code.** A body starting `<html` is a block whatever the status says. The ladder in `red/cliente.py` is numbered and ordered deliberately — do not reorder it.
- **Nothing is a filter until a differential test proves it.** A bogus value must return 0 and a valid one strictly fewer than unfiltered (`tests/fuentes/test_filtros_diferenciales.py`). Never add a query parameter without proving it filters.
- **A failed count is never folded into a sum.** An unanswered request aborts the aggregate, never counts as zero. Summing over `finalidad` once produced "62.99% uncoded" because the largest slice had timed out; the true figure is 0.000%.
- **A suspiciously empty result is an error state, not data.** An empty batch is refused, never applied — otherwise it tombstones an entire dimension and reports success.

## Architecture

Layered, and the layering is load-bearing. Full reasoning, the migration
contract, the append-only exceptions and why L0 is a redaction layer:
[`arquitectura.md`](docs/superpowers/specs/arquitectura.md).

**Every module lives in the package of its layer — there are no loose files
under `boe_agent/`**, and the package a file sits in is the first thing that
says what it may import.

```
dominio/         errores · canonico · mascara · nif -- one definition each, stdlib only
red/             http: Cliente, fetch + validate. Knows no source.
fuentes/         source-specific knowledge: URLs, endpoints, response shapes (bdns · boe)
parseo/          pure parsers: a record in, objects out, nothing opened
db/              conexion · migraciones · taxonomias · paginas_redactadas ·
                 documentos_integros · conteos · observaciones_boe ·
                 concesiones_versionadas · entidades · contratos
comandos/        the `python -m` entry points, one per unit. Nothing imports them.
migraciones/     NNNN_*.sql, applied in filename order, checksum-verified
```

**L0 is two sibling stores, one per source, and `concesiones_versionadas` is
L1** — the module names say what the layer *is* (a page store that is redacted
before it is written; a store of whole documents kept verbatim; a concesion
store that keeps every version) instead of what number it carries.
`paginas_redactadas` is BDNS's L0 and `documentos_integros` is BOE's; they are
**siblings, not one table with a `fuente` column**, because the grains are
irreconcilable — a page is a slice of a declared universe and carries
`page_size`/`total_elements`, a document is a whole thing with its own
identifier and carries neither. **The tables did not move with them**: they are
still `l0_paginas`, `l0_documentos` and
`concesion`/`cuarentena`, because a migration's checksum covers the whole file
and renaming a table means a new numbered migration, not an edit. L0/L1 stay
the vocabulary for the *layers* in the specs
([`07-layers.md`](docs/superpowers/specs/ingestion/07-layers.md)) and in every
column and symbol that already carried them (`RegistroL0`, `PersonaFisicaEnL1`,
`registro_l0`).

Entry points (`python -m`) sit above the stack and **nothing imports them**, one
per unit, **nine of them**: `comandos.taxonomias` (1),
`comandos.ingesta_de_un_dia` (2), `comandos.barrido` (3),
`comandos.proyeccion` (4), `comandos.entidades` (5), `comandos.conciliacion` (6),
`comandos.recogida_boe` (7), `comandos.proyeccion_boe` (8),
`comandos.barrido_boe` (9).
Three of them — 1, 2 and 5 — kept their `_main` inside a `db/` module until this
layout, which is what made those three the only storage modules importing
`conexion` and `migraciones`. **The list is checkable**, and worth checking
rather than trusting: `grep -rn 'if __name__ == "__main__"' src/` must return
exactly these nine and nothing under `db/`. The `== "__main__"` is not
decoration: the looser `grep -rn 'if __name__' src/` returns **ten**, because
`comandos/__init__.py` quotes the grep in its own docstring and the check
matches its own documentation. That was already true when this file said six and
the loose grep returned seven, and anyone who ran it then would have concluded
there was an undocumented entry point.

- `red/` must not learn about BDNS or BOE; `fuentes/` must not do HTTP handling, retries or status branching; **nothing under `dominio/` may acquire a dependency** — those are the leaves of the import graph, each the only definition of its concept so a copy cannot drift. One violation, parked: the `advertencia`/`totalElements` envelope vocabulary lives in `red/cliente.py`; resolve it when a second source arrives.
- **Editing an already-applied migration raises `MigracionAlterada`** — that is the runner working; add a new numbered file. The checksum covers the whole file, comments included, so a codebase-wide rename stops at `migraciones/`.
- **The store is append-only.** Versioned tables carry `content_hash`, `valid_from`, `valid_to`, `ingested_at`, `source_url`, `parser_version`; current state is `WHERE valid_to IS NULL`. A record that disappears gets a tombstone, **nothing is ever `DELETE`d**, and an unchanged record must issue *zero* SQL so its `ingested_at` cannot move.
- **BDNS's L0 is a redaction layer, not raw bytes; BOE's is the raw bytes.** They are the two halves of one rule — *mirror the source's own disclosure decision* — and they diverge because the sources do. `l0_paginas`: the individual filter runs before it, the hash is over *our* serialisation, and replaying a row's `source_url` returns more records than the row holds (600 against 291). `l0_documentos`: **no filter runs at the edge**, all BOE awardees are kept by the owner's decision ([`05-scope-rules.md`](docs/superpowers/specs/ingestion/05-scope-rules.md)), so `contenido` is exactly what the source sent, the hash is over *its* bytes, and replaying `source_url` returns exactly what is stored. `migraciones/0004_l0_paginas.sql` states the redaction claim unqualified and is applied, so it can never be edited; `0009`'s header is where the divergence is recorded inside `migraciones/`.

## Conventions

- **Domain names are Spanish and never translated** (`finalidad`, `importe`, `concesion`, `entidad`, `nif`, `es_ute`, `veces`…). English is for the lineage columns above, plus envelope and request fields that keep the source's own names (`page_size`, `total_elements`) — the same "store what the source said" rule applied to field names. Comments and docstrings match the file you are editing: Spanish in the Spanish-domain modules.
- **Organisations only — with two bounded, owner-accepted exceptions, and only one of them is measured.** A data-minimisation rule, not a filter to apply later. **The second exception is BOE, and it is the larger one**: no natural-person filter runs at the BOE edge at all, so sole traders who contract with the state are kept with their names in `l0_documentos`. It is **bounded by statute, not by a percentage** — publication of a contract awardee is a statutory transparency duty — and it is **not measured and cannot be**, because [`05-scope-rules.md`](docs/superpowers/specs/ingestion/05-scope-rules.md) shows the sole-trader/company distinction is unmakeable from a masked NIF (`Supeim, S.L.` is a limited company carrying `****6112*`; an autónomo looks identical). The BDNS exception, by contrast, is a measured residue of a filter that does run. Measured on this branch (12 days, 205,485 records received, 29,413 surviving organisations): **29 of those 29,413 organisations (0.099%)**, **29 of the 205,485 records received (0.014%)**, are foreign natural persons that BDNS publishes with full name and **without** the `*` mask, so the boundary filter passes them. The owner decided (`PLAN.md` §O1) to keep them with the name — the money must be traceable, and the source published it. Kept **in the database, never in git**; a committed fixture still substitutes fabricated records for every natural person. **The git rule covers both exceptions and is not narrowed by either** — decision D7-7 (2026-09-16) applies the same substitution to BOE fixtures, so no natural person reaches a versioned file from either source. **What else remains absolute:** never unmask, never re-identify, never store what the source chose to withhold. A masked `beneficiario` never reaches L1 and `PersonaFisicaEnL1` is a raw abort, never a quarantine row. Figures: [`05-scope-rules.md`](docs/superpowers/specs/ingestion/05-scope-rules.md), decision 9 in [`00-decisions.md`](docs/superpowers/specs/ingestion/00-decisions.md).
- **`ayuda_equivalente` is authoritative for money, not `importe`** — for GARANTÍA instruments `importe` overstates by up to 16.7×. Store what the source said: server artefacts verbatim, including the trailing space in `"ES - ESPAÑA "`.
- Runtime dependencies are `httpx` and `psycopg[binary]`; ask before adding one. YAGNI is enforced in review: no ORM, no CLI framework, no async, no caching layer, no config system.

## Facts worth not re-deriving

Measured figures, each with its date and — where one was withdrawn — what was
wrong with it: [`hechos-medidos.md`](docs/superpowers/specs/hechos-medidos.md).
**Never reuse a number from memory**; this repository exists to catch that.
Plans live in `docs/superpowers/plans/`, and they are records: **a rename does not
reach them**, so the paths a plan names are the ones that existed when it was
written. The phase-1 plan ends with a post-mortem of its own defects, most of them **seam defects** — each unit did what it was told
and the gap was between the instructions. When writing a plan, name the owner of
every shared value: a lineage column, a URL, an envelope.
