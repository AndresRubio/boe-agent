"""El programa de Pulumi de la demo en AWS (diseño 2026-10-13-demo-aws §3): lee
la configuración del stack y lo que `preparar.sh` dejó en `salida/`, y llama a
`infra.crear`.

Por qué para si falta `salida/REVISION`: sin ella no hay bundle que subir, y la
instancia arrancaría sin código. Y por qué para si no es el `HEAD` del repositorio:
un commit posterior a `preparar.sh` subiría un bundle viejo con la revisión vieja."""

import subprocess
from pathlib import Path

import pulumi

import infra

AQUI = Path(__file__).parent
SALIDA = AQUI / "salida"
VOLCADO = AQUI.parent / "datos" / "boe_demo.dump"

revision = SALIDA / "REVISION"
if not revision.exists():
    raise RuntimeError("falta despliegue/aws/salida/REVISION: corre despliegue/aws/preparar.sh")
preparada = revision.read_text().strip()
cabeza = subprocess.run(["git", "-C", str(AQUI), "rev-parse", "HEAD"],
                        check=True, capture_output=True, text=True).stdout.strip()
if preparada != cabeza:
    raise RuntimeError(f"salida/REVISION es {preparada[:12]} y el repositorio está en "
                       f"{cabeza[:12]}: corre despliegue/aws/preparar.sh otra vez")

config = pulumi.Config()
region = pulumi.Config("aws").require("region")
ajustes = infra.Ajustes(
    tipo_instancia=config.get("tipoInstancia") or infra.TIPO_INSTANCIA,
    modelo=config.get("modelo") or infra.MODELO,
    modelo_base=config.get("modeloBase") or infra.MODELO_BASE,
    correo_avisos=config.require("correoAvisos"),
    limite_mensual_usd=config.get("limiteMensualUsd") or "10",
    revision=preparada,
    bundle=str(SALIDA / "boe-agent.bundle"),
    volcado=str(VOLCADO),
)
for nombre, valor in infra.crear(ajustes, region).items():
    pulumi.export(nombre, valor)
pulumi.export("region", region)
