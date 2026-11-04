# The AWS demo's web log in CloudWatch, with a switch. Design, 2026-10-29

The demo on AWS (`2026-10-13-demo-aws-design.md`, merged into `main` as `853ca80`) keeps every
log on its one EC2 instance: the first boot writes `/var/log/boe-demo.log`, and Docker keeps each
container's output in its default `json-file` log, unrotated. Both die with the instance, and
every code change replaces it. The event log design (`2026-10-20-registro-design.md` §7) left
"where the lines go once deployed" to the owner and named CloudWatch through Docker's `awslogs`
driver as one way. This design sends the `web` container's log to one CloudWatch Logs group,
behind a switch the owner can flip from the Mac at any time.

No live request to BDNS or BOE is needed. Writing this document created no AWS resource. The
reads behind §1 were the AWS price list, the account's Free plan state and its Free Tier usage,
all read-only. Every step that creates resources or spends money is the owner's.

Chosen with the owner, 2026-10-29:

| # | Decision | By |
|---|---|---|
| DC-1 | Only the `web` container's log goes to CloudWatch. The `db` log stays on the instance because Postgres writes a failing statement in full, and for the chat that is SQL built from what a visitor typed, unmasked (§6). The first-boot log, Ollama's log and the ingestion runs on the Mac stay out too | owner ("Web container") |
| DC-2 | Docker's own `awslogs` driver ships it: no agent on the instance and no change to the app (§3 has the alternatives) | owner (design approved) |
| DC-3 | A switch, `demo.sh cloudwatch si` and `demo.sh cloudwatch no`, recreates only `web` with or without shipping, any time the instance runs. A new instance starts with shipping on | owner ("I would like a toggle feature to switch off whenever I want") |
| DC-4 | One log group, `/boe-demo/web`, kept 90 days, deleted by `pulumi destroy` with the rest of the stack | owner (design approved) |
| DC-5 | Reading: five saved Logs Insights queries in the console and `demo.sh eventos` in the terminal; `demo.sh registro` stays as it is | owner (design approved) |
| DC-6 | Docker's `json-file` log rotates at 10 MB × 5 for `db`, `ollama`, and `web` while the switch is off | owner (design approved) |

## 1. What is known, and from where

### 1.1 The log the app writes

- Every entry point, the web included, writes one JSON object per event on stderr, each line
  starting with `{` (`src/boe_agent/comandos/registro.py`; event log design §1). The keys `ts`,
  `level` and `logger` keep the names log tools look for.
- The web emits `web.listo`, `web.peticion`, `web.error`, `chat.pregunta` and `chat.rechazo`
  (event log design §3), plus `comando.inicio` and `comando.fin`. `chat.pregunta` carries the
  visitor's question and the model's SQL, both masked before the line is written
  (`web/app.py`, `linea_de_registro_tapada`). `web.peticion` logs the route template, never the
  requested path. Uvicorn's access log is off (`comandos/web.py:216`), and the exception handlers
  log the exception's class only (`web/app.py`, `_registrar_error`).
- Lines that are not JSON also reach the container's output: the `modelo … listo` print, a
  failed start's message (`comandos/web.py`, `_salir`, which can quote a psycopg message), and
  the traceback Uvicorn prints for an exception no handler catches.

### 1.2 The instance today

- `despliegue/docker-compose.demo.yml` and `despliegue/compose.aws.yml` set no `logging:`, so
  all three containers use Docker's default `json-file` driver, which does not rotate by default.
- The instance role has `AmazonSSMManagedInstanceCore` and an inline policy that lists and
  reads the bucket, nothing else (`despliegue/aws/infra.py`, `crear`). No log group exists.
- The instance requires IMDSv2 with a hop limit of 1, so no container reaches the role's
  credentials while the host does (`infra.py`; `tests/test_infra.py`,
  `test_ningun_contenedor_llega_a_las_credenciales_del_rol`).
- `user_data` carries the bundled commit and `user_data_replace_on_change=True`, so any code
  change replaces the instance; the root disk has `delete_on_termination=True`.
