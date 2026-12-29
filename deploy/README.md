# Running the demo and the scheduled pipeline

This page covers three things on a Mac: the demo's copy of the database on `127.0.0.1:5434`, the packaged demo (web and copy), and the scheduled pipeline that keeps the data current. The AWS version of the demo is in [aws/README.md](aws/README.md). How the pages and the chat work is in [web-demo.md](../docs/web-demo.md) and [chat.md](../docs/chat.md), and what each pipeline phase does is in [pipeline.md](../docs/pipeline.md).

## The demo copy (127.0.0.1:5434)

The demo reads a copy of the development database (5433), never 5433 itself. The copy is restored from a `pg_dump` on the first start of an empty volume, and carries the two roles of `demo_roles.sql`.

### Make the dump

This only reads 5433.

```bash
mkdir -p deploy/data
docker exec boe-agent-db-1 pg_dump -Fc --exclude-table=chunk --no-privileges -U boe -d boe > deploy/data/boe_demo.dump
```

It leaves out the `chunk` table and all privileges. Once `pipeline_role.sql` has granted rights to `boe_pipeline` on 5433, a dump that keeps privileges does not restore into 5434, where that role does not exist. `deploy/initdb/10-restore.sh` uses `--exit-on-error`, so the start would fail after `down -v` had already deleted the copy that was serving.

`deploy/data/` is not under version control.

### Start and stop

```bash
docker compose -f deploy/docker-compose.demo.yml up -d db
docker compose -f deploy/docker-compose.demo.yml ps     # wait for "healthy"
docker compose -f deploy/docker-compose.demo.yml stop
```

The dump must be in `deploy/data/` before the first `up`, or the restore fails. `down` without `-v` removes the container and keeps the data.

`healthy` arrives when the restore and the roles have finished. Health check failures in the first 10 minutes (`start_period`) do not count, because the restore with the stored figures took about 350 s on the real copy (2026-12-28). If it never arrives, `docker compose -f deploy/docker-compose.demo.yml logs db` says why.

The restore also recomputes the `mv_` materialized views on the restored rows. Those are the figures that the metrics and coverage pages read when no period is given. If any view is left unfilled, the start fails.

### Rebuild from scratch

Needed after a new dump or a change to `demo_roles.sql`, because the scripts in `initdb/` only run on an empty volume.

```bash
docker compose -f deploy/docker-compose.demo.yml down -v
docker compose -f deploy/docker-compose.demo.yml up -d db
```

`down -v` deletes only the demo's volume (`boe-demo_boe_demo_pgdata`), never the one behind 5433.

If an `initdb/` script fails, the volume is no longer empty and a later `up` does not run the scripts again, so the copy can report `healthy` while half built. Run `down -v` again. (This comes from reading the code and has not been tried.)

A copy that already has data keeps the roles of the file it started with. To give it new roles and limits, either run `down -v` and `up`, or run the script inside the `db` container:

```bash
docker compose -f deploy/docker-compose.demo.yml exec db bash /deploy/demo_roles.sh
```

Compose mounts the whole `deploy/` folder at `/deploy` and not single files. A single file mount keeps showing the old file once git rewrites it.

### Connections

- Pages: `postgresql://boe_demo_pages:boe_demo_pages@localhost:5434/boe`
- Chat: `postgresql://boe_demo_chat:boe_demo_chat@localhost:5434/boe`

Change the default passwords with `BOE_DEMO_ADMIN_PASSWORD` (the owner, `boe`), `BOE_DEMO_PAGES_PASSWORD` and `BOE_DEMO_CHAT_PASSWORD`, before the first start.

## The chat's limits

All are optional. `commands.web` reads them at start (`commands.evaluate_questions` also reads `BOE_DEMO_MAX_COST`), and a malformed value makes it exit 2 and name the variable. In the packaged demo, `docker-compose.demo.yml` passes them to `web`: set them in the shell before `up`. Unset, they arrive empty, which means the default.

