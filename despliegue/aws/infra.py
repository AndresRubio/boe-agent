"""Los recursos de la demo en AWS (diseño 2026-10-13-demo-aws §3): un bucket
privado con el código y el volcado, un rol que lee ese bucket, habla con SSM,
lee la clave de la base y la arranca, y escribe el registro de la web, un grupo de
seguridad sin ninguna entrada, la instancia, la base en RDS con su grupo, un presupuesto
con avisos y el grupo de CloudWatch Logs del registro con sus consultas guardadas (diseño
2026-10-29-registro-cloudwatch §4). `crear` los declara; `__main__.py` le pasa la
configuración.

Por qué una función y no código suelto en `__main__.py`: las pruebas la llaman
con los mocks de Pulumi y sin cuenta de AWS."""

import json
from dataclasses import dataclass
from pathlib import Path

import pulumi
import pulumi_aws as aws

import nombre_modelo

#: La AMI de Ubuntu 24.04 (x86_64, gp3) que Canonical publica en SSM.
PARAMETRO_AMI = (
    "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
)
POLITICA_SSM = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
#: Porcentajes del límite mensual a los que avisa el presupuesto.
UMBRALES = (50, 80, 100)
TIPO_INSTANCIA = "m7i-flex.large"
#: El modelo horneado con la huella del prompt congelado (DA-1) y su base. El nombre se
#: calcula al cargar con la huella de `instrucciones.py` (ver `nombre_modelo.py`); el stack puede
#: fijar otro con la clave `modelo` (`__main__.py`).
MODELO_BASE = nombre_modelo.MODELO_BASE
MODELO = nombre_modelo.modelo_horneado(MODELO_BASE)
PLANTILLA = Path(__file__).with_name("arranque.sh.plantilla")
#: La base en RDS (diseño 2026-10-29-demo-aws-rds §3): el PostgreSQL mayor del contenedor de
#: la copia (`pgvector/pgvector:pg16`), la clase del plan gratuito, y el usuario y la base del
#: contenedor (`docker-compose.demo.yml`), para que el volcado restaure con su dueño.
MOTOR_BASE = "16"
CLASE_BASE = "db.t4g.micro"
USUARIO_BASE = "boe"
NOMBRE_BASE = "boe"
PUERTO_BASE = 5432
#: El grupo de CloudWatch Logs del registro de la web. `despliegue/compose.cloudwatch.yml`
#: lo repite, y `tests/test_compose.py` ata los dos.
GRUPO_REGISTRO = "/boe-demo/web"
RETENCION_REGISTRO_DIAS = 90
#: Las consultas guardadas de Logs Insights, por su nombre tras `boe-demo/`, que la consola
#: enseña como una carpeta. El panel de la demo del diseño 2026-10-20-registro §4. Por qué
#: `arranques` no pide `periodo`: es una lista, y Logs Insights la parte en `periodo.0`,
#: `periodo.1`.
CONSULTAS = {
    "preguntas": (
        "fields @timestamp, resultado, segundos, intento\n"
        '| filter evento = "chat.pregunta"\n'
        "| stats count(*) as preguntas, pct(segundos, 50) as p50,"
        " pct(segundos, 95) as p95 by resultado, bin(1d)"),
    "peticiones": (
        'filter evento = "web.peticion"\n'
        "| stats count(*) as peticiones, pct(ms, 95) as p95_ms by ruta, estado"),
    "errores": (
        "fields @timestamp, evento, ruta, estado, excepcion\n"
        '| filter level = "ERROR"\n'
        "| sort @timestamp desc"),
    "rechazos": (
        'filter evento = "chat.rechazo"\n'
        "| stats count(*) as rechazos by motivo, bin(1h)"),
    "arranques": (
        "fields @timestamp, modelo, huella, prompt_en_el_modelo\n"
        '| filter evento = "web.listo"\n'
        "| sort @timestamp desc"),
}


@dataclass(frozen=True)
class Ajustes:
    """Lo que `__main__.py` lee de la configuración del stack y de `salida/`."""

    tipo_instancia: str
    modelo: str
    modelo_base: str
    correo_avisos: str
    limite_mensual_usd: str
    revision: str
    bundle: str
    volcado: str
    zona: str


def renderizar_arranque(*, bucket: str, region: str, modelo: str, modelo_base: str,
                        revision: str, base: str, id_base: str, secreto: str) -> str:
    """El script del primer arranque con sus ocho marcas `@@…@@` rellenas.
    Lanza `ValueError` si queda alguna.

    Por qué marcas `@@…@@` y no `string.Template`: el script es bash y usa `$`."""
    texto = PLANTILLA.read_text()
    valores = {"BUCKET": bucket, "REGION": region, "MODELO": modelo,
               "MODELO_BASE": modelo_base, "REVISION": revision, "BASE": base,
               "ID_BASE": id_base, "SECRETO": secreto}
    for clave, valor in valores.items():
        texto = texto.replace(f"@@{clave}@@", valor)
    if "@@" in texto:
        raise ValueError("el script del arranque conserva una marca @@…@@ sin rellenar")
    return texto


