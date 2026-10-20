# La demo en AWS

Una instancia `m7i-flex.large` del plan gratuito, creada y quitada con Pulumi, sin
ningún puerto de entrada: se llega por un túnel de SSM y se enseña el navegador en
una pantalla compartida. Corre qwen2.5-coder 3b horneado
(`boe-demo-qwen25coder3b:<huella>`, con la huella del prompt de hoy, que `infra.py` lee de
`instrucciones.py`), no gemma4: gemma4 no cabe en 8 GiB. Diseño:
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

3. **La región.** España (`eu-south-2`) si tiene el tipo; si no, Irlanda (`eu-west-1`).
   `eu-south-2` es una región que hay que activar: antes de mirarla, actívala en la consola
   (*Account → AWS Regions*, *Enable*) y espera a que diga que está activa. Después:

   ```bash
   aws ec2 describe-instance-type-offerings --region eu-south-2 --location-type region \
     --filters Name=instance-type,Values=m7i-flex.large \
     --query 'InstanceTypeOfferings[].InstanceType'
   ```

4. **Las herramientas.**

   ```bash
   brew install pulumi/tap/pulumi
   brew install --cask session-manager-plugin
   ```

5. **El stack.** El estado de Pulumi queda en `~/.pulumi` (DA-4: el paso siguiente lo
   lleva a S3), cifrado con una frase de paso que vive en un fichero fuera del repositorio,
   para que ni `pulumi` ni `demo.sh` la pidan cada vez. **Guarda esa carpeta y ese
   fichero** (la frase, también en tu gestor de contraseñas): sin ellos Pulumi olvida lo
   que creó y habría que borrarlo a mano en la consola. Guarda también
   `despliegue/aws/Pulumi.demo.yaml`: no se versiona, lleva la región y la sal de la frase
   de paso (`encryptionsalt`), y sin él `pulumi config get aws:region` falla al quitarlo todo
   y `AWS_REGION` queda vacía. Como mínimo, apunta la región.

   ```bash
   mkdir -p ~/.config/boe-demo
   (umask 077; openssl rand -base64 32 > ~/.config/boe-demo/frase-pulumi)
   chmod 600 ~/.config/boe-demo/frase-pulumi
   export PULUMI_CONFIG_PASSPHRASE_FILE="$HOME/.config/boe-demo/frase-pulumi"
   cd despliegue/aws
   uv sync
   pulumi login --local
   pulumi stack init demo                      # toma la frase del fichero
   pulumi config set aws:region eu-west-1      # o eu-south-2, según el paso 3
   pulumi config set correoAvisos <tu-correo>  # los avisos del presupuesto
   pulumi config set limiteMensualUsd 10       # opcional; 10 por defecto
   cd -                                        # de vuelta a la raíz
   ```

   `Pulumi.demo.yaml` no se versiona: lleva tu correo. En cada terminal donde uses `aws`,
   `pulumi` o `demo.sh`, junto a `AWS_PROFILE` (o en tu `~/.zshrc`):

   ```bash
   export AWS_PROFILE=boe-demo
   export AWS_REGION=eu-west-1                 # la misma región que aws:region
   export PULUMI_CONFIG_PASSPHRASE_FILE="$HOME/.config/boe-demo/frase-pulumi"
   ```

## Cada despliegue

1. **El volcado**, si falta o es anterior al código (sólo lee 5433):

   ```bash
   mkdir -p despliegue/datos
   docker exec boe-agent-db-1 pg_dump -Fc --exclude-table=chunk -U boe -d boe \
     > despliegue/datos/boe_demo.dump
   ```

2. **Preparar** el bundle del código confirmado; se niega, diciendo por qué, si hay cambios
   sin confirmar, si no puede leer el volcado (Docker parado, por ejemplo) o si el volcado
   no tiene la última migración:

   ```bash
   despliegue/aws/preparar.sh
   ```

3. **Mirar y crear.** `pulumi` corre desde `despliegue/aws`; si confirmaste algo después
   de `preparar.sh`, para y pide repetirlo.

   ```bash
   cd despliegue/aws
   pulumi preview   # por crear: los once recursos (bucket, su bloqueo, dos objetos,
                    # rol, anexo, política, perfil, grupo sin entrada, instancia y
                    # presupuesto) más la fila del propio stack de Pulumi y, según la
                    # versión, la del proveedor de aws
   pulumi up
   cd -             # de vuelta a la raíz
   ```