| Variable | Default | Limits |
|---|---|---|
| `BOE_DEMO_MAX_COST` | `10000000` | A query from the model whose estimated plan cost is higher does not run. `0` turns the gate off |
| `BOE_DEMO_QUESTIONS_PER_MINUTE` | `6` | Questions per address in a sliding minute |
| `BOE_DEMO_QUESTIONS_PER_DAY` | `500` | Questions from everyone in a UTC day |
| `BOE_DEMO_IP_HEADER` | empty | The header to read the client address from (`X-Forwarded-For`). Empty counts the connection's address |

Set `BOE_DEMO_IP_HEADER` only behind a trusted proxy. The first value of the header is read, so the proxy must overwrite the header with the address it sees and not append to what the client sent. If it appends, the client writes its own value and changes address at will. The daily limit and the single model slot still count.

One question at a time reaches the model. A second one gets a 503 with `Retry-After: 5`.

`BOE_TRACES_ENDPOINT` (empty by default) is separate. When set, every model call leaves an OpenTelemetry trace with the full question, prompt and SQL in the local Phoenix it points to:

```bash
docker run --rm -d --name phoenix -p 127.0.0.1:6006:6006 arizephoenix/phoenix:latest
```

The endpoint is `http://127.0.0.1:6006/v1/traces` and it needs the `traces` extra, which `uv sync --extra dev` brings. Use it for development and evaluation only. No compose file passes it, and it must never be set where visitors type, because the event log stores no typed text unmasked and a trace would.

## The packaged demo (web and copy)

`web` is the image of `deploy/Dockerfile`, with no data or model inside. It listens on `127.0.0.1:8000`, waits for `db` to be healthy and reads only the connection strings of the two roles. The model is the Mac's Ollama, reached at `host.docker.internal:11434`, because Docker on macOS does not see the GPU. That Ollama must accept connections from Docker and have the model downloaded.

```bash
docker compose -f deploy/docker-compose.demo.yml up -d --build
docker compose -f deploy/docker-compose.demo.yml logs web | tail -5   # wait for "model ... ready"
```

### The model

The model is `boe-demo-gemma4:dff07ba652ba`: gemma4 with the demo's prompt baked in, so the web sends only the question. `BOE_DEMO_MODEL` changes it. If the model does not exist in the Mac's Ollama, `web` exits 2 and names it. Create it with the copy running:

```bash
BOE_DEMO_CHAT_DSN=postgresql://boe_demo_chat:boe_demo_chat@localhost:5434/boe uv run python -m boe_agent.commands.modelfile gemma4:latest > "$TMPDIR/Modelfile"
ollama create boe-demo-gemma4:dff07ba652ba -f "$TMPDIR/Modelfile"
```

The tag is the fingerprint of the prompt. When the schema, the rules or the examples change, the fingerprint changes, `web` refuses to start with the old model (exit 2) and you have to bake a new one. With an empty volume, the first `up` restores the dump and applies the roles before `web` starts.

### When the code or the data changes

| What changed | Do |
|---|---|
| Only the prompt's rules or examples | Bake the new model. The same copy serves |
| What the chat's views expose, with no migration | Rebuild the pipeline image, re-apply the roles, bake, restart the web (below) |
| A migration | Apply it on 5433, rebuild what it needs there, take a new dump, then `down -v`, `up -d db`, bake, `up -d --build web`. An old copy does not get the new roles, and the previous model no longer starts |

To change roles without a new copy, with this commit checked out where the demo was built from:

1. Rebuild `boe-pipeline:pinned` from this commit ("Build the image" below). The image carries its own `demo_roles.sql`, and an older one restores the old grants when it publishes.
2. Stop the web and apply the roles again:

   ```bash
   docker compose -f deploy/docker-compose.demo.yml stop web
   docker compose -f deploy/docker-compose.demo.yml up -d db
   docker compose -f deploy/docker-compose.demo.yml exec db bash /deploy/demo_roles.sh
   ```

