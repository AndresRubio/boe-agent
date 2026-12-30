# The demo on AWS

One `m7i-flex.large` instance of the free plan, created and removed with Pulumi, with no inbound port at all. You reach it through an SSM tunnel and show the browser on a shared screen. It runs a baked qwen2.5-coder 3b (`boe-demo-qwen25coder3b:<fingerprint>`, the fingerprint of today's prompt). The copy of the database lives in RDS (`db.t4g.micro`, PostgreSQL 16) and sleeps with the demo. The demo's pages and chat are described in [web-demo.md](../../docs/web-demo.md) and [chat.md](../../docs/chat.md), and the local version in [../README.md](../README.md).

You run everything that creates resources or spends money. Commands run from the repository root unless a step says otherwise.

## Once: the account and the Mac

1. The account, as root. The root user is only for this, and afterwards you use an IAM user. IAM Identity Center does not work on the free plan: to give access to the account it needs AWS Organizations, and creating an organization moves the account to the paid plan and ends the credits.
   - MFA on root: account menu (top right), *Security credentials*, *Assign MFA device*.
   - IAM access to billing: account menu, *Account*, *IAM user and role access to Billing information*, *Edit*, turn it on. Without this the IAM user cannot see *Budgets* or *Free Tier*, and only root can change it.
   - The user: *IAM → Users → Create user*, with console access, its own password and the `AdministratorAccess` policy (*Attach policies directly*). No access keys. Note the sign-in URL it shows (`https://<account>.signin.aws.amazon.com/console`).
   - Leave root, sign in with that user at that URL and give it MFA too.

2. The Mac. `aws login` opens the browser, you sign in as the IAM user (not root) and the CLI receives temporary credentials. When the session expires, run `aws login --profile boe-demo` again.

   ```bash
   aws login --profile boe-demo --region eu-west-1
   aws configure set region eu-west-1 --profile boe-demo   # aws login does not save the region
   aws sts get-caller-identity --profile boe-demo          # the Arn ends in :user/<your user>
   ```

3. The free plan and the region. The account must be on the free plan (`FREE`, `ACTIVE`). The command also shows the remaining credits and the day the plan ends, which is the last day the demo can run without moving to the paid plan. The region is Ireland (`eu-west-1`), and `m7i-flex.large` must appear among the free types:

   ```bash
   aws freetier get-account-plan-state --profile boe-demo --region us-east-1
   aws ec2 describe-instance-types --profile boe-demo --region eu-west-1 \
     --filters Name=free-tier-eligible,Values=true --query 'InstanceTypes[].InstanceType'
   ```

4. The tools.

   ```bash
   brew install pulumi/tap/pulumi
   brew install --cask session-manager-plugin
   ```

5. The passphrase and the variables. Pulumi encrypts the state of its two stacks with a passphrase, which lives in a file outside the repository so that neither `pulumi` nor `demo.sh` asks for it each time. **Keep that file** (and the passphrase in your password manager too): without it Pulumi cannot open the stacks and you would have to delete what it created by hand in the console. It never goes into git.

   If the stacks already exist, you already have this file: do not create it again, because a new passphrase does not open them. Point the variable below at the file you have.

   ```bash
   mkdir -p ~/.config/boe-demo
   (umask 077; openssl rand -base64 32 > ~/.config/boe-demo/pulumi-passphrase)
   chmod 600 ~/.config/boe-demo/pulumi-passphrase
   pbcopy < ~/.config/boe-demo/pulumi-passphrase    # paste it into your password manager
   ```

   In every terminal where you use `aws`, `pulumi` or `demo.sh` (best in your `~/.zshrc`):

   ```bash
   export AWS_PROFILE=boe-demo
   export AWS_REGION=eu-west-1                 # the same region as aws:region
   export PULUMI_CONFIG_PASSPHRASE_FILE="$HOME/.config/boe-demo/pulumi-passphrase"
   ```

6. The state bucket. The state of the demo stack lives in a versioned S3 bucket, `boe-agent-estado-pulumi-448703133709`, created first by a separate project, `deploy/aws/state/`. That project's own state stays in `~/.pulumi`, and its settings file `Pulumi.estado.yaml` sits untracked in its folder. Each `Pulumi.yaml` says where its state goes, so `pulumi login` is not needed.

   ```bash
   cd deploy/aws
   uv sync
   cd state
   pulumi stack init estado                    # in ~/.pulumi
   pulumi up                                   # to create: the bucket, its versioning, its
                                               # encryption, its public access block and its
                                               # policy (TLS only), plus the stack's own row
   cd ../../..                                 # back to the root
   ```

   The five resources are protected, so a `pulumi destroy` here refuses ("Remove everything" says how).

7. The demo stack, in that bucket. Also keep `deploy/aws/Pulumi.demo.yaml`: it is not under version control, it holds the region and the passphrase salt (`encryptionsalt`), and without it `pulumi config get aws:region` fails when you remove everything, leaving `AWS_REGION` empty. It lives in the checkout where you create it, so if that is a worktree and you remove it, the file goes too. Copy it to `~/.config/boe-demo/` after every change. It never goes into git.

   ```bash
   cd deploy/aws
   pulumi stack init demo                      # in the state bucket
   pulumi config set aws:region eu-west-1
   pulumi config set correoAvisos <your-email> # budget alerts
   pulumi config set limiteMensualUsd 12       # 10 if unset
   pulumi config set zona eu-west-1a           # zone of database and instance; eu-west-1a if unset
   cp Pulumi.demo.yaml ~/.config/boe-demo/     # again after every `config set`
   cd -                                        # back to the root
   ```

   With 12 USD, a month with everything stopped raises no alert: the instance's disk costs about 2.40 USD and the sleeping database about 2.97, 5.37 in total (computed 2026-10-29), and the first alert fires at 6. The budget counts spending before credits, so it alerts even when credits pay everything. The free plan does not charge the card, and when the credits run out the account stops until it moves to the paid plan.

   The zone must offer `m7i-flex.large` (the command below lists them). Choose it before the first `pulumi up`: changing it later replaces the database, and the next boot restores the copy again.

   ```bash
   aws ec2 describe-instance-type-offerings --region eu-west-1 --location-type availability-zone \
     --filters Name=instance-type,Values=m7i-flex.large --query 'InstanceTypeOfferings[].Location'
   ```

   If `pulumi config` of an existing stack shows no zone or a limit below 12, set both before `pulumi up`:

   ```bash
   cd deploy/aws
   [ -f Pulumi.demo.yaml ] || cp ~/.config/boe-demo/Pulumi.demo.yaml .
   pulumi config set --stack demo limiteMensualUsd 12
   pulumi config set --stack demo zona <a zone from the list>
   cp Pulumi.demo.yaml ~/.config/boe-demo/
   cd -
   ```

## Every deployment

1. The dump, if it is missing or older than the code (this only reads 5433):

   ```bash
   mkdir -p deploy/data
   docker exec boe-agent-db-1 pg_dump -Fc --exclude-table=chunk --no-privileges -U boe -d boe \
     > deploy/data/boe_demo.dump
   ```

2. Prepare the bundle of the committed code. It refuses, saying why, if there are uncommitted changes, if it cannot read the dump (Docker stopped, for instance) or if the dump lacks the last migration:

   ```bash
   deploy/aws/prepare.sh
   ```

3. Look and create. `pulumi` runs from `deploy/aws`.

   ```bash
   cd deploy/aws
   pulumi preview   # to create: the 28 resources (bucket, its access block, two objects, role,
                    # policy attachment, two policies, profile, security group with no inbound,
                    # instance, budget; the database, its group and the role's permission on it;
                    # the seven of the watchdog: two roles, their two policies, the state
                    # machine, the rule and its target; and the log group and its five saved
                    # queries) plus the row of the Pulumi stack itself and, depending on the
                    # version, that of the aws provider
   pulumi up        # the first time it waits for RDS to create the database
   cd -             # back to the root
   ```

4. Start, from the root. The first time takes more than 20 minutes: it installs Docker, builds the web, restores the copy into RDS, downloads qwen (1.9 GB), bakes it and warms it. If `start` gives up first, `logs` says where it is, and `start` again keeps waiting. If it stops for good, see "If the first boot stops".

   ```bash
   deploy/aws/demo.sh start
   deploy/aws/demo.sh logs
   ```

## Measure, the first time

Do this before showing the demo to anyone. Note how long the first `start` took. Then, from the root, set the stack's region and open a session on the instance:

```bash
export AWS_REGION=$(cd deploy/aws && pulumi stack output region)
aws ssm start-session --target "$(cd deploy/aws && pulumi stack output idInstancia)"
```

And there:

```bash
sudo -i
cd /opt/boe-demo/repo
# The demo's only compose command: it reads the CloudWatch switch.
C=/opt/boe-demo/repo/deploy/aws/compose.sh
M=$(sed -n 's/^BOE_DEMO_MODEL=//p' /opt/boe-demo/keys.env)
$C exec -T ollama ollama stop "$M"    # the web left it loaded; this way the load is measured cold
systemd-run --unit=measure-development --collect /bin/bash -c "$C exec -T web uv run --no-sync \
  python -u -m boe_agent.commands.evaluate_questions $M development > /opt/boe-demo/measurement-development.txt 2>&1"
tail -f /opt/boe-demo/measurement-development.txt    # Ctrl-C stops watching; the measurement goes on
```

There are 22 questions, and the run took 22 minutes on 2026-10-25. `systemd-run` detaches it: SSM closes the session after 20 minutes without typing, and the measurement keeps going and ends in the file.

**Measure `development`.** The held out split is scored only once per model and prompt. If you want it for this one, run it once more with `held_out` instead of `development`, and its score stays as the only one for that prompt.

Note the hits, the **warm median** and the maximum (the latency line of the output), and also how long `stop` plus `start` takes to come back. Warm means with the model already loaded: `evaluate_questions` loads and warms it before the first question (the load and warm-up line, which is the cold start) and only then times each one. If the warm median is over 60 s, this instance is not good enough to show, and the choice between a bigger paid instance and another model service comes back to you.

**The demo is left cold when this ends**: `evaluate_questions` unloads the model, and the next question would pay for the load. If you will use the demo before stopping, restart the web, which warms it again, and wait for `model ... ready`:

```bash
$C restart web
$C logs -f web     # "model ... ready" appears after a few minutes; Ctrl-C stops watching
```

If you stop it, there is no need: on start the web warms it by itself.

**Check**: with `deploy/aws/demo.sh tunnel` open, `/` and `/metrics` load at `http://localhost:8080`, and a chat question (`/ask`) comes back with its answer.

**The budget**, after the first day with the instance running: in *Billing → Budgets*, the budget `mensual-…` must show actual spend greater than 0. If it stays at 0 while *Billing → Credits* shows credits spent, excluding credits from the budget does not do what we think and it would never alert. Fix that before relying on it.

### The six database checks

Once, on the first deployment with RDS. Write each result in [measurements.md](../../docs/measurements.md). The first three run in a session on the instance (as in "Measure", with `sudo -i`). The rest run on the Mac from the root.

1. The restore with data. The two timestamps around it give how long it took, and the functions line must say `40 of 40` (on RDS the `REVOKE` statements on `pg_catalog` do not apply, and the chat's guard vetoes them):

   ```bash
   grep -E '^== |pg_catalog functions' /var/log/boe-demo.log
   ```

2. The chat cannot raise its `temp_file_limit`: the first of the two `psql` commands must answer `permission denied to set parameter "temp_file_limit"`. The second counts the functions of `pg_catalog` and must say `3286`, those of plain PostgreSQL 16 (measured 2026-10-30). Another number means RDS adds functions the tests do not see, so look at them before showing the chat.

   ```bash
   . /opt/boe-demo/keys.env
   CHAT="postgresql://boe_demo_chat:$BOE_DEMO_CHAT_PASSWORD@$BOE_DEMO_DB_HOST/boe?sslmode=verify-full&sslrootcert=/opt/boe-demo/rds-ca.pem"
   psql "$CHAT" -c "SELECT set_config('temp_file_limit', '1GB', true)"
   psql "$CHAT" -Atc "SELECT count(*) FROM pg_proc WHERE pronamespace = 'pg_catalog'::regnamespace"
   ```

3. How long the database takes. First the chat's coverage read for grants, with its 30 s limit:

   ```bash
   psql "$CHAT" -c '\timing on' -c "SET statement_timeout = '30s'" \
     -c "SELECT ledger, figure, numerator, denominator, population FROM v_coverage WHERE day_window IS NULL AND ledger = 'grants'"
   ```

   Then the pages, from the Mac with `demo.sh tunnel` open, against those of the Mac copy in [measurements.md](../../docs/measurements.md). The pages role cuts at 30 s: a page over that does not load, and staying with `db.t4g.micro` or going back to a database in Docker is your decision.

   ```bash
   for p in / /metrics /coverage /delays '/dossier?q=Q2866001G'; do
     curl -s -o /dev/null -w "$p %{http_code} %{time_total}\n" "http://localhost:8080$p"
   done
   ```

   And the 22 `development` questions, as above. The run of 2026-10-25, with an earlier prompt, scored 8 of 22 on the first try and 10 with the retry, median 44.2 s, maximum 90.9 s.

4. One full cycle: `stop` leaves both stopped (the database goes through `stopping`; repeat `status` until it says `stopped`), and `start` brings them back. Note how long until ready.

   ```bash
   time deploy/aws/demo.sh stop
   deploy/aws/demo.sh status
   time deploy/aws/demo.sh start
   ```

5. The watchdog. The rule must match an `RDS-EVENT-0154` event of this database (it answers `"Result": true`), and the state machine, started by hand as shown in "The database" below, stops the database when the instance is stopped and leaves it when the instance is running.

   ```bash
   cd deploy/aws
   BASE=$(pulumi stack output --stack demo idBase)
   ARN=$(aws rds describe-db-instances --db-instance-identifier "$BASE" \
     --query 'DBInstances[0].DBInstanceArn' --output text)
   RULE=$(aws events list-rules --name-prefix siete-dias --query 'Rules[0].Name' --output text)
   aws events test-event-pattern \
     --event-pattern "$(aws events describe-rule --name "$RULE" --query EventPattern --output text)" \
     --event "{\"id\": \"1\", \"detail-type\": \"RDS DB Instance Event\", \"source\": \"aws.rds\",
               \"account\": \"123456789012\", \"time\": \"2026-11-01T00:00:00Z\",
               \"region\": \"eu-west-1\", \"resources\": [\"$ARN\"],
               \"detail\": {\"EventID\": \"RDS-EVENT-0154\"}}"
   cd -
   ```

6. One deployment with only code changes, and another with a new copy. After any commit, run `prepare.sh` and `pulumi up` ("Changing the code"): on the new instance, the command of check 1 does not show `restoring the copy into the database`. Then, with a new dump and `pulumi up --replace` ("Only a new copy"), it does show it and the boot reaches `ready`. That also shows that the administrator can still get into `postgres` after `demo_roles.sh` closed it to PUBLIC.

## Changing the model, by hand

The instance holds models of up to about 4 billion parameters quantised to 4 bits, since the Ollama container has 4 GiB (`compose.aws.yml`). `qwen2.5-coder:1.5b`, `qwen2.5-coder:3b`, `llama3.2:3b` and `phi4-mini` fit, for instance. A 7b model would need a bigger, paid instance. Each model takes 2 or 3 GB of the 30 GB disk.

In a session on the instance, with `sudo -i` and `C` as in "Measure". `commands.modelfile` bakes today's prompt into the base model and leaves on stderr the `ollama create` line with the baked name (`boe-demo-<base>:<fingerprint>`):

```bash
cd /opt/boe-demo/repo
BASE=llama3.2:3b
$C exec -T ollama ollama pull "$BASE"
$C run --rm --no-deps -T web uv run --no-sync python -m boe_agent.commands.modelfile "$BASE" \
  > /opt/boe-demo/Modelfile 2> /opt/boe-demo/modelfile.err
NAME=$(awk '/^ollama create / {print $3}' /opt/boe-demo/modelfile.err); echo "$NAME"
$C cp /opt/boe-demo/Modelfile ollama:/tmp/Modelfile
$C exec -T ollama ollama create "$NAME" -f /tmp/Modelfile
sed -i "s|^BOE_DEMO_MODEL=.*|BOE_DEMO_MODEL=$NAME|" /opt/boe-demo/keys.env
$C up -d --no-deps web   # recreates the web with the new model; `restart` does not re-read keys.env
$C logs -f web     # "model ... ready"; Ctrl-C stops watching
```

Then measure as in "Measure": the command takes the model from `keys.env`. `development` can be repeated as often as you like. `held_out` is scored only once per model and prompt, when you want a score to compare. To go back to qwen, run the same `sed` with qwen's name and again `up -d --no-deps web` (without `--no-deps`, Compose would also start `db`, the Docker database that AWS does not use). `$C exec ollama ollama list` shows the models and `ollama rm` frees disk. A replacement of the instance ("Changing the code") starts again with qwen. A fine tune of the model is never trained on the demo's questions, or its score would say nothing.

## Demo day

```bash
deploy/aws/demo.sh start
deploy/aws/demo.sh tunnel          # open http://localhost:8080 and share it
deploy/aws/demo.sh stop            # when done: you pay only for the disks
```

`tunnel 9000` uses another local port.

## The database

The copy lives in RDS (`db.t4g.micro`), not on the instance, and sleeps with the demo: `start` starts it and `stop` stops it. AWS starts a database that has been stopped for 7 days, and the watchdog stops it again if the instance is not running.

- A commit only replaces the instance: `pulumi up` works with the database stopped, and the boot of the new instance starts it. A change to the database itself needs `demo.sh start` before `pulumi up`.
- A new copy (another `boe_demo.dump`) restores by itself on the first boot of the next instance. The same copy is not restored again.
- `pulumi destroy` removes the database with no final snapshot, and the bucket with it. The copy is still on the Mac, in `deploy/data/boe_demo.dump`. Destroy everything before the free plan ends.

To try the watchdog without waiting 7 days, with the instance stopped and the database available (`aws rds start-db-instance --db-instance-identifier <idBase>`, then `demo.sh status` until it says `available`):

```bash
aws stepfunctions start-execution --profile boe-demo --region eu-west-1 \
  --state-machine-arn "$(cd deploy/aws && pulumi stack output --stack demo maquinaVigia)"
```

After a few minutes the database goes to `stopping` (`demo.sh status`). With the instance running, the execution ends in the state `Dejarla` (leave it) and the database stays available.

## The web log in CloudWatch

The web's output also goes to the CloudWatch Logs group `/boe-demo/web`, which keeps it for 90 days. It is what `logs` shows: one JSON line per event, with the question and the SQL masked ([logging.md](../../docs/logging.md)). Ollama's lines and the first boot's stay on the instance. It fits in the free allowance: at the chat's daily limit the web writes 16.2 MB a month, and the allowance is 5 GB (computed 2026-10-29).

To read it from the Mac, with the instance stopped too:

```bash
deploy/aws/demo.sh events        # the last hour and what keeps arriving; Ctrl-C stops watching
deploy/aws/demo.sh events 2d     # from two days ago
```

In the console, *CloudWatch → Logs Insights → Saved queries*, the folder `boe-demo` has five: `questions` (per outcome and day, with median and p95 seconds), `requests`, `errors`, `refusals` and `starts` (which model and fingerprint served from each start, and how long the start took, in total and for the closed lists).

**The switch.** A new instance starts out sending. To stop sending, and to start again:

```bash
deploy/aws/demo.sh cloudwatch off
deploy/aws/demo.sh cloudwatch on
deploy/aws/demo.sh status         # the switch and what the web is logging with now
```

Changing it recreates the web: a minute without answering, or about 4 if Ollama had unloaded the model from memory. Do not change it in the middle of a demo. It survives `stop` and `start`. With the switch `off`, the log stays on the instance (5 files of 10 MB) and `logs` shows it the same way. `cloudwatch` needs the instance running (`demo.sh start` first).

Before the first use of these commands you need `prepare.sh` and `pulumi up` ("Changing the code"), which replaces the instance. An instance booted with older code has no `compose.sh`: `cloudwatch` refuses and says so, `status` says `unknown (the instance has no compose.sh)` and `logs` does not show the web part. With an older stack, `events` does not find the output `grupoRegistro`.

If `events` shows nothing new with the switch `on` although the web is receiving requests, Docker cannot write to the group: the web keeps answering and those lines are lost. In a session on the instance (as in "Measure"), `journalctl -u docker | grep awslogs` says why, and `demo.sh cloudwatch off` cuts the retries.

## If the first boot stops

`deploy/aws/demo.sh logs` shows the last 50 lines of `/var/log/boe-demo.log` (each step, and each `failed (n/5)` of what is retried), without the progress of `ollama pull`, and of the web.

The boot can be run again and finishes what is missing: every step first checks whether it is done. cloud-init keeps the script as it was in `/var/lib/cloud/instance/user-data.txt`. In a session on the instance (as in "Measure"), with `sudo -i`:

```bash
cloud-init status                    # must say done or error, not running
systemd-run /bin/bash /var/lib/cloud/instance/user-data.txt
tail -f /var/log/boe-demo.log        # it writes there, not to the screen; Ctrl-C stops watching
```

**If what failed was `awslogs`** (Ubuntu's `docker.io` without the driver, or an option the driver rejects): the boot stops at the step `run --rm ... commands.modelfile` or at `up -d --no-deps web`, and `logs` shows a Docker error naming `awslogs`. Turn the switch off (`demo.sh cloudwatch off`) and run the boot again as above: it creates the web with the local log.

**If what failed was the restore of the copy** (the log ends in a `pg_restore` or `psql` error), run the boot again: the copy's checksum is written into the database only when everything went well, so it restores from zero. If it fails again with the same error, repeating will not fix it, because the copy does not go into RDS as it is. Stop the demo and investigate that error. If it ends with the database not becoming available in 30 minutes, look at it with `demo.sh status` before repeating.

Do not use `$C down -v`: it would delete `boe-demo_ollama_models`, with qwen downloaded and baked, and the boot would download it again.

## Changing the code

Commit, run `prepare.sh`, then `pulumi up` (from `deploy/aws`). Since the boot script carries the revision, the instance is **replaced**: a new boot and the model downloaded again. The database keeps the checksum of its copy, so the same copy is not restored again. Note that `pulumi up` refuses if `output/REVISION` is not `HEAD`, so after **any** new commit (a merge or a documentation change too), even a change that is only configuration, such as `limiteMensualUsd`, goes through `prepare.sh` and replaces the instance.

**Only a new copy** (the dump remade, the same code): `pulumi up` uploads the new object, but the instance's script does not change, so it does not replace the instance and the database keeps the old copy. Force the replacement. The new boot sees another checksum and restores:

```bash
cd deploy/aws
pulumi up --replace 'urn:pulumi:demo::boe-demo-aws::aws:ec2/instance:Instance::demo'
cd -
```

## Remove everything

From `deploy/aws`, the region first, so that every command below looks at the stack's region.

```bash
cd deploy/aws
export AWS_REGION=$(pulumi config get aws:region)
pulumi destroy
cd -
```

Then check that nothing of the demo is left (each command must come back empty, or only `terminated` in the first one; the volumes one lists the loose volumes of the whole region):

```bash
aws ec2 describe-instances --filters Name=tag:Name,Values=boe-demo \
  --query 'Reservations[].Instances[].State.Name'
aws ec2 describe-volumes --filters Name=status,Values=available --query 'Volumes[].VolumeId'
aws s3 ls | grep boe-demo-
aws rds describe-db-instances --query "DBInstances[?starts_with(DBInstanceIdentifier, 'base')].DBInstanceIdentifier"
aws stepfunctions list-state-machines --query "stateMachines[?starts_with(name, 'vigia')].name"
aws events list-rules --name-prefix siete-dias --query 'Rules[].Name'
aws ec2 describe-security-groups \
  --query "SecurityGroups[?starts_with(GroupName, 'sin-entrada') || starts_with(GroupName, 'solo-instancia')].GroupId"
aws iam list-roles --query "Roles[?starts_with(RoleName, 'instancia') || starts_with(RoleName, 'vigia') || starts_with(RoleName, 'avisos')].RoleName"
aws iam list-instance-profiles \
  --query "InstanceProfiles[?starts_with(InstanceProfileName, 'instancia')].InstanceProfileName"
aws budgets describe-budgets \
  --account-id "$(aws sts get-caller-identity --query Account --output text)" \
  --query "Budgets[?starts_with(BudgetName, 'mensual')].BudgetName"
aws logs describe-log-groups --log-group-name-prefix /boe-demo \
  --query 'logGroups[].logGroupName'
aws logs describe-query-definitions --query-definition-name-prefix boe-demo/ \
  --query 'queryDefinitions[].name'
```

The state bucket stays, with an empty `demo` stack and its history, and another `pulumi up` starts again at "Every deployment". To remove it too, only with the demo already destroyed (it takes with it what Pulumi knows of the demo): take off its protection, empty it in the console (*S3*, the bucket, *Empty*, which also deletes old versions) and destroy it.

```bash
cd deploy/aws/state
pulumi state unprotect --all --yes
# now empty it in the console
pulumi destroy
pulumi stack rm estado
cd -
```

## Decisions

The demo is one virtual machine with no inbound port, reached through an SSM tunnel and shown on a shared screen, so it needs no HTTPS, login or domain. EKS was rejected: its control plane costs a fee and gains nothing for one presenter.

The cloud runs qwen2.5-coder 3b on a free plan `m7i-flex.large`, while the Mac demo keeps gemma4. Gemma4 on a paid 16 GiB instance and a hosted model on Bedrock were rejected in favour of staying on the free plan.

The database is RDS PostgreSQL 16 on `db.t4g.micro`, stopped while the demo is off. Aurora Serverless v2 would pause by itself, but the free plan caps an Aurora cluster at 1 GiB of storage and the database was 2,293 MB (2026-10-29).
