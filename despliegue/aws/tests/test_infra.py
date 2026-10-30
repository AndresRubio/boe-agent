"""Lo que la pila declara, leído de los mocks (diseño 2026-10-13-demo-aws §3, §9)."""

import json

import pytest

import infra
from conftest import AMI_FALSA, MOCKS, SECRETO_FALSO

INSTANCIA = ("aws:ec2/instance:Instance", "demo")
GRUPO = ("aws:ec2/securityGroup:SecurityGroup", "sin-entrada")
BLOQUEO = ("aws:s3/bucketPublicAccessBlock:BucketPublicAccessBlock", "datos")
BUCKET = ("aws:s3/bucket:Bucket", "datos")
ROL = ("aws:iam/role:Role", "instancia")
POLITICA = ("aws:iam/rolePolicy:RolePolicy", "lectura-bucket")
ANEXO = ("aws:iam/rolePolicyAttachment:RolePolicyAttachment", "ssm")
PERFIL = ("aws:iam/instanceProfile:InstanceProfile", "instancia")
PRESUPUESTO = ("aws:budgets/budget:Budget", "mensual")
BASE = ("aws:rds/instance:Instance", "base")
GRUPO_BASE = ("aws:ec2/securityGroup:SecurityGroup", "solo-instancia")
POLITICA_BASE = ("aws:iam/rolePolicy:RolePolicy", "base")


def test_declara_exactamente_los_recursos_del_diseno(recursos):
    assert sorted(recursos) == sorted([
        BUCKET, BLOQUEO,
        ("aws:s3/bucketObjectv2:BucketObjectv2", "codigo"),
        ("aws:s3/bucketObjectv2:BucketObjectv2", "volcado"),
        ROL, ANEXO, POLITICA, PERFIL, GRUPO, INSTANCIA, PRESUPUESTO,
        GRUPO_BASE, BASE, POLITICA_BASE])


def test_el_grupo_no_tiene_ninguna_entrada(recursos):
    grupo = recursos[GRUPO]
    assert not grupo.get("ingress")
    assert grupo["egress"] == [
        {"protocol": "-1", "fromPort": 0, "toPort": 0, "cidrBlocks": ["0.0.0.0/0"]}]


def test_la_instancia_exige_imdsv2_y_cifra_su_disco(recursos):
    instancia = recursos[INSTANCIA]
    assert instancia["metadataOptions"] == {
        "httpEndpoint": "enabled", "httpTokens": "required", "httpPutResponseHopLimit": 1}
    assert instancia["rootBlockDevice"] == {
        "volumeType": "gp3", "volumeSize": 30, "encrypted": True, "deleteOnTermination": True}


def test_ningun_contenedor_llega_a_las_credenciales_del_rol(recursos):
    # Un salto: el token de IMDSv2 no cruza el puente de Docker.
    assert recursos[INSTANCIA]["metadataOptions"]["httpPutResponseHopLimit"] == 1


def test_la_instancia_usa_la_ami_de_canonical_el_tipo_y_el_grupo(recursos):
    instancia = recursos[INSTANCIA]
    assert instancia["ami"] == AMI_FALSA
    assert [i.args["name"] for i in MOCKS.invocaciones
            if i.token == "aws:ssm/getParameter:getParameter"] == [infra.PARAMETRO_AMI]
    assert instancia["instanceType"] == "m7i-flex.large"
    assert instancia["vpcSecurityGroupIds"] == ["sin-entrada-id"]
    assert instancia["iamInstanceProfile"] == "instancia"
    assert instancia["associatePublicIpAddress"] is True
    assert instancia["userDataReplaceOnChange"] is True


def test_el_script_de_la_instancia_lleva_bucket_region_modelo_y_revision(recursos):
    script = recursos[INSTANCIA]["userData"]
    assert 'BUCKET="boe-demo-prueba"' in script
    assert 'REGION="eu-west-1"' in script
    assert f'MODELO="{infra.MODELO}"' in script
    assert f'MODELO_BASE="{infra.MODELO_BASE}"' in script
    assert "Revisión del código: abc123" in script


