"""The resources of the demo on AWS: `create` declares them and `__main__.py` passes it the
configuration. It is a function so that the tests can call it with Pulumi's mocks and no AWS
account. What each resource is for: `deploy/aws/README.md`.

Resource names, S3 keys, security group descriptions, output names and the watchdog's
definition stay in Spanish: AWS already has them, and renaming most of them would replace the
resource."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import pulumi
import pulumi_aws as aws

import model_name

#: The Ubuntu 24.04 AMI (x86_64, gp3) that Canonical publishes in SSM.
AMI_PARAMETER = (
    "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
)
SSM_POLICY = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
#: Percentages of the monthly limit at which the budget alerts.
THRESHOLDS = (50, 80, 100)
INSTANCE_TYPE = "m7i-flex.large"
BASE_MODEL = model_name.BASE_MODEL
MODEL = model_name.baked_model(BASE_MODEL)
TEMPLATE = Path(__file__).with_name("boot.sh.template")
#: The PostgreSQL major version, user and database of the copy's container
#: (`docker-compose.demo.yml`), so that the dump restores with its owner.
DB_ENGINE = "16"
DB_INSTANCE_CLASS = "db.t4g.micro"
DB_USER = "boe"
DB_NAME = "boe"
DB_PORT = 5432
#: `deploy/compose.cloudwatch.yml` repeats it, and `tests/test_compose.py` ties the two.
LOG_GROUP = "/boe-demo/web"
LOG_RETENTION_DAYS = 90


class SavedQuery(NamedTuple):
    """A Logs Insights query. `resource` is its Pulumi name, which cannot change."""

    resource: str
    text: str


#: By the name the console shows inside the folder `boe-demo`. The events and their fields are
#: in `docs/logging.md`.
QUERIES = {
    "questions": SavedQuery("consulta-preguntas", (
        "fields @timestamp, result, seconds, attempt\n"
        '| filter event = "chat.question"\n'
        "| stats count(*) as questions, pct(seconds, 50) as p50,"
        " pct(seconds, 95) as p95 by result, bin(1d)")),
    "requests": SavedQuery("consulta-peticiones", (
        'filter event = "web.request"\n'
        "| stats count(*) as requests, pct(ms, 95) as p95_ms by route, status")),
    "errors": SavedQuery("consulta-errores", (
        "fields @timestamp, event, route, status, exception\n"
        '| filter level = "ERROR"\n'
        "| sort @timestamp desc")),
    "refusals": SavedQuery("consulta-rechazos", (
        'filter event = "chat.rejection"\n'
        "| stats count(*) as refusals by reason, bin(1h)")),
    "starts": SavedQuery("consulta-arranques", (
        "fields @timestamp, model, fingerprint, prompt_in_model, startup_s, lists_s\n"
        '| filter event = "web.ready"\n'
        "| sort @timestamp desc")),
}


@dataclass(frozen=True)
class Settings:
    """What `__main__.py` reads from the stack's configuration and from `output/`."""

    instance_type: str
    model: str
    base_model: str
    alerts_email: str
    monthly_limit_usd: str
    revision: str
    bundle: str
    dump: str
    zone: str


def render_startup(*, bucket: str, region: str, model: str, base_model: str,
                   revision: str, db_host: str, db_id: str, secret: str) -> str:
    """The first boot script with its `@@...@@` marks filled in. Raises `ValueError` if any is
    left. The marks are not `string.Template` because bash uses `$`."""
    text = TEMPLATE.read_text()
    marks = {"BUCKET": bucket, "REGION": region, "MODEL": model,
             "BASE_MODEL": base_model, "REVISION": revision, "DB_HOST": db_host,
             "DB_ID": db_id, "SECRET": secret}
    for mark, value in marks.items():
        text = text.replace(f"@@{mark}@@", value)
    if "@@" in text:
        raise ValueError("the boot script still has an unfilled @@...@@ mark")
    return text


