# The scheduled pipeline (units T1–T3): design, 2026-11-11

The daily refresh of both ledgers becomes one command that runs the whole runbook of
[`carga-de-meses.md`](carga-de-meses.md) on its own. It runs on the owner's Mac against 5433 and
on the AWS demo against RDS, on a schedule, at boot, or by hand, and no step waits for a person.
The owner settled every choice below in one session on 2026-11-11, and three units build it: T1
hardens what exists (built as T1a and then T1b), T2 builds the pipeline on
the Mac, T3 runs it in AWS. Shrinking days (B6) and RV-3's false versions come after T3, in a
unit of their own.

Zero live requests were spent on this document. The figures come from read-only SQL on 5433
(2026-11-11), from code read by line at `fc6740a`, and from the docs cited next to each one.
T1's details are in [`2026-11-11-unidad-t1-endurecimiento-design.md`](2026-11-11-unidad-t1-endurecimiento-design.md);
T2 and T3 get their own design docs when they start.

## 1. What exists, measured

### 1.1 The pieces are built; nothing chains or starts them

- The work queue (unit O1, `cola_de_trabajo`, `comandos/cola.py`) claims one day at a time with
  `FOR UPDATE SKIP LOCKED`, backs off after a failure, dead-letters after 5 attempts and holds a
  3-hour lease ([O1 design](2026-09-23-unidad-o1-cola-design.md) §2.2–2.3).
- The daily BDNS re-sweep is a recipe a person types: `cola rebarrer bdns <hoy-N> <hoy>`,
  `cola procesar bdns`, `proyeccion <hoy-N> <hoy>`, then `entidades`, `convocantes` and `rutas`
  ([`ingestion/04-sync.md`](ingestion/04-sync.md), note of 2026-10-15). BOE has no re-sweep: a
  published summary does not change, so BOE only needs the new days queued.
- Decision 21 ([`ingestion/09-orquestacion.md`](ingestion/09-orquestacion.md)) chose "a Postgres
  work queue plus cron. No Temporal, no DBOS", and said DBOS is the better fit "if
  durable-execution infrastructure is later wanted for its own sake". Nothing in the repository
  schedules anything, by design (O1 design §1.3).
- Every `[live]` run and every write to 5433 starts today on the owner's word for a given range
  (`AGENTS.md`, *Commands*; `carga-de-meses.md`, *Who decides*).

### 1.2 What a daily run costs

- In the load of 2026-11-10, `cola procesar bdns --maximo 14` took 30 s and `cola procesar boe
  --maximo 14` took 486 s, both 14/14 at the first attempt (`PROGRESS.md` §95). That is about 2 s
  per BDNS day and 35 s per BOE day.
- A day in the BDNS window costs one count request per run, plus a full re-paging when its count
  moved. How often counts move is barely measured. The count ledger holds 673 BDNS days; 34 were
  probed more than once (2026-09-12 to 2026-11-10) and 9 of those saw their count change between
  passes (read-only SQL on `conteos_dia`, 2026-11-11). The daily re-paging cost of a 120-day
  window is therefore unmeasured.
- BDNS keeps publishing long after the award date. For 2025-01 the delay was p50 54, p90 151 and
  max 624 days; for 2025-02 p50 34, p90 292 and max 590
  ([`hechos-medidos.md`](hechos-medidos.md), *Publication delay per granting body*, measured
  2026-10-19).
- 5433 is 2,306 MB (2026-11-11). Its full `pg_dump -Fc` is about 350 MB (the dump taken before the
  2026-10-27 load is 348 MB) and `boe_demo.dump` is 350,618,337 bytes (2026-11-11). Rebuilding 5434
  from it took about 220 s with `ANALYZE` (`carga-de-meses.md` step 9).

### 1.3 The AWS demo has never ingested, and never re-reads the bucket

- Cloud-init runs the boot script once per instance (`despliegue/aws/arranque.sh.plantilla:1-6`).
  It downloads `datos/boe_demo.dump` only when the local file is missing (:70-73), compares the
  dump's sha256 with the comment on database `boe`, and on a difference runs
  `DROP DATABASE IF EXISTS boe WITH (FORCE)`, `CREATE DATABASE boe` and `pg_restore` (:132-140).
  The comment is written only after everything succeeded (:165-167).