3. Bake the new model, as above.
4. Bring the web up with `docker compose -f deploy/docker-compose.demo.yml up -d --build web`. If the web runs from a local launch configuration instead, stop it there in step 2 and give its `BOE_DEMO_MODEL` the new fingerprint.

The web does not need a restart when a run or a restore changes the copy. A request lets it look, at most once a minute and on a background thread, at the copy's stamp (the server's start, the database's oid and the newest run). If it changed, the web reads the period block, the closed lists and the buyers' NIFs again, and logs it. If that read fails it logs the failure, and the wait before the next try doubles with each failure in a row, up to 32 minutes. A restart is still needed when a migration reaches the copy, because the schema text is inside the baked prompt.

The home and coverage pages show when the last run ended, with what result and up to which day the data are current. The copy must have been restored with a `demo_roles.sql` that lets the pages role read four columns of `runs`. A `pipeline` image older than the web publishes a copy without that grant, and the page says it cannot read the copy's runs. Build both from the same commit.

### Stop

`docker compose -f deploy/docker-compose.demo.yml down` (no `-v`) removes the containers and keeps the copy. `stop web` stops only the web. To unload the model from Ollama:

```bash
curl -s http://localhost:11434/api/generate -d '{"model":"boe-demo-gemma4:dff07ba652ba","keep_alive":0}'
```

## On AWS

The same demo runs on a free plan instance, with qwen2.5-coder 3b instead of gemma4 and `compose.aws.yml` on top of this compose file (plus `compose.cloudwatch.yml` when log shipping is on): [aws/README.md](aws/README.md).

## The pipeline by hand

`python -m boe_agent.commands.pipeline` is the scheduled run against 5433: each source's daily window, the weekly phase when due, projection, recomputes and a row in the `runs` table. It applies no migration and exits 2 if the schema is not the one the code expects. You can run it by hand, or let the Mac schedule it (next section). Every step below is the owner's.

1. Take a dump of 5433 by hand, as step 1 of [loading-months.md](../docs/loading-months.md) says. It goes first, because the useful dump is the one from before a migration.

2. Apply any pending migration on 5433. `open_for_writing()` applies all of them, and an applied migration is frozen for good, so the owner decides:

   ```bash
   BOE_AGENT_DSN=postgresql://boe:...@localhost:5433/boe uv run python -c "from boe_agent.db.writing import open_for_writing; open_for_writing().close()"
   ```

3. Create the role `boe_pipeline`. Run the script as the owner of the `migrations` table (`boe` on 5433), a member of it, or a superuser. The script sets no password, and it fails if the role would end up able to create in `public`, write `migrations`, or `DELETE` or `TRUNCATE` any table. The owner sets the password by hand:

   ```bash
   docker exec -i boe-agent-db-1 psql -v ON_ERROR_STOP=1 -U boe -d boe < deploy/pipeline_role.sql
   docker exec -it boe-agent-db-1 psql -U boe -d boe -c '\password boe_pipeline'
   ```

4. Run the image from the repository root. You first need the image `boe-pipeline:pinned` and the environment file `~/.config/boe-agent/pipeline.env`, both described below ("The environment file" and "Build the image"). The run takes its backup with `pg_dump` 16 and publishes with the roles in `/app/deploy/demo_roles.sql`, and the Mac has neither, so it runs inside the image. If a variable is missing from the file, it exits 2 before connecting.

   ```bash
   docker run --rm --name boe-pipeline --env-file ~/.config/boe-agent/pipeline.env -v "$PWD/deploy/data:/data" boe-pipeline:pinned
   ```

   This is the container name the wrapper uses, so Docker will not let a manual run and a scheduled one overlap silently. With the launchd job installed, `launchctl kickstart -k gui/$UID/es.boe-agent.pipeline` does the same and also posts the notification.

   The other form, `uv run python -m boe_agent.commands.pipeline`, is the exception. It needs the PostgreSQL 16 client on `PATH`, the roles file at `/app/deploy/demo_roles.sql`, and four variables: `BOE_AGENT_DSN`, `BOE_PIPELINE_COPY_DSN`, `BOE_PIPELINE_IMAGE` and `BOE_PIPELINE_DATA`.

