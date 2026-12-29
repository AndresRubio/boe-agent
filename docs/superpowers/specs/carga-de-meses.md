# Loading months

The procedure for loading a range of months from both sources into the dev database (5433),
or re-sweeping months already loaded, and carrying the result to the demo copy (5434). Run the
steps in order; each one ends on a check, and the next step starts only when that check holds.
The last step runs a review and the tests before the record is committed to `main`.
The runs so far are `PROGRESS.md` §76 (March–June 2025, 2026-10-25) and §78 (July–December, 2026-10-26);
their timings below are a guide for planning, not a measurement to quote.

## Who decides

Step 2 is `[live]` (it sends requests to BDNS and BOE) and steps 2 to 9 write 5433. Both run
only on the owner's explicit word for this range. A refusal from the session's permission
policy is a stop: ask the owner and wait for their word on that same command.

Since T2b the scheduled run (`es.boe-agent.tuberia`, 09:00 on the Mac, `despliegue/LEEME.md`) also
writes 5433, so a load by hand can meet it. Both take the run lock: while a command of this
runbook holds it, the 09:00 run exits 3 and posts a notice, and while the run holds it, the next
command here exits 3. The run waits for nobody and does not retry that day, so a load planned
across 09:00 is better done with the job booted out (`launchctl bootout gui/$UID/es.boe-agent.tuberia`)
and installed again afterwards. The run's own backups sit in `despliegue/datos/copias/` and its
rotation never touches the hand-named dump of step 1.

## Setup

```bash
export BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe   # required: commands stop with DsnAusente without it
DESDE=2025-07-01 HASTA=2025-12-31                               # the range, inclusive, ISO days
```

Every command below is `uv run python -m boe_agent.comandos.<name> ...`, written here as the
bare name. N is the number of days in the range.

## Steps

### 1. The database is up and backed up

```bash
docker start boe-agent-db-1        # if `docker ps` does not list it on 5433
docker exec boe-agent-db-1 pg_dump -U boe -d boe -Fc > despliegue/datos/boe-5433-antes-de-<what>.dump
```

`despliegue/datos/` is git-ignored. Done when the dump file exists and is not empty.

### 2. Fill L0 through the work queue `[live]`

```bash
cola estado bdns $DESDE $HASTA          # read-only: which days are queued, done, failed
cola estado boe  $DESDE $HASTA
cola encolar bdns $DESDE $HASTA         # queues the days not queued yet; $HASTA is yesterday or earlier in Madrid
cola encolar boe  $DESDE $HASTA
cola procesar bdns --maximo N  2> "$TMPDIR/cola-bdns.jsonl"
cola procesar boe  --maximo N  2> "$TMPDIR/cola-boe.jsonl"
```

Run the two `procesar` one after the other: every writing command takes the run lock, so a second
one started while the first runs exits 3 (since unit T1b, design T1 §2.8). §78's load would have
taken about 2 h 54 min plus 2 h 28 min in sequence. In §76,
122 days took about 15.5 min for BDNS and about 80 min for BOE, which the client paces at about
one request per second. In §78, 184 days took about 2 h 54 min for BDNS, most of it four large days
in November and December, and about 2 h 28 min for BOE. Each day writes one `cola.trabajo` event to stderr with its `estado` and
`intentos` (catalogue: `2026-10-20-registro-design.md`).

Done when `procesar` exits 0 and `cola estado` shows every day of the range `hecho` for both
sources, with 0 `fallido` and 0 `dead_letter`. Exit 1 means some day ended `fallido` or
`dead_letter`, a day went back to `pendiente`, the client stopped, or the loop ran out of
claimable days while the queue still held days `procesar` could not claim (a pass that ends on
`--maximo` does not look); the last lines name them (`nada reclamable: …`). A day goes back without an attempt when
the client stopped at a WAF block page (`cliente parado por bloqueo`), and the next run claims it
again; a hard stop such as `PersonaFisicaEnL0` gives its day back the same way and ends the
command with the exception. That day stays `pendiente`, so every later run claims it again and
stops again until a person fixes the cause. A `dead_letter` day waits for a
person too (`cola reabrir`). `encolar`, `reabrir` and `rebarrer` refuse a `$HASTA` that is today
or later in Madrid.

### 3. Project BDNS to L1

```bash
proyeccion $DESDE $HASTA
```

About 63 s for four months in §76. Rows that break an invariant go to `cuarentena`; read them
before moving on:

```sql
SELECT ventana, invariante, detalle, count(*) FROM cuarentena
WHERE resuelta_en IS NULL GROUP BY 1, 2, 3 ORDER BY 1;
```