- The boot script waits for `web` by reading `docker compose logs web` for `modelo … listo`
  (`despliegue/aws/arranque.sh.plantilla`), and `demo.sh registro` shows the last 50 lines of the
  same command.

### 1.3 Docker on the instance

- The boot script installs Ubuntu's `docker.io`. For 24.04 the updates and security pockets
  publish `docker.io-app` 29.1.3-0ubuntu3~24.04.2 (Launchpad, read 2026-10-29).
- Docker's `awslogs` page (read 2026-10-29): `awslogs-group` is required; the stream defaults to
  the container ID; with no region set, on EC2 "the driver uses the instance's region";
  credentials come from "the Amazon EC2 instance profile" when the daemon runs on EC2; the driver
  needs `logs:CreateLogStream` and `logs:PutLogEvents`; `awslogs-create-group` defaults to
  `false`.
- Docker's dual logging page (read 2026-10-29): when a driver cannot read logs back, Docker
  "automatically enables dual logging", a local cache of 5 files of 20 MB each per container,
  compressed when rotated. `docker logs`, and so `docker compose logs`, keep working.
- Docker's logging configuration page (read 2026-10-29): delivery is `blocking` by default;
  `non-blocking` keeps a per-container buffer, `max-buffer-size` defaults to 1 MB, and "When the
  buffer is full, new messages will not be enqueued."
- Docker 29.1.3's driver source (`daemon/logger/awslogs/cloudwatchlogs.go` at tag
  `docker-v29.1.3`, read 2026-10-29): the region comes first, from `awslogs-region`, then
  `AWS_REGION`, then IMDS, and a failed lookup fails the container's start in both modes. Then, in
  `non-blocking` mode, the stream is created by a background goroutine that retries with a
  backoff of up to 32 s and logs "Error while trying to initialize awslogs" to the daemon, so
  the container starts even when CloudWatch refuses. In `blocking` mode a failed creation fails
  the start.
- The driver runs inside the Docker daemon on the host, so it reaches the role's credentials
  through IMDS, and the hop limit that keeps containers away from them does not stand in its way.
- Compose merging (measured 2026-10-29 with Docker Compose v5.6.0 on the Mac): when an override
  file names another `logging.driver`, its `options` replace the base file's. A base `json-file`
  block with `max-size` and `max-file` plus an `awslogs` override gives `awslogs` with only the
  override's three options.

### 1.4 Pulumi and AWS

- `pulumi` 3.268.0 and `pulumi-aws` 7.50.0 (the AWS project's lock, introspected 2026-10-29):
  `cloudwatch.LogGroup` takes `name`, `retention_in_days`, `log_group_class`, `skip_destroy`,
  `kms_key_id` and `tags`; `cloudwatch.QueryDefinition` takes `name`, `log_group_names` and
  `query_string`. `LogGroup.arn` drops the `:*` suffix the API adds, "for greater compatibility
  with other AWS services" (its docstring), so a policy over the streams appends it.
- CloudWatch Logs encrypts every log group at rest: "Log group data is always encrypted in
  CloudWatch Logs", with AES-GCM by default and a KMS key optional (CloudWatch Logs user guide,
  "Encrypt log data in CloudWatch Logs using AWS Key Management Service", read 2026-10-29).
- Prices for eu-west-1 from the AWS Price List API (`AmazonCloudWatch`, 2026-10-29): ingestion in
  the Standard class 0.57 USD per GB, storage 0.03 USD per GB-month, Logs Insights 0.0057 USD per
  GB scanned, Live Tail 0.01 USD per minute. The pricing page's free tier: "5 GB Data (ingestion,
  archive storage, and data scanned by Logs Insights queries)" a month.
- The account (`aws freetier get-account-plan-state`, 2026-10-29): plan `FREE`, `ACTIVE`, 159.36
  USD of credits left, ending 2027-03-28.

### 1.5 How much the web writes

