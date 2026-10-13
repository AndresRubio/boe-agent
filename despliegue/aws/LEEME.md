# La demo en AWS

Una instancia `m7i-flex.large` del plan gratuito, creada y quitada con Pulumi, sin
ningún puerto de entrada: se llega por un túnel de SSM y se enseña el navegador en
una pantalla compartida. Corre qwen2.5-coder 3b horneado
(`boe-demo-qwen25coder3b:3ef39f777eb8`), no gemma4: gemma4 no cabe en 8 GiB. Diseño:
`docs/superpowers/specs/2026-10-13-demo-aws-design.md`.

Todo lo que crea recursos o gasta dinero lo corres tú. Las órdenes van desde la raíz
del repositorio salvo que se diga otra cosa.

## Una vez: la cuenta y el Mac

1. **La cuenta.** MFA en el usuario raíz. Un usuario administrador en IAM Identity
   Center, y en el Mac:

   ```bash
   aws configure sso --profile boe-demo
   export AWS_PROFILE=boe-demo
   aws sso login
   ```

2. **El plan gratuito.** *Billing → Free Tier* tiene que decir que la cuenta está en el
   plan gratuito. Y que el tipo sigue siendo gratuito:

   ```bash
   aws ec2 describe-instance-types --region eu-west-1 \
     --filters Name=free-tier-eligible,Values=true --query 'InstanceTypes[].InstanceType'
   ```

3. **La región.** España (`eu-south-2`) si tiene el tipo; si no, Irlanda (`eu-west-1`):

   ```bash
   aws ec2 describe-instance-type-offerings --region eu-south-2 --location-type region \
     --filters Name=instance-type,Values=m7i-flex.large --query 'InstanceTypeOfferings[].InstanceType'
   ```

4. **Las herramientas.**

   ```bash
   brew install pulumi/tap/pulumi
   brew install --cask session-manager-plugin
   ```

5. **El stack.** El estado de Pulumi queda en `~/.pulumi` (DA-4: el paso siguiente lo
   lleva a S3). **Guarda esa carpeta y la frase de paso**: sin ellas Pulumi olvida lo que
   creó y habría que borrarlo a mano en la consola.

   ```bash
   cd despliegue/aws
   uv sync
   pulumi login --local
   pulumi stack init demo                      # pide la frase de paso
   pulumi config set aws:region eu-west-1      # o eu-south-2, según el paso 3
   pulumi config set correoAvisos <tu-correo>  # los avisos del presupuesto
   pulumi config set limiteMensualUsd 10       # opcional; 10 por defecto
   ```

   `Pulumi.demo.yaml` no se versiona: lleva tu correo.

## Cada despliegue

1. **El volcado**, si falta o es anterior al código (sólo lee 5433):

   ```bash
   mkdir -p despliegue/datos
   docker exec boe-agent-db-1 pg_dump -Fc --exclude-table=chunk -U boe -d boe > despliegue/datos/boe_demo.dump
   ```

2. **Preparar** el bundle del código confirmado; se niega, diciendo por qué, si hay cambios
   sin confirmar o el volcado no tiene la última migración:

   ```bash
   despliegue/aws/preparar.sh
   ```

3. **Mirar y crear**, desde `despliegue/aws`:

   ```bash
   pulumi preview   # once recursos: bucket, su bloqueo, dos objetos, rol, anexo, política,
                    # perfil, grupo sin entrada, instancia y presupuesto
   pulumi up
   ```

4. **Encender.** La primera vez tarda más de 20 minutos: instala Docker, construye la web,
   restaura la copia, baja qwen (1,9 GB), lo hornea y lo calienta. Si `encender` se rinde
   antes, `registro` dice dónde va, y `encender` otra vez sigue esperando.

   ```bash
   despliegue/aws/demo.sh encender
   despliegue/aws/demo.sh registro
   ```

## Medir, la primera vez

Antes de enseñarla a nadie (diseño §6). Apunta cuánto tardó el primer `encender`. Después,
en la instancia:

```bash
aws ssm start-session --target "$(cd despliegue/aws && pulumi stack output idInstancia)"
sudo -i
cd /opt/boe-demo/repo
C="docker compose --env-file /opt/boe-demo/claves.env -f despliegue/docker-compose.demo.yml -f despliegue/compose.aws.yml"
time $C exec web uv run --no-sync python -m boe_agent.comandos.evaluar_preguntas boe-demo-qwen25coder3b:3ef39f777eb8 desarrollo
```

**Sólo `desarrollo`**: el tramo reservado se puntúa una vez por modelo y prompt, y el de qwen
3b ya se puntuó (4/10). Apunta los aciertos, la mediana y el máximo, y también cuánto tarda
`apagar` + `encender` en volver. Si la mediana pasa de 60 s, esta instancia no vale para
enseñarla, y la elección entre A y B vuelve a ti.

## El día de la demo

```bash
despliegue/aws/demo.sh encender
despliegue/aws/demo.sh tunel          # abre http://localhost:8080 y compártelo
despliegue/aws/demo.sh apagar         # al terminar: sólo se paga el disco
```

`tunel 9000` usa otro puerto local. La demo local del Mac sigue en el 8000.

## Cambiar el código

Confirma, `preparar.sh` y `pulumi up`. Como el script de arranque lleva la revisión, la
instancia se **reemplaza**: arranque nuevo, copia nueva, modelo descargado otra vez.

## Quitarlo todo

Desde `despliegue/aws`: `pulumi destroy`. Después comprueba que no queda nada de la demo (cada
orden debe salir vacía, o sólo `terminated` en la primera; la de los volúmenes lista los sueltos
de toda la cuenta):

```bash
aws ec2 describe-instances --filters Name=tag:Name,Values=boe-demo --query 'Reservations[].Instances[].State.Name'
aws ec2 describe-volumes --filters Name=status,Values=available --query 'Volumes[].VolumeId'
aws s3 ls | grep boe-demo-
aws ec2 describe-security-groups --query "SecurityGroups[?starts_with(GroupName, 'sin-entrada')].GroupId"
aws iam list-roles --query "Roles[?starts_with(RoleName, 'instancia')].RoleName"
aws iam list-instance-profiles --query "InstanceProfiles[?starts_with(InstanceProfileName, 'instancia')].InstanceProfileName"
aws budgets describe-budgets --account-id "$(aws sts get-caller-identity --query Account --output text)" --query "Budgets[?starts_with(BudgetName, 'mensual')].BudgetName"
```
