# The layering, and why it is load-bearing

Carved out of `AGENTS.md`; the substance is unchanged. `AGENTS.md` keeps the
diagram and the one-line rules, and this file keeps the reasoning.

```
dominio/         errores · canonico · mascara · nif -- one definition each, stdlib only
red/             http: Cliente, fetch + validate · sonda: a TCP connect that says whether a port listens. Knows no source.
fuentes/         source-specific knowledge: URLs, endpoints, response shapes (bdns · boe)
parseo/          pure parsers: a record in, objects out, nothing opened
db/              conexion · migraciones · cerrojo · escritura · corridas · taxonomias ·
                 paginas_redactadas · documentos_integros · conteos ·
                 observaciones_boe · concesiones_versionadas · entidades · convocantes · organos ·
                 contratos · rutas · ficha · cola · volcados · mermas · lectura ·
                 cifras_guardadas
comandos/        the `python -m` entry points. Nothing imports them.
migraciones/     NNNN_*.sql, applied in filename order, checksum-verified
```

**Every module is in the package of its layer**; there are no loose files under
`boe_agent/`. L0 is **two sibling modules, one per source**
(`paginas_redactadas` for BDNS, `documentos_integros` for BOE), and
`concesiones_versionadas` is L1; the names say what the layer is rather than
what number it carries. The two L0 stores are siblings rather than one table
with a `fuente` column because their grains are irreconcilable: a page is a
slice of a declared universe and carries `page_size`/`total_elements`, while a
document is a whole thing with its own identifier and carries neither. The
tables did not move with them (`l0_paginas`, `l0_documentos`, `concesion`,
`cuarentena`): a migration's checksum covers the whole file, so renaming a
table is a new numbered migration, not an edit. L0/L1 remain the vocabulary for the *layers*
([`ingestion/07-layers.md`](ingestion/07-layers.md)) and for every column and
symbol that already carried them.

Entry points (`python -m`) sit above the stack, one per unit of the ingestion
order, **twenty-three of them**: `comandos.taxonomias` (1),
`comandos.ingesta_de_un_dia` (2), `comandos.barrido` (3, plus `--completitud`),
`comandos.proyeccion` (4), `comandos.entidades` (5), `comandos.conciliacion` (6),
`comandos.recogida_boe` (7), `comandos.proyeccion_boe` (8),
`comandos.barrido_boe` (9, plus `--completitud` and `--re-observar`),
`comandos.convocantes` (10), `comandos.organos` (11),
`comandos.cobertura` (12, read-only, applies no migration),
`comandos.retrasos` (13, read-only, applies no migration),
`comandos.buscar` (14, read-only, applies no migration),
`comandos.metricas` (15, read-only, applies no migration),
`comandos.cola` (16, plus `estado`, which is read-only and applies no migration),
`comandos.ficha` (17, read-only, applies no migration),
`comandos.evaluar_ruta` (18, read-only, applies no migration, opens no connection),
`comandos.rutas` (19, writes `ruta_convocatoria`, applies migrations, makes no request),
`comandos.web` (20, read-only, applies no migration: the demo's FastAPI app; since T2c it
reloads the period block, the closed lists and the `organo` NIFs when the copy changes, through
`web/recarga.py`, and shows the last run on `/` and `/cobertura` through `web/frescura.py`),
`comandos.evaluar_preguntas` (21, read-only, applies no migration: scores a model
on the demo questions against a local Ollama),
`comandos.modelfile` (22, read-only, applies no migration: prints the Modelfile
that bakes the chat prompt, DW-19),
`comandos.tuberia` (23, `[live, writes]`, applies no migration: the scheduled run, with no
arguments, reading `BOE_AGENT_DSN`, `BOE_TUBERIA_IMAGEN`, `BOE_TUBERIA_DATOS` and
`BOE_TUBERIA_DSN_COPIA`. It backs up 5433 first, plans each source's window, fills L0 under a
request cap, projects what L0 moved, recomputes the dimensions, writes one `corrida` row and one
per source, publishes `boe_demo.dump` and rebuilds the copy on 5434 when its gate holds, and refuses
with exit 2 on a schema `migraciones.estado` does not expect). Five modules without a `__main__`
serve it, as `comandos.registro` serves the others: `comandos/proyeccion_de_corrida` (the
projection and the recomputes of a run), `comandos/avisos_de_corrida` (the warning keys and
`aviso.txt`), `comandos/fuentes_de_corrida` (one frozen record per source with what the run knows
of it), `comandos/lecturas_de_corrida` (the reads the run and its projection share: the database
clock, the days the previous row left unprojected, the windows L0 touched, a failure's reason
without its message) and
`comandos/copias_de_corrida` (the repair of the local copy, the backup of 5433 and the publication,
each returning a frozen value the run folds in). Below them, `db/volcados` runs `pg_dump` and
`pg_restore` as child processes, reads a dump whole before it takes its name, rotates the backups
and switches the copy on 5434 with two renames. It opens connections, to `postgres`, `<base>` and
`<base>_nueva`, which is why `db/__init__.py` no longer says no store does. `red/sonda` opens a
socket itself, in the one layer that may (`tests/apoyo/test_escaner_red.py`): it says whether anything accepts a TCP connection on a host and
port, and the run uses it to tell a stopped 5434 from a failing one.