def test_el_bucket_bloquea_todo_acceso_publico(recursos):
    assert recursos[BUCKET] == {"bucketPrefix": "boe-demo-", "forceDestroy": True}
    assert recursos[BLOQUEO] == {
        "bucket": "datos-id", "blockPublicAcls": True, "blockPublicPolicy": True,
        "ignorePublicAcls": True, "restrictPublicBuckets": True}


def test_el_rol_solo_lo_asume_ec2(recursos):
    confianza = json.loads(recursos[ROL]["assumeRolePolicy"])
    assert confianza["Statement"] == [{
        "Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"},
        "Action": "sts:AssumeRole"}]
    assert recursos[PERFIL] == {"role": "instancia"}


def test_el_rol_solo_lee_su_bucket_y_habla_con_ssm(recursos):
    politica = json.loads(recursos[POLITICA]["policy"])
    assert politica["Statement"] == [
        {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::boe-demo-prueba"},
        {"Effect": "Allow", "Action": "s3:GetObject",
         "Resource": "arn:aws:s3:::boe-demo-prueba/*"}]
    assert recursos[ANEXO] == {"role": "instancia", "policyArn": infra.POLITICA_SSM}


def test_el_presupuesto_avisa_al_50_80_y_100(recursos):
    presupuesto = recursos[PRESUPUESTO]
    assert (presupuesto["budgetType"], presupuesto["timeUnit"], presupuesto["limitUnit"]) == (
        "COST", "MONTHLY", "USD")
    assert presupuesto["limitAmount"] == "10"
    assert [(n["threshold"], n["notificationType"], n["thresholdType"],
             n["subscriberEmailAddresses"]) for n in presupuesto["notifications"]] == [
        (u, "ACTUAL", "PERCENTAGE", ["avisos@example.org"]) for u in (50, 80, 100)]


def test_el_presupuesto_cuenta_el_gasto_que_pagan_los_creditos(recursos):
    # Con los créditos del plan gratuito descontados, el coste neto es 0 y no avisaría nunca.
    assert recursos[PRESUPUESTO]["costTypes"] == {"includeCredit": False}


def test_la_revision_preparada_tiene_que_ser_el_head():
    infra.comprobar_revision("a" * 40, "a" * 40)
    with pytest.raises(RuntimeError, match=r"salida/REVISION es b{12} y el repositorio está en "
                                           r"a{12}: corre despliegue/aws/preparar.sh otra vez"):
        infra.comprobar_revision("b" * 40, "a" * 40)


def test_la_base_es_postgres_16_micro_privada_cifrada_y_sin_instantanea_final(recursos):
    base = recursos[BASE]
    assert {k: base[k] for k in (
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
    # Sin clave en el programa: la genera y la guarda RDS.
    assert "password" not in base


def test_la_base_y_la_instancia_estan_en_la_zona_de_la_configuracion(recursos):
    assert recursos[BASE]["availabilityZone"] == "eu-west-1a"
    assert recursos[INSTANCIA]["availabilityZone"] == "eu-west-1a"


def test_a_la_base_solo_llega_la_instancia(recursos):
    assert recursos[BASE]["vpcSecurityGroupIds"] == ["solo-instancia-id"]
    grupo = recursos[GRUPO_BASE]
    assert grupo["ingress"] == [{"protocol": "tcp", "fromPort": 5432, "toPort": 5432,
                                 "securityGroups": ["sin-entrada-id"]}]
    assert not grupo.get("egress")
    # El grupo de la instancia sigue sin ninguna entrada.
    assert not recursos[GRUPO].get("ingress")


def test_el_rol_lee_una_clave_y_ve_y_arranca_una_base(recursos):
    politica = json.loads(recursos[POLITICA_BASE]["policy"])
    assert recursos[POLITICA_BASE]["role"] == "instancia-id"
    assert politica["Statement"] == [
        {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": SECRETO_FALSO},
        {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StartDBInstance"],
         "Resource": "arn:prueba:base"}]


def test_el_script_de_la_instancia_lleva_la_base_y_su_clave(recursos):
    script = recursos[INSTANCIA]["userData"]
    assert 'BASE="base-prueba.abc.eu-west-1.rds.amazonaws.com"' in script
    assert 'ID_BASE="base-prueba"' in script
    assert f'SECRETO="{SECRETO_FALSO}"' in script
