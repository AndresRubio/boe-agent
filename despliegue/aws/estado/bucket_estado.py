"""El bucket donde el stack `demo` guarda su estado de Pulumi (diseño 2026-10-13-demo-aws,
DA-4): versionado, cifrado, sin acceso público ni conexiones sin TLS, y protegido.
`crear` lo declara; `__main__.py` exporta su nombre.

Por qué un proyecto aparte: el bucket tiene que existir antes que el stack que guarda en
él, y `pulumi destroy` en la demo no debe poder llevárselo. Su propio estado queda en
`~/.pulumi` (`backend` en su `Pulumi.yaml`)."""

import json

import pulumi
import pulumi_aws as aws

#: Fijo porque el `Pulumi.yaml` de la demo lo nombra y no interpola (las pruebas comprueban
#: que coinciden). Por qué no empieza por `boe-demo-`: *Quitarlo todo* del LEEME busca así lo
#: que queda de la demo, y este bucket sobrevive a su `pulumi destroy`.
NOMBRE = "boe-agent-estado-pulumi-448703133709"


def politica_solo_tls(arn_bucket: str) -> str:
    """La política del bucket: niega toda petición que no vaya por TLS."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Sid": "SoloTLS", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
            "Resource": [arn_bucket, f"{arn_bucket}/*"],
            "Condition": {"Bool": {"aws:SecureTransport": "false"}},
        }],
    })


def crear() -> dict[str, pulumi.Output]:
    """Declara el bucket y sus cuatro ajustes, y devuelve la salida `bucket`.

    Por qué `protect` en los cinco y no sólo en el bucket: un cambio del programa que quitara
    el versionado o el bloqueo se negaría igual que un `pulumi destroy`. Por qué sin
    `force_destroy`: AWS no borra un bucket con objetos, y aquí los objetos son el estado de
    la demo. Por qué sin `retain_on_delete`: con `protect` ya hay que quitar la protección a
    propósito, y retenerlo dejaría un bucket que Pulumi ya no ve."""
    protegido = pulumi.ResourceOptions(protect=True)
    bucket = aws.s3.Bucket("estado", bucket=NOMBRE, opts=protegido)
    aws.s3.BucketVersioning(
        "estado", bucket=bucket.id,
        versioning_configuration=aws.s3.BucketVersioningVersioningConfigurationArgs(
            status="Enabled"),
        opts=protegido)
    # SSE-S3: la clave la lleva S3, sin KMS que pagar ni que perder.
    por_defecto = (
        aws.s3.BucketServerSideEncryptionConfigurationRuleApplyServerSideEncryptionByDefaultArgs)
    aws.s3.BucketServerSideEncryptionConfiguration(
        "estado", bucket=bucket.id,
        rules=[aws.s3.BucketServerSideEncryptionConfigurationRuleArgs(
            apply_server_side_encryption_by_default=por_defecto(sse_algorithm="AES256"))],
        opts=protegido)
    aws.s3.BucketPublicAccessBlock(
        "estado", bucket=bucket.id, block_public_acls=True, block_public_policy=True,
        ignore_public_acls=True, restrict_public_buckets=True, opts=protegido)
    aws.s3.BucketPolicy(
        "solo-tls", bucket=bucket.id, policy=bucket.arn.apply(politica_solo_tls),
        opts=protegido)
    return {"bucket": bucket.bucket}