`comandos.argumentos` has no `__main__` either: it reads the dates the sweeps, the projections and the queue
receive, and stops a wrong one before the command opens the database.

> *Until 2026-09-23 this paragraph read "**fifteen of them**" and the list stopped at
> `comandos.metricas` (15). Unit O1 added `comandos.cola` (16) the same day and never
> updated this file, so it was already a unit behind when F1 added `comandos.ficha` (17)
> and found it.*

> *2026-09-25, P5: this paragraph read "**seventeen of them**" and the list stopped at
> `comandos.ficha` (17). Unit P5 added `comandos.evaluar_ruta` (18) on 2026-09-25 and this
> file went unupdated again, caught by the unit's own final review.*

> *2026-10-28: this paragraph read "**nineteen of them**" and the list stopped at
> `comandos.rutas` (19), three units behind since the demo added `comandos.web` (20),
> `comandos.evaluar_preguntas` (21) and `comandos.modelfile` (22) on 2026-10-05 and
> 2026-10-06 (E7 of the 2026-10-15 review). Found by the retro of 2026-10-28, which also
> made this file the one place that lists them: `AGENTS.md` now states only the count and
> the grep, and `tests/apoyo/test_puntos_de_entrada.py` holds its claimed count to the
> real one.*

> *2026-09-25, P5b: this paragraph read "**eighteen of them**" until unit P5b added `comandos.rutas` (19).*

Three of those lived inside a `db/` module before this layout (which is how
`db/` came to import `conexion` and `migraciones` at all), and the first attempt
at collecting them moved two and left `ingesta_de_un_dia` behind while claiming
all of them were here. `grep -rn 'if __name__ == "__main__"' src/` settles it in
one line, **with the `== "__main__"`**, which is not decoration: the looser
`grep -rn 'if __name__' src/` returns one line more, because
`comandos/__init__.py` quotes the grep command in its own docstring and the
check matches its own documentation. A claim that does not survive being checked
spends the reader's trust before it fails.

## The directions that must not be crossed

`red/` must not learn about BDNS or BOE. `fuentes/` must not do HTTP handling,
retries, or status branching.

Nothing under `dominio/` may acquire a dependency: its modules (four when this
page was written, thirteen on 2026-10-28) are the leaves of the import graph,
each the **only** definition of its concept precisely
so that a copy cannot drift. The project has paid for that twice already (see
the docstring of `dominio/mascara.py` for the `CHECK` that widened without its
Python predicate following it).

`parseo/` is pure in the same sense: it receives **a record the fetch layer
already obtained** and returns objects, and opens nothing. The record is a
`dict` for BDNS (`parseo/concesiones.py`) and the announcement's **XML text**
for BOE (`parseo/anuncios.py`, 2026-09-17). The layer's rule is that it opens
nothing, not that everything arrives as a dictionary. That rule made `dominio/canonico.py`
necessary: the canonical serialiser used to live in `db/paginas_redactadas.py`, so importing
it dragged `psycopg` into a pure parser.