Since unit B6 the line of each window also counts `desplazadas`: copies of a re-dated grant
that a newer L0 observation under another day already speaks for, which write nothing. A
`fallo` with `VentanaMenguada` or `LoteVacio` is a day that shrank and is not confirmed yet.
Under the pipeline the day projects by itself once a complete observation at least 12 h after
the walk finds the same smaller total: the next daily run for a day within 180 days, the weekly
deep re-sweep for an older one. By hand, rerun `proyeccion` for that day after the next probe.
The confirmation lets the tombstones through, all or none, only when they are no more than the
records the source dropped since L1 was last projected, so a shrink that comes with additions,
or a parser fault burying more, stays refused. A person who checked the source accepts it for
one day with `proyeccion --aceptar-merma AAAA-MM-DD TOTAL "motivo"`: `TOTAL` is the cut's total,
or 0 for a day the source now declares empty (refused unless the ledger shows the source answered 0). After accepting a 0, `cola reabrir bdns AAAA-MM-DD
AAAA-MM-DD` clears the day's dead letter (`2026-11-14-unidad-b6-dia-menguante-design.md` §2.2,
§2.3).

A `fallo` with `DiaAjenoIlegible` is a day holding a copy of a grant whose current version is
dated another day that L0 cannot read now (its cut does not reconcile, or it has no page). The
day waits and L1 is not touched. It clears by itself once that other day is re-swept to a cut
that reconciles; if that day is stuck itself, re-sweep it (`cola reabrir` or `cola rebarrer
bdns` for that day, `[live]`), then project both. The `proyeccion` line names the other days
(design §2.4).

Done when the summary shows 0 `fallos` and every quarantined row has a known cause. In §76 the
89 rows were all `valor_fuera_de_rango` on `beneficiario`, the asterisk case D6-9 in
`pendientes.md`. §78 added 488 of the same case and §81 129. A new cause goes into `pendientes.md` before step 4.

To see what a quarantined record says, read it back from its L0 page. `cuarentena.parcial` is
empty for this case, and `posicion` indexes the page BDNS served, not the redacted array L0
stores, so search the page for the field instead (here, the asterisk):

```sql
WITH paginas AS (
  SELECT DISTINCT p.id, p.contenido
  FROM cuarentena c
  JOIN l0_paginas p USING (fuente, endpoint, ventana, pagina, fetched_at)
  WHERE c.resuelta_en IS NULL AND c.ventana BETWEEN :'desde' AND :'hasta'
)
SELECT r->>'beneficiario', left(r->>'convocatoria', 80)
FROM paginas, jsonb_array_elements(contenido::jsonb) r
WHERE r->>'beneficiario' LIKE '%*%';
```

*(Added 2026-12-27, PROGRESS.md §133.)* The query fails if any page in the range holds something that `jsonb` refuses: an
escaped NUL, a bare `NaN` or half of a UTF-16 pair. In that case select `p.id` and `p.contenido` alone and read each page
with Python's `json.loads`, which accepts all three.

### 4. Recompute the BDNS dimensions

```bash
entidades
convocantes
rutas
```

Done when each exits 0, `entidades` prints its counts conserved (`n/n`), and `convocantes`
finds every current grant with a payer.

### 5. Project BOE to L1

```bash
proyeccion_boe $DESDE $HASTA
```

Done when the range ends `resumen COMPLETO` with no `ventanas_con_fallo`, and every quarantined
announcement in `contrato_cuarentena` has a known cause. How to read the exit:

- exit 0: complete and clean.
- exit 1 with `resumen COMPLETO` and the line saying the quarantines are below the quota
  (`por debajo de la cuota`): the range finished but is not clean. §76 ended this way, with 8
  `sin_adjudicatarios`.
- exit 1 naming `ventanas_con_fallo`: real failures; those days give no denominator.
- a `PARCIAL` label: a guard stopped the run before the end of the range.

Days with no announcements come back under `vacias_por_la_fuente` as `sin_edicion` (no edition,
a Sunday) or `sin_5a` (an edition with no section 5A). They are not failures.

### 6. Recompute the BOE buyers

```bash
organos
```

Done when it exits 0. A buyer whose department codes lead to different policy domains no longer
stops the recompute: `organos` writes that buyer with domain 0 (unmapped) and no department,
prints it under `con códigos de dominios distintos, escritos sin mapear` with its codes, and
exits 0. The line is for the owner to read, and a person decides whether a code needs a row in
the domain CSV. A buyer whose codes share a domain is still printed under `con varios
departamentos del mismo dominio`. `convocantes` (step 4) does the same for a payer with two
INVENTE codes: it writes the payer with none and prints it under `con dos códigos INVENTE,
escritos sin código`.

