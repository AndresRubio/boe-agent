"""Los recursos de la demo en AWS (diseño 2026-10-13-demo-aws §3): un bucket
privado con el código y el volcado, un rol que lee ese bucket, habla con SSM,
lee la clave de la base y la arranca, un grupo de seguridad sin ninguna entrada,
la instancia, la base en RDS con su grupo y un presupuesto con avisos. `crear`
los declara; `__main__.py` le pasa la configuración.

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


CONFIANZA_EC2 = json.dumps({
    "Version": "2012-10-17",
    "Statement": [{
        "Effect": "Allow",
        "Principal": {"Service": "ec2.amazonaws.com"},
        "Action": "sts:AssumeRole",
    }],
})


def crear(a: Ajustes, region: str) -> dict[str, pulumi.Output]:
    """Declara los recursos y devuelve las salidas `idInstancia`, `bucket` e `idBase`.

    Por qué la instancia depende de los dos objetos y de los dos permisos del rol:
    su primer arranque descarga los objetos con ese rol, y sin ellos fallaría al
    primer paso."""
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
        opts=pulumi.ResourceOptions(depends_on=[codigo, volcado, anexo, lectura, lectura_base],
                                    ignore_changes=["ami"]))

    # Por qué sin créditos: en el plan gratuito el gasto se paga con créditos, y con
    # ellos dentro el coste neto queda en 0 y el presupuesto no avisaría nunca.
    aws.budgets.Budget(
        "mensual", budget_type="COST", limit_amount=a.limite_mensual_usd, limit_unit="USD",
        time_unit="MONTHLY", cost_types=aws.budgets.BudgetCostTypesArgs(include_credit=False),
        notifications=[aws.budgets.BudgetNotificationArgs(
            comparison_operator="GREATER_THAN", notification_type="ACTUAL", threshold=umbral,
            threshold_type="PERCENTAGE", subscriber_email_addresses=[a.correo_avisos])
            for umbral in UMBRALES])

    return {"idInstancia": instancia.id, "bucket": bucket.bucket, "idBase": base.identifier}
