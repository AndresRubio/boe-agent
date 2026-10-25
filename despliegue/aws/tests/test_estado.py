"""El bucket del estado de Pulumi (`estado/`, diseño 2026-10-13-demo-aws DA-4), leído de los
mocks, y los dos `Pulumi.yaml` que lo nombran."""

import json

import yaml

import bucket_estado
from conftest import AQUI, MOCKS

BUCKET = ("aws:s3/bucket:Bucket", "estado")
VERSIONADO = ("aws:s3/bucketVersioning:BucketVersioning", "estado")
CIFRADO = ("aws:s3/bucketServerSideEncryptionConfiguration:"
           "BucketServerSideEncryptionConfiguration", "estado")
BLOQUEO = ("aws:s3/bucketPublicAccessBlock:BucketPublicAccessBlock", "estado")
POLITICA = ("aws:s3/bucketPolicy:BucketPolicy", "solo-tls")
ARN = f"arn:aws:s3:::{bucket_estado.NOMBRE}"


def proyecto(ruta: str) -> dict:
    return yaml.safe_load((AQUI / ruta).read_text())


def test_declara_el_bucket_y_sus_cuatro_ajustes(recursos_estado):
    assert sorted(recursos_estado) == sorted([BUCKET, VERSIONADO, CIFRADO, BLOQUEO, POLITICA])


def test_el_bucket_lleva_su_nombre_y_no_se_borra_con_objetos_dentro(recursos_estado):
    # Sin `forceDestroy`: AWS no borra un bucket con objetos, y los objetos son el estado.
    assert recursos_estado[BUCKET] == {"bucket": bucket_estado.NOMBRE}


def test_quitarlo_todo_no_lo_cuenta_como_resto_de_la_demo():
    # El LEEME busca lo que queda de la demo con `aws s3 ls | grep boe-demo-`.
    assert "boe-demo-" not in bucket_estado.NOMBRE


def test_los_cinco_recursos_estan_protegidos_y_no_se_retienen(recursos_estado):
    assert {clave: MOCKS.opciones[clave] for clave in recursos_estado} == {
        clave: {"protect": True, "retainOnDelete": False} for clave in recursos_estado}


def test_el_bucket_guarda_las_versiones_viejas(recursos_estado):
    assert recursos_estado[VERSIONADO] == {
        "bucket": "estado-id", "versioningConfiguration": {"status": "Enabled"}}


def test_el_bucket_cifra_con_sse_s3(recursos_estado):
    assert recursos_estado[CIFRADO] == {
        "bucket": "estado-id",
        "rules": [{"applyServerSideEncryptionByDefault": {"sseAlgorithm": "AES256"}}]}


def test_el_bucket_bloquea_todo_acceso_publico(recursos_estado):
    assert recursos_estado[BLOQUEO] == {
        "bucket": "estado-id", "blockPublicAcls": True, "blockPublicPolicy": True,
        "ignorePublicAcls": True, "restrictPublicBuckets": True}


def test_el_bucket_niega_toda_peticion_sin_tls(recursos_estado):
    assert recursos_estado[POLITICA]["bucket"] == "estado-id"
    assert json.loads(recursos_estado[POLITICA]["policy"])["Statement"] == [{
        "Sid": "SoloTLS", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
        "Resource": [ARN, f"{ARN}/*"],
        "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]


def test_la_demo_guarda_su_estado_en_el_bucket_que_crea_estado():
    # Pulumi.yaml no interpola: el nombre está escrito dos veces y esto las ata.
    region = proyecto("estado/Pulumi.yaml")["config"]["aws:region"]
    assert proyecto("Pulumi.yaml")["backend"] == {
        "url": f"s3://{bucket_estado.NOMBRE}?region={region}"}


def test_el_estado_del_bucket_vive_en_el_backend_local_y_usa_el_entorno_de_la_demo():
    estado = proyecto("estado/Pulumi.yaml")
    assert estado["backend"] == {"url": "file://~"}
    assert estado["runtime"]["options"] == {"toolchain": "uv", "virtualenv": "../.venv"}