5. If the very first run does not finish and leaves no row (the `runs` table is still empty, and `alert.txt` says it did not finish, unless the process died before writing it), project by hand the days it fetched. Nothing else will: the next run reads the raw store only from its own start, the BOE days are already `done`, and a BDNS day that did not change stores no new page. The run's output has one line for each day it fetched, and each source is projected from the first to the last of its days:

   ```bash
   BOE_AGENT_DSN=postgresql://boe:...@localhost:5433/boe uv run python -m boe_agent.commands.project FROM TO
   BOE_AGENT_DSN=postgresql://boe:...@localhost:5433/boe uv run python -m boe_agent.commands.project_boe FROM TO
   ```

The first run also does the weekly part, a deep BDNS re-sweep from the queue's first day to 180 days before yesterday. That is one probe per day of the range, about 540 on 2026-12-21 and one more each day, so it takes longer than a daily run.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | The run ended up to date and neither repairing the local copy nor publishing failed |
| 1 | It ended incomplete, failed or at a hard stop, or up to date with one of those two failures, or an exception cut it outside a step |
| 2 | It refused to run: a variable is missing, an argument was given, or the schema is not the expected one |
| 3 | Another run holds the lock |

## The pipeline on the Mac

A launchd job, `es.boe-agent.pipeline`, runs the wrapper `deploy/mac/pipeline.sh` every day at 09:00 (and when installed). The wrapper waits for Docker to answer and for `boe-agent-db-1` to be `healthy`, runs the image `boe-pipeline:pinned` and posts the image's `alert.txt` to Notification Center.

In order, the run repairs the 5434 copy if a database swap was left half done by a crash or with the old database not yet dropped, backs up 5433 (if that fails the run ends failed and writes nothing but its row), runs each source's daily window, projects, recomputes, and checks its publication gate. When the gate allows publishing, it replaces `deploy/data/boe_demo.dump` and rebuilds the 5434 copy beside the serving one, renaming it into place at the end.

Installing it is the owner's decision: it is the standing permission for a run that sends requests and writes.

### The environment file

It lives outside the repository with mode 600. The wrapper refuses, with exit 69, to read one with another mode. The default is `~/.config/boe-agent/pipeline.env`, and `BOE_PIPELINE_ENV_FILE` changes it. It holds only the two connection strings, with no quotes and no `export` because `docker run --env-file` reads it, and with `host.docker.internal` as the host since the run is inside a container:

```bash
mkdir -p ~/.config/boe-agent
cat > ~/.config/boe-agent/pipeline.env <<'END'
BOE_AGENT_DSN=postgresql://boe_pipeline:<password>@host.docker.internal:5433/boe
BOE_PIPELINE_COPY_DSN=postgresql://boe:<admin_password>@host.docker.internal:5434/postgres
END
chmod 600 ~/.config/boe-agent/pipeline.env
```

The image sets `BOE_PIPELINE_DATA=/data`, and `BOE_PIPELINE_IMAGE` to the commit it was built from. The wrapper mounts `deploy/data` at `/data`. The role and the migrations are steps 2 and 3 of "The pipeline by hand".

The 5434 copy needs its `boe` database, which the demo compose creates on its first start ("The packaged demo"). Without it every run fails the swap, reports the error for the local copy and publishes nothing. 5434 counts as not answering only if nothing listens on its host and port, as when the owner stops it on purpose. The run then publishes only the dump, leaves a line in its report, keeps its exit code, and adds an alert that the local copy is stopped. The alert is marked new only when the previous run did not have it, so you hear once per stop, and a connection string that never reaches the copy (`localhost:5434` from inside the container, or a wrong port) does not stay silent for ever. A wrong password, a host name that does not resolve or a missing database is not a stop: it is a failure with its own alert and exit 1.

