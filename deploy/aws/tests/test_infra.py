"""What the stack declares, read from the mocks."""

import json

import pytest

import infra
import model_name
from conftest import FAKE_AMI, FAKE_SECRET, MOCKS

# The resource names stay in Spanish: Pulumi would replace a renamed resource.
INSTANCE = ("aws:ec2/instance:Instance", "demo")
INSTANCE_GROUP = ("aws:ec2/securityGroup:SecurityGroup", "sin-entrada")
ACCESS_BLOCK = ("aws:s3/bucketPublicAccessBlock:BucketPublicAccessBlock", "datos")
BUCKET = ("aws:s3/bucket:Bucket", "datos")
ROLE = ("aws:iam/role:Role", "instancia")
POLICY = ("aws:iam/rolePolicy:RolePolicy", "lectura-bucket")
SSM_ATTACHMENT = ("aws:iam/rolePolicyAttachment:RolePolicyAttachment", "ssm")
PROFILE = ("aws:iam/instanceProfile:InstanceProfile", "instancia")
BUDGET = ("aws:budgets/budget:Budget", "mensual")
DATABASE = ("aws:rds/instance:Instance", "base")
DATABASE_GROUP = ("aws:ec2/securityGroup:SecurityGroup", "solo-instancia")
DATABASE_POLICY = ("aws:iam/rolePolicy:RolePolicy", "base")
WATCHDOG_ROLE = ("aws:iam/role:Role", "vigia")
WATCHDOG_POLICY = ("aws:iam/rolePolicy:RolePolicy", "vigia")
STATE_MACHINE = ("aws:sfn/stateMachine:StateMachine", "vigia")
RULE = ("aws:cloudwatch/eventRule:EventRule", "siete-dias")
TARGET = ("aws:cloudwatch/eventTarget:EventTarget", "siete-dias")
ALERTS_ROLE = ("aws:iam/role:Role", "avisos")
ALERTS_POLICY = ("aws:iam/rolePolicy:RolePolicy", "avisos")
WATCHDOG = (WATCHDOG_ROLE, WATCHDOG_POLICY, STATE_MACHINE, RULE, TARGET, ALERTS_ROLE, ALERTS_POLICY)
LOG = ("aws:cloudwatch/logGroup:LogGroup", "web")
LOG_WRITE = ("aws:iam/rolePolicy:RolePolicy", "escritura-registro")
QUERY = "aws:cloudwatch/queryDefinition:QueryDefinition"
#: The ARN the mocks give the log group (conftest), without `:*`.
LOG_ARN = "arn:aws:logs:eu-west-1:123456789012:log-group:/boe-demo/web"


def test_it_declares_exactly_these_resources(resources):
    assert sorted(resources) == sorted([
        BUCKET, ACCESS_BLOCK,
        ("aws:s3/bucketObjectv2:BucketObjectv2", "codigo"),
        ("aws:s3/bucketObjectv2:BucketObjectv2", "volcado"),
        ROLE, SSM_ATTACHMENT, POLICY, PROFILE, INSTANCE_GROUP, INSTANCE, BUDGET,
        DATABASE_GROUP, DATABASE, DATABASE_POLICY, *WATCHDOG,
        LOG, LOG_WRITE,
        *[(QUERY, f"consulta-{c}")
          for c in ("preguntas", "peticiones", "errores", "rechazos", "arranques")]])


def test_the_group_has_no_ingress(resources):
    group = resources[INSTANCE_GROUP]
    assert not group.get("ingress")
    assert group["egress"] == [
        {"protocol": "-1", "fromPort": 0, "toPort": 0, "cidrBlocks": ["0.0.0.0/0"]}]


@pytest.mark.parametrize("group", [INSTANCE_GROUP, DATABASE_GROUP])
def test_a_group_description_is_ascii(resources, group):
    # EC2 answers 400 to a group description with an accent.
    assert resources[group]["description"].isascii()


def test_the_instance_requires_imdsv2_and_encrypts_its_disk(resources):
    instance = resources[INSTANCE]
    assert instance["metadataOptions"] == {
        "httpEndpoint": "enabled", "httpTokens": "required", "httpPutResponseHopLimit": 1}
    assert instance["rootBlockDevice"] == {
        "volumeType": "gp3", "volumeSize": 30, "encrypted": True, "deleteOnTermination": True}


def test_no_container_reaches_the_role_credentials(resources):
    # One hop: the IMDSv2 token does not cross Docker's bridge.
    assert resources[INSTANCE]["metadataOptions"]["httpPutResponseHopLimit"] == 1