def comprobar_revision(preparada: str, cabeza: str) -> None:
    """Lanza `RuntimeError` si la revisión de `salida/REVISION` no es el `HEAD`.

    Por qué: un commit posterior a `preparar.sh` subiría un bundle viejo con la
    revisión vieja. Aquí y no en `__main__.py` para que las pruebas la llamen."""
    if preparada != cabeza:
        raise RuntimeError(f"salida/REVISION es {preparada[:12]} y el repositorio está en "
                           f"{cabeza[:12]}: corre despliegue/aws/preparar.sh otra vez")


def politica_lectura(arn_bucket: str) -> str:
    """La política en línea del rol: listar el bucket y leer sus objetos, nada más."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": arn_bucket},
            {"Effect": "Allow", "Action": "s3:GetObject", "Resource": f"{arn_bucket}/*"},
        ],
    })


def politica_base(arn_secreto: str, arn_base: str) -> str:
    """La política en línea del rol para la base: leer la clave del administrador, y ver y
    arrancar esa base, nada más. El primer arranque la arranca si la encuentra parada."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue",
             "Resource": arn_secreto},
            {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StartDBInstance"],
             "Resource": arn_base},
        ],
    })


def politica_escritura(arn_grupo: str) -> str:
    """La política en línea que deja a Docker escribir el registro de la web: crear los
    flujos del grupo y poner sus líneas, nada más. Por qué `:*`: el proveedor da el ARN
    del grupo sin él, y los flujos cuelgan de ahí."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
            "Resource": f"{arn_grupo}:*",
        }],
    })


def confianza(servicio: str) -> str:
    """La política de confianza de un rol que sólo asume `servicio`."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Service": servicio},
            "Action": "sts:AssumeRole",
        }],
    })


CONFIANZA_EC2 = confianza("ec2.amazonaws.com")

#: Lo que RDS emite cuando arranca una base que lleva 7 días parada (diseño
#: 2026-10-29-demo-aws-rds §1.1). Un arranque de una persona o del primer arranque es
#: otro aviso, y la vigía no lo mira.
EVENTO_SIETE_DIAS = "RDS-EVENT-0154"


def patron_siete_dias(arn_base: str) -> str:
    """El patrón de EventBridge: sólo ese aviso y sólo de esa base."""
    return json.dumps({"source": ["aws.rds"], "detail-type": ["RDS DB Instance Event"],
                       "resources": [arn_base], "detail": {"EventID": [EVENTO_SIETE_DIAS]}})


def maquina_vigia(id_base: str, id_instancia: str) -> str:
    """La máquina de Step Functions que vuelve a parar la base que AWS arrancó a los 7 días
    (diseño 2026-10-29-demo-aws-rds §3). Espera a que esté disponible, porque sólo una base
    disponible se puede parar, y entonces mira la instancia: si está en marcha o arrancando,
    la deja, para no quitarle la base a una demo que se encendió mientras esperaba.

    Una base que alguien paró mientras tanto termina la máquina en `Parada`.

    Por qué un tope de 6 h: una base que no llega a disponible no deja la máquina dando
    vueltas, y gastando transiciones, para siempre. Por qué cada paso que llama a AWS
    reintenta: sin eso, un error pasajero (un throttle) termina la ejecución y la base sigue
    encendida hasta el aviso siguiente, 7 días después. Los campos de RDS van con los nombres
    del SDK de Step Functions (`DbInstanceIdentifier`), no con los de la API de RDS."""
    reintentos = [{"ErrorEquals": ["States.ALL"], "IntervalSeconds": 30, "MaxAttempts": 5,
                   "BackoffRate": 2}]
    return json.dumps({
        "Comment": "boe-demo: vuelve a parar la base que AWS arrancó a los 7 días",
        "TimeoutSeconds": 6 * 3600,
        "StartAt": "Esperar",
        "States": {
            "Esperar": {"Type": "Wait", "Seconds": 60, "Next": "Base"},
            "Base": {
                "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:rds:describeDBInstances",
                "Parameters": {"DbInstanceIdentifier": id_base},
                "ResultSelector": {"estado.$": "$.DbInstances[0].DbInstanceStatus"},
                "Retry": reintentos, "Next": "Disponible"},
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
                "Parameters": {"InstanceIds": [id_instancia]},
                "ResultSelector": {"estado.$": "$.Reservations[0].Instances[0].State.Name"},
                "Retry": reintentos, "Next": "Encendida"},
            "Encendida": {
                "Type": "Choice",
                "Choices": [{"Or": [
                    {"Variable": "$.estado", "StringEquals": "running"},
                    {"Variable": "$.estado", "StringEquals": "pending"}],
                    "Next": "Dejarla"}],
                "Default": "Parar"},
            "Parar": {
                "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:rds:stopDBInstance",
                "Parameters": {"DbInstanceIdentifier": id_base}, "Retry": reintentos,
                "End": True},
            "Dejarla": {"Type": "Succeed"},
        },
    })


