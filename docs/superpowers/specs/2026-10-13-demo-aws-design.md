# The demo on AWS — one free-plan VM, Pulumi, reached through SSM. Design, 2026-10-13

The demo that runs on the owner's Mac (`2026-10-01-demo-web-design.md`, merged `2f0612f`; UI
`bbc386a`; guardrails G1 `0bbd506`) is moved to **one EC2 instance on the AWS free plan**,
created and destroyed with **Pulumi** (Python), with **no inbound port**: the owner reaches it
through an SSM port-forwarding tunnel and screen-shares the browser. This is the AWS design
that DW-12 deferred to its own session.

**Zero live requests to BDNS or BOE are needed**, and no AWS resource is created by writing
this document or its plan. Every step that creates resources or spends money is the owner's.
What is measured below is read-only on 5433, code read by line at `6d87bd3`, the latency note
`2026-10-06-demo-latencia.md`, and the `pulumi`/`pulumi-aws` packages introspected on
2026-10-13.

Chosen with the owner, 2026-10-13:

| # | Decision | By |
|---|---|---|
| DA-1 | **Path C**: the cloud runs **qwen2.5-coder 3b**, baked as `boe-demo-qwen25coder3b:3ef39f777eb8`, on a **free-plan `m7i-flex.large`** (2 vCPU, 8 GiB). Not A (gemma4 on a paid 16 GiB Graviton) nor B (Bedrock). The local demo keeps gemma4 (DW-20); the difference is one environment variable | owner |
| DA-2 | No EKS (control-plane fee, nothing gained for one presenter); k3s on the same VM is a possible later learning step, not this design | owner |
| DA-3 | Infrastructure as code with **Pulumi, in Python** | owner |
| DA-4 | Pulumi state in the **local backend** (`pulumi login --local`) first; since 2026-10-25 the `demo` stack keeps it in an **S3 bucket** of the owner's account, made by its own small project (`despliegue/aws/estado/`, whose state stays local). The owner destroyed the local stack and started over: no state was migrated | owner |
| DA-5 | The shape: one VM, Docker Compose, no inbound rule, SSM tunnel, `apagar`/`encender` between demos, measure on the instance before demoing | owner (approved design, 2026-10-13) |

## 1. What is known, and from where

- **The model fits; gemma4 would not.** gemma4's real CPU footprint is about 9.6 GB
  (`2026-10-06-demo-latencia.md` §0) and the largest free type has 8 GiB. qwen 3b on the CPU:
  2.67 GB (`/api/ps`, same note §2).
- **qwen 3b's measured accuracy** with the frozen prompt `3ef39f777eb8`: development 6/20 (6/20
  with the retry), held-out 4/10; gemma4 13/20 (14/20), 5/10 (demo design §6). About half or more
  of the answers will be wrong; the page shows the SQL and the explanation, which is how a viewer
  sees it (DW-21).
