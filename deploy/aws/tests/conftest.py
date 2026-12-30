"""Pulumi's mocks for the tests: no call leaves for AWS. `resources` holds what the demo stack
registers, by `(type, name)`, with the inputs Pulumi hands the provider; `state_resources`, the same
for the state bucket; `outputs`, the resolved outputs of `infra.create`."""

import sys
from pathlib import Path

import pulumi
import pytest
from pulumi.runtime.mocks import MockMonitor

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "state"))

FAKE_AMI = "ami-0test"
SECRET_AMI = "ami-0marked-secret"
#: The administrator's secret that RDS manages, as it would give it when creating the database.
FAKE_SECRET = "arn:aws:secretsmanager:eu-west-1:123456789012:secret:rds!db-test"


class Mocks(pulumi.runtime.Mocks):
    def __init__(self):
        self.registered = []
        self.invocations = []
        #: By `(type, name)`, the options `protect` and `retainOnDelete` that reach the engine.
        self.options = {}
        #: By `(type, name)`, the URNs of the resources it depends on.
        self.dependencies = {}

    def new_resource(self, args):
        self.registered.append(args)
        state = dict(args.inputs)
        # What AWS would give back and the references between resources need.
        state.setdefault("name", args.name)
        state.setdefault("arn", f"arn:test:{args.name}")
        if args.typ == "aws:s3/bucket:Bucket":
            # The name the stack asks for or, with `bucket_prefix`, a test one.
            state.setdefault("bucket", "boe-demo-test")
            state["arn"] = f"arn:aws:s3:::{state['bucket']}"
        if args.typ == "aws:rds/instance:Instance":
            state.setdefault("identifier", "database-test")
            state.setdefault("address", "database-test.abc.eu-west-1.rds.amazonaws.com")
            state.setdefault("masterUserSecrets", [{"secretArn": FAKE_SECRET}])
        if args.typ == "aws:cloudwatch/logGroup:LogGroup":
            # As the provider gives it: without the `:*` the API adds.
            state["arn"] = f"arn:aws:logs:eu-west-1:123456789012:log-group:{state['name']}"
        return f"{args.name}-id", state

    def call(self, args):
        # A dict and not (dict, None): pulumi 3.268 iterates the second item without checking for None.
        self.invocations.append(args)
        if args.token == "aws:ssm/getParameter:getParameter":
            # `value` differs from `insecureValue` to show which one the stack reads.
            return {"id": args.args["name"], "name": args.args["name"], "value": SECRET_AMI,
                    "insecureValue": FAKE_AMI, "type": "String", "arn": "arn:test",
                    "version": 1, "withDecryption": True}
        return {}


class Monitor(MockMonitor):
    """The mocks' monitor, which also notes the options `new_resource` does not get."""

    def RegisterResource(self, request):
        self.mocks.options[(request.type, request.name)] = {
            "protect": request.protect, "retainOnDelete": request.retainOnDelete}
        self.mocks.dependencies[(request.type, request.name)] = list(request.dependencies)
        return super().RegisterResource(request)


MOCKS = Mocks()
pulumi.runtime.set_mocks(MOCKS, preview=False, monitor=Monitor(MOCKS))


def declare(create) -> tuple[dict, dict]:
    """Calls `create` with the mocks and returns what it registered, by `(type, name)`, and its
    resolved outputs. Only what this call registered, because both stacks share the mocks."""
    before = len(MOCKS.registered)
    resolved: dict = {}

    @pulumi.runtime.test
    def wait_for():
        return pulumi.Output.all(**create()).apply(resolved.update)

    wait_for()
    return {(r.typ, r.name): r.inputs for r in MOCKS.registered[before:]}, resolved


@pytest.fixture(scope="session")
def settings(tmp_path_factory):
    import infra

    d = tmp_path_factory.mktemp("output")
    (d / "boe-agent.bundle").write_bytes(b"bundle")
    (d / "boe_demo.dump").write_bytes(b"dump")
    return infra.Settings(
        instance_type="m7i-flex.large", model=infra.MODEL, base_model=infra.BASE_MODEL,
        alerts_email="alerts@example.org", monthly_limit_usd="10", revision="abc123",
        bundle=str(d / "boe-agent.bundle"), dump=str(d / "boe_demo.dump"),
        zone="eu-west-1a")


@pytest.fixture(scope="session")
def declared(settings):
    import infra

    return declare(lambda: infra.create(settings, "eu-west-1"))


@pytest.fixture(scope="session")
def resources(declared):
    return declared[0]


@pytest.fixture(scope="session")
def outputs(declared):
    return declared[1]


@pytest.fixture(scope="session")
def state_resources():
    import state_bucket

    return declare(state_bucket.create)[0]