4. **Encender**, desde la raíz. La primera vez tarda más de 20 minutos: instala Docker,
   construye la web, restaura la copia, baja qwen (1,9 GB), lo hornea y lo calienta. Si
   `encender` se rinde antes, `registro` dice dónde va, y `encender` otra vez sigue
   esperando. Si se para del todo: *Si el primer arranque se para*, abajo.

   ```bash
   despliegue/aws/demo.sh encender
   despliegue/aws/demo.sh registro
   ```

## Medir, la primera vez

Antes de enseñarla a nadie (diseño §6). Apunta cuánto tardó el primer `encender`. Después,
desde la raíz, la región del stack primero y luego una sesión en la instancia:

```bash
export AWS_REGION=$(cd despliegue/aws && pulumi stack output region)
aws ssm start-session --target "$(cd despliegue/aws && pulumi stack output idInstancia)"
```

Y en ella:

```bash
sudo -i
cd /opt/boe-demo/repo
C="docker compose --env-file /opt/boe-demo/claves.env -f despliegue/docker-compose.demo.yml"
C="$C -f despliegue/compose.aws.yml"
time $C exec web uv run --no-sync python -m boe_agent.comandos.evaluar_preguntas \
  "$(sed -n 's/^BOE_DEMO_MODELO=//p' /opt/boe-demo/claves.env)" desarrollo
```

**Mide `desarrollo`**. Los 6/20 y 4/10 de qwen 3b son del prompt `3ef39f777eb8`; con el de hoy
(`27f0f04ff1fd`, tras las rondas C1 a C8 y C9 del chat) no tiene nota todavía. El tramo
reservado se puntúa una sola vez por modelo y prompt: si lo quieres para este, es una pasada
más con `reservado` en lugar de `desarrollo`, y su nota queda como la única de ese prompt.
Apunta los aciertos, la **mediana en caliente** y el máximo (la línea
`latencia mediana … · máxima …`), y también cuánto tarda `apagar` + `encender` en volver.
*En caliente* quiere decir con el modelo ya cargado: `evaluar_preguntas` lo carga y lo calienta
antes de la primera pregunta (la línea `carga y calentamiento`, que es el arranque en frío) y
sólo después mide cada una; es lo que espera quien pregunta cuando `encender` ya dijo `lista`.
Si la mediana en caliente pasa de 60 s, esta instancia no vale para enseñarla, y la elección
entre A y B vuelve a ti.

**Al acabar, la demo queda fría**: `evaluar_preguntas` descarga el modelo (`keep_alive: 0`) y
la web no lo sabe, así que la pregunta siguiente pagaría la carga (unos 179 s estimados, más
que los 120 s que tiene) aunque `encender` diga `lista`. Reinicia la web, que lo calienta
otra vez, y espera a que diga `modelo … listo`:

```bash
$C restart web
$C logs -f web     # sale «modelo … listo» tras unos minutos; Ctrl-C deja de mirar
```

Desde el Mac, `despliegue/aws/demo.sh registro` enseña las mismas líneas.

**Comprobar** (diseño §7.3): con `despliegue/aws/demo.sh tunel` abierto, en
`http://localhost:8080` cargan `/` y `/metricas`, y una pregunta en el chat (`/preguntar`)
vuelve con su respuesta.

**El presupuesto**, tras el primer día con la instancia en marcha: en *Billing → Budgets*, el
presupuesto `mensual-…` tiene que enseñar un gasto real (*actual*) mayor que 0. Si sigue en 0
mientras *Billing → Credits* enseña créditos gastados, quitar los créditos del presupuesto no
hace lo que creemos y no avisaría nunca: díselo a Claude.

## El día de la demo

```bash
despliegue/aws/demo.sh encender
despliegue/aws/demo.sh tunel          # abre http://localhost:8080 y compártelo
despliegue/aws/demo.sh apagar         # al terminar: sólo se paga el disco
```

`tunel 9000` usa otro puerto local. La demo local del Mac sigue en el 8000.

## Si el primer arranque se para

`despliegue/aws/demo.sh registro` enseña las últimas 50 líneas de `/var/log/boe-demo.log`
(cada paso, y cada `falló (n/5)` de lo que se reintenta) y de la web. Los primeros minutos,
`demo.sh estado` dice `en curso (SSM aún no la ve)`: el agente de SSM aún no se ha registrado.

