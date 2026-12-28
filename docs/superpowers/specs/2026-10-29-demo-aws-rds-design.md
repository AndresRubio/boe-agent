# The AWS demo's database on RDS, asleep while the demo is off. Design, 2026-10-29

The demo on AWS (`2026-10-13-demo-aws-design.md`, merged into `main` as `853ca80`) runs Postgres
in a Docker container on its one EC2 instance, restored from the dump on every new instance. This
design moves that database to Amazon RDS for PostgreSQL 16 and keeps it stopped whenever the demo
is off. The instance, Ollama, the web, the SSM tunnel and the bucket stay as they are.

No live request to BDNS or BOE is needed. Writing this document created no AWS resource. The one
thing created in AWS was a throwaway RDS instance the owner made and deleted on 2026-10-29 to
measure §1.3; nothing of it is left (instances, snapshots, automated backups and its security
group all listed empty afterwards). Every later step that creates resources or spends money is
the owner's.

Chosen with the owner, 2026-10-29:

| # | Decision | By |
|---|---|---|
| DR-1 | RDS for PostgreSQL 16 on `db.t4g.micro`, one zone, 20 GB of gp3. Aurora Serverless v2 would pause itself, but the Free plan caps an Aurora cluster at 1 GiB of storage and the database is 2,293 MB (`hechos-medidos.md`), and the account stays on the Free plan | owner ("I have free plan") |
| DR-2 | The database sleeps while the demo is off: `demo.sh apagar` stops it, and a watchdog stops it again when AWS starts it after 7 days stopped | owner |
| DR-3 | The budget limit goes from 5 to 12 USD, so a month with everything stopped stays under the first alert (§9) | owner (section 1 approved) |
| DR-4 | On RDS the chat's guard over 31 built-in functions moves into `guarda.comprobar`, because the role script cannot revoke them there (§1.3, §6) | owner (section 2 approved after the real check) |
| DR-5 | The boot, compose, `demo.sh` and the watchdog as in §4 and §5; the tests and first-deploy checks as in §7 and §8 | owner (sections 3 and 4 approved) |

## 1. What is known, and from where

### 1.1 The Free plan and prices

- The Free plan allows RDS (`db.t3.micro` and `db.t4g.micro` only), EventBridge, Step Functions
  and Secrets Manager ([supported services](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html),
  read 2026-10-29). It ends after six months or when the credits run out, and then the account
  closes ([plans](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html)).
  The owner gave this account's end date as 2027-03-28 on 2026-10-24: everything is destroyed
  before then.
- On-demand prices for eu-west-1 from AWS's price lists published 2026-10-29: `db.t4g.micro`
  single zone 0.017 USD an hour; RDS gp3 0.127 USD per GB-month (20 GB minimum, so 2.54 a
  month); a Secrets Manager secret 0.40 a month; Step Functions free up to 4,000 state
  transitions a month, then 0.000025 each; EventBridge events from AWS services on the default
  bus free. Automated backups cost nothing up to the size of the provisioned storage.
