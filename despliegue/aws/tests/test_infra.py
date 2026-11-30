"""Lo que la pila declara, leído de los mocks (diseño 2026-10-13-demo-aws §3, §9)."""

import json

import pytest

import infra
import nombre_modelo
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
ROL_VIGIA = ("aws:iam/role:Role", "vigia")
POLITICA_VIGIA = ("aws:iam/rolePolicy:RolePolicy", "vigia")
MAQUINA = ("aws:sfn/stateMachine:StateMachine", "vigia")
REGLA = ("aws:cloudwatch/eventRule:EventRule", "siete-dias")
DESTINO = ("aws:cloudwatch/eventTarget:EventTarget", "siete-dias")
ROL_AVISOS = ("aws:iam/role:Role", "avisos")
POLITICA_AVISOS = ("aws:iam/rolePolicy:RolePolicy", "avisos")
VIGIA = (ROL_VIGIA, POLITICA_VIGIA, MAQUINA, REGLA, DESTINO, ROL_AVISOS, POLITICA_AVISOS)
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
        GRUPO_BASE, BASE, POLITICA_BASE, *VIGIA,
        REGISTRO, ESCRITURA,
        *[(CONSULTA, f"consulta-{c}")
          for c in ("preguntas", "peticiones", "errores", "rechazos", "arranques")]])


def test_el_grupo_no_tiene_ninguna_entrada(recursos):
    grupo = recursos[GRUPO]
    assert not grupo.get("ingress")
    assert grupo["egress"] == [
        {"protocol": "-1", "fromPort": 0, "toPort": 0, "cidrBlocks": ["0.0.0.0/0"]}]


@pytest.mark.parametrize("grupo", [GRUPO, GRUPO_BASE])
def test_la_descripcion_de_un_grupo_es_ascii(recursos, grupo):
    # EC2 rechaza con un 400 la descripción de un grupo que tenga una tilde.
    assert recursos[grupo]["description"].isascii()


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


def cumple(regla: dict, entrada: dict) -> bool:
    """Si `entrada` cumple una regla de un Choice: un StringEquals o un Or de ellos."""
    if "Or" in regla:
        return any(cumple(r, entrada) for r in regla["Or"])
    return entrada[regla["Variable"].removeprefix("$.")] == regla["StringEquals"]


def recorrer(definicion: dict, estados_base: list[str], estado_instancia: str) -> list[str]:
    """Los estados por los que pasa la máquina, con respuestas de mentira: la base contesta
    `estados_base` en orden (el último se repite) y la instancia, `estado_instancia`. Entiende
    lo que la máquina usa: Wait, Task con ResultSelector de un campo, Choice con StringEquals
    y Or, Succeed y End."""
    camino, nombre, entrada, respuestas = [], definicion["StartAt"], {}, list(estados_base)
    for _ in range(200):
        camino.append(nombre)
        estado = definicion["States"][nombre]
        if estado["Type"] == "Succeed" or estado.get("End"):
            return camino
        if estado["Type"] == "Task":
            if "describeDBInstances" in estado["Resource"]:
                entrada = {"estado": respuestas.pop(0) if len(respuestas) > 1 else respuestas[0]}
            elif "describeInstances" in estado["Resource"]:
                entrada = {"estado": estado_instancia}
        if estado["Type"] == "Choice":
            nombre = next((r["Next"] for r in estado["Choices"] if cumple(r, entrada)),
                          estado["Default"])
        else:
            nombre = estado["Next"]
    raise AssertionError(f"la máquina no termina: {camino[-10:]}")


def test_la_regla_solo_mira_el_arranque_a_los_7_dias_de_esa_base(recursos):
    assert json.loads(recursos[REGLA]["eventPattern"]) == {
        "source": ["aws.rds"], "detail-type": ["RDS DB Instance Event"],
        "resources": ["arn:prueba:base"], "detail": {"EventID": ["RDS-EVENT-0154"]}}
    assert recursos[DESTINO]["arn"] == "arn:prueba:vigia"
    assert recursos[DESTINO]["roleArn"] == "arn:prueba:avisos"


@pytest.mark.parametrize(("estados_base", "instancia", "final"), [
    (["available"], "stopped", "Parar"),
    (["starting", "starting", "available"], "stopped", "Parar"),
    (["available"], "running", "Dejarla"),
    (["available"], "pending", "Dejarla"),
    (["starting", "available"], "stopping", "Parar"),
])
def test_la_maquina_para_la_base_solo_si_la_demo_no_esta_encendida(
        recursos, estados_base, instancia, final):
    definicion = json.loads(recursos[MAQUINA]["definition"])
    camino = recorrer(definicion, estados_base, instancia)
    assert camino[-1] == final
    # La instancia se mira cuando la base ya está disponible, justo antes de parar.
    assert camino[-3:-1] == ["Instancia", "Encendida"]


