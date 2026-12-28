# Stored figures for the demo's pages (O-28, 2026-12-27)

The demo's `/metricas` page recomputes every figure from the grants table on each load. On a quiet
Mac it takes 27 to 28 s. When the Mac is busy one of its statements passes the pages role's 30 s
limit and the page answers 503, as it did on the morning of 2026-12-27 at load average 57
([hechos-medidos](hechos-medidos.md), the `/metricas` section of 2026-12-27). `/cobertura` reads the
same coverage view and takes 19 to 22 s. The demo copy on 5434 never changes once it is built, so
there is nothing to recompute between loads: the figures can be computed once, when the copy is
restored, and the pages can read them.

The owner chose to precompute on 2026-12-27, in a question that described materialized views and
named AGENTS.md's "no caching layer" rule, and then left the choice between the two ways below to
Claude ("make the decision yourself").

## Goals

- `/metricas` without a period, and `/cobertura` without a period, read stored figures and answer in
  a few seconds on the demo copy. Measured on a restored copy of today's dump: the page's sixteen
  reads take about 1.8 s of database time against the stored views, against about 26 s live. The
  page still fetches every row of each view to print the top 20 and the true count (about 1.08
  million rows, today as before); that part's cost is unmeasured, and the build measures the page
  whole.
- The stored figures on 5434 and on AWS are always those of the data in the copy. A copy can never
  serve figures older than its own rows.
- Every figure, column and row stays exactly what the live views give today.

## Non-goals

- Pages read with a period (`?desde=&hasta=`). The period reaches the views through two
  transaction-local settings (`v_periodo`, `0033`), which a stored copy cannot follow. Those reads
  stay live; a month read was 10.1 s in §83, well under the limit.
- The chat. Its own SQL keeps reading the live views through `demo_chat`. Its coverage read
  (`ejecucion.cobertura_de`) also stays live: it runs on the chat role, which sees only the chat's
  relation list, and adding a relation to that list changes the prompt's fingerprint (`HUELLA`),
  which is the owner's call (C8). That read already degrades without failing: past its 30 s
  (`LIMITE_COBERTURA`) the answer keeps its rows and shows `MENSAJE_COBERTURA_LENTA`.
- `/retrasos` (23 s) and `/ficha` (39 s), which read other views.
- The `metricas` and `cobertura` commands on 5433. They keep reading the live views.

## Anti-goals

- A stored figure that differs from the live view for the same data. That would be a wrong number
  on a public page, which is worse than a slow one.
- A new step in the load procedure that someone can forget, after which the demo serves old figures
  without anyone noticing.

## Approaches

**A. Materialized views, recomputed by every restore. Chosen.** A migration adds one materialized
view per relation the no-period pages read, `CREATE MATERIALIZED VIEW mv_<x> AS SELECT * FROM v_<x>`,
filled when the migration is applied. `pg_dump` does not copy a materialized view's rows: it writes a
`MATERIALIZED VIEW DATA` entry, and `pg_restore` runs `REFRESH MATERIALIZED VIEW` there, over the
restored rows. Checked on 2026-12-27 on a scratch `postgres:16`: a view filled over 2 rows, with 3
more inserted afterwards, still said 2 at the source and said 5 in the restored copy. Every way a
demo copy is built is a full `pg_restore` of a dump (`despliegue/initdb/10-restaurar.sh`,
`despliegue/aws/arranque.sh.plantilla`, `db/volcados.restaurar_al_lado` for the pipeline), so every
copy computes its own figures. Nothing new to run after a load. On 5433 the stored rows go stale
after each load and nobody reads them there; they never travel, since the dump carries only the
instruction to recompute.

**B. Ordinary tables filled by a new `[writes]` command**, run by the load procedure and the
pipeline after each load and before the dump, with the time it ran. The page could print "figures
as of …". Rejected: more code, and it is exactly the step the second anti-goal forbids. A skipped
run leaves the demo on old figures.

**C. Cheaper live views** (indexes, or one pass over `concesion` in place of six). Rejected: the cost
still grows with the table, and it rewrites the bodies of frozen views for a gain nobody measured.

## The design

### Migration `0048_cifras_guardadas.sql`

(Designed as `0047`. It became `0048` on 2026-12-28, when PROGRESS §134 merged its own `0047` into `main`.)

One materialized view per relation that the no-period `/metricas` and `/cobertura` read:

