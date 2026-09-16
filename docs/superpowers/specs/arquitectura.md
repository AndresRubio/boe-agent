# The layering, and why it is load-bearing

Carved out of `AGENTS.md`; the substance is unchanged. `AGENTS.md` keeps the
diagram and the one-line rules — this file keeps the reasoning.

```
dominio/         errores · canonico · mascara · nif -- one definition each, stdlib only
red/             http: Cliente, fetch + validate. Knows no source.
fuentes/         BDNS-specific knowledge: URLs, endpoints, response shapes
parseo/          pure parsers: dicts in, objects out, nothing opened
db/              conexion · migraciones · taxonomias · paginas_redactadas ·
                 conteos · concesiones_versionadas · entidades
comandos/        the `python -m` entry points. Nothing imports them.
migraciones/     NNNN_*.sql, applied in filename order, checksum-verified
```

**Every module is in the package of its layer**; there are no loose files under
`boe_agent/`. `paginas_redactadas` is the L0 layer and `concesiones_versionadas`
is L1 — the names say what the layer is rather than what number it carries. The
tables did not move with them (`l0_paginas`, `concesion`, `cuarentena`): a
migration's checksum covers the whole file, so renaming a table is a new numbered
migration, not an edit. L0/L1 remain the vocabulary for the *layers*
([`ingestion/07-layers.md`](ingestion/07-layers.md)) and for every column and
symbol that already carried them.

Entry points (`python -m`) sit above the stack, one per unit of the ingestion
order, **six of them**: `comandos.taxonomias` (1),
`comandos.ingesta_de_un_dia` (2), `comandos.barrido` (3, plus `--completitud`),
`comandos.proyeccion` (4), `comandos.entidades` (5), `comandos.conciliacion` (6).
Three of those lived inside a `db/` module before this layout — which is how
`db/` came to import `conexion` and `migraciones` at all — and the first attempt
at collecting them moved two and left `ingesta_de_un_dia` behind while claiming
all of them were here. `grep -rn 'if __name__' src/` settles it in one line.

## The directions that must not be crossed

`red/` must not learn about BDNS or BOE. `fuentes/` must not do HTTP handling,
retries, or status branching.

Nothing under `dominio/` may acquire a dependency: those four modules are the
leaves of the import graph, each the **only** definition of its concept precisely
so that a copy cannot drift. The project has paid for that twice already — see
the docstring of `dominio/mascara.py` for the `CHECK` that widened without its
Python predicate following it.

`parseo/` is pure in the same sense: it receives dictionaries and returns
objects, and opens nothing. That is what made `dominio/canonico.py` necessary —
the canonical serialiser used to live in `db/paginas_redactadas.py`, so importing it dragged
`psycopg` into a pure parser.

One violation, deliberately parked: the `advertencia`/`totalElements` envelope
vocabulary lives in `red/cliente.py`. Resolve it when a second source arrives, not
piecemeal.

## Migrations

Plain SQL applied in filename order. Each file's DDL and its `migracion`
bookkeeping row commit together or not at all, and `aplicar` requires
`conn.autocommit is False`.

Editing an already-applied migration raises `MigracionAlterada` — that is the
runner working; add a new numbered file instead.

The checksum covers the **whole file, comments included**, which makes applying a
migration the least reversible thing this project does. A consequence worth
stating: a rename that sweeps the codebase stops at `migraciones/`. A stale
module path inside a SQL comment is cheaper than a frozen checksum that no longer
matches its file.

## The store is append-only

BDNS says its data is *"sometidos a correcciones"* and exposes no modification
timestamp, so content hashing is the only way to detect a correction.

Every **versioned** table carries `content_hash`, `valid_from`, `valid_to`,
`ingested_at`, `source_url`, `parser_version`. Current state is
`WHERE valid_to IS NULL`, enforced by a partial unique index.

There are **two** classes of exception, both deliberate:

- `l0_paginas` carries `content_hash`, `fetched_at`, `source_url`,
  `parser_version` only: an L0 row is never superseded by another, so there is no
  validity interval to close — a changed page appends an observation and
  "current" is the highest `fetched_at`.
- **`entidad` and `entidad_nombre` carry no lineage columns at all.** They are
  derived and recomputable, so their history is already held by `concesion`.
  Detail in [`estado-actual.md`](estado-actual.md).

A record that disappears gets a tombstone; **nothing is ever `DELETE`d**. An
unchanged record must issue *zero* SQL, so its `ingested_at` cannot move.

`source_url` must reproduce the fetch — record the URL actually requested, query
parameters included, never one reassembled afterwards.

## L0 is a redaction layer, not raw bytes

The individual filter runs *before* L0, so what is stored are the surviving
organisations re-serialised by us, and the content hash is over *our*
serialisation. Two consequences:

1. The canonical serialiser must stay deterministic.
2. `contenido` is `text` rather than `jsonb` — jsonb reorders keys and drops
   insignificant whitespace, so the bytes it returns would not be the bytes that
   were hashed.

Replaying a row's `source_url` therefore returns more records than the row holds
(600 against 291 for 2026-09-03); the divergence is declared, not a corruption.
See [`07-layers.md`](ingestion/07-layers.md).
