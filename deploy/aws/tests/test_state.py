"""The Pulumi state bucket (`state/`), read from the mocks, and the two `Pulumi.yaml` that name it.
Its resource names stay in Spanish: Pulumi would replace a renamed resource."""

import json

import yaml

import state_bucket
from conftest import HERE, MOCKS

BUCKET = ("aws:s3/bucket:Bucket", "estado")
VERSIONING = ("aws:s3/bucketVersioning:BucketVersioning", "estado")
ENCRYPTION = ("aws:s3/bucketServerSideEncryptionConfiguration:"
              "BucketServerSideEncryptionConfiguration", "estado")
ACCESS_BLOCK = ("aws:s3/bucketPublicAccessBlock:BucketPublicAccessBlock", "estado")
POLICY = ("aws:s3/bucketPolicy:BucketPolicy", "solo-tls")
ARN = f"arn:aws:s3:::{state_bucket.NAME}"


def project(path: str) -> dict:
    return yaml.safe_load((HERE / path).read_text())


def test_it_declares_the_bucket_and_its_four_settings(state_resources):
    assert sorted(state_resources) == sorted([BUCKET, VERSIONING, ENCRYPTION, ACCESS_BLOCK, POLICY])


def test_the_bucket_has_its_name_and_is_not_deleted_with_objects_inside(state_resources):
    # No `forceDestroy`: AWS then refuses to delete a bucket with objects.
    assert state_resources[BUCKET] == {"bucket": state_bucket.NAME}


def test_removing_everything_does_not_count_it_as_a_demo_leftover():
    # The README looks for leftovers with `aws s3 ls | grep boe-demo-`.
    assert "boe-demo-" not in state_bucket.NAME


def test_the_five_resources_are_protected_and_not_retained(state_resources):
    assert {key: MOCKS.options[key] for key in state_resources} == {
        key: {"protect": True, "retainOnDelete": False} for key in state_resources}


def test_the_bucket_keeps_old_versions(state_resources):
    assert state_resources[VERSIONING] == {
        "bucket": "estado-id", "versioningConfiguration": {"status": "Enabled"}}


def test_the_bucket_encrypts_with_sse_s3(state_resources):
    assert state_resources[ENCRYPTION] == {
        "bucket": "estado-id",
        "rules": [{"applyServerSideEncryptionByDefault": {"sseAlgorithm": "AES256"}}]}


def test_the_bucket_blocks_all_public_access(state_resources):
    assert state_resources[ACCESS_BLOCK] == {
        "bucket": "estado-id", "blockPublicAcls": True, "blockPublicPolicy": True,
        "ignorePublicAcls": True, "restrictPublicBuckets": True}


def test_the_bucket_denies_every_request_without_tls(state_resources):
    assert state_resources[POLICY]["bucket"] == "estado-id"
    assert json.loads(state_resources[POLICY]["policy"])["Statement"] == [{
        "Sid": "SoloTLS", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
        "Resource": [ARN, f"{ARN}/*"],
        "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]


def test_the_demo_keeps_its_state_in_the_bucket_that_state_creates():
    # Pulumi.yaml cannot interpolate, so the name is written twice.
    region = project("state/Pulumi.yaml")["config"]["aws:region"]
    assert project("Pulumi.yaml")["backend"] == {
        "url": f"s3://{state_bucket.NAME}?region={region}"}


def test_the_bucket_state_lives_in_the_local_backend_and_uses_the_demo_env():
    state = project("state/Pulumi.yaml")
    assert state["backend"] == {"url": "file://~"}
    assert state["runtime"]["options"] == {"toolchain": "uv", "virtualenv": "../.venv"}