@pytest.mark.parametrize("estados_base", [["stopped"], ["starting", "stopping"]])
def test_la_maquina_termina_si_alguien_paro_la_base_mientras_esperaba(recursos, estados_base):
    definicion = json.loads(recursos[MAQUINA]["definition"])
    camino = recorrer(definicion, estados_base, "stopped")
    assert camino[-1] == "Parada"
    assert "Parar" not in camino


def test_cada_paso_de_la_maquina_que_llama_a_aws_reintenta_unas_pocas_veces(recursos):
    # Un error pasajero de AWS (un throttle) no deja la base encendida otros 7 días.
    estados = json.loads(recursos[MAQUINA]["definition"])["States"]
    tareas = {nombre: e for nombre, e in estados.items() if e["Type"] == "Task"}
    assert set(tareas) == {"Base", "Instancia", "Parar"}
    for tarea in tareas.values():
        assert tarea["Retry"] == [{"ErrorEquals": ["States.ALL"], "IntervalSeconds": 30,
                                   "MaxAttempts": 5, "BackoffRate": 2}]


def test_la_maquina_habla_de_esa_base_y_esa_instancia_y_se_rinde_a_las_6_horas(recursos):
    definicion = json.loads(recursos[MAQUINA]["definition"])
    estados = definicion["States"]
    assert estados["Base"]["Parameters"] == {"DbInstanceIdentifier": "base-prueba"}
    assert estados["Parar"]["Parameters"] == {"DbInstanceIdentifier": "base-prueba"}
    assert estados["Instancia"]["Parameters"] == {"InstanceIds": ["demo-id"]}
    assert definicion["TimeoutSeconds"] == 6 * 3600
    assert recursos[MAQUINA]["roleArn"] == "arn:prueba:vigia"


def test_cada_rol_de_la_vigia_hace_justo_su_parte(recursos):
    assert json.loads(recursos[ROL_VIGIA]["assumeRolePolicy"])["Statement"][0]["Principal"] == {
        "Service": "states.amazonaws.com"}
    assert json.loads(recursos[POLITICA_VIGIA]["policy"])["Statement"] == [
        {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StopDBInstance"],
         "Resource": "arn:prueba:base"},
        {"Effect": "Allow", "Action": "ec2:DescribeInstances", "Resource": "*"}]
    assert json.loads(recursos[ROL_AVISOS]["assumeRolePolicy"])["Statement"][0]["Principal"] == {
        "Service": "events.amazonaws.com"}
    assert json.loads(recursos[POLITICA_AVISOS]["policy"])["Statement"] == [
        {"Effect": "Allow", "Action": "states:StartExecution", "Resource": "arn:prueba:vigia"}]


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


def test_arranques_pide_cuanto_tardo_cada_arranque(recursos):
    # El primer despliegue ha de decirlo. La consulta no corre en ninguna parte antes de ese
    # despliegue, y una errata en un nombre saldría entonces: cada uno se busca en quien lo emite.
    (primera, *_) = recursos[(CONSULTA, "consulta-arranques")]["queryString"].splitlines()
    campos = set(primera.removeprefix("fields ").split(", ")) - {"@timestamp"}
    assert {"arranque_s", "listas_s"} <= campos
    emisor = (nombre_modelo.RAIZ / "src/boe_agent/comandos/web.py").read_text()
    assert [c for c in sorted(campos) if f'"{c}"' not in emisor] == []


def test_la_instancia_espera_a_sus_objetos_y_a_los_permisos_del_rol(recursos):
    # El de escribir el registro también: así las líneas del primer arranque llegan desde el
    # principio y no tras los reintentos de Docker.
    nombres = {urn.rsplit("::", 1)[1] for urn in MOCKS.dependencias[INSTANCIA]}
    assert {"codigo", "volcado", "ssm", "lectura-bucket", "base", "escritura-registro"} <= nombres


def test_las_salidas_dicen_la_instancia_el_bucket_la_base_la_vigia_y_el_registro(salidas):
    assert salidas == {"idInstancia": "demo-id", "bucket": "boe-demo-prueba",
                       "idBase": "base-prueba", "maquinaVigia": "arn:prueba:vigia",
                       "grupoRegistro": "/boe-demo/web"}