- `demo.sh encender` starts a stopped instance, which keeps its old copy. A new dump with the same
  code needs `pulumi up --replace` on the instance (`despliegue/aws/LEEME.md`, around line 483),
  because `user_data_replace_on_change` replaces the instance only on a commit
  (`despliegue/aws/infra.py:343-346`).
- Pulumi declares the dump as `aws.s3.BucketObjectv2` with key `datos/boe_demo.dump`
  (`infra.py:271-273`). The bucket has no versioning and no event notifications (:264-273). The
  instance role may list the bucket and read its objects, nothing more (:114-122). Egress is open
  to `0.0.0.0/0` (:292-296), so the instance can reach BDNS and BOE. No systemd unit or timer is
  shipped.
- A restore with data has never run on RDS (`LEEME.md`, around line 250), and the first deploy on
  RDS is still the owner's ([`pendientes.md`](pendientes.md) O-11). Whether pages stay under the
  pages role's 30 s on `db.t4g.micro` is open (O-12).

### 1.4 The web keeps what it read at startup

The web opens one connection per request, with no pool (`db/conexion.py:3`). At startup it reads
the loaded period, the schema text and the closed lists, and "lo cargado no cambia mientras la
copia sirve" (`comandos/web.py:155`, `web/app.py:388`). After a restore or a run, it shows the old
period until it restarts.

## 2. What the owner decided

| Question | Decision | Rejected |
|---|---|---|
| What runs the pipeline | Our own command, started by launchd on the Mac and a systemd timer in AWS | DBOS; Temporal (§8) |
| Process model | Batch | A streaming broker |
| When it runs | 09:00 Europe/Madrid, at boot, and by hand; each run fetches everything due since the last pull recorded in the database, however long the gap | A fixed one-day window |
| Where it runs | A container, same image on the Mac and in AWS | `uv run` on the Mac host |
| What it may do | The whole runbook, with no step waiting for the owner | Asking before each live run |
| AWS's share | Every day due since the last pull plus the 120-day BDNS re-sweep *(180 since 2026-12-21, PROGRESS.md §126, O-2.)*, when its data is over ~36 h old; no weekly deep re-sweep | A daily run regardless |
| How AWS gets a new dump | Pulumi keeps uploading it; S3 "object created" goes to EventBridge, which runs the restore check through SSM Run Command | An IAM key on the Mac; an SQS queue and poller; polling S3 |
| How it restores | The full dump into a second database, checked, then renamed in | Shipping only the changes; a second schema |
| Database role | One without DDL rights for the pipeline; the admin only restores | The admin for everything |
| Web after new data | Reloads its startup data when the runs table shows a newer run | Restarting the web |
| Runs during visits | Go ahead; the first RDS runs get timed | Deferring while busy |
| Alerts | macOS notification for Mac runs, SNS email for AWS runs, only on failure or new items | |
| Freshness | A line on `/` and `/cobertura`: data up to, last update, status | |
| Order | T1 hardening, T2 the Mac, T3 AWS, then B6 | One unit; two units |

Six defaults the owner confirmed with the rest:

1. The 36-hour rule reads the date of the last finished run in AWS's own database, so an old dump
   pushed late still counts as old.
2. The weekly jobs run on Sundays, on the Mac only.
3. A run by hand in AWS goes through a new `demo.sh` sub-command over SSM, like `estado`.
4. The owner starts and watches the first scheduled Mac run, as with the first AWS run.
5. `AGENTS.md` gets a dated exception for the scheduled pipeline, landing with T2.
   `carga-de-meses.md` stays the runbook for big loads by hand.
6. Decision 21 gets a note saying what replaced cron.

## 3. The pipeline

One new entry point (its name is settled in T2's design; the count of entry points goes from 22
to 23). It calls library functions, never a command's `_main`, because every writing `_main`
applies pending migrations first. Each run:

1. Takes the run lock, a session-level advisory lock that dies with its process. A second start
   exits; commands run by hand and the AWS restore take the same lock.
2. Refuses to start when a migration is pending, when the database is ahead of the code, or when
   the last run recorded a block page for today.