### Build the image

The image comes from a chosen commit, not from the working tree:

```bash
git archive <commit> | docker build --target pipeline --build-arg COMMIT=<commit> -t boe-pipeline:<commit> -f deploy/Dockerfile -
docker tag boe-pipeline:<commit> boe-pipeline:pinned
```

The wrapper always runs `boe-pipeline:pinned`. Changing version means repeating `docker tag`.

### Install and uninstall

The plist has two markers, `@REPOSITORY@` (the root of this repository) and `@LOGS@` (the log directory). The `sed` uses `$PWD`, so run it from the repository root. The path must not contain `&`, `|` or `<`, which the `sed` substitution and the plist's XML would read as syntax. launchd does not create the directory of `StandardOutPath`, so create it before `bootstrap`:

```bash
mkdir -p ~/Library/Logs/boe-agent
sed -e "s|@REPOSITORY@|$PWD|" -e "s|@LOGS@|$HOME/Library/Logs/boe-agent|" deploy/mac/es.boe-agent.pipeline.plist > ~/Library/LaunchAgents/es.boe-agent.pipeline.plist
launchctl bootstrap gui/$UID ~/Library/LaunchAgents/es.boe-agent.pipeline.plist
```

The plist sets `RunAtLoad`, so `bootstrap` starts a run at once. To reinstall after editing the plist, remove it first, because `bootstrap` of a loaded label fails. To remove it:

```bash
launchctl bootout gui/$UID/es.boe-agent.pipeline
rm ~/Library/LaunchAgents/es.boe-agent.pipeline.plist
```

For a first run on demand, without waiting for 09:00, use `launchctl kickstart -k gui/$UID/es.boe-agent.pipeline`. `-k` sends TERM to a running wrapper, which stops its container with `docker stop` before exiting 143 (see "When a run does not finish").

### Where things end up

- The day's log: `~/Library/Logs/boe-agent/pipeline-YYYY-MM-DD.log`, with the image's output. `launchd.log` in the same directory holds what launchd itself writes.
- Backups of 5433: `deploy/data/backups/boe-5433-YYYYMMDDTHHMMSSZ.dump`. Each is read in full before it takes its name, and the last seven are kept. Rotation only touches names of that form, never a dump you named by hand, and never deletes the one just written. A `.partial` left by a dead run is removed before the next backup.
- `deploy/data/boe_demo.dump` (no `chunk`, no privileges) and `deploy/data/alert.txt`.

The wrapper's exit code:

| Code | Meaning |
|---|---|
| 0 | Up to date |
| 1 | Any other result except refusal, or an up to date run whose repair or publication failed |
| 2 | Refused: schema or a missing variable |
| 3 | Another command held the lock |
| 69 | The wrapper refused: environment file missing or with another mode, Docker or the 5433 database not ready after `BOE_PIPELINE_WAIT` seconds (300 by default), or a numeric variable that is not a valid integer |
| 124 | The run passed its deadline and the wrapper stopped it |
| 128 + signal | The wrapper received a signal and stopped the container (143 TERM, 130 INT, 129 HUP) |

Notifications for 2, 3 and for another code with no alert name the code. Those for 69 give the reason without the number. A manual load from [loading-months.md](../docs/loading-months.md) holding the lock makes the 09:00 run exit 3. It does not wait.

### When a run does not finish

launchd starts no other run while the wrapper is alive, so a hung run would silently stop every later one. The wrapper therefore puts a time limit on everything it calls.