def politica_vigia(arn_base: str) -> str:
    """La máquina ve y para esa base, y ve instancias (`DescribeInstances` no admite recurso)."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StopDBInstance"],
             "Resource": arn_base},
            {"Effect": "Allow", "Action": "ec2:DescribeInstances", "Resource": "*"},
        ],
    })


def politica_avisos(arn_maquina: str) -> str:
    """EventBridge sólo arranca esa máquina."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Action": "states:StartExecution",
                       "Resource": arn_maquina}],
    })


def crear(a: Ajustes, region: str) -> dict[str, pulumi.Output]:
    """Declara los recursos y devuelve las salidas `idInstancia`, `bucket`, `idBase`,
    `maquinaVigia` y `grupoRegistro`.

    Por qué la instancia depende de los dos objetos y de los permisos del rol: su
    primer arranque descarga los objetos con ese rol, y sin ellos fallaría al primer
    paso; y con el permiso de escribir el registro, las líneas del primer arranque llegan
    desde el principio y no tras los reintentos de Docker."""
    bucket = aws.s3.Bucket("datos", bucket_prefix="boe-demo-", force_destroy=True)
    aws.s3.BucketPublicAccessBlock(
        "datos", bucket=bucket.id, block_public_acls=True, block_public_policy=True,
        ignore_public_acls=True, restrict_public_buckets=True)
    codigo = aws.s3.BucketObjectv2(
        "codigo", bucket=bucket.id, key="codigo/boe-agent.bundle",
        source=pulumi.FileAsset(a.bundle))
    volcado = aws.s3.BucketObjectv2(
        "volcado", bucket=bucket.id, key="datos/boe_demo.dump",
        source=pulumi.FileAsset(a.volcado))

    rol = aws.iam.Role("instancia", assume_role_policy=CONFIANZA_EC2)
    anexo = aws.iam.RolePolicyAttachment("ssm", role=rol.name, policy_arn=POLITICA_SSM)
    lectura = aws.iam.RolePolicy(
        "lectura-bucket", role=rol.id, policy=bucket.arn.apply(politica_lectura))
    perfil = aws.iam.InstanceProfile("instancia", role=rol.name)

    # Sin `skip_destroy`: `pulumi destroy` se lo lleva con lo demás. Sin clave de KMS:
    # CloudWatch Logs cifra siempre lo guardado.
    registro = aws.cloudwatch.LogGroup(
        "web", name=GRUPO_REGISTRO, retention_in_days=RETENCION_REGISTRO_DIAS)
    escritura = aws.iam.RolePolicy(
        "escritura-registro", role=rol.id, policy=registro.arn.apply(politica_escritura))
    for clave, consulta in CONSULTAS.items():
        aws.cloudwatch.QueryDefinition(
            f"consulta-{clave}", name=f"boe-demo/{clave}", log_group_names=[registro.name],
            query_string=consulta)

    grupo = aws.ec2.SecurityGroup(
        "sin-entrada",
        description="boe-demo: ninguna entrada; salida para SSM, S3 y las descargas",
        egress=[aws.ec2.SecurityGroupEgressArgs(
            protocol="-1", from_port=0, to_port=0, cidr_blocks=["0.0.0.0/0"])])

    # La base (diseño 2026-10-29-demo-aws-rds §3). Por qué la zona fija: cambiarle la zona a
    # una base la reemplaza, y la instancia se reemplaza en cada commit; las dos en la misma,
    # para que la restauración no cruce zonas.
    grupo_base = aws.ec2.SecurityGroup(
        "solo-instancia",
        description="boe-demo: la base; sólo entra la instancia, por 5432",
        ingress=[aws.ec2.SecurityGroupIngressArgs(
            protocol="tcp", from_port=PUERTO_BASE, to_port=PUERTO_BASE,
            security_groups=[grupo.id])])
    base = aws.rds.Instance(
        "base",
        engine="postgres", engine_version=MOTOR_BASE, instance_class=CLASE_BASE,
        allocated_storage=20, storage_type="gp3", storage_encrypted=True,
        publicly_accessible=False, multi_az=False, availability_zone=a.zona,
        vpc_security_group_ids=[grupo_base.id],
        username=USUARIO_BASE, db_name=NOMBRE_BASE, manage_master_user_password=True,
        backup_retention_period=1, skip_final_snapshot=True, deletion_protection=False,
        # Que falle si la versión pasa a soporte extendido, que se paga aparte.
        engine_lifecycle_support="open-source-rds-extended-support-disabled",
        apply_immediately=True)
    secreto = base.master_user_secrets.apply(lambda secretos: secretos[0].secret_arn)
    lectura_base = aws.iam.RolePolicy(
        "base", role=rol.id,
        policy=pulumi.Output.all(secreto, base.arn).apply(lambda v: politica_base(v[0], v[1])))

    # Por qué `insecure_value`: el id de una AMI pública no es secreto, y `value` sale
    # marcado como secreto en el plan y en el estado.
    ami = aws.ssm.get_parameter_output(name=PARAMETRO_AMI).insecure_value
    user_data = pulumi.Output.all(bucket.bucket, base.address, base.identifier, secreto).apply(
        lambda v: renderizar_arranque(
            bucket=v[0], region=region, modelo=a.modelo, modelo_base=a.modelo_base,
            revision=a.revision, base=v[1], id_base=v[2], secreto=v[3]))
    instancia = aws.ec2.Instance(
        "demo",
        ami=ami,
        instance_type=a.tipo_instancia,
        availability_zone=a.zona,
        iam_instance_profile=perfil.name,
        vpc_security_group_ids=[grupo.id],
        associate_public_ip_address=True,
        # Por qué un salto: la respuesta que da el token de IMDSv2 no cruza el puente de
        # Docker, así que ningún contenedor llega a las credenciales del rol; el
        # anfitrión (aws, el agente de SSM), sí.
        metadata_options=aws.ec2.InstanceMetadataOptionsArgs(
            http_endpoint="enabled", http_tokens="required", http_put_response_hop_limit=1),
        root_block_device=aws.ec2.InstanceRootBlockDeviceArgs(
            volume_type="gp3", volume_size=30, encrypted=True, delete_on_termination=True),
        user_data=user_data,
        user_data_replace_on_change=True,
        tags={"Name": "boe-demo"},
        # Por qué ignorar `ami`: el parámetro apunta a la última imagen de Ubuntu, y un
        # `pulumi up` sin otro cambio reemplazaría la instancia cuando Canonical publica
        # una nueva. Un reemplazo por otra causa también conserva la primera imagen.
        opts=pulumi.ResourceOptions(depends_on=[codigo, volcado, anexo, lectura, lectura_base,
                                                escritura],
                                    ignore_changes=["ami"]))

    # La vigía (diseño 2026-10-29-demo-aws-rds §3): AWS arranca una base parada a los 7
    # días, y esto la vuelve a parar si la demo no está encendida.
    rol_vigia = aws.iam.Role("vigia", assume_role_policy=confianza("states.amazonaws.com"))
    aws.iam.RolePolicy("vigia", role=rol_vigia.id, policy=base.arn.apply(politica_vigia))
    maquina = aws.sfn.StateMachine(
        "vigia", role_arn=rol_vigia.arn,
        definition=pulumi.Output.all(base.identifier, instancia.id).apply(
            lambda v: maquina_vigia(v[0], v[1])))
    regla = aws.cloudwatch.EventRule(
        "siete-dias", description="boe-demo: RDS arrancó la base a los 7 días parada",
        event_pattern=base.arn.apply(patron_siete_dias))
    rol_avisos = aws.iam.Role("avisos", assume_role_policy=confianza("events.amazonaws.com"))
    aws.iam.RolePolicy("avisos", role=rol_avisos.id, policy=maquina.arn.apply(politica_avisos))
    aws.cloudwatch.EventTarget("siete-dias", rule=regla.name, arn=maquina.arn,
                               role_arn=rol_avisos.arn)

    # Por qué sin créditos: en el plan gratuito el gasto se paga con créditos, y con
    # ellos dentro el coste neto queda en 0 y el presupuesto no avisaría nunca.
    aws.budgets.Budget(
        "mensual", budget_type="COST", limit_amount=a.limite_mensual_usd, limit_unit="USD",
        time_unit="MONTHLY", cost_types=aws.budgets.BudgetCostTypesArgs(include_credit=False),
        notifications=[aws.budgets.BudgetNotificationArgs(
            comparison_operator="GREATER_THAN", notification_type="ACTUAL", threshold=umbral,
            threshold_type="PERCENTAGE", subscriber_email_addresses=[a.correo_avisos])
            for umbral in UMBRALES])

    return {"idInstancia": instancia.id, "bucket": bucket.bucket, "idBase": base.identifier,
            "maquinaVigia": maquina.arn, "grupoRegistro": registro.name}