- A stopped RDS instance bills storage and backups only. AWS starts it again after 7 days stopped
  and sends `RDS-EVENT-0154` ("DB instance is being started due to it exceeding the maximum allowed
  time being stopped."); starting one "can take from minutes to hours"
  ([stopping an instance](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_StopInstance.html)).
- The stopped EC2 instance's disk costs about 2.40 USD a month (`despliegue/aws/LEEME.md`).

### 1.2 What the code assumes today

- The container restores the dump as the superuser `boe` into database `boe`
  (`despliegue/initdb/10-restaurar.sh`), runs `ANALYZE` (without it the coverage read takes
  26.9 s instead of 7.0 s, same file) *(`VACUUM (ANALYZE)` since 2026-12-22, PROGRESS.md §127, CH-3.)*, then `roles_demo.sh`. *(Since 2026-12-28, PROGRESS.md §136, O-28: between the restore and the vacuum it fails if a materialized view of `0048` is left unfilled.)*
- `roles_demo.sql` revokes from `PUBLIC` 40 signatures of `pg_catalog` functions under 29 names:
  `set_config`, `pg_terminate_backend`, `pg_cancel_backend`, the `*_to_xml*` family,
  `pg_logical_emit_message` and the advisory locks. Its own comments record why: one
  `database_to_xml` ran the copy out of memory, and `pg_logical_emit_message` wrote about 1 GB of
  WAL from one `SELECT`. `tests/db/test_roles_demo.py` checks each revoke.
- `pregunta/guarda.py` calls itself a courtesy: the guard is the `boe_demo_chat` role.
  `pregunta/ejecucion.py` runs the model's SQL through a named cursor in a read-only transaction
  and always rolls back. The web opens one connection per request (`db/conexion.py`, `web/app.py`).

### 1.3 Measured on 2026-10-29: the role script without a real superuser

Two runs of the same check (`2026-10-29-demo-aws-rds/comprobar_rds.sh`): one on a local
`pgvector/pgvector:pg16` whose admin has `CREATEROLE` and `CREATEDB` and no superuser, one on a
real RDS instance (PostgreSQL 16.15, `db.t4g.micro`, master `boe_admin`, member of
`rds_superuser`). Locally the superuser created the database and pgvector before the run; on RDS
the master created both. Each loads the schema of `boe_demo.dump` without data and runs
`roles_demo.sql` unchanged. Outputs: `comprobacion-local-2026-10-29.txt` and
`comprobacion-rds-2026-10-29.txt` in the same folder.

| What | Local stand-in | Real RDS |
|---|---|---|
| The 40 `pg_catalog` revokes | warn, change nothing; the chat role can run all 40 | the same |
| `ALTER ROLE boe_demo_chat SET temp_file_limit` | refused | works (RDS gives the parameter the context `rds_superuser`) |
| `demo_chat` objects handed to `boe_demo_definidor` | fails until the admin is granted that role and the definer gets `CREATE` on the schema | works with the script unchanged |
| `REVOKE CONNECT, TEMPORARY` on `postgres` and `template1` (`roles_demo.sh`) | warns, changes nothing | works: the chat role cannot connect to `postgres`, `template1` or `rdsadmin` |
| Revokes on pgvector's functions in `public` | warn | work |

So on RDS the only gap is the 40 revokes. What the chat's SQL can do through that gap, measured on
the local stand-in through `guarda.comprobar` and `ejecucion.ejecutar` with one connection per query
(`2026-10-29-demo-aws-rds/sondas.py`):

- `set_config` runs, and it cannot lift the 10 s limit of the query that calls it: both forms
  tried (in the target list, and in a `MATERIALIZED` CTE that runs first) were cancelled at 10.0 s.
- It can raise `work_mem` in the middle of a query. A sort that spilled 41,128 kB to disk at the
  role's 16 MB ran in 192,055 kB of memory after `set_config('work_mem', '900MB', true)` in an outer
  row (`EXPLAIN ANALYZE`). The RDS instance has 1 GiB.
- `pg_logical_emit_message` wrote about 46 MB of WAL in 0.5 s inside the read-only transaction.
- `query_to_xml` and `ts_stat` run SQL written inside a string; `ts_stat` ran `set_config` that way.
- `pg_advisory_lock` takes a session lock, which dies with the per-request connection.

Server defaults on the RDS instance: `max_connections` 79, `shared_buffers` 230,818 kB,
`work_mem` 4 MB, `maintenance_work_mem` 64 MB, `temp_file_limit` none.

## 2. Layout

```
EC2 instance (as today, minus the db container)          RDS (new, private)
  web ──TLS, verify-full──────────────────────────────▶  boe on PostgreSQL 16, db.t4g.micro
  ollama                                                  security group: 5432 from the
  first boot: psql, pg_restore, aws (secret, start)       instance's group only
                                                          admin password: RDS-managed secret

EventBridge rule (RDS-EVENT-0154 for this database) ──▶ Step Functions: leave it on if the
                                                         demo instance runs, else wait until
                                                         available and stop it
```

## 3. What Pulumi creates (`despliegue/aws/infra.py`)

Added to the stack beside today's resources:

- The database: `aws.rds.Instance`, engine `postgres` major 16, `db.t4g.micro`, 20 GB gp3,
  `storage_encrypted`, `publicly_accessible=False`, `multi_az=False`, `backup_retention_period=1`,
  `skip_final_snapshot=True`, `deletion_protection=False`, `username="boe"`, `db_name="boe"`,
  `manage_master_user_password=True`, `engine_lifecycle_support` set to refuse paid Extended
  Support. The user and database names are the container's, so the dump restores with its owner.
- One zone for both: the database and the instance take the same zone from the stack
  configuration, so the restore never crosses zones. The zone is fixed in configuration because
  changing a database's zone replaces the database, and the instance is replaced on every commit.
- The database's security group: inbound 5432 from the instance's `sin-entrada` group only.
  The instance's group still has no inbound rule.
- The instance role gains `secretsmanager:GetSecretValue` on the master secret's ARN and
  `rds:DescribeDBInstances` and `rds:StartDBInstance` on the database's ARN. Nothing else.
- The watchdog: an EventBridge rule matching `source: aws.rds`, `RDS-EVENT-0154` and this
  database's ARN; a target that starts a Step Functions state machine; the machine, built from
  direct SDK integrations (no Lambda); a role for the machine (`rds:DescribeDBInstances` and
  `rds:StopDBInstance` on the database, `ec2:DescribeInstances`, which takes no resource) and one
  for EventBridge (`states:StartExecution` on the machine). The machine waits 60 s, describes the
  database and loops until it is `available`, since only an available database can be stopped. Then
  it describes the demo instance: if it is running or pending, it ends and leaves the database on;
  otherwise it stops the database. Checking the instance last means a demo started during the wait
  keeps its database. *(Amended 2026-10-30 when built: the first draft checked the instance before
  waiting. Amended again after the code review: a database found `stopped` or `stopping` ends the
  run, where it used to poll for 6 h, and each of the three AWS calls retries up to 5 times from
  30 s apart, doubling, so a throttle does not leave the database on for another 7 days.)*
- The rendered boot script gains two marks, the database's address and the secret's ARN, so
  the instance is created after the database.
- Outputs: `idInstancia`, `bucket` and `idBase` (the database's identifier, for `demo.sh`).
- The budget keeps its code but the LEEME's `limiteMensualUsd` becomes 12 (DR-3).

Pulumi can only modify the database while it is running. A commit only replaces the instance, so
`pulumi up` works with the database stopped; a change to the database's own settings needs
`demo.sh encender` first. Deleting a stopped database is allowed, so `pulumi destroy` needs no step
before it.

## 4. The first boot of each new instance (`arranque.sh.plantilla`)

Each step checks first whether it is done, as today, so running the boot again finishes what is
missing.

1. Installs `postgresql-client-16` from Ubuntu next to Docker and git.
2. Reads the admin password from the RDS-managed secret into the script's environment. It never
   reaches a file, `user_data` or Pulumi's state.
3. Describes the database every 30 s, up to 60 times, until it is `available`, starting it when it
   finds it `stopped`. A loop and not `aws rds wait db-instance-available`: the waiter does not start
   a stopped database, and one that is stopping has to finish first. *(Amended 2026-10-30 when
   built.)* A start made by a person or by this script raises `RDS-EVENT-0088`, which the watchdog
   ignores.
4. Downloads the RDS certificate bundle for eu-west-1 into `/opt/boe-demo`.
5. Compares the dump's sha256 with the comment on database `boe`. If they differ or there is no
   comment, it drops `boe` (connected to `postgres`), creates it, runs
   `pg_restore --exit-on-error` and `ANALYZE` *(`VACUUM (ANALYZE)` since 2026-12-22, PROGRESS.md §127, CH-3.)*, then `roles_demo.sh` with `PGHOST`, `PGSSLMODE` and
   `PGPASSWORD` in the environment (the script itself is unchanged), and only then writes
   `COMMENT ON DATABASE boe` with the hash. A restore that fails halfway leaves no comment, so the
   next run starts it over. When only the code changed, the hashes match and the restore is skipped.
6. Logs how many of the 40 `pg_catalog` signatures `PUBLIC` can still execute (40 on RDS, 0 where
   the revokes hold), so the log says which guard holds.
7. Generates new passwords for the two app roles and sets them with `ALTER ROLE`. They go into
   `claves.env`, which no longer holds an admin password. A stop and start keeps them with the disk;
   a new instance makes new ones.
8. Then as today: Ollama, the baked model, the web, `LISTO`.

Every failure exits 1 with a line in `/var/log/boe-demo.log`: a secret it cannot read, a database
that is not available within the loop's 30 minutes, a failed restore.

### Compose on AWS

`docker-compose.demo.yml` keeps `db` for the Mac. On AWS nothing starts it: the boot starts
`ollama` and, once the model is baked, `web` with `--no-deps`. `compose.aws.yml` sets the web's two
connection strings to the database's address with `sslmode=verify-full` and `sslrootcert` pointing
at the bundle, mounted read-only. The 2 GB the database container had are free for the instance.

## 5. `demo.sh`

- `encender` starts the database if it is stopped, starts the instance, then waits for both. A web
  that comes up before the database answers exits with 2 and Docker starts it again, as it does
  today while Ollama loads.
- `apagar` stops the instance, waits for it, then stops the database if it is `available`. In any
  other state it prints the state and leaves it alone. *(Amended 2026-10-30 after the code review:
  a database left `starting`, `modifying` or `backing-up` stayed on until someone noticed, at about
  0.41 USD a day, since the watchdog only answers `RDS-EVENT-0154`. `apagar` now waits up to
  30 min for one it can stop, leaves one that is `stopped` or `stopping`, and says to run it again
  if the wait runs out. `demo.sh` also counts a failed `aws` call as one more turn of its loops,
  as the boot does.)*
- `estado` prints the database's state beside the instance's.

## 6. The chat's guards on RDS

`guarda.comprobar` refuses any SQL that names one of 31 functions anywhere in its text, in any case,
quoted or not, with or without `pg_catalog.`: the 29 names `roles_demo.sql` revokes, plus `ts_stat`
and `ts_rewrite`, the other built-ins that run SQL written in a string. It also refuses any `U&`
identifier, which could spell a refused name in escapes. Once every function that runs SQL from a
string is refused, the model cannot assemble a refused name at run time. Names inside string
literals count too: a legitimate question has no reason to contain them.

The check runs on the Mac's Docker demo as well, so both behave the same; there the revokes still
hold underneath it. `guarda.py`'s docstring changes accordingly: for these functions the text check
is the guard on RDS.

A name check is weaker than a revoke: it holds as long as no other built-in runs SQL from a string.
The AWS demo is reachable only through the owner's SSM tunnel.

Not changed: the role's own settings (10 s, read-only, 16 MB `work_mem`, 256 MB `temp_file_limit`,
four connections, `lock_timeout`, no parallel workers, `search_path`), its grants and the definer, all
of which hold on RDS (§1.3).

## 7. Testing

The ladder from `pruebas.md` applies, plus the AWS suite in its own project (`despliegue/aws/`).

Without Docker or AWS:

- `tests/pregunta/test_guarda.py`: each of the 31 names refused in upper and lower case, quoted,
  with `pg_catalog.` and through `U&"…"`; ordinary SQL passes, including identifiers that contain a
  refused name as part of a longer word.
- `despliegue/aws/tests/test_infra.py` (Pulumi mocks): the database is private, encrypted, keeps one
  day of backups, skips the final snapshot and sits in the configured zone with the instance; its
  group admits only the instance's group; the role reads one secret and can describe and start one
  database; the rule matches only `RDS-EVENT-0154` for that database; the machine checks the
  instance before stopping; the resource list matches §3.
- `test_arranque.py` and `test_arranque_en_ubuntu.py`, with fake `aws`, `psql` and `pg_restore`: a
  stopped database gets started; a matching hash skips the restore; a new hash runs drop, create,
  restore, `ANALYZE` *(`VACUUM (ANALYZE)` since 2026-12-22, PROGRESS.md §127, CH-3.)*, roles and comment in that order; a failed restore leaves no comment and exits
  1; no admin password reaches `claves.env`.
- `test_compose.py`: on AWS the web's connection strings point at RDS with `verify-full` and the
  bundle; nothing starts `db`.
- `test_scripts.py`: `encender`, `apagar` and `estado` with the database stopped, available and
  starting.

With Docker:

- A test base that copies RDS's gap: `roles_demo.sql` applied as today, then `EXECUTE` on the 40
  signatures granted back to `PUBLIC` (function privileges live in each database's own `pg_proc`, so
  other test bases are untouched). The attacks `tests/db/test_roles_demo.py` runs against the role
  (XML dumps, WAL writes, advisory locks, `set_config`, ending other sessions) run there through
  `guarda.comprobar` and `ejecucion.ejecutar`, and each is refused. Both suites read the attacks
  from one shared list.
- A test that the names the check refuses cover every function the role script's patterns match in
  the catalog, so a new overload or a new name on either side fails the build.

## 8. Checks on the first deploy (the owner runs them)

1. The full restore with data, which has never run on RDS: its time from the boot log, and the log
   line with the 40 signatures.
2. As the chat role, `SELECT set_config('temp_file_limit', '1GB', true)` must fail. §1.3 did not
   measure this; it follows from RDS reserving the parameter for `rds_superuser`, of which the chat
   role is not a member.
3. Page and chat timings on `db.t4g.micro`: the coverage read against its 7.0 s on the container
   and the pages role's 30 s, then the 22-question development set against
   `2026-10-13-demo-aws/medicion-desarrollo-2026-10-25.txt`.
4. A full sleep cycle: `apagar` leaves both stopped; `encender` brings both back, timed until the
   demo answers.
5. The watchdog, started by hand with a sample `RDS-EVENT-0154` event: with the instance stopped the
   database stops; with it running the database stays on.
6. A redeploy after a code-only commit: the new instance skips the restore. Then one with a new
   dump: the boot drops `boe` and restores it, which also shows the admin can still connect to
   `postgres` after `roles_demo.sh` closed it to `PUBLIC`.

## 9. Cost

From the prices in §1.1, computed with scripts on 2026-10-29. The EC2 instance is left out; it costs
the same either way.

| | USD |
|---|---|
| A month with the database asleep (storage 2.54, secret 0.40, four 7-day restarts of about half an hour) | 2.97 |
| Each hour the database is on | 0.017 |
| A month with 5 / 20 / 100 hours of use | 3.05 / 3.28 / 4.64 |
| A month with everything stopped, the instance's disk (2.40) included | 5.37 |
| The watchdog in a month (about 80 of the 4,000 free transitions) | 0 |

Against the old 5 USD limit, a month with everything stopped would set off the 50%, 80% and 100%
alerts every month. With 12 the first alert is at 6 USD. Asleep until the plan ends on 2027-03-28,
the database spends about 14 USD of credits. The LEEME's budget paragraph is rewritten with figures
recomputed when this is built.

## 10. Done when

- `pulumi preview` shows exactly the §3 resources added, and the AWS suite and the root suite pass.
- The first deploy passes §8's six checks, recorded in a measurement file beside this spec.
- After `apagar`, both the instance and the database are stopped; after `encender`, the demo answers.

## 11. What this does not do

- No Aurora, no RDS Proxy, no Multi-AZ, no read replica, no public access, no IAM database
  authentication, no custom parameter group.
- No change to the Mac's demo beyond the stricter `guarda.comprobar`, no migration, nothing on 5433.
- No new runtime dependency in the app.

## 12. Open

- Speed on the micro instance. The Free plan allows no RDS class above micro. If page reads
  pass the pages role's 30 s on `db.t4g.micro` (§8, check 3), the fallback is Postgres in Docker on
  the instance as today, which keeps every guard. That would be the owner's call.
- Rotation of the RDS-managed secret while the database is stopped. Not known. The boot reads
  the current value every time, so a rotation that runs or fails between boots does not break it.
  The first weeks of use will show whether a stopped database leaves the secret in a bad state.
- On a PostgreSQL with the micro's 1 GiB, one query that builds a 1 GB value restarts the whole
  server; RDS itself has not been tried. Found by the code review on
  2026-10-30, measured on a local `postgres:16` with 1 GiB of memory and no swap, as a plain role
  with the chat's 10 s and 16 MB: `SELECT length(repeat('xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', 20000000))`
  and `SELECT length(format('%1000000000s', 'x'))` both pass `guarda.comprobar`, the kernel kills
  the backend, and the server resets every connection and runs crash recovery. With 1 GB of swap
  the first one finished in 7.7 s. `string_agg` over `generate_series(1, 20000000)` does the same,
  so a list of names cannot close this, and PostgreSQL has no per-query memory cap. (`lpad`
  refuses 268,435,455 characters or more in a UTF8 database; at 250 million it finished in
  1.4 s.) The old Docker database had the same gap with 2 GiB: one 1 GB `repeat` finished, two in
  one query crashed it. The cost is a few
  seconds of outage for pages and chat, with no data lost; the demo is reachable only through the
  owner's SSM tunnel, and the SQL comes from the model. Accepting it or refusing some names is the
  owner's call (pendientes O-14).