- Each probe while waiting (`docker info`, `docker inspect`) gets what is left of `BOE_PIPELINE_WAIT`, and at least five seconds. A Docker that does not answer ends in the 69 refusal with its alert.
- The run gets `BOE_PIPELINE_DEADLINE` one second steps, 21,600 by default, about 6 hours with the Mac awake. The wrapper counts steps and not clock time, so a night with the lid closed does not use up the deadline. On 2026-11-14 a weekly run was estimated at about 1 h 20 min if each request takes the one second the client leaves between two starts. That is a floor, because BDNS's latency per page is unmeasured. If the run's `tallies` show a weekly run over 3 hours, raise the deadline.
- When the deadline runs out, the wrapper notes it in the day's log, runs `docker stop -t 60 boe-pipeline` (the run gets TERM and closes its connection; a session in the middle of a statement keeps the lock until the server notices its client has gone, at most about 10 s later, through `client_connection_check_interval`; after 60 s Docker kills the run), kills its own client if still alive, posts an alert and exits 124. `BOE_PIPELINE_GRACE` changes the 60 s. The plist sets `ExitTimeOut` to 300 so that `bootout` and `kickstart -k` can let that stop finish, and a larger grace needs a larger `ExitTimeOut` too.
- If Docker does not answer `docker stop` either, the alert says `boe-pipeline` may still be running. The next run then fails with code 125 on the container name, with its daily alert, until the owner stops it (`docker stop boe-pipeline`). The wrapper does not remove it itself because a manual run uses the same name.

A run stopped this way has no row in `runs` if it was stopped before writing it (the row is written just before publishing, so a stop during publication leaves it). In both cases nothing needs doing by hand. The next run charges an attempt to the day left `in_progress`, the lock goes with the session, the repair step undoes a half done swap on 5434, and projection reads the raw store from the cut of the last finished projection, so it projects what the stopped run fetched. Only the very first run has no such cut (step 5 of "The pipeline by hand"). Until then the home and coverage pages show the previous run, and say so if the data fall more than two days behind.

Inside the container there are two more limits, so that the run itself records the failure. Each `pg_dump` and `pg_restore` is killed after 1,800 s, which leaves the run failed if it was the backup, or raises a publication alert if it was publishing. The run's sessions wait at most 5 minutes for a lock (`lock_timeout`), so a forgotten `psql` with an open transaction ends in a failed step and not in a hung run.

The sessions also set `client_connection_check_interval` to 10 s. Killing the client of a long statement does not stop the statement: the server keeps running it and holds the run lock until it ends, so every later run would exit 3. With this option the server checks the client every 10 s during a statement, cancels it when the client is gone and releases the lock. It only acts when the client has gone. Another session holding a lock is still the case of `lock_timeout`.

`BOE_PIPELINE_DOCKER_PATHS` is a `:` separated list of places where the wrapper looks for `docker`, in addition to launchd's `PATH` (`/usr/bin:/bin:/usr/sbin:/sbin`). The default, appended at the end, is `/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin`.

### Two things to check on your Mac

- macOS privacy (TCC). If the repository is under Desktop, Documents or Downloads, macOS may refuse to let a LaunchAgent run a script there, with no notification and `Operation not permitted` in `launchd.log`. Give `/bin/bash` full disk access or move the repository. The first `launchctl kickstart` shows which case you are in.
- Freshness of the alert. The wrapper posts `alert.txt` only if its modification time is not earlier than the start of the run, in whole seconds. If the clock of Docker's virtual machine lags the Mac's after a sleep, a new alert can look old and not be posted. The exit code and the log still say what happened.

### Restore a backup by hand

The backup is all of 5433 with its privileges, so its `GRANT` statements name roles. In an empty database the role `boe_pipeline` (and any other role in the dump) must exist first. If it does not, add `-x` to `pg_restore` and lose the privileges:

```bash
docker exec boe-agent-db-1 createdb -U boe boe_restored
docker exec -i boe-agent-db-1 pg_restore -U boe -d boe_restored < deploy/data/backups/boe-5433-YYYYMMDDTHHMMSSZ.dump
```

This restores beside the original and does not touch `boe`. Replacing `boe` with it is the owner's decision, after the manual dump of [loading-months.md](../docs/loading-months.md).
