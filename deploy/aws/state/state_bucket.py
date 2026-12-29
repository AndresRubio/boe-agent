"""The bucket where the `demo` stack keeps its Pulumi state: versioned, encrypted, protected,
with no public access and TLS only.

It is a project of its own because the bucket has to exist before the stack that keeps its
state there, and `pulumi destroy` on the demo must not take it. Its own state stays in
`~/.pulumi` (`backend` in its `Pulumi.yaml`)."""

import json

import pulumi
import pulumi_aws as aws

#: Fixed, because the demo's `Pulumi.yaml` names it and cannot interpolate. It does not start
#: with `boe-demo-`, the prefix "Remove everything" in the README searches for leftovers.
NAME = "boe-agent-estado-pulumi-448703133709"


def tls_only_policy(bucket_arn: str) -> str:
    """The bucket's policy: denies every request without TLS."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Sid": "SoloTLS", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
            "Resource": [bucket_arn, f"{bucket_arn}/*"],
            "Condition": {"Bool": {"aws:SecureTransport": "false"}},
        }],
    })


def create() -> dict[str, pulumi.Output]:
    """Declares the bucket and its four settings, and returns the output `bucket`.

    All five are protected, so removing the versioning or the access block is refused like a
    `pulumi destroy`. There is no `force_destroy`: AWS then refuses to delete a bucket with
    objects, and these objects are the demo's state.

    The resource names stay in Spanish: Pulumi would replace a renamed resource."""
    protected = pulumi.ResourceOptions(protect=True)
    bucket = aws.s3.Bucket("estado", bucket=NAME, opts=protected)
    aws.s3.BucketVersioning(
        "estado", bucket=bucket.id,
        versioning_configuration=aws.s3.BucketVersioningVersioningConfigurationArgs(
            status="Enabled"),
        opts=protected)
    # SSE-S3: S3 holds the key, so there is no KMS key to pay for or lose.
    by_default = (
        aws.s3.BucketServerSideEncryptionConfigurationRuleApplyServerSideEncryptionByDefaultArgs)
    aws.s3.BucketServerSideEncryptionConfiguration(
        "estado", bucket=bucket.id,
        rules=[aws.s3.BucketServerSideEncryptionConfigurationRuleArgs(
            apply_server_side_encryption_by_default=by_default(sse_algorithm="AES256"))],
        opts=protected)
    aws.s3.BucketPublicAccessBlock(
        "estado", bucket=bucket.id, block_public_acls=True, block_public_policy=True,
        ignore_public_acls=True, restrict_public_buckets=True, opts=protected)
    aws.s3.BucketPolicy(
        "solo-tls", bucket=bucket.id, policy=bucket.arn.apply(tls_only_policy),
        opts=protected)
    return {"bucket": bucket.bucket}