def test_the_instance_uses_the_canonical_ami_the_type_and_the_group(resources):
    instance = resources[INSTANCE]
    assert instance["ami"] == FAKE_AMI
    assert [i.args["name"] for i in MOCKS.invocations
            if i.token == "aws:ssm/getParameter:getParameter"] == [infra.AMI_PARAMETER]
    assert instance["instanceType"] == "m7i-flex.large"
    assert instance["vpcSecurityGroupIds"] == ["sin-entrada-id"]
    assert instance["iamInstanceProfile"] == "instancia"
    assert instance["associatePublicIpAddress"] is True
    assert instance["userDataReplaceOnChange"] is True


def test_the_instance_script_carries_bucket_region_model_and_revision(resources):
    script = resources[INSTANCE]["userData"]
    assert 'BUCKET="boe-demo-test"' in script
    assert 'REGION="eu-west-1"' in script
    assert f'MODEL="{infra.MODEL}"' in script
    assert f'BASE_MODEL="{infra.BASE_MODEL}"' in script
    assert "Code revision: abc123" in script


def test_the_bucket_blocks_all_public_access(resources):
    assert resources[BUCKET] == {"bucketPrefix": "boe-demo-", "forceDestroy": True}
    assert resources[ACCESS_BLOCK] == {
        "bucket": "datos-id", "blockPublicAcls": True, "blockPublicPolicy": True,
        "ignorePublicAcls": True, "restrictPublicBuckets": True}


def test_only_ec2_assumes_the_role(resources):
    trust_policy = json.loads(resources[ROLE]["assumeRolePolicy"])
    assert trust_policy["Statement"] == [{
        "Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"},
        "Action": "sts:AssumeRole"}]
    assert resources[PROFILE] == {"role": "instancia"}