### 7. Check what was written (read-only)

```bash
barrido --completitud 2025-01-01 $HASTA        # from the first loaded day
barrido_boe --completitud 2025-01-01 $HASTA
cobertura
metricas
```

Done when all four exit 0 and both `--completitud` runs report 0 days never attempted. After
any writing command, read the table it writes (§38's lesson), for example current rows by month:

```sql
SELECT to_char(fecha_concesion, 'YYYY-MM') AS mes, count(*)
FROM concesion WHERE valid_to IS NULL GROUP BY 1 ORDER BY 1;

SELECT left(d.ventana, 7) AS mes, count(*)
FROM contrato c
JOIN (SELECT DISTINCT documento_id, ventana FROM l0_documentos) d USING (documento_id)
WHERE c.valid_to IS NULL GROUP BY 1 ORDER BY 1;
```

Run SQL read-only:
`docker exec boe-agent-db-1 psql -U boe -d boe -c "SET default_transaction_read_only = on" -c "..."`.
psql substitutes `:'desde'` and `:'hasta'` only in what it reads from stdin, never in `-c`, so the
queries that use them go in on stdin with the range as variables:
`docker exec -i boe-agent-db-1 psql -U boe -d boe -v desde=$DESDE -v hasta=$HASTA <<'SQL'`, with
`SET default_transaction_read_only = on;` as the script's first line.

### 8. Extend the curated `Q` list

Every untyped `Q` NIF with at least €1M of current `ayuda_equivalente` gets a row in
`src/boe_agent/datos/tipo_entidad_excepciones.csv`, typed by the legal nature its name states
(`2026-09-22-unidad-p1-tipo-entidad-design.md`, DP1-4 and DP1-6). A name that does not say what
kind of body it is stays out with a row in `src/boe_agent/datos/tipo_entidad_fuera.csv`, which holds
every earlier decision to leave one out: read it before typing a NIF. The list, with the name as the
CSV wants it and the first award month the row's `nota` cites, is `entidades.organismos_q_sin_clasificar`
(nif, observed name, first award month, current `ayuda_equivalente`; threshold `MINIMO_AYUDA_Q`),
which reads and writes nothing:

```bash
uv run python -c "from boe_agent.db.conexion import conectar; from boe_agent.db.entidades import organismos_q_sin_clasificar; c = conectar(); [print(*o, sep='\t') for o in organismos_q_sin_clasificar(c)]; c.close()"
```

Pin each new typed row in `EXCEPCIONES_PUBLICADAS` and each new left-out one in `FUERA_PUBLICADOS`,
both in `tests/dominio/test_tipo_entidad.py`, run that test (it fails when a NIF sits in both files),
then run `entidades` again. Done when every NIF the list returns is in `tipo_entidad_fuera.csv`.

### 9. Rebuild the demo copy on 5434

Follow `despliegue/LEEME.md` (*Hacer el volcado*, *Rehacerla desde cero*). First keep the old
dump under another name (`mv despliegue/datos/boe_demo.dump despliegue/datos/boe_demo-<months>.dump`),
then dump without privileges, `down -v`, `up -d db`, and wait for `healthy` (about 220 s in §81, `ANALYZE` included; 222 s in §127 with `VACUUM (ANALYZE)`; 287 s on a throwaway copy in §136, with the stored figures of `0048`; about 350 s on the real copy, §136, which is why the healthcheck has a 10 min `start_period` since §137). Done when 5434
answers the step 7 counts with the same figures as 5433 (`docker exec boe-demo-db-1 psql -U boe -d boe ...`).
The restore also recomputes the stored figures of `0048` and fails if one is left unfilled. To confirm, in the
same `psql`, `SELECT count(*) FILTER (WHERE ispopulated), count(*) FROM pg_matviews` gives 16|16.

### 10. Check the web

Start the demo with `preview_start {name: "demo-web"}` and check it as
`.claude/skills/verify/SKILL.md` (*Web demo*) says. Done when every page answers 200 with the new
months on the home page, and the chat answers one question about grants and one about contracts
with rows. In §76 the chat's coverage read passed its 10 s limit (CH-1, fixed); slow pages are
CH-2 in `pendientes.md`.

### 11. Record

Write a new `PROGRESS.md` section, and update `hechos-medidos.md` (the figures),
`estado-actual.md` (*Now*: months loaded, counts, quarantines) and `pendientes.md` (O-2 and any
new item). Take every number from this run's output or a fresh query; never reuse one from
memory. Done when the four files agree with each other and with the database.

The per-month figures the earlier sections give, read-only on 5433. Records declared per sweep
month, grants per award month with the ones lacking a NIF:

```sql
WITH ultimo AS (
  SELECT DISTINCT ON (ventana) ventana, total_elements FROM conteos_dia
  WHERE fuente = 'bdns' AND ventana BETWEEN :'desde' AND :'hasta' AND error IS NULL
  ORDER BY ventana, observado_en DESC
)
SELECT left(ventana, 7) AS mes, sum(total_elements) AS declarados FROM ultimo GROUP BY 1 ORDER BY 1;

SELECT to_char(fecha_concesion, 'YYYY-MM') AS mes, count(*), sum(ayuda_equivalente),
       count(*) FILTER (WHERE nif_beneficiario IS NULL) AS sin_nif,
       sum(ayuda_equivalente) FILTER (WHERE nif_beneficiario IS NULL) AS su_ayuda
FROM concesion WHERE valid_to IS NULL AND fecha_concesion BETWEEN :'desde' AND :'hasta'
GROUP BY 1 ORDER BY 1;
```

Contracts and announcements per publication month, then the money once per lot, which is the
denominator of `contratos/dinero sin clave` in each month's `cobertura`:

```sql
SELECT left(d.ventana, 7) AS mes, count(*) AS contratos, count(DISTINCT c.documento_id) AS anuncios
FROM contrato c
JOIN (SELECT DISTINCT documento_id, ventana FROM l0_documentos) d USING (documento_id)
WHERE c.valid_to IS NULL AND d.ventana BETWEEN :'desde' AND :'hasta' GROUP BY 1 ORDER BY 1;
```

```bash
for m in 2026-01 2026-02; do printf "$m "; cobertura $m $m 2>/dev/null | grep '^contratos/dinero sin clave:' | sed -E 's#.*/([0-9.]+) = .*#\1#'; done
```

The size: `SELECT pg_size_pretty(pg_database_size('boe'))`.

### 12. Finish

A load commits straight to `main` with no pull request, so before the push nothing else runs the
finish line `AGENTS.md` sets before a merge to `main` (*Commands*; the ladder is in
[`pruebas.md`](pruebas.md#which-tests-to-run-while-developing)). In order:

1. A fresh agent (in Claude Code, for example `router:reviewer`) reads the whole diff, the
   `PROGRESS.md` section and the state-page edits included, against `CODING_STANDARDS.md`. In a
   load's record the rule that catches most is *Factual claims*: an explanation of a figure that
   names no query or output proving it, and does not say it is unmeasured. The author fixes what
   it finds.
2. The tests, on the tree that will be committed, so after every fix:

   ```bash
   uv run python -m tests.apoyo.seleccion -- -n auto   # the test files the change can reach, db tests included
   uv run pytest -n auto                               # the full suite
   ```

3. The commit, on the owner's word.

`seleccion` also runs the `db` tests that the smoke layer of `scripts/check.sh` skips, in the files
the change reaches. Measured 2026-12-03: with a change to `src/boe_agent/datos/tipo_entidad_*.csv`
(step 8), `seleccion --lista` selects 119 files, among them `tests/db/test_entidades.py`,
`tests/bdd/test_tipo_entidad.py` and the three `tests/comandos/test_tuberia*.py`; over those five
files, `pytest --collect-only -q -m "not db and not red and not modelo and not imagen"` keeps 9
of their 193 tests.

Done when every finding of the review is fixed or answered, both test runs exit 0 after the last
fix with Docker up (the `db` tests skip without it), and the owner has said to commit.

## Re-sweeping months already loaded

Step 2 changes and the rest stays. `cola rebarrer bdns|boe $DESDE $HASTA` re-arms the `hecho`
days of the range and queues the missing ones; `cola procesar` then re-probes each day and
re-pages BDNS only where the day's count moved. To ask BOE again for announcements already
stored, `barrido_boe --re-observar $DESDE $HASTA` (outside the queue). Then steps 3 to 7, 8 to
11 if the figures moved, and 12 before any commit.

## Gotchas

- Commands that write apply pending migrations first, which freezes them on 5433. A range load
  needs none: before step 2, check that `migraciones/` holds no file above the last line of
  `CONGELADAS` in `tests/db/test_migraciones_congeladas.py`, and settle any such file with the owner.
- `docker compose up` from a worktree creates a new, empty database (verify skill, *Before you
  start*). Start the existing containers by name.
- `cola estado`, `--completitud`, `cobertura` and `metricas` apply nothing and are safe at any time.