El arranque se puede correr otra vez y termina lo que falte: cada paso mira antes si ya está
hecho. Él mismo sólo reintenta, cinco veces, lo que sale a la red (apt, snap, S3, `build web`,
`ollama pull`); `up --wait` no se reintenta, y la espera de snap se rinde a los 10 minutos. Si
se para ahí, o tras los cinco intentos de otro paso, lo que lo cubre es correrlo otra vez.
cloud-init guarda el script tal cual en `/var/lib/cloud/instance/user-data.txt`. En una sesión
en la instancia (como en *Medir*), con `sudo -i`:

```bash
cloud-init status                    # tiene que decir done o error, no running
systemd-run /bin/bash /var/lib/cloud/instance/user-data.txt
tail -f /var/log/boe-demo.log        # escribe ahí, no en pantalla; Ctrl-C deja de mirar
```

`bash /var/lib/cloud/instance/user-data.txt` a secas hace lo mismo, pero se corta si se cierra
la sesión (SSM cierra las que no hacen nada); `systemd-run` lo deja corriendo aparte.

**Si lo que falló fue la restauración de la copia** (el registro acaba en `web no dijo
'listo'` o en un error de `up --wait` sobre db, y `$C logs db` muestra el de `pg_restore`):
postgres sólo corre `initdb/` sobre un volumen vacío, así que después arranca con la copia a
medias y sin los roles de la demo. Borra sólo el volumen de la base y vuelve a correr el
arranque (con `C` como en *Medir*):

```bash
cd /opt/boe-demo/repo
$C rm --stop --force db web
docker volume rm boe-demo_boe_demo_pgdata
systemd-run /bin/bash /var/lib/cloud/instance/user-data.txt
```

No uses `$C down -v`: borraría también `boe-demo_ollama_modelos`, con qwen descargado y
horneado, y el arranque lo bajaría otra vez.

## Cambiar el código

Confirma, `preparar.sh` y `pulumi up` (desde `despliegue/aws`). Como el script de arranque
lleva la revisión, la instancia se **reemplaza**: arranque nuevo, copia nueva, modelo
descargado otra vez. Ojo: `pulumi up` se niega si `salida/REVISION` no es el `HEAD`, así que,
tras **cualquier** confirmación nueva (también una fusión o un cambio de documentos), incluso
un cambio sólo de configuración, como `limiteMensualUsd`, pasa por `preparar.sh` y reemplaza
la instancia.

**Sólo una copia nueva** (el volcado rehecho y el mismo código): `pulumi up` sube el objeto
nuevo, pero el script de la instancia no cambia, así que no la reemplaza y ella sigue con la
copia vieja. Fuerza el reemplazo:

```bash
cd despliegue/aws
pulumi up --replace 'urn:pulumi:demo::boe-demo-aws::aws:ec2/instance:Instance::demo'
cd -
```

La AMI no cuenta como cambio (`ignore_changes`): un `pulumi up` no reemplaza la instancia
porque Canonical publique otra imagen, y un reemplazo, por la causa que sea, arranca con la
misma imagen de Ubuntu que la primera.

## Quitarlo todo

Desde `despliegue/aws`, la región primero: `aws:region` sigue en la configuración después del
`destroy`, y así cada orden de abajo mira la región del stack.

```bash
cd despliegue/aws
export AWS_REGION=$(pulumi config get aws:region)
pulumi destroy
cd -
```

Después comprueba que no queda nada de la demo (cada orden debe salir vacía, o sólo
`terminated` en la primera; la de los volúmenes lista los sueltos de toda la región):

```bash
aws ec2 describe-instances --filters Name=tag:Name,Values=boe-demo \
  --query 'Reservations[].Instances[].State.Name'
aws ec2 describe-volumes --filters Name=status,Values=available --query 'Volumes[].VolumeId'
aws s3 ls | grep boe-demo-
aws ec2 describe-security-groups \
  --query "SecurityGroups[?starts_with(GroupName, 'sin-entrada')].GroupId"
aws iam list-roles --query "Roles[?starts_with(RoleName, 'instancia')].RoleName"
aws iam list-instance-profiles \
  --query "InstanceProfiles[?starts_with(InstanceProfileName, 'instancia')].InstanceProfileName"
aws budgets describe-budgets \
  --account-id "$(aws sts get-caller-identity --query Account --output text)" \
  --query "Budgets[?starts_with(BudgetName, 'mensual')].BudgetName"
```