def check_revision(prepared: str, head: str) -> None:
    """Raises `RuntimeError` if the revision in `output/REVISION` is not `HEAD`: a commit made
    after `prepare.sh` would upload an old bundle."""
    if prepared != head:
        raise RuntimeError(f"output/REVISION is {prepared[:12]} and the repository is at "
                           f"{head[:12]}: run deploy/aws/prepare.sh again")


def read_policy(bucket_arn: str) -> str:
    """Lets the role list the bucket and read its objects."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": bucket_arn},
            {"Effect": "Allow", "Action": "s3:GetObject", "Resource": f"{bucket_arn}/*"},
        ],
    })


def database_policy(secret_arn: str, database_arn: str) -> str:
    """Lets the role read the administrator's password, and see and start that database: the
    first boot starts it if it finds it stopped."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue",
             "Resource": secret_arn},
            {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StartDBInstance"],
             "Resource": database_arn},
        ],
    })


def write_policy(group_arn: str) -> str:
    """Lets Docker create the log group's streams and write lines to them. The provider gives
    the group's ARN without the `:*` that covers its streams."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
            "Resource": f"{group_arn}:*",
        }],
    })


def trust_policy(service: str) -> str:
    """The trust policy of a role that only `service` assumes."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Service": service},
            "Action": "sts:AssumeRole",
        }],
    })


EC2_TRUST_POLICY = trust_policy("ec2.amazonaws.com")

#: What RDS emits when it starts a database that has been stopped for 7 days. A start by a
#: person or by the first boot is another event.
SEVEN_DAY_EVENT = "RDS-EVENT-0154"


def seven_day_pattern(database_arn: str) -> str:
    """The EventBridge pattern: only that event and only from that database."""
    return json.dumps({"source": ["aws.rds"], "detail-type": ["RDS DB Instance Event"],
                       "resources": [database_arn], "detail": {"EventID": [SEVEN_DAY_EVENT]}})


def watchdog_state_machine(database_id: str, instance_id: str) -> str:
    """The Step Functions machine that stops the database AWS started after 7 days. It waits
    until the database is available, the only state it can be stopped in, and then leaves it
    alone if the instance is running or starting. If someone stopped it meanwhile, it ends.

    It gives up after 6 hours, so a database that never becomes available does not keep it
    spending transitions. Each step that calls AWS retries: otherwise a passing error would leave
    the database on until the next event, 7 days later. The RDS fields use the names of the Step
    Functions SDK (`DbInstanceIdentifier`), which differ from those of the RDS API."""
    retries = [{"ErrorEquals": ["States.ALL"], "IntervalSeconds": 30, "MaxAttempts": 5,
                "BackoffRate": 2}]
    return json.dumps({
        "Comment": "boe-demo: vuelve a parar la base que AWS arrancó a los 7 días",
        "TimeoutSeconds": 6 * 3600,
        "StartAt": "Esperar",
        "States": {
            "Esperar": {"Type": "Wait", "Seconds": 60, "Next": "Base"},
            "Base": {
                "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:rds:describeDBInstances",
                "Parameters": {"DbInstanceIdentifier": database_id},
                "ResultSelector": {"estado.$": "$.DbInstances[0].DbInstanceStatus"},
                "Retry": retries, "Next": "Disponible"},
            "Disponible": {
                "Type": "Choice",
                "Choices": [
                    {"Variable": "$.estado", "StringEquals": "available", "Next": "Instancia"},
                    {"Or": [{"Variable": "$.estado", "StringEquals": "stopped"},
                            {"Variable": "$.estado", "StringEquals": "stopping"}],
                     "Next": "Parada"}],
                "Default": "Esperar"},
            "Parada": {"Type": "Succeed"},
            "Instancia": {
                "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:ec2:describeInstances",
                "Parameters": {"InstanceIds": [instance_id]},
                "ResultSelector": {"estado.$": "$.Reservations[0].Instances[0].State.Name"},
                "Retry": retries, "Next": "Encendida"},
            "Encendida": {
                "Type": "Choice",
                "Choices": [{"Or": [
                    {"Variable": "$.estado", "StringEquals": "running"},
                    {"Variable": "$.estado", "StringEquals": "pending"}],
                             "Next": "Dejarla"}],
                "Default": "Parar"},
            "Parar": {
                "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:rds:stopDBInstance",
                "Parameters": {"DbInstanceIdentifier": database_id}, "Retry": retries,
                "End": True},
            "Dejarla": {"Type": "Succeed"},
        },
    })