Measured 2026-10-29 by formatting lines with the real `FormatoJSON`: a `web.peticion` line is
245 bytes; a `chat.pregunta` line averages 654 bytes over the 87 questions of
`src/boe_agent/datos/preguntas_demo.csv` with their reference SQL, 1,037 at most. A page view
writes one `web.peticion` (the CSS is inline, so a page is one request); a question writes a
`web.peticion` and a `chat.pregunta`. The chat stops at 500 questions a day
(`web/cupo.py`, `POR_DIA`). At that cap every day for a month, with four page views per five
questions and the instance on around the clock, the web writes 16.2 MB, 0.32% of the free 5 GB.
Without the free tier that month would cost about one cent.

## 2. Shape

```
web (stderr) --> dockerd, awslogs driver, non-blocking --> CloudWatch Logs /boe-demo/web
                      |                                    one stream per container
                      +--> local cache, 5 x 20 MB --> docker compose logs web
                                                         (boot script, demo.sh registro)
```

The switch decides whether `web` is created with the `awslogs` driver or with the rotated
`json-file` one. Docker restarts a container with the settings it was created with, so the
choice holds across `demo.sh apagar` and `demo.sh encender` without anything re-reading it.

## 3. Alternatives considered

- The CloudWatch agent on the host, tailing Docker's `json-file` logs. It would leave the
  container untouched and could ship the first-boot log too. It means installing and configuring
  another package at boot, and each app line arrives wrapped inside Docker's own JSON as a string,
  so Logs Insights would not discover its fields. The owner chose the web log only, which removes
  its one advantage.
- Shipping from the app with an AWS client. A new runtime dependency, and the container
  cannot reach the role's credentials by design (§1.2).
- A Pulumi setting as the switch. The setting would reach the instance through `user_data`,
  and any change there replaces the instance: a whole new first boot, with the copy restored and
  the model rebuilt.
- Removing the role's write permission as the switch. With `non-blocking` delivery `web` keeps
  running, but Docker retries the stream forever and drops the lines (§1.3): an off position that
  looks like a fault in the daemon's log, with a `pulumi up` each way.

## 4. What Pulumi adds (`despliegue/aws/infra.py`)

| Resource | Shape |
|---|---|
| `cloudwatch.LogGroup` `web` | `name=GRUPO_REGISTRO` (`"/boe-demo/web"`, a module constant), `retention_in_days=90`, the Standard class, no `skip_destroy`, so `pulumi destroy` deletes it; no KMS key (§1.4) |
| `iam.RolePolicy` `escritura-registro` | one statement: `logs:CreateLogStream` and `logs:PutLogEvents` on the group's ARN followed by `:*`, which covers the group and its streams; no `logs:CreateLogGroup`, since Pulumi creates the group and `awslogs-create-group` stays `false` |
| five `cloudwatch.QueryDefinition`s | each with `log_group_names=[the group's name]`; their `name`s start with `boe-demo/`, which the console shows as a folder (below) |