- `mv_cobertura` over `v_cobertura`, all its rows, with and without `ventana`. It serves the
  companions, the period block (`CONSULTA_PERIODO`) and `/cobertura`.
- `mv_cobertura_paginas` over `v_cobertura_paginas`.
- `mv_metrica_<x>` over each of the fourteen `v_metrica_<x>` views in `metricas.VISTAS`.

Each is `CREATE MATERIALIZED VIEW mv_<x> AS SELECT * FROM v_<x>` with data, so it is filled when the
migration runs. The six slow reads (the coverage read and five grants metrics) take about 23 of
the page's 27 s, and the design stores every relation the page reads anyway: one rule is easier
to keep than a list of the slow ones, which changes as the data grows, and the whole page then
reads stored rows. No index. Two of them are large: on today's demo dump
`mv_metrica_pares_repetidos` holds 659,030 rows and `mv_metrica_dependencia_beneficiario` 399,925;
the other fourteen hold 2 to 11,583. Reading the two with the page's `ORDER BY` took 1.03 s and
0.70 s, mostly the sort of every row; an index in that order would trade the sort for an index scan
of every row, for a gain nobody measured.

The refresh at restore runs as the restoring role, with no session settings, so `v_periodo` is
empty and the stored rows are those of everything loaded, the same as the no-period live read.

### Readers

- `metricas.leer_metricas(conn, periodo, *, guardadas=False)`. With `guardadas` and no period, it
  reads `mv_<x>` in place of `v_<x>` for every view, the two companion reads and the period read.
  With a period it reads the live views whatever `guardadas` says. `TABLAS_EXIGIDAS` names the
  relations actually read, so a copy without `0048` gets the existing schema refusal and its 503,
  naming `0048` through `migraciones.MIGRACION_DE_RELACION`.
- `cobertura.leer_cobertura(conn, periodo, *, guardadas=False)`, the same rule.
- The web passes `guardadas=True` from `/metricas` and `/cobertura`. The two commands keep the
  default, so 5433 always reads live.
- A materialized view that was never filled makes Postgres raise
  `ObjectNotInPrerequisiteState`, a subclass of `OperationalError`, so the web shows its "la base de
  la demo no responde" 503 (`base_sin_respuesta`) and logs the route and the class. That page
  misnames the cause, and the readers do not check for it: the three restore paths refuse a copy
  with an unfilled view (below), so only a copy built some other way can reach it. Claude's call,
  to keep the readers to one query per relation. Nothing falls back to the live view: a fallback
  would hide a broken restore behind a slow page.

### Building and checking a copy

- The pages role gets `SELECT` on the sixteen `mv_` relations through the generated block of
  `despliegue/roles_demo.sql`. `esquema.RELACIONES_PAGINAS` gives plain grants, and a plain grant
  on a relation that does not exist stops the file, so the sixteen go in a list of their own in
  `esquema.py` whose grants are wrapped in the `to_regclass` check that `COLUMNAS_PAGINAS` already
  uses (`bloque_de_permisos`). `roles_demo.sql` then still runs on a copy without `0048`. Two tests
  pin the pages role's relations and change with it: `tests/web/test_app.py` (the list equals the
  union of the readers' `TABLAS_EXIGIDAS`) and `tests/db/test_roles_demo.py` (every relation the
  role can read is listed).
- `pg_restore --exit-on-error` already stops a restore whose refresh fails, and the copy never
  reports healthy. A copy restored from a dump whose views were never filled restores them empty
  without an error, so the three restore paths check `pg_matviews.ispopulated` for every `mv_`
  relation and fail if one is false: `10-restaurar.sh` and the AWS boot script with one `psql`
  line, `volcados.comprobar_copia` in Python before the switch.
- A catalog test pins that each `mv_<x>` has the columns of `v_<x>`, in order, with their types.
  A later migration that changes a `v_` view's columns must recreate its `mv_` view in the same
  migration, or this test fails. It reads `pg_attribute`: `information_schema.columns` and
  `information_schema.views` do not list materialized views, so `esquema.CONSULTA_COLUMNAS` and the
  enumeration in `tests/db/test_metricas_esquema.py` cannot be reused for it.

### Rules for later migrations

A materialized view depends on its view, so dropping a `v_` view now needs its `mv_` view dropped
first. `CREATE OR REPLACE VIEW` that only adds columns still works, and the catalog test above
catches the copy left behind. The live definition rule of `pruebas.md` applies to the `mv_` views
as to any relation.

