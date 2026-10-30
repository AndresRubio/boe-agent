"""Lo que la pila declara, leído de los mocks (diseño 2026-10-13-demo-aws §3, §9)."""

import json

import pytest

import infra
from conftest import AMI_FALSA, MOCKS

INSTANCIA = ("aws:ec2/instance:Instance", "demo")
GRUPO = ("aws:ec2/securityGroup:SecurityGroup", "sin-entrada")
BLOQUEO = ("aws:s3/bucketPublicAccessBlock:BucketPublicAccessBlock", "datos")
BUCKET = ("aws:s3/bucket:Bucket", "datos")
ROL = ("aws:iam/role:Role", "instancia")
POLITICA = ("aws:iam/rolePolicy:RolePolicy", "lectura-bucket")
ANEXO = ("aws:iam/rolePolicyAttachment:RolePolicyAttachment", "ssm")
PERFIL = ("aws:iam/instanceProfile:InstanceProfile", "instancia")
PRESUPUESTO = ("aws:budgets/budget:Budget", "mensual")
REGISTRO = ("aws:cloudwatch/logGroup:LogGroup", "web")
ESCRITURA = ("aws:iam/rolePolicy:RolePolicy", "escritura-registro")
CONSULTA = "aws:cloudwatch/queryDefinition:QueryDefinition"
#: El ARN que los mocks dan al grupo del registro (conftest), sin `:*`.
ARN_REGISTRO = "arn:aws:logs:eu-west-1:123456789012:log-group:/boe-demo/web"


def test_declara_exactamente_los_recursos_del_diseno(recursos):
    assert sorted(recursos) == sorted([
        BUCKET, BLOQUEO,
        ("aws:s3/bucketObjectv2:BucketObjectv2", "codigo"),
        ("aws:s3/bucketObjectv2:BucketObjectv2", "volcado"),
        ROL, ANEXO, POLITICA, PERFIL, GRUPO, INSTANCIA, PRESUPUESTO,
        REGISTRO, ESCRITURA,
        *[(CONSULTA, f"consulta-{c}")
          for c in ("preguntas", "peticiones", "errores", "rechazos", "arranques")]])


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


def test_el_registro_de_la_web_guarda_90_dias_y_se_va_con_la_pila(recursos):
    # Sin `skipDestroy`, sin clave de KMS propia y en la clase Standard: `pulumi destroy` lo
    # borra con lo demás (diseño 2026-10-29-registro-cloudwatch DC-4).
    assert recursos[REGISTRO] == {"name": "/boe-demo/web", "retentionInDays": 90}
    assert infra.GRUPO_REGISTRO == "/boe-demo/web"


def test_el_rol_solo_crea_flujos_y_escribe_lineas_en_el_registro(recursos):
    politica = json.loads(recursos[ESCRITURA]["policy"])
    # Sin logs:CreateLogGroup: el grupo lo crea Pulumi y Docker no lo pide.
    assert politica["Statement"] == [{
        "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
        "Resource": f"{ARN_REGISTRO}:*"}]
    assert recursos[ESCRITURA]["role"] == "instancia-id"


@pytest.mark.parametrize(("clave", "filtro"), [
    ("preguntas", 'filter evento = "chat.pregunta"'),
    ("peticiones", 'filter evento = "web.peticion"'),
    ("errores", 'filter level = "ERROR"'),
    ("rechazos", 'filter evento = "chat.rechazo"'),
    ("arranques", 'filter evento = "web.listo"'),
])
def test_cada_consulta_guardada_lee_el_registro_y_su_evento(recursos, clave, filtro):
    consulta = recursos[(CONSULTA, f"consulta-{clave}")]
    # `boe-demo/` hace una carpeta en la consola.
    assert consulta["name"] == f"boe-demo/{clave}"
    assert consulta["logGroupNames"] == ["/boe-demo/web"]
    assert filtro in consulta["queryString"]


def test_arranques_no_pide_la_lista_periodo(recursos):
    # Logs Insights parte una lista JSON en `periodo.0`, `periodo.1`: no daría una columna.
    assert "periodo" not in recursos[(CONSULTA, "consulta-arranques")]["queryString"]


def test_la_instancia_espera_a_sus_objetos_y_a_los_permisos_del_rol(recursos):
    # El de escribir el registro también: así las líneas del primer arranque llegan desde el
    # principio y no tras los reintentos de Docker.
    nombres = {urn.rsplit("::", 1)[1] for urn in MOCKS.dependencias[INSTANCIA]}
    assert {"codigo", "volcado", "ssm", "lectura-bucket", "escritura-registro"} <= nombres


def test_las_salidas_dicen_la_instancia_el_bucket_y_el_grupo_del_registro(salidas):
    assert salidas == {"idInstancia": "demo-id", "bucket": "boe-demo-prueba",
                       "grupoRegistro": "/boe-demo/web"}