One violation, deliberately parked: the `advertencia`/`totalElements` envelope
vocabulary lives in `red/cliente.py`. Resolve it when a second source arrives, not
piecemeal.

## Migrations

Plain SQL applied in filename order. Each file's DDL and its `migracion`
bookkeeping row commit together or not at all, and `aplicar` requires
`conn.autocommit is False`.

Editing an already-applied migration raises `MigracionAlterada`. That is the
runner working; add a new numbered file instead.

The checksum covers the **whole file, comments included**, which makes applying a
migration the least reversible thing this project does. One consequence: a
rename that sweeps the codebase stops at `migraciones/`. A stale
module path inside a SQL comment is cheaper than a frozen checksum that no longer
matches its file.

## The store is append-only

BDNS says its data is *"sometidos a correcciones"* and exposes no modification
timestamp, so content hashing is the only way to detect a correction.

Every **versioned** table carries `content_hash`, `valid_from`, `valid_to`,
`ingested_at`, `source_url`, `parser_version`. Current state is
`WHERE valid_to IS NULL`, enforced by a partial unique index.

There are **two** classes of exception, both deliberate:

- `l0_paginas` and `l0_documentos` carry `content_hash`, `fetched_at`,
  `source_url`, `parser_version` only: an L0 row is never superseded by another,
  so there is no validity interval to close: a changed page or document appends
  an observation and "current" is the highest `fetched_at`.
- **`entidad` and `entidad_nombre` carry no lineage columns at all.** They are
  derived and recomputable, so their history is already held by `concesion`.
  Detail in [`estado-actual.md`](estado-actual.md).

A record that disappears gets a tombstone; **nothing is ever `DELETE`d**. An
unchanged record must issue *zero* SQL, so its `ingested_at` cannot move.

`source_url` must reproduce the fetch: record the URL actually requested, query
parameters included, never one reassembled afterwards.

## BDNS's L0 is a redaction layer; BOE's is the raw bytes

**This is one rule, not two**: *mirror the source's own disclosure decision*
([`05-scope-rules.md`](ingestion/05-scope-rules.md)). It produces opposite
storage because the sources behave oppositely. Which store a row is in says
which half applies; there is no `fuente` column to read.

**`l0_paginas` (BDNS) is redacted.** The individual filter runs *before* L0, so
what is stored are the surviving organisations re-serialised by us, and the
content hash is over *our* serialisation. Two consequences:

1. The canonical serialiser must stay deterministic.
2. `contenido` is `text` rather than `jsonb`: jsonb reorders keys and drops
   insignificant whitespace, so the bytes it returns would not be the bytes that
   were hashed.

Replaying a row's `source_url` therefore returns more records than the row holds
(600 against 291 for 2026-09-03); the divergence is declared, not a corruption.
See [`07-layers.md`](ingestion/07-layers.md).

**`l0_documentos` (BOE) is verbatim.** **No filter runs at the edge at all.** All
BOE awardees are kept (the owner's decision, because publication of a contract
awardee is a statutory transparency duty), so `contenido` is exactly the bytes
the source sent, the hash is over *those* bytes, and replaying `source_url`
returns exactly what is stored. The consequence: some BOE awardees are
natural persons (sole traders contracting with the state), and they are on disk
with their published names. Nothing changes about git: every committed fixture
still fabricates every natural person (D7-7). `contenido` is `text` and not
`xml` here for the same reason it is not `jsonb` there: Postgres's `xml` type
normalises, and what it returned would not be what was hashed.

**`migraciones/0004_l0_paginas.sql` states the redaction claim unqualified and
cannot be corrected.** It is applied and its checksum covers the whole file,
comments included. `0009_l0_documentos.sql`'s header is therefore the only place
inside `migraciones/` where the divergence is recorded, and it records it.