### AGENTS.md

AGENTS.md lists "no caching layer" among the things YAGNI review refuses. This unit adds a dated
exception in the file's own form: the `mv_` materialized views are derived storage inside the
database, recomputed by every restore, which the owner chose on 2026-12-27 (O-28).

## Cost, and what is measured

Measured on 2026-12-27/28 at load average about 6, on a throwaway `pgvector/pgvector:pg16` container
capped at 2 GiB like the demo's, from today's `boe_demo.dump` (416,696,005 bytes):

- The restore took 2 min 32 s. Right after it, before any `ANALYZE`, creating the sixteen views took
  72 s in all (`v_cobertura` 24.0 s, `v_metrica_composicion` 12.1 s, the four other slow grants
  views 5.9 to 8.1 s, `v_metrica_fin_de_mes` 4.2 s, `v_metrica_ruta` 1.8 s, the rest under a second).
  That is the state in which `pg_restore` refreshes them, since all three restore paths run
  `VACUUM (ANALYZE)` after it.
- After `VACUUM (ANALYZE)` (7 s there), refreshing all sixteen took 28 s.
- Each of the sixteen gave the same rows as its live view, `EXCEPT ALL` both ways: 0 and 0.

The refresh stays inside `pg_restore`, in the unanalysed state: about 44 s more per rebuild on the
Mac buys no change to the three restore paths beyond their `ispopulated` check. Leaving the
`MATERIALIZED VIEW DATA` entries out of `pg_restore` (`-L`) and refreshing after the vacuum would
need the same new step in all three paths. Claude's call. On the AWS `db.t4g.micro` (1 GiB, burst
disk) the refresh is unmeasured; the build measures the restore on the throttled stand-in of
[`copia-lenta.md`](../../../.claude/skills/verify/copia-lenta.md), and if it is far slower, moving
the refresh after the vacuum is the fallback.

Applying `0048` on 5433 computes the views once there, unmeasured, of the order of the 28 s above.
Disk: about 1.08 million rows in all, unmeasured.

## What the build must prove

- On a clone of 5433 with `0048`: every `mv_<x>` gives the same rows as `v_<x>` (an `EXCEPT` both
  ways, per relation), and `metricas` printed from the stored relations is byte for byte the live
  `metricas`.
- A restore of a dump taken after more rows went in gives figures of the new rows (the scratch check
  above, repeated on the real dump with the demo compose).
- `/metricas` and `/cobertura` without a period answer 200 on the rebuilt demo copy, with timings;
  with a period, unchanged.
- The web, a copy without `0048`: the existing 503 naming `0048`.
- Tests that load rows and then read `/metricas` or `/cobertura` refresh the `mv_` views first, through
  one helper in `tests/apoyo/`, or they would read the rows of when the migration ran.

## Left to the builder

- The helper's name and the `guardadas` parameter's exact shape.
- Where the `ispopulated` check sits in `volcados.comprobar_copia` and the two scripts.
- Which spec pages change: `postproceso/04-metricas.md` ("Reading in one transaction"), `comandos.md`,
  `carga-de-meses.md` step 10, `despliegue/LEEME.md`, `pruebas.md` for the refresh helper.

## Owner actions this unit creates

Applying `0048` on 5433 freezes it there, so it waits for the owner. The steps, in this order, as
O-20 did for `0045` and `0046`:

1. A full backup of 5433 (`pg_dump -Fc`).
2. `migraciones.aplicar` from the merge commit, with the scheduled job not running.
3. Rebuild and retag the pipeline image `boe-tuberia:fijada` from that same commit (the two commands
   of `despliegue/LEEME.md`, *Construir la imagen*). `comandos/tuberia.py` refuses a schema that
   differs from its image's migrations in either direction, so without this step a scheduled run
   would refuse every night, and its copy check would not have the new `ispopulated` test. Today the
   launchd job `es.boe-agent.tuberia` is not installed on this Mac, so nothing runs in between.
4. Rebuild the demo copy (`carga-de-meses.md` steps 9 and 10), which computes the stored figures on
   5434.
5. Rebuild the web container. Before step 4, the web of this unit pointed at today's 5434 answers
   503 on `/metricas` and `/cobertura` naming `0048`.
6. `0048`'s line in `CONGELADAS`.