def watchdog_policy(database_arn: str) -> str:
    """Lets the machine see and stop that database, and see instances (`DescribeInstances`
    accepts no resource)."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StopDBInstance"],
             "Resource": database_arn},
            {"Effect": "Allow", "Action": "ec2:DescribeInstances", "Resource": "*"},
        ],
    })


def alerts_policy(state_machine_arn: str) -> str:
    """Lets EventBridge start that machine."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Action": "states:StartExecution",
                       "Resource": state_machine_arn}],
    })


def create(settings: Settings, region: str) -> dict[str, pulumi.Output]:
    """Declares the resources and returns the outputs `idInstancia`, `bucket`, `idBase`,
    `maquinaVigia` and `grupoRegistro`."""
    bucket = aws.s3.Bucket("datos", bucket_prefix="boe-demo-", force_destroy=True)
    aws.s3.BucketPublicAccessBlock(
        "datos", bucket=bucket.id, block_public_acls=True, block_public_policy=True,
        ignore_public_acls=True, restrict_public_buckets=True)
    code = aws.s3.BucketObjectv2(
        "codigo", bucket=bucket.id, key="codigo/boe-agent.bundle",
        source=pulumi.FileAsset(settings.bundle))
    dump = aws.s3.BucketObjectv2(
        "volcado", bucket=bucket.id, key="datos/boe_demo.dump",
        source=pulumi.FileAsset(settings.dump))

    role = aws.iam.Role("instancia", assume_role_policy=EC2_TRUST_POLICY)
    ssm_attachment = aws.iam.RolePolicyAttachment(
        "ssm", role=role.name, policy_arn=SSM_POLICY)
    bucket_read = aws.iam.RolePolicy(
        "lectura-bucket", role=role.id, policy=bucket.arn.apply(read_policy))
    profile = aws.iam.InstanceProfile("instancia", role=role.name)

    log_group = aws.cloudwatch.LogGroup(
        "web", name=LOG_GROUP, retention_in_days=LOG_RETENTION_DAYS)
    log_write = aws.iam.RolePolicy(
        "escritura-registro", role=role.id, policy=log_group.arn.apply(write_policy))
    for name, query in QUERIES.items():
        aws.cloudwatch.QueryDefinition(
            query.resource, name=f"boe-demo/{name}", log_group_names=[log_group.name],
            query_string=query.text)

    instance_group = aws.ec2.SecurityGroup(
        "sin-entrada",
        description="boe-demo: ninguna entrada; salida para SSM, S3 y las descargas",
        egress=[aws.ec2.SecurityGroupEgressArgs(
            protocol="-1", from_port=0, to_port=0, cidr_blocks=["0.0.0.0/0"])])

    database_group = aws.ec2.SecurityGroup(
        "solo-instancia",
        description="boe-demo: la base; solo entra la instancia, por 5432",
        ingress=[aws.ec2.SecurityGroupIngressArgs(
            protocol="tcp", from_port=DB_PORT, to_port=DB_PORT,
            security_groups=[instance_group.id])])
    # The zone is fixed because changing a database's zone replaces it. The instance, which each
    # commit replaces, goes in the same one so that the restore does not cross zones.
    database = aws.rds.Instance(
        "base",
        engine="postgres", engine_version=DB_ENGINE, instance_class=DB_INSTANCE_CLASS,
        allocated_storage=20, storage_type="gp3", storage_encrypted=True,
        publicly_accessible=False, multi_az=False, availability_zone=settings.zone,
        vpc_security_group_ids=[database_group.id],
        username=DB_USER, db_name=DB_NAME, manage_master_user_password=True,
        backup_retention_period=1, skip_final_snapshot=True, deletion_protection=False,
        # Fail if the version moves to extended support, which is paid separately.
        engine_lifecycle_support="open-source-rds-extended-support-disabled",
        apply_immediately=True)
    secret = database.master_user_secrets.apply(lambda secrets: secrets[0].secret_arn)
    database_access = aws.iam.RolePolicy(
        "base", role=role.id,
        policy=pulumi.Output.all(secret, database.arn).apply(
            lambda v: database_policy(v[0], v[1])))

    # `insecure_value`: the id of a public AMI is no secret, and `value` is marked as one in the
    # plan and in the state.
    ami = aws.ssm.get_parameter_output(name=AMI_PARAMETER).insecure_value
    user_data = pulumi.Output.all(
        bucket.bucket, database.address, database.identifier, secret).apply(
        lambda v: render_startup(
            bucket=v[0], region=region, model=settings.model, base_model=settings.base_model,
            revision=settings.revision, db_host=v[1], db_id=v[2], secret=v[3]))
    instance = aws.ec2.Instance(
        "demo",
        ami=ami,
        instance_type=settings.instance_type,
        availability_zone=settings.zone,
        iam_instance_profile=profile.name,
        vpc_security_group_ids=[instance_group.id],
        associate_public_ip_address=True,
        # One hop: the answer that carries the IMDSv2 token does not cross Docker's bridge, so
        # no container reaches the role's credentials. The host does.
        metadata_options=aws.ec2.InstanceMetadataOptionsArgs(
            http_endpoint="enabled", http_tokens="required", http_put_response_hop_limit=1),
        root_block_device=aws.ec2.InstanceRootBlockDeviceArgs(
            volume_type="gp3", volume_size=30, encrypted=True, delete_on_termination=True),
        user_data=user_data,
        user_data_replace_on_change=True,
        tags={"Name": "boe-demo"},
        # The first boot downloads the objects and writes its log with the role, so both have to
        # exist before it. `ami` is ignored because the parameter points to the latest image, and
        # a `pulumi up` would replace the instance each time Canonical publishes one.
        opts=pulumi.ResourceOptions(
            depends_on=[code, dump, ssm_attachment, bucket_read, database_access, log_write],
            ignore_changes=["ami"]))

    # The watchdog: AWS starts a database that has been stopped for 7 days.
    watchdog_role = aws.iam.Role("vigia", assume_role_policy=trust_policy("states.amazonaws.com"))
    aws.iam.RolePolicy("vigia", role=watchdog_role.id, policy=database.arn.apply(watchdog_policy))
    machine = aws.sfn.StateMachine(
        "vigia", role_arn=watchdog_role.arn,
        definition=pulumi.Output.all(database.identifier, instance.id).apply(
            lambda v: watchdog_state_machine(v[0], v[1])))
    rule = aws.cloudwatch.EventRule(
        "siete-dias", description="boe-demo: RDS arrancó la base a los 7 días parada",
        event_pattern=database.arn.apply(seven_day_pattern))
    alerts_role = aws.iam.Role("avisos", assume_role_policy=trust_policy("events.amazonaws.com"))
    aws.iam.RolePolicy("avisos", role=alerts_role.id, policy=machine.arn.apply(alerts_policy))
    aws.cloudwatch.EventTarget("siete-dias", rule=rule.name, arn=machine.arn,
                               role_arn=alerts_role.arn)

    # Without credits: on the free plan they pay for everything, so with them included the net
    # cost would stay at 0 and the budget would never alert.
    aws.budgets.Budget(
        "mensual", budget_type="COST", limit_amount=settings.monthly_limit_usd, limit_unit="USD",
        time_unit="MONTHLY", cost_types=aws.budgets.BudgetCostTypesArgs(include_credit=False),
        notifications=[aws.budgets.BudgetNotificationArgs(
            comparison_operator="GREATER_THAN", notification_type="ACTUAL", threshold=threshold,
            threshold_type="PERCENTAGE", subscriber_email_addresses=[settings.alerts_email])
                       for threshold in THRESHOLDS])

    return {"idInstancia": instance.id, "bucket": bucket.bucket, "idBase": database.identifier,
            "maquinaVigia": machine.arn, "grupoRegistro": log_group.name}