- **The prompt is unchanged since the freeze**: DW-22 (`PROGRESS.md` §44) and G1 (§46, "the
  prompt, the huella `3ef39f777eb8` and the scores are unchanged") left it as it was, so the qwen
  3b model baked from it is the one that was scored. *(2026-10-20, merging `main` `2a8c17b`: no
  longer true. The chat rounds C1 to C8 and C9 changed the prompt twice; its hash is now
  `27f0f04ff1fd` and `infra.MODELO` follows it. The scores above belong to `3ef39f777eb8`, so qwen
  3b has no score on today's prompt and §6's measurement is the first.)* *(2026-12-22, PROGRESS.md §128: the
  hash is now `a4e4116658fd`, which has no score.)*
- **Latency on 2 vCPU is estimated, not measured**: cold first answer about 179 s, warm about
  17 s for the 3b on `m7i-flex.large` (latency note §7, [E]); on the Mac at 2 threads, cold
  103.0 s and warm 5.3–6.6 s (§2, E9). The app's warm-up at start allows **600 s**
  (`comandos/web.py:55`), so a cold start does not kill it; a visitor's question has 120 s.
- **`comandos.web` exits with 2** when the model is missing, unreachable, or carries another
  prompt (`comandos/web.py:150-161`), and prints `modelo … listo` only after the warm-up.
- **`comandos.modelfile <base>`** prints the Modelfile on stdout and, on stderr, the line
  `ollama create <name> -f <fichero> …`, where `<name>` is `nombre_horneado(base, huella)`.
- **The copy** is restored by `despliegue/initdb/10-restaurar.sh` from
  `despliegue/datos/boe_demo.dump` (made read-only from 5433 by the command in
  `despliegue/LEEME.md`), and the two roles get their passwords from `BOE_DEMO_CLAVE_PAGINAS`
  and `BOE_DEMO_CLAVE_CHAT` (`despliegue/roles_demo.sh`).
- **`despliegue/docker-compose.demo.yml`** has `db` (`mem_limit: 2g`, `127.0.0.1:5434`) and
  `web` (`127.0.0.1:8000`), with the model at `http://host.docker.internal:11434` — the Mac's
  Ollama. That name does not resolve on Linux, and there is no `ollama` service.
- **The Mac is arm64, `m7i-flex.large` is x86_64**: the `web` image is built on the instance.
- **Packages** (introspected 2026-10-13): `pulumi` 3.268.0, `pulumi-aws` 7.50.0. Used:
  `ec2.Instance(ami, instance_type, iam_instance_profile, vpc_security_group_ids,
  associate_public_ip_address, metadata_options, root_block_device, user_data,
  user_data_replace_on_change)`, `ec2.SecurityGroup(egress, ingress)`, `s3.Bucket(bucket_prefix,
  force_destroy)`, `s3.BucketPublicAccessBlock`, `s3.BucketObjectv2(source=FileAsset)`,
  `iam.Role`, `iam.RolePolicy`, `iam.RolePolicyAttachment`, `iam.InstanceProfile`,
  `budgets.Budget(notifications=[BudgetNotificationArgs(…)])`, `ssm.get_parameter_output`;
  tests through `pulumi.runtime.set_mocks` with `Mocks.new_resource(MockResourceArgs(typ,
  name, inputs, …))` and `Mocks.call(MockCallArgs(token, args, provider))`.
- **On the Mac**: AWS CLI 2.37.6 is installed; the Pulumi CLI and the Session Manager plugin
  are not.
- **The free plan** (latency note §7, AWS documentation cited there): credits, 6 months; free
  types include `m7i-flex.large`; to be re-checked in the account before the first `pulumi up`.

## 2. Layout

```
despliegue/aws/                  its own uv project — not in the app's dependencies or image
  pyproject.toml, uv.lock        pulumi, pulumi-aws; dev: pytest
  Pulumi.yaml                    name boe-demo-aws, runtime python (toolchain uv), backend the
                                 state bucket (s3://boe-agent-estado-pulumi-448703133709)
  estado/                        the state bucket's own Pulumi project (boe-agent-estado): its
                                 Pulumi.yaml pins its state to file://~ and uses ../.venv
  __main__.py                    reads config, calls infra.crear(...), exports outputs
  infra.py                       the resources (one function, testable with mocks)
  arranque.sh.plantilla          the first-boot script, rendered with the bucket and model
  preparar.sh                    on the Mac: makes the git bundle and checks the dump
  demo.sh                        on the Mac: encender | apagar | estado | tunel | registro
  LEEME.md                       the owner's runbook, in Spanish
  tests/                         pytest with Pulumi mocks; the rendered script; the compose merge
  .python-version                3.12, as the root project
  .gitignore                     salida/ and Pulumi.*.yaml (the stack file holds the alert
                                 address and the secrets salt; the repository is not the place)
  salida/                        gitignored: the bundle and REVISION
despliegue/compose.aws.yml       the override that adds ollama and the restart policies
```

The root project is untouched: `testpaths = ["tests"]` keeps the AWS tests out of the main
suite, and the `Dockerfile` copies only `src`.

## 3. What Pulumi creates

| Resource | Shape |
|---|---|
| `s3.Bucket` | `bucket_prefix="boe-demo-"`, `force_destroy=True` (destroy removes it with its objects) |
| `s3.BucketPublicAccessBlock` | all four flags `True` |
| two `s3.BucketObjectv2` | `codigo/boe-agent.bundle` and `datos/boe_demo.dump`, from `FileAsset`s |
| `iam.Role` + `iam.InstanceProfile` | trusted by `ec2.amazonaws.com` only |
| `iam.RolePolicyAttachment` | `arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore` |
| `iam.RolePolicy` | `s3:GetObject` on `<bucket>/*` and `s3:ListBucket` on `<bucket>`, nothing else |
| `ec2.SecurityGroup` | **no `ingress`**; one egress rule, all protocols to `0.0.0.0/0` |
| `ec2.Instance` | `user_data` carries the bundled commit (`salida/REVISION`), so new code means a new script and, with `user_data_replace_on_change`, a new instance; AMI from `ssm.get_parameter_output("/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id").insecure_value` (a public AMI id is no secret) with `ignore_changes=["ami"]` (a new Ubuntu image does not replace the instance; a replacement keeps the first image); `instance_type` from config; `associate_public_ip_address=True` (outbound only: SSM, S3, image and model pulls); `metadata_options`: `http_tokens="required"`, `http_put_response_hop_limit=1` (no container reaches the role's credentials); root `gp3`, 30 GiB, `encrypted=True`, `delete_on_termination=True`; `user_data` the rendered script; `user_data_replace_on_change=True`; `depends_on` the two objects and the role's two permissions |
| `budgets.Budget` | `COST`, `MONTHLY`, limit from config in USD, `cost_types.include_credit=False` (on the free plan credits pay the bill, so net cost would stay 0 and never alert; owner, 2026-10-13), `ACTUAL` notifications at 50, 80 and 100 % to the configured address |

**Config** (`Pulumi.demo.yaml`, stack `demo`): `aws:region` (default `eu-west-1`; the runbook
checks `eu-south-2` first), `boe-demo-aws:tipoInstancia` (`m7i-flex.large`),
`boe-demo-aws:modelo` (`boe-demo-qwen25coder3b:a4e4116658fd` since 2026-12-22; `27f0f04ff1fd` from 2026-10-20, `3ef39f777eb8` before), `boe-demo-aws:modeloBase`
(`qwen2.5-coder:3b`), `boe-demo-aws:correoAvisos` (required), `boe-demo-aws:limiteMensualUsd`
(`10`).

*2026-10-20:* the `modelo` default is no longer typed by hand. `infra.MODELO` is
`despliegue/aws/nombre_modelo.py` applied to `modeloBase` and the `HUELLA` it reads from
`src/boe_agent/pregunta/instrucciones.py`, so it follows the chat prompt; a stack `modelo` value
still overrides it. `tests/guardas/test_modelo_aws.py` (root suite) pins it to
`instrucciones.nombre_horneado` and fails when a live deployment file names a tag with another hash.

**Outputs**: `idInstancia`, `bucket`, `region`.

The auto-assigned public IPv4 is released on stop, so it is billed only while running; no
Elastic IP is created.

*2026-10-25, the state bucket (DA-4):* `despliegue/aws/estado/` declares
`boe-agent-estado-pulumi-448703133709` (`bucket_estado.py`), with versioning, SSE-S3 (`AES256`),
the four public-access flags, and a bucket policy that denies any request without TLS. All five
resources carry `protect=True`, so `pulumi destroy` there refuses and a program change that drops
one of them fails too; there is no `force_destroy`, since AWS does not delete a bucket that holds
objects; there is no `retain_on_delete` either, because removing the bucket already takes a
deliberate unprotect. The name does not start with `boe-demo-`, which the runbook's teardown check
greps for, and it is written twice (`bucket_estado.NOMBRE` and the demo's `Pulumi.yaml`, which
does not interpolate), so `tests/test_estado.py` ties the two. No lifecycle rule: the state files
are small and the old versions are the backups.

## 4. The first boot (`arranque.sh.plantilla`, rendered into `user_data`)

cloud-init runs `user_data` once per instance (it keeps it as
`/var/lib/cloud/instance/user-data.txt`). The script logs to `/var/log/boe-demo.log`,
uses `set -euo pipefail`, and is written so that running it again finishes the job (each
step checks whether it is already done). It adds `/snap/bin` to `PATH`; `reintentar` runs
`apt-get update`/`install`, `snap install`, both `aws s3 cp` and `ollama pull` up to 5 times,
30 s apart; `apt-get install` waits up to 600 s for the dpkg lock (`DPkg::Lock::Timeout`;
`update` does not honour it in apt 2.7, the retries cover it), and `snap wait system
seed.loaded` (at most 600 s, or the boot stops) comes before the snap. A pipe never ends in
`grep -q` (an early exit SIGPIPEs the writer and, under `pipefail`, makes the `if` false): the
two checks use awk with `END`.

1. `apt-get install -y docker.io docker-compose-v2 git`; `snap install aws-cli --classic`;
   `systemctl enable --now docker`.
2. Fetch `codigo/boe-agent.bundle` and `datos/boe_demo.dump` from the bucket; `git clone` the
   bundle into `/opt/boe-demo/repo`; copy the dump to `repo/despliegue/datos/`.
3. If `/opt/boe-demo/claves.env` does not exist, write it (mode `600`, root) with three random
   passwords (`openssl rand -hex 24`) for `BOE_DEMO_CLAVE_ADMIN`, `BOE_DEMO_CLAVE_PAGINAS`,
   `BOE_DEMO_CLAVE_CHAT`, and `BOE_DEMO_MODELO=<modelo>` (the base compose file already reads
   `${BOE_DEMO_MODELO}`, so the override does not set it). No secret passes through Pulumi, its state or `user_data`.
4. `C="docker compose --env-file /opt/boe-demo/claves.env -f despliegue/docker-compose.demo.yml
   -f despliegue/compose.aws.yml"`; `$C build web` (retried); `$C up -d db ollama`; wait until
   both are healthy.
5. `$C exec -T ollama ollama pull <modeloBase>`.
6. `$C run --rm --no-deps web uv run --no-sync python -m
   boe_agent.comandos.modelfile <modeloBase> > /opt/boe-demo/Modelfile 2> modelfile.err` (the
   service already carries `BOE_DEMO_DSN_CHAT` with the generated password); the name is the third word of the `ollama create` line. **If it differs from `<modelo>`, stop
   with a message** and `modelfile.err` in the log (also when `modelfile` itself fails): the
   prompt changed and the configured model is stale.
7. Copy the Modelfile into the `ollama` container and `ollama create <modelo> -f …`.
8. `$C up -d web`; wait for `modelo … listo` in its log (up to 15 min); write
   `/opt/boe-demo/LISTO`.

**`despliegue/compose.aws.yml`** (merged over the base file):

- `ollama`: `image: ollama/ollama:0.35.1` (the version measured on the Mac), volume
  `ollama_modelos:/root/.ollama`, no published port, `mem_limit: 4g`, healthcheck `ollama
  list`, `restart: unless-stopped`.
- `db`: `restart: unless-stopped` (its `mem_limit: 2g` stays); `healthcheck.start_period:
  15m`, merged over the base file's healthcheck (its `test` stays), so restoring the copy is
  not cut at the base's 60 × 5 s while `up --wait --wait-timeout 900` waits.
- `web`: `BOE_DEMO_MODELO_URL: http://ollama:11434`, `depends_on` `ollama` healthy,
  `mem_limit: 1g`, `restart: unless-stopped`; the model name comes from `claves.env`.

Limits add up to 7 GiB of the 8. A runaway query that blows `db`'s 2 GiB (demo design §12.5)
restarts `db` alone; the model keeps running. After `apagar`/`encender`, Docker restarts all
three; `web` warms the model again before serving. If `web` starts before `ollama` answers,
it exits 2 and Docker restarts it.

**G1 on AWS**: `BOE_DEMO_CABECERA_IP` stays empty (no proxy). Every tunnelled request comes from
the Docker bridge address, so the per-address quota (6/min) is one presenter's — enough.

## 5. On the Mac

- `preparar.sh`: refuses unless the working tree is clean; `git bundle create
  despliegue/aws/salida/boe-agent.bundle HEAD` and writes the commit to `salida/REVISION`;
  refuses unless `despliegue/datos/boe_demo.dump` exists (else it prints the dump command from
  `despliegue/LEEME.md`) **and its own `migracion` table holds the repository's last migration**
  (read with `pg_restore --data-only --table=migracion` inside the local
  `pgvector/pgvector:pg16` image; file dates would say nothing after a fresh checkout).
- `demo.sh` reads `idInstancia` and `region` from `pulumi stack output --stack demo` (Pulumi
  keeps the selected stack per checkout, so another clone or worktree has none):
  - `encender`: `start-instances`, `wait instance-running`, then polls `test -f
    /opt/boe-demo/LISTO && curl -fsS -o /dev/null http://127.0.0.1:8000/` through `aws ssm
    send-command` until it succeeds (20 min at most);
  - `tunel [puerto]`: `aws ssm start-session --document-name AWS-StartPortForwardingSession`,
    remote 8000, local **8080** by default so the local demo on 8000 can keep running;
  - `apagar`: `stop-instances` and `wait instance-stopped`;
  - `estado`: the instance state and whether `LISTO` exists;
  - `registro`: the last 50 lines of `/var/log/boe-demo.log`, without the `ollama pull` progress
    lines, and of `docker compose logs web`.

## 6. Measuring before demoing

The first time the instance is `LISTO`, the owner runs on it (through `aws ssm start-session`)
`docker compose … exec web uv run --no-sync python -m boe_agent.comandos.evaluar_preguntas
boe-demo-qwen25coder3b:<huella> desarrollo`, and the time from `encender` to `LISTO`.
**Only the development slice**: the held-out slice is scored once per model and frozen prompt
(demo design §6), and qwen 3b's was. The score, the median and maximum latency and the cold
start go to `PROGRESS.md`. If the warm median is over 60 s, the demo is not worth showing on
this instance, and the choice between A and B comes back to the owner.

## 7. Done when

1. `pulumi preview` on the Mac lists exactly the resources of §3.
2. The unit tests pass (§9).
3. After `pulumi up`, `demo.sh encender` reaches `LISTO`; `demo.sh tunel` serves `/`,
   `/metricas` and an answer from `/preguntar` at `http://localhost:8080`.
4. §6's measurement is recorded.
5. `demo.sh apagar` then `encender` comes back to `LISTO` with the copy and the model intact.
6. `pulumi destroy` leaves no instance, volume, bucket, role, profile, security group or
   budget (the runbook lists the commands that check each).

## 8. The owner's one-time steps (the runbook's first section)

MFA on the root user; an admin user through IAM Identity Center and `aws configure sso`;
*Billing → Free Tier* shows the free plan; `aws ec2 describe-instance-type-offerings` for
`m7i-flex.large` in `eu-south-2` and `eu-west-1`; `brew install pulumi/tap/pulumi` and the
Session Manager plugin; `pulumi stack init estado` and `pulumi up` in `despliegue/aws/estado/`
(the state bucket); `pulumi stack init demo` with a passphrase the owner keeps. No `pulumi
login`: each `Pulumi.yaml` names its backend.

## 9. Testing (no AWS needed)

- **Pulumi mocks** (`tests/test_infra.py`): the security group has no ingress; IMDSv2 is
  required; the root volume is encrypted, gp3, 30 GiB, deleted on termination; the bucket's
  four public-access flags are on; the role trusts only EC2; the inline policy names only that
  bucket and only `GetObject`/`ListBucket`; the budget notifies at 50/80/100; the AMI comes
  from the Canonical parameter. Each with a mutation in the plan.
- **The state bucket** (`tests/test_estado.py`, same mocks): exactly the five resources;
  versioning on, `AES256`, the four flags, the deny-without-TLS policy on the bucket and its
  objects; `protect` on all five and no `retain_on_delete` or `force_destroy`; the name free of
  `boe-demo-`; the demo's `Pulumi.yaml` backend is `s3://<that name>?region=<estado's
  aws:region>`; the estado project keeps `file://~` and `../.venv`.
- **The script** (`tests/test_arranque.py`): the rendered template has no placeholder left,
  carries the bucket, model and base model, and passes `bash -n`; no secret appears in it.
- **The compose merge** (`tests/test_compose.py`): `docker compose -f … -f … config` (no
  daemon work beyond parsing) gives every published port on `127.0.0.1`, `ollama` with no port,
  `restart: unless-stopped` on all three, and memory limits summing to at most 7 GiB.
- `bash -n` on `preparar.sh` and `demo.sh`.

## 10. What this does not do

- No HTTPS, login, domain or public URL: there is no inbound port.
- No CI/CD: code reaches the instance as a bundle; a change means `preparar.sh` and `pulumi up`
  (which replaces the instance, since `user_data` changes).
- No GPU, no Bedrock, no gemma4 on AWS.

## 11. Open for the owner

1. After §6: is qwen 3b on this instance good enough to show, or back to A/B?