The stack gains one output, `grupoRegistro` (the group's name), which `demo.sh eventos` reads the
way it reads `idInstancia` and `region`. The instance's `depends_on` gains the new policy, as it
has the bucket policy, so the first boot's lines arrive from the start and not after the
driver's retries.

The five saved queries cover the demo board of the event log design (§4, board 3):

```
boe-demo/preguntas
fields @timestamp, resultado, segundos, intento
| filter evento = "chat.pregunta"
| stats count(*) as preguntas, pct(segundos, 50) as p50, pct(segundos, 95) as p95 by resultado, bin(1d)

boe-demo/peticiones
filter evento = "web.peticion"
| stats count(*) as peticiones, pct(ms, 95) as p95_ms by ruta, estado

boe-demo/errores
fields @timestamp, evento, ruta, estado, excepcion
| filter level = "ERROR"
| sort @timestamp desc

boe-demo/rechazos
filter evento = "chat.rechazo"
| stats count(*) as rechazos by motivo, bin(1h)

boe-demo/arranques
fields @timestamp, modelo, huella, prompt_en_el_modelo, arranque_s, listas_s
| filter evento = "web.listo"
| sort @timestamp desc
```

`boe-demo/arranques` says which model and prompt fingerprint served each period, which is what a
comparison of models on the instance needs, and how long each boot took (`arranque_s`) and how much
of that was the closed lists (`listas_s`), which is what the first deploy must report. *(Until §91
`web.listo` carried a `periodo` list, which this query left out because Logs Insights flattens a JSON
array into numbered fields. The event now carries only the list's length, `periodo_lineas`.)*

## 5. What changes on the instance

### `despliegue/compose.cloudwatch.yml`

A new third override, applied only while the switch is on:

```yaml
services:
  web:
    logging:
      driver: awslogs
      options:
        awslogs-group: /boe-demo/web
        awslogs-region: ${BOE_DEMO_REGION:?falta BOE_DEMO_REGION en claves.env}
        mode: non-blocking
        max-buffer-size: 1m
```

The region is explicit because the lookup Docker does without it is the one step that can stop
`web` from starting (§1.3); the boot script writes `BOE_DEMO_REGION` into `claves.env`, and
Compose refuses the file with that message if it is missing. `non-blocking` because the default
would stall the web's writes, and so its requests, while CloudWatch is slow, and would keep `web`
from starting when the stream cannot be created; a full buffer drops lines instead. The group's name is written here and in `infra.GRUPO_REGISTRO`, and a test ties the two.

### `despliegue/compose.aws.yml`

It gains `logging: {driver: json-file, options: {max-size: 10m, max-file: "5"}}` on `db`,
`ollama` and `web`. With the third file the `web` block becomes the `awslogs` one with its own
options only (§1.3).

### `despliegue/aws/compose.sh`

A new script, the one definition of the demo's `docker compose` command
on the instance. It reads `/opt/boe-demo/cloudwatch`, which holds `si` or `no`; a missing file
reads as `si`, the default. Any other content stops it with exit 2 before calling Docker. It
runs `docker compose --env-file /opt/boe-demo/claves.env -f despliegue/docker-compose.demo.yml
-f despliegue/compose.aws.yml`, plus `-f despliegue/compose.cloudwatch.yml` when the flag says
`si`, from `/opt/boe-demo/repo`, with its own arguments passed on untouched. The boot script,
`demo.sh` and the runbook's `$C` all call it. That matters because any later `up` through a
command with a different set of files would recreate `web` with other log settings.

### `arranque.sh.plantilla`

Before its first compose call the boot script writes `si` to
`/opt/boe-demo/cloudwatch` if the file does not exist, so a re-run keeps an owner's `no`. It
adds `BOE_DEMO_REGION=$REGION` to `claves.env` when it creates that file. Every
compose call goes through `compose.sh`. The one-off `run --rm web … comandos.modelfile`
container gets the same log settings, so with shipping on its output lands in its own short
stream: the Modelfile, which is the prompt (the repository's rules and examples, and the schema
read from the copy's catalog), and the `ollama create` line. Nothing in it comes from a visitor.

### `demo.sh`

- `cloudwatch si|no`: a missing or other argument prints the usage and exits 2 before asking
  Pulumi or AWS anything, as `tunel` does with a bad port. With the instance not `running` it says
  to run `demo.sh encender` first and exits 1. Otherwise it writes the flag over SSM and, if the
  boot has already created `web`, runs `compose.sh up -d web` in the same command. If `web` does
  not exist yet it touches no container: the boot reads the flag when it creates `web`, and a boot
  that stopped picks it up when run again (runbook, «Si el primer arranque se para»). With
  `/opt/boe-demo/LISTO` present it then waits for the web to answer with the same loop as
  `encender` (shared, not copied); without it, it says the first boot has not finished. A flip
  while the boot waits for `modelo … listo` recreates `web`, and the boot's wait reads the new
  container's log. `up -d web` recreates `web` only when its
  settings changed, so flipping to the state it is already in does nothing. Flipping takes the
  web down for about a minute, or up to about 4 minutes when Ollama has unloaded the model (a cold
  load and warm-up measured 224.9 s on this instance, `hechos-medidos.md`, 2026-10-25).
- `estado`: with the instance running, also prints the flag as the wrapper reads it and the log
  driver the running `web` was created with (`docker inspect` of its `HostConfig.LogConfig.Type`),
  in the same SSM command as today's check, and says so when the two disagree. The driver is
  what ships; the flag is only what the next `up` will use.
- `eventos [desde]`: `aws logs tail <grupoRegistro> --follow --since <desde> --format short`,
  `desde` defaulting to `1h`. It reads CloudWatch, so it works while the instance is stopped.
- `registro` and the compose command it runs over SSM switch to `compose.sh`; what it shows stays
  the same, because dual logging keeps `docker compose logs web` working either way.

### If CloudWatch refuses the stream

A missing permission, a wrong group name or CloudWatch Logs down in the region leave the demo
running: in `non-blocking` mode `web` starts anyway, Docker keeps retrying the stream, and the
lines wait in the 1 MB buffer until it fills and then drop (§1.3). The cost is a silent gap in
the central log. `demo.sh eventos` shows nothing new, and `journalctl -u docker` on the instance
shows "Error while trying to initialize awslogs". `demo.sh cloudwatch no` stops the retries. With
the region written in the file, nothing on the CloudWatch side can stop `web` from starting.

### `despliegue/aws/LEEME.md`

`C=/opt/boe-demo/repo/despliegue/aws/compose.sh` replaces the two
lines that build `$C`; `pulumi preview`'s comment counts 18 resources where it says eleven
(`LEEME.md`, step 5); a short section on the switch, `eventos`, the saved queries, and the
warning that flipping the switch restarts the web, so not during a demo; the teardown check
gains `aws logs describe-log-groups --log-group-name-prefix /boe-demo`.

## 6. Privacy

What reaches CloudWatch is the `web` container's output, the same text `docker compose logs web`
shows on the instance today. The JSON events keep the event log design's rules (§2 there): no
database row, no query string, the question and the SQL masked. The non-JSON lines of §1.1 go
too, since Docker cannot filter lines. A failed start's message can quote a psycopg error, and
the event log design keeps psycopg messages out of events because one can carry the DSN. Until
now such a line stayed on the instance's disk. With shipping on, it is kept 90 days in the
account's CloudWatch, encrypted at rest (§1.4) and readable by whoever can read the account's
logs, today the owner's IAM user alone.

The `db` container stays out (DC-1). By default Postgres logs the text of any statement that
fails, and the chat's statements are model-generated SQL built from visitors' questions, never
masked there.

## 7. Cost

At the chat's daily cap the web writes 16.2 MB a month (§1.5), well inside the 5 GB free tier.
On the Free plan nothing is billed in any case: usage beyond the always-free allowances comes out
of the credits. The log group, the policy and the saved queries cost nothing while the switch is
off. The stack's budget and its alerts stay as they are.

## 8. Testing (no AWS needed)

- Pulumi mocks (`tests/test_infra.py`): the exact resource list grows by the log group, the
  write policy and the five queries; the group is named `infra.GRUPO_REGISTRO`, keeps 90 days and
  has no `skip_destroy`; the write policy allows exactly `logs:CreateLogStream` and
  `logs:PutLogEvents` on `<group ARN>:*`; the bucket policy and the SSM attachment are unchanged;
  each query names the group and its event; the instance depends on the write policy; the outputs
  include `grupoRegistro`. The mocks give the group an ARN, as they give the bucket one.
- The compose merge (`tests/test_compose.py`, `docker compose config`): with the third file,
  `web` logs through `awslogs` with exactly the group `infra.GRUPO_REGISTRO`, `mode:
  non-blocking` and `max-buffer-size: 1m`, and `db` and `ollama` through `json-file` 10 MB × 5;
  without it, all three through `json-file` 10 MB × 5. With the third file and no
  `BOE_DEMO_REGION`, `config` fails naming the variable. The existing checks (ports on 127.0.0.1,
  restart policies, memory limits) hold on both merges.
- The wrapper (new tests, a fake `docker` on `PATH` that records its arguments, a temporary
  root in place of `/opt/boe-demo`): flag `si` and a missing flag give three files, `no` gives
  two, anything else exits 2 without calling `docker`; `--env-file` comes first and an argument
  with spaces arrives as one.
- The boot script (`test_arranque.py`, `test_arranque_en_ubuntu.py`): a first run writes
  `si`, a re-run over an existing `no` keeps it; `claves.env` carries `BOE_DEMO_REGION`; no
  `docker compose` call is left in the script but the `docker compose version` install check.
  The Ubuntu harness's fake `git clone` creates only `.git` today, so it must also put the real
  `compose.sh` and the compose files in the fake repository, or every scenario fails.
- `demo.sh` (`test_scripts.py`, the existing fake `aws` and `pulumi`): `cloudwatch` with no or
  a bad argument prints the usage and calls nobody; stopped instance, exit 1 and no
  `send-command`; without `LISTO`, the flag is written and no `up` runs; with it, `si` and `no`
  send the flag write and `compose.sh up -d web`, then wait as `encender` does; `estado` prints
  the flag and the driver, with a mismatch said, still in four `aws` calls (the existing test
  counts them); `eventos` calls
  `aws logs tail` with the group from the stack output, `--follow` and `--since 1h` by default.
  `grupoRegistro` is read inside `eventos` only: the existing test counts two `pulumi` calls, and
  a stack deployed before this unit has no such output, so reading it at the top would break
  every command until `pulumi up`. The `ejecutar` mode of the fake `aws` rewrites only the first
  `/opt/boe-demo/repo` today; `registro`'s test needs `compose.sh`, the flag and `claves.env`
  under the temporary instance as well.
- Every new behaviour's test gets a mutation check before the unit's PROGRESS section, as the
  unit workflow requires.
- The root suite: this unit touches `despliegue/`, so the full root suite runs too
  (`pruebas.md`), besides `uv run pytest` inside `despliegue/aws/`.

## 9. Overlap with the RDS design

`2026-10-29-demo-aws-rds-design.md`, written the same day by another session and untracked in
the main checkout when this was written, moves the database to RDS. It changes the same files:
`infra.py` and the exact resource list in `test_infra.py`, `compose.aws.yml`, the boot script,
`demo.sh` and the runbook. Neither design needs the other. Whichever lands second takes the
other's version of those files and adds its own pieces on top. The switch and the wrapper do not
depend on where the database runs: the RDS design's boot calls go through `compose.sh` like the
rest, and the `db` rotation line goes away with the `db` service if that design removes it. This
design does not edit that document.

## 10. Done when

1. The AWS project's suite and the full root suite pass offline.
2. `pulumi preview` lists the log group, the write policy, the five queries, the instance's
   replacement (its `user_data` carries the new commit) and the `codigo` object's update (the
   new bundle), and nothing else changes.
3. On the new instance, `docker info --format '{{.Plugins.Log}}'` lists `awslogs`: Ubuntu builds
   its own `docker.io`, and no document read for this design says that build keeps the driver.
4. After the owner's `pulumi up` and `demo.sh encender`, `demo.sh eventos` shows the `web.listo`
   line, and a question asked through the tunnel shows up there as `chat.pregunta` and in
   `boe-demo/preguntas`.
5. `demo.sh cloudwatch no`: the web answers again; `estado` shows the flag `no` and the driver
   `json-file`; a new question does not reach CloudWatch but does show in `demo.sh registro`;
   after `apagar` and `encender`, `estado` still shows both.
   `demo.sh cloudwatch si` brings shipping back.
6. `pulumi destroy` also removes the log group and the saved queries, and the runbook's teardown
   check shows none left.

## 11. What this does not do

- The first-boot log, Ollama's log and the `db` log stay on the instance (DC-1).
- The ingestion commands run on the Mac do not reach CloudWatch; that would be its own unit.
- No metric filters or alarms: an alarm needs an SNS topic, and the stack's alerts are the
  budget's emails.
- No dashboard beyond the saved queries, and no KMS key of its own.

## 12. The owner's steps

`despliegue/aws/preparar.sh`, then `pulumi up` (it replaces the instance, as any code change
does), then the checks of §10.3 to §10.6. `pulumi up` comes before using the new `demo.sh`: the
Mac runs the merged `demo.sh`, which calls `compose.sh` on the instance, and an instance booted
from an older commit has no `compose.sh`, so `registro`'s web half and `cloudwatch` would fail
there.
