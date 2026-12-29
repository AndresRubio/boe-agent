"""The Pulumi program of the demo on AWS: reads the stack's configuration and what
`prepare.sh` left in `output/`, and calls `infra.create`.

It stops if `output/REVISION` is missing or is not `HEAD`: the instance would boot without
code, or with old code."""

import subprocess
from pathlib import Path

import pulumi

import infra

HERE = Path(__file__).parent
OUTPUT = HERE / "output"
DUMP = HERE.parent / "data" / "boe_demo.dump"

revision_file = OUTPUT / "REVISION"
if not revision_file.exists():
    raise RuntimeError("deploy/aws/output/REVISION is missing: run deploy/aws/prepare.sh")
prepared = revision_file.read_text().strip()
head = subprocess.run(["git", "-C", str(HERE), "rev-parse", "HEAD"],
                      check=True, capture_output=True, text=True).stdout.strip()
infra.check_revision(prepared, head)

# The configuration keys and the output names stay in Spanish: the deployed stack uses them.
config = pulumi.Config()
region = pulumi.Config("aws").require("region")
settings = infra.Settings(
    instance_type=config.get("tipoInstancia") or infra.INSTANCE_TYPE,
    model=config.get("modelo") or infra.MODEL,
    base_model=config.get("modeloBase") or infra.BASE_MODEL,
    alerts_email=config.require("correoAvisos"),
    monthly_limit_usd=config.get("limiteMensualUsd") or "10",
    revision=prepared,
    bundle=str(OUTPUT / "boe-agent.bundle"),
    dump=str(DUMP),
    zone=config.get("zona") or f"{region}a",
)
for name, value in infra.create(settings, region).items():
    pulumi.export(name, value)
pulumi.export("region", region)