def test_the_role_only_reads_its_bucket_and_talks_to_ssm(resources):
    policy = json.loads(resources[POLICY]["policy"])
    assert policy["Statement"] == [
        {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::boe-demo-test"},
        {"Effect": "Allow", "Action": "s3:GetObject",
         "Resource": "arn:aws:s3:::boe-demo-test/*"}]
    assert resources[SSM_ATTACHMENT] == {"role": "instancia", "policyArn": infra.SSM_POLICY}


def test_the_budget_alerts_at_50_80_and_100(resources):
    budget = resources[BUDGET]
    assert (budget["budgetType"], budget["timeUnit"], budget["limitUnit"]) == (
        "COST", "MONTHLY", "USD")
    assert budget["limitAmount"] == "10"
    assert [(n["threshold"], n["notificationType"], n["thresholdType"],
             n["subscriberEmailAddresses"]) for n in budget["notifications"]] == [
        (t, "ACTUAL", "PERCENTAGE", ["alerts@example.org"]) for t in (50, 80, 100)]


def test_the_budget_counts_the_spend_that_credits_pay(resources):
    # With credits included the net cost is 0 and it would never alert.
    assert resources[BUDGET]["costTypes"] == {"includeCredit": False}


def test_the_prepared_revision_must_be_head():
    infra.check_revision("a" * 40, "a" * 40)
    with pytest.raises(RuntimeError, match=r"output/REVISION is b{12} and the repository is at "
                                           r"a{12}: run deploy/aws/prepare.sh again"):
        infra.check_revision("b" * 40, "a" * 40)


def test_the_database_is_private_encrypted_pg16_micro_with_no_final_snapshot(resources):
    database = resources[DATABASE]
    assert {k: database[k] for k in (
        "engine", "engineVersion", "instanceClass", "allocatedStorage", "storageType",
        "storageEncrypted", "publiclyAccessible", "multiAz", "backupRetentionPeriod",
        "skipFinalSnapshot", "deletionProtection", "username", "dbName",
        "manageMasterUserPassword", "engineLifecycleSupport", "applyImmediately")} == {
        "engine": "postgres", "engineVersion": "16", "instanceClass": "db.t4g.micro",
        "allocatedStorage": 20, "storageType": "gp3", "storageEncrypted": True,
        "publiclyAccessible": False, "multiAz": False, "backupRetentionPeriod": 1,
        "skipFinalSnapshot": True, "deletionProtection": False, "username": "boe",
        "dbName": "boe", "manageMasterUserPassword": True,
        "engineLifecycleSupport": "open-source-rds-extended-support-disabled",
        "applyImmediately": True}
    # RDS generates and keeps the password.
    assert "password" not in database


def test_the_database_and_the_instance_are_in_the_configured_zone(resources):
    assert resources[DATABASE]["availabilityZone"] == "eu-west-1a"
    assert resources[INSTANCE]["availabilityZone"] == "eu-west-1a"


def test_only_the_instance_reaches_the_database(resources):
    assert resources[DATABASE]["vpcSecurityGroupIds"] == ["solo-instancia-id"]
    group = resources[DATABASE_GROUP]
    assert group["ingress"] == [{"protocol": "tcp", "fromPort": 5432, "toPort": 5432,
                                 "securityGroups": ["sin-entrada-id"]}]
    assert not group.get("egress")
    assert not resources[INSTANCE_GROUP].get("ingress")


def test_the_role_reads_one_password_and_sees_and_starts_one_database(resources):
    policy = json.loads(resources[DATABASE_POLICY]["policy"])
    assert resources[DATABASE_POLICY]["role"] == "instancia-id"
    assert policy["Statement"] == [
        {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": FAKE_SECRET},
        {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StartDBInstance"],
         "Resource": "arn:test:base"}]


def test_the_instance_script_carries_the_database_and_its_password(resources):
    script = resources[INSTANCE]["userData"]
    assert 'DB_HOST="database-test.abc.eu-west-1.rds.amazonaws.com"' in script
    assert 'DB_ID="database-test"' in script
    assert f'SECRET="{FAKE_SECRET}"' in script


def meets(rule: dict, entry: dict) -> bool:
    """Whether `entry` meets a Choice rule: a StringEquals or an Or of them."""
    if "Or" in rule:
        return any(meets(r, entry) for r in rule["Or"])
    return entry[rule["Variable"].removeprefix("$.")] == rule["StringEquals"]


def walk(definition: dict, database_states: list[str], instance_state: str) -> list[str]:
    """The states the machine goes through with fake answers: the database gives
    `database_states` in order (the last one repeats) and the instance `instance_state`.
    Understands only what the machine uses."""
    visited, name, entry, answers = [], definition["StartAt"], {}, list(database_states)
    for _ in range(200):
        visited.append(name)
        state = definition["States"][name]
        if state["Type"] == "Succeed" or state.get("End"):
            return visited
        if state["Type"] == "Task":
            if "describeDBInstances" in state["Resource"]:
                entry = {"estado": answers.pop(0) if len(answers) > 1 else answers[0]}
            elif "describeInstances" in state["Resource"]:
                entry = {"estado": instance_state}
        if state["Type"] == "Choice":
            name = next((r["Next"] for r in state["Choices"] if meets(r, entry)),
                        state["Default"])
        else:
            name = state["Next"]
    raise AssertionError(f"the machine does not end: {visited[-10:]}")


def test_the_rule_only_watches_the_7_day_start_of_that_database(resources):
    assert json.loads(resources[RULE]["eventPattern"]) == {
        "source": ["aws.rds"], "detail-type": ["RDS DB Instance Event"],
        "resources": ["arn:test:base"], "detail": {"EventID": ["RDS-EVENT-0154"]}}
    assert resources[TARGET]["arn"] == "arn:test:vigia"
    assert resources[TARGET]["roleArn"] == "arn:test:avisos"


@pytest.mark.parametrize(("database_states", "instance", "last"), [
    (["available"], "stopped", "Parar"),
    (["starting", "starting", "available"], "stopped", "Parar"),
    (["available"], "running", "Dejarla"),
    (["available"], "pending", "Dejarla"),
    (["starting", "available"], "stopping", "Parar"),
])
def test_the_state_machine_stops_the_database_only_if_the_demo_is_off(
        resources, database_states, instance, last):
    definition = json.loads(resources[STATE_MACHINE]["definition"])
    visited = walk(definition, database_states, instance)
    assert visited[-1] == last
    # It looks at the instance once the database is available, just before stopping.
    assert visited[-3:-1] == ["Instancia", "Encendida"]


@pytest.mark.parametrize("database_states", [["stopped"], ["starting", "stopping"]])
def test_the_state_machine_ends_if_someone_stopped_the_database_while_waiting(
        resources, database_states):
    definition = json.loads(resources[STATE_MACHINE]["definition"])
    visited = walk(definition, database_states, "stopped")
    assert visited[-1] == "Parada"
    assert "Parar" not in visited


def test_every_state_machine_step_that_calls_aws_retries_a_few_times(resources):
    # A passing AWS error must not leave the database on for another 7 days.
    states = json.loads(resources[STATE_MACHINE]["definition"])["States"]
    tasks = {name: e for name, e in states.items() if e["Type"] == "Task"}
    assert set(tasks) == {"Base", "Instancia", "Parar"}
    for task in tasks.values():
        assert task["Retry"] == [{"ErrorEquals": ["States.ALL"], "IntervalSeconds": 30,
                                  "MaxAttempts": 5, "BackoffRate": 2}]


def test_the_state_machine_names_that_database_and_instance_and_quits_at_6_hours(resources):
    definition = json.loads(resources[STATE_MACHINE]["definition"])
    states = definition["States"]
    assert states["Base"]["Parameters"] == {"DbInstanceIdentifier": "database-test"}
    assert states["Parar"]["Parameters"] == {"DbInstanceIdentifier": "database-test"}
    assert states["Instancia"]["Parameters"] == {"InstanceIds": ["demo-id"]}
    assert definition["TimeoutSeconds"] == 6 * 3600
    assert resources[STATE_MACHINE]["roleArn"] == "arn:test:vigia"


def test_each_watchdog_role_does_exactly_its_part(resources):
    assert json.loads(resources[WATCHDOG_ROLE]["assumeRolePolicy"])["Statement"][0]["Principal"] == {
        "Service": "states.amazonaws.com"}
    assert json.loads(resources[WATCHDOG_POLICY]["policy"])["Statement"] == [
        {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StopDBInstance"],
         "Resource": "arn:test:base"},
        {"Effect": "Allow", "Action": "ec2:DescribeInstances", "Resource": "*"}]
    assert json.loads(resources[ALERTS_ROLE]["assumeRolePolicy"])["Statement"][0]["Principal"] == {
        "Service": "events.amazonaws.com"}
    assert json.loads(resources[ALERTS_POLICY]["policy"])["Statement"] == [
        {"Effect": "Allow", "Action": "states:StartExecution", "Resource": "arn:test:vigia"}]


def test_the_web_log_keeps_90_days_and_goes_with_the_stack(resources):
    # No `skipDestroy`, so `pulumi destroy` removes it with the rest.
    assert resources[LOG] == {"name": "/boe-demo/web", "retentionInDays": 90}
    assert infra.LOG_GROUP == "/boe-demo/web"


def test_the_role_only_creates_streams_and_writes_lines_to_the_log(resources):
    policy = json.loads(resources[LOG_WRITE]["policy"])
    # No logs:CreateLogGroup: Pulumi creates the group.
    assert policy["Statement"] == [{
        "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
        "Resource": f"{LOG_ARN}:*"}]
    assert resources[LOG_WRITE]["role"] == "instancia-id"


@pytest.mark.parametrize(("resource", "name", "filter_"), [
    ("consulta-preguntas", "questions", 'filter event = "chat.question"'),
    ("consulta-peticiones", "requests", 'filter event = "web.request"'),
    ("consulta-errores", "errors", 'filter level = "ERROR"'),
    ("consulta-rechazos", "refusals", 'filter event = "chat.rejection"'),
    ("consulta-arranques", "starts", 'filter event = "web.ready"'),
])
def test_every_saved_query_reads_the_log_and_its_event(resources, resource, name, filter_):
    query = resources[(QUERY, resource)]
    # `boe-demo/` makes a folder in the console.
    assert query["name"] == f"boe-demo/{name}"
    assert query["logGroupNames"] == ["/boe-demo/web"]
    assert filter_ in query["queryString"]


def test_the_starts_query_asks_how_long_each_start_took(resources):
    # The query runs nowhere before a deployment, so each field is looked up in its emitter.
    (first, *_) = resources[(QUERY, "consulta-arranques")]["queryString"].splitlines()
    fields = set(first.removeprefix("fields ").split(", ")) - {"@timestamp"}
    assert {"startup_s", "lists_s"} <= fields
    emitter = (model_name.ROOT / "src/boe_agent/commands/web.py").read_text()
    assert [c for c in sorted(fields) if f'"{c}"' not in emitter] == []


def test_the_instance_waits_for_its_objects_and_the_role_permissions(resources):
    names = {urn.rsplit("::", 1)[1] for urn in MOCKS.dependencies[INSTANCE]}
    assert {"codigo", "volcado", "ssm", "lectura-bucket", "base", "escritura-registro"} <= names


def test_the_outputs_name_instance_bucket_database_watchdog_and_log(outputs):
    assert outputs == {"idInstancia": "demo-id", "bucket": "boe-demo-test",
                       "idBase": "database-test", "maquinaVigia": "arn:test:vigia",
                       "grupoRegistro": "/boe-demo/web"}