3. On the Mac, dumps 5433, checks the dump with `pg_restore --list`, and keeps the last 7.
   *(2026-11-13, T2's design §1.4 and §1.5: `--list` exited 0 on a dump cut to 10% of its bytes,
   so T2 reads each dump whole with `pg_restore -f /dev/null`. The dump published to 5434 and AWS
   is taken with `--no-privileges`, since the pipeline's role exists only on 5433.)*
4. Works out the days to fetch from the last pull recorded in the database, however long the
   system was off (the next subsection). "Today" is computed in Europe/Madrid, and windows end
   at yesterday so a Sunday or an early boot never stores a day BOE has not published yet.
5. Fills L0 through the existing queue, with a request cap per source. A block page stops that
   source for the day; the claimed day goes back to `pendiente` without counting an attempt.
6. Projects the days whose L0 changed since the last finished projection (read from L0's
   `fetched_at`), plus the days earlier runs failed to project, one day per call, then runs
   `entidades`, `convocantes`, `rutas` and `organos`.
7. Checks its postconditions in the database. When they hold, the Mac rebuilds 5434 and writes
   `boe_demo.dump`; when they fail, the previous copy and dump stay as they were.
8. Inserts one row into the runs table, and alerts when it failed or found new items.

### How a run knows what to fetch after time off

The window has no fixed length. Every run, scheduled, at boot or by hand, starts from the last
pull recorded in the database and fetches everything due since then, whether the system was off
for an hour, three days or a month.

- The record of the last pull is the queue. `cola_de_trabajo` holds one row per source and day,
  and its newest `hecho` day is the last day pulled for that source. It lives in the database,
  so it survives restarts and travels inside the dump to AWS; no file on one machine holds it.
  The runs table (T2) adds when each run started and ended, how far it got and why it stopped.
- For each source the run fetches every day that is not `hecho` yet, up to yesterday: the days
  the queue already holds as `pendiente` or `fallido`, and the days after the newest `hecho`
  one, which it queues first. Dead-letter days wait for the weekly reopen.
- BDNS also re-sweeps the 120 days before yesterday *(180 since 2026-12-21, PROGRESS.md §126, O-2.)*, because grants keep arriving late (§1.2).
  When the newest `hecho` day is older than that, the new days already cover the gap.
- The unit is the day, because both sources are asked by day. A restart a few hours after a
  finished run on the same day finds nothing due and ends at once. One that crosses midnight
  finds yesterday due. Records BDNS publishes today arrive with tomorrow's run.
- A long gap can need more requests than one run's cap. When a run stops at its cap with days
  still due and it closed at least one day, the pipeline starts another run straight away. A
  run that closed nothing does not repeat, so no loop can form, and the client's pace of one
  request per second holds across them. A block page still stops that source until the next
  day.
- In AWS the queue comes with the dump. After a restore, the next run starts where the Mac's
  last run left off, and the 36-hour rule reads the runs table that came with it.

### Sundays, the runs table and the pipeline's role

On Sundays, after the daily run, the Mac starts a second run that re-sweeps BDNS back to
2025-01-01 with its own request cap, refreshes the taxonomies, and reopens dead-letter days
whose last error has a temporary cause. Its 678 days need at least 678 count requests before
any re-paging, more than a daily run's cap, so the two runs claim separate windows.

The runs table is T2's migration `0042`, insert-only. It holds the start and end, the commit of
the image, the windows, the counts per step, the requests per source, the outcome and the items
for the owner. It travels inside the dump, which is how the AWS copy knows its data date. The
owner applies `0042` on 5433; until then the pipeline refuses to start (step 2).

The pipeline connects as a role that can read, insert and update rows and use temporary tables,
and cannot create, alter or drop anything. Nothing in the recomputes needs more: they upsert, use
`CREATE TEMP TABLE`, and there is no materialized view to refresh (code read, `db/entidades.py`,
`db/convocantes.py`, `db/organos.py`). On the demo copies the role also needs grants that
`despliegue/roles_demo.sql` takes away from PUBLIC: EXECUTE on `pg_try_advisory_lock(bigint)`
(the run lock) and `pg_advisory_xact_lock(bigint)` (the recomputes' locks), and USAGE on schema
`public`. It also needs USAGE on the sequences and TEMP on the database.

## 4. The Mac (T2)

- launchd runs a small wrapper at 09:00, when the Mac wakes if it slept through 09:00, and at
  login after a restart. Each start fetches whatever is due since the last pull (§3).
  The wrapper keeps the Mac awake while it runs (`caffeinate`), fails loudly when Docker or 5433 is
  down, runs the container, and posts a macOS notification when the run failed or has new items.
- The image is the one AWS uses, plus the Postgres 16 client tools and the `migraciones/`
  directory: `despliegue/Dockerfile` copies only `src` today, so the migration check would have
  no files to compare. The image built from a commit the owner picks is the version that runs;
  the working checkout on `main` never runs unattended.
- 5434 is rebuilt over the network by the same restore-beside-and-rename as AWS (§5), so the
  container never needs control of Docker. Mounting the Docker socket would give it control of
  every container, 5433 included.
- The dump goes to `despliegue/datos/boe_demo.dump`. The owner pushes it to AWS with `pulumi up`.
- The owner starts the first scheduled run and watches it. From then on the schedule is the
  standing yes that `AGENTS.md`'s exception records.

## 5. AWS (T3)

T3 starts after the first deploy on RDS (O-11). If O-12 sends the database back into Docker on
the instance, the restore below targets that container instead of RDS, and nothing else changes.

- The restore check moves out of the once-per-instance cloud-init script into a systemd unit that
  runs at every start. It compares the bucket's dump with the fingerprint on `boe`; when they
  match it does nothing. EventBridge runs the same check through SSM Run Command when S3 reports
  a new `datos/boe_demo.dump`. If the instance is off, that command fails harmlessly and the next
  start catches the dump.
- A restore restores into `boe_nueva`, runs `ANALYZE` *(`VACUUM (ANALYZE)` since 2026-12-22, PROGRESS.md §127, CH-3.)* and the demo roles, and checks the row
  counts and that its migration list equals the code's. Then it switches. The run lock is per
  database, and PostgreSQL renames a database only when nobody is connected to it, the lock's
  holder included, so the lock alone cannot cover the rename. The switch therefore takes the
  run lock in `boe` (waiting for a running pipeline to finish), sets `ALLOW_CONNECTIONS false`
  on `boe` so no new session can enter, lets the lock go with its connection, ends the
  sessions still connected, renames `boe` to `boe_vieja` and `boe_nueva` to `boe`, and drops
  `boe_vieja` once the web answers. `boe_vieja` keeps refusing connections until then. The
  switch takes about a second, and requests in that second fail. When a check fails,
  `boe_nueva` is dropped and the demo keeps the old copy. T3's design settles the exact
  statements and the rights the admin needs on RDS. A second database, because
  the dump holds more than one schema and the `vector` extension, and `pg_restore` cannot rename a
  schema on the way in. RDS needs room for two copies of about 2.3 GB for a few minutes.
- A systemd timer starts the pipeline at 09:00 Madrid time and after every boot, once the restore
  check is done. It runs only when the newest finished run in its database is more than about 36
  hours old, so BDNS is not asked twice for what the Mac already fetched. It fetches every day due
  since the last pull plus the 120-day BDNS re-sweep *(180 since 2026-12-21, PROGRESS.md §126, O-2.)* (§3), never the weekly deep re-sweep, and
  keeps no backups: the Mac's dump rebuilds it. A newer dump replaces what AWS fetched on
  its own, and the queue state inside the dump makes the next run fetch the missing days again.
- Nobody has measured how BDNS's firewall treats AWS addresses, and the instance's public address
  changes on every start. The owner starts the first AWS run and watches it.
- The web checks the runs table at most once a minute and reloads its startup data when a newer
  run or restore appears.
- Alerts go to one SNS topic by email. The instance role gains `sns:Publish` on that topic, and
  EventBridge gets a role allowed to send that one command to the instance.
- Runs go ahead while someone uses the demo. Pages can briefly show a grant before its
  organisation's data is recomputed, and a run may slow them. The first runs on RDS get timed.

## 6. Safety: what an unattended run must never do

Each rule comes from the Fable review of 2026-11-11 and is built in T1, except where noted.

| id | Rule | What it stops |
|---|---|---|
| F1 | No retry on a block page; the source stops for the day | Hundreds of requests into a block, and a whole window dead-lettered by repeated blocks |
| F2 | A request cap per run and source (1,000 for a daily run, above the 220-page mega-day sent three times; the owner accepted it on 2026-11-11) | A loop or a moving count draining the public service |
| F3 | A migration check that applies nothing | An unattended run freezing a migration on 5433 |
| F4 | One run at a time | Two writers on the same day or the same dimension |
| F5 | An error on a day counts as an attempt; RV-1 fixed | One bad day reclaimed and crashing every run |
| F6 | Postconditions and a publish gate (T2) | A run that did nothing reporting success, and a bad copy reaching the demo |
| F7 | Project only the days that changed | RV-3's false `corregida` versions on every daily projection (RV-3 itself is fixed after T3) |
| F8 | The database address is required | Writing to `localhost:5432` by mistake |
| F9 | "Today" in Madrid, windows end at yesterday | Off-by-one days around midnight UTC, and Sundays stored as `sin_edicion` before BOE publishes |
| F10 | Backups checked before rotation (T2) | A truncated dump pushing out the last good one |

## 7. No step waits for a person

A failed check leaves data out, the previous dump stays published, and the run's report says why.

| id | Case that used to need the owner | Rule |
|---|---|---|
| R1 | A quarantine cause never seen before | The rows stay out, the run carries on, the report marks the new cause |
| R2 | `OrganoIncoherente` | Every other buyer is written; the conflicting one goes to domain 0, unmapped, and its money moves there on the demo |
| R2 | `ConvocanteIncoherente` (two INVENTE codes under one payer) | Every other payer is written; the conflicting one gets no INVENTE code |
| R3 | New public bodies (Q tax IDs) with at least €1M | They stay `sin_clasificar` and the report lists them; the owner adds rows to the curated CSV when they choose |
| R4 | Recording the run in `PROGRESS.md` | A row in the runs table; `PROGRESS.md` stays for units of work |
| R5 | A `dead_letter` day | Temporary causes reopen once a week; the others stay and are listed |
| R6 | BOE `PARCIAL` | BOE is projected one day per call; a day wholly in quarantine is skipped and named |
| R7 | Personal data in L0 or L1, altered content, a dimension that shrank or came out empty, a row the schema refuses (`FilaIncoherente`, `DimensionIncoherente`, added by the owner on 2026-11-11) | Hard stops: that source stops, nothing is published, never resolved automatically |
| R8 | A new BDNS instrument | Taxonomies refresh weekly |

Shrinking days (B6) stay in the dead letter and appear in each report until their own unit.
Their withdrawn grants already inflate the totals on 5433 today; the pipeline only shows them
more often.

## 8. Rejected, and why

- DBOS 3.5.0 (MIT, released 2026-11-10, [PyPI](https://pypi.org/project/dbos/)) would bring
  SQLAlchemy, croniter, click and pyyaml, its own system database and migrations outside the
  checksummed ones, and in-flight workflows stranded by every code change. Its schedules fire only
  while a DBOS process runs, and runs missed while it is down are skipped unless backfill is on
  ([scheduled workflows](https://docs.dbos.dev/python/tutorials/scheduled-workflows)). Its
  strongest feature, a workflow that waits days for an approval, has nothing to do once no step
  waits for a person. Decision 21's seam still lets DBOS wrap the pipeline later.
- Temporal needs its own server and database, beside the model and the web on a 2 vCPU, 8 GiB
  instance.
- A streaming broker (Kafka, Redpanda, Redis Streams) would sit between a daily poll and Postgres
  with nothing to stream: neither source pushes events.
- An SQS queue as the work queue: the queue already lives in Postgres, and the Mac would depend on
  AWS to ingest.
- Shipping only the changes to AWS: the dimensions are rebuilt on every run (`entidades` updated
  380,817 rows in the load of 2026-11-10, `PROGRESS.md` §95), and AWS writes its own rows between
  dumps, so changes from the Mac would collide with them.
- Restarting the web after each run: in a throttled stand-in for the micro database its slowest
  startup read took 119.60 s (`PROGRESS.md` §89), and the pages are down meanwhile.

## 9. What is still unmeasured

- How BDNS's firewall treats AWS addresses: the first AWS run, started by the owner.
- How long a restore with data and each pipeline step take on `db.t4g.micro`: T3's first runs.
- How many days of a 120-day BDNS window move per day, and what re-paging them costs: T2 counts it
  over its first two weeks before the window is fixed.
- What BOE serves on a 5xx. If it is HTML, the block rule stops BOE for that run, and T2's
  report has to say when the same day stopped several runs in a row (T1 design §8).

## 10. Who does what, and when

| Step | Who |
|---|---|
| T1 (T1a, then T1b): design, build, fresh review | Claude, in a worktree; the owner's word to merge each |
| T2: design, build, fresh review; `AGENTS.md` exception | Claude; the owner's word to merge |
| Apply `0042` on 5433 | The owner |
| The first scheduled Mac run | The owner starts and watches it |
| O-11, the first deploy on RDS, and O-12 | The owner, before T3 |
| T3: design, build, fresh review | Claude; the owner's word to merge, and the deploy is the owner's |
| The first AWS run | The owner starts and watches it |
| B6 and RV-3 | One unit after T3 |
