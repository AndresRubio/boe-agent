# La demo en AWS

Una instancia `m7i-flex.large` del plan gratuito, creada y quitada con Pulumi, sin
ningún puerto de entrada: se llega por un túnel de SSM y se enseña el navegador en
una pantalla compartida. Corre qwen2.5-coder 3b horneado
(`boe-demo-qwen25coder3b:<huella>`, con la huella del prompt de hoy). La copia de la base vive
en RDS (`db.t4g.micro`, PostgreSQL 16) y duerme con la demo. Diseños:
`docs/superpowers/specs/2026-10-13-demo-aws-design.md` y
`docs/superpowers/specs/2026-10-29-demo-aws-rds-design.md`.

Todo lo que crea recursos o gasta dinero lo corres tú. Las órdenes van desde la raíz
del repositorio salvo que se diga otra cosa.

## Una vez: la cuenta y el Mac

1. La cuenta, como raíz. El usuario raíz sólo sirve para esto; después se usa un
   usuario de IAM. IAM Identity Center no vale en el plan gratuito: para dar acceso a la
   cuenta necesita AWS Organizations, y crear una organización pasa la cuenta al plan de
   pago y acaba con los créditos.
   - MFA en el raíz: menú de la cuenta (arriba a la derecha) → *Security credentials* →
     *Assign MFA device*.
   - Acceso de IAM a la facturación: menú de la cuenta → *Account* → *IAM user and role
     access to Billing information* → *Edit* → activarlo. Sin esto el usuario de IAM no ve
     *Budgets* ni *Free Tier*, y sólo el raíz puede cambiarlo.
   - El usuario: *IAM → Users → Create user*, con acceso a la consola, contraseña propia y
     la política `AdministratorAccess` (*Attach policies directly*). Sin claves de acceso.
     Apunta la URL de entrada que enseña (`https://<cuenta>.signin.aws.amazon.com/console`).
   - Sal del raíz, entra con ese usuario por esa URL y ponle MFA también.

2. El Mac. `aws login` abre el navegador, entras con el usuario de IAM (no con el raíz)
   y la CLI recibe credenciales temporales. Cuando la sesión caduque,
   `aws login --profile boe-demo` otra vez.

   ```bash
   aws login --profile boe-demo --region eu-west-1
   aws configure set region eu-west-1 --profile boe-demo   # aws login no guarda la región
   aws sts get-caller-identity --profile boe-demo          # el Arn acaba en :user/<tu usuario>
   ```

3. El plan gratuito y la región. La cuenta tiene que estar en el plan gratuito (`FREE`,
   `ACTIVE`); la orden dice también los créditos que quedan y el día en que acaba el plan,
   que es el último en que la demo puede correr sin pasar al de pago. La región es Irlanda
   (`eu-west-1`), y `m7i-flex.large` tiene que salir entre los tipos gratuitos:

   ```bash
   aws freetier get-account-plan-state --profile boe-demo --region us-east-1
   aws ec2 describe-instance-types --profile boe-demo --region eu-west-1 \
     --filters Name=free-tier-eligible,Values=true --query 'InstanceTypes[].InstanceType'
   ```

4. Las herramientas.

   ```bash
   brew install pulumi/tap/pulumi
   brew install --cask session-manager-plugin
   ```

5. La frase de paso y las variables. Pulumi cifra con una frase de paso el estado de sus dos
   stacks, y la frase vive en un fichero fuera del repositorio, para que ni `pulumi` ni
   `demo.sh` la pidan cada vez. **Guarda ese fichero** (la frase, también en tu gestor de
   contraseñas): sin él Pulumi no abre los stacks y habría que borrar a mano en la consola lo
   que creó. Nunca entra en git.

   ```bash
   mkdir -p ~/.config/boe-demo
   (umask 077; openssl rand -base64 32 > ~/.config/boe-demo/frase-pulumi)
   chmod 600 ~/.config/boe-demo/frase-pulumi
   pbcopy < ~/.config/boe-demo/frase-pulumi    # pégala en tu gestor de contraseñas
   ```

   En cada terminal donde uses `aws`, `pulumi` o `demo.sh` (mejor en tu `~/.zshrc`):

   ```bash
   export AWS_PROFILE=boe-demo
   export AWS_REGION=eu-west-1                 # la misma región que aws:region
   export PULUMI_CONFIG_PASSPHRASE_FILE="$HOME/.config/boe-demo/frase-pulumi"
   ```

6. El bucket del estado. El estado del stack de la demo vive en un bucket de S3 versionado,
   `boe-agent-estado-pulumi-448703133709`, que crea antes un proyecto aparte,
   `despliegue/aws/estado/`. El estado de ese proyecto queda en `~/.pulumi`. Cada
   `Pulumi.yaml` dice dónde va su estado, así que `pulumi login` no hace falta.

   ```bash
   cd despliegue/aws
   uv sync
   cd estado
   pulumi stack init estado                    # en ~/.pulumi
   pulumi up                                   # por crear: el bucket, su versionado, su
                                               # cifrado, su bloqueo y su política (sólo
                                               # TLS), más la fila del stack
   cd ../../..                                 # de vuelta a la raíz
   ```

   Los cinco recursos están protegidos: un `pulumi destroy` aquí se niega (*Quitarlo todo*
   dice cómo quitarlo).

7. El stack de la demo, en ese bucket. Guarda también `despliegue/aws/Pulumi.demo.yaml`: no
   se versiona, lleva la región y la sal de la frase de paso (`encryptionsalt`), y sin él
   `pulumi config get aws:region` falla al quitarlo todo y `AWS_REGION` queda vacía. Vive en
   la carpeta del repositorio donde lo crees: si es un worktree y lo quitas, se va con él. Por
   eso se copia a `~/.config/boe-demo/` tras cada cambio. Nunca entra en git.

   ```bash
   cd despliegue/aws
   pulumi stack init demo                      # en el bucket del estado
   pulumi config set aws:region eu-west-1
   pulumi config set correoAvisos <tu-correo>  # los avisos del presupuesto
   pulumi config set limiteMensualUsd 12       # 10 si no se pone
   pulumi config set zona eu-west-1a           # la de la base y la instancia; eu-west-1a si no se pone
   cp Pulumi.demo.yaml ~/.config/boe-demo/     # otra vez tras cada `config set`
   cd -                                        # de vuelta a la raíz
   ```

   Con 12 USD, un mes con todo parado no avisa: el disco de la instancia cuesta unos
   2,40 USD y la base dormida unos 2,97, 5,37 en total, y el primer aviso salta a los 6. El
   presupuesto cuenta el gasto antes de los créditos, así que avisa aunque los créditos lo
   paguen todo; el plan gratuito no cobra a la tarjeta, y cuando se acaban los créditos la
   cuenta se para hasta pasar al de pago.

   La zona tiene que ofrecer `m7i-flex.large` (la orden de abajo la lista). Elígela antes del
   primer `pulumi up`: cambiarla después reemplaza la base, y el arranque siguiente restaura la
   copia otra vez.

   ```bash
   aws ec2 describe-instance-type-offerings --region eu-west-1 --location-type availability-zone \
     --filters Name=instance-type,Values=m7i-flex.large --query 'InstanceTypeOfferings[].Location'
   ```

   El stack `demo` que ya existe se creó antes de la base en RDS: guarda `limiteMensualUsd` 5 y
   no tiene zona, así que la zona sería `eu-west-1a` sin que nadie la haya mirado. Antes de su
   primer `pulumi up` con la base, elige la zona con la orden de arriba y pon las dos:

   ```bash
   cd despliegue/aws
   [ -f Pulumi.demo.yaml ] || cp ~/.config/boe-demo/Pulumi.demo.yaml .
   pulumi config set --stack demo limiteMensualUsd 12
   pulumi config set --stack demo zona <una zona de la lista>
   cp Pulumi.demo.yaml ~/.config/boe-demo/
   cd -
   ```

## Cada despliegue

1. El volcado, si falta o es anterior al código (sólo lee 5433):

   ```bash
   mkdir -p despliegue/datos
   docker exec boe-agent-db-1 pg_dump -Fc --exclude-table=chunk -U boe -d boe \
     > despliegue/datos/boe_demo.dump
   ```

2. Preparar el bundle del código confirmado; se niega, diciendo por qué, si hay cambios
   sin confirmar, si no puede leer el volcado (Docker parado, por ejemplo) o si el volcado
   no tiene la última migración:

   ```bash
   despliegue/aws/preparar.sh
   ```

3. Mirar y crear. `pulumi` corre desde `despliegue/aws`.

   ```bash
   cd despliegue/aws
   pulumi preview   # por crear: los 28 recursos (bucket, su bloqueo, dos objetos, rol,
                    # anexo, dos políticas, perfil, grupo sin entrada, instancia, presupuesto;
                    # la base, su grupo y el permiso del rol sobre ella; los siete de la
                    # vigía: dos roles, sus dos políticas, la máquina, la regla y su
                    # destino; y el grupo del registro y sus cinco consultas guardadas) más
                    # la fila del propio stack de Pulumi y, según la versión, la del
                    # proveedor de aws
   pulumi up        # la primera vez espera a que RDS cree la base
   cd -             # de vuelta a la raíz
   ```

4. Encender, desde la raíz. La primera vez tarda más de 20 minutos: instala Docker,
   construye la web, restaura la copia en RDS, baja qwen (1,9 GB), lo hornea y lo calienta. Si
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
# La orden de compose de la demo, la única: lee el interruptor de CloudWatch.
C=/opt/boe-demo/repo/despliegue/aws/compose.sh
M=$(sed -n 's/^BOE_DEMO_MODELO=//p' /opt/boe-demo/claves.env)
$C exec -T ollama ollama stop "$M"    # la web lo dejó cargado; así la carga se mide en frío
systemd-run --unit=medir-desarrollo --collect /bin/bash -c "$C exec -T web uv run --no-sync \
  python -u -m boe_agent.comandos.evaluar_preguntas $M desarrollo > /opt/boe-demo/medicion-desarrollo.txt 2>&1"
tail -f /opt/boe-demo/medicion-desarrollo.txt    # Ctrl-C deja de mirar; la medición sigue
```

Son 22 preguntas y tardó 22 minutos el 2026-10-25. `systemd-run` la corre aparte: SSM cierra
la sesión a los 20 minutos sin teclear, y la medición sigue y termina en el fichero.

**Mide `desarrollo`**. El tramo reservado se puntúa una sola vez por modelo y prompt: si lo
quieres para este, es una pasada más con `reservado` en lugar de `desarrollo`, y su nota queda
como la única de ese prompt.
Apunta los aciertos, la **mediana en caliente** y el máximo (la línea
`latencia mediana … · máxima …`), y también cuánto tarda `apagar` + `encender` en volver.
*En caliente* quiere decir con el modelo ya cargado: `evaluar_preguntas` lo carga y lo calienta
antes de la primera pregunta (la línea `carga y calentamiento`, que es el arranque en frío) y
sólo después mide cada una. Si la mediana en caliente pasa de 60 s, esta instancia no vale
para enseñarla, y la elección entre A y B vuelve a ti.

**Al acabar, la demo queda fría**: `evaluar_preguntas` descarga el modelo y la pregunta
siguiente pagaría la carga. Si vas a usar la demo antes de apagar, reinicia la web, que lo
calienta otra vez, y espera a que diga `modelo … listo`:

```bash
$C restart web
$C logs -f web     # sale «modelo … listo» tras unos minutos; Ctrl-C deja de mirar
```

Si apagas, no hace falta: al encender, la web lo calienta sola.

**Comprobar** (diseño §7.3): con `despliegue/aws/demo.sh tunel` abierto, en
`http://localhost:8080` cargan `/` y `/metricas`, y una pregunta en el chat (`/preguntar`)
vuelve con su respuesta.

**El presupuesto**, tras el primer día con la instancia en marcha: en *Billing → Budgets*, el
presupuesto `mensual-…` tiene que enseñar un gasto real (*actual*) mayor que 0. Si sigue en 0
mientras *Billing → Credits* enseña créditos gastados, quitar los créditos del presupuesto no
hace lo que creemos y no avisaría nunca: díselo a Claude.

### Las seis comprobaciones de la base

Una vez, en el primer despliegue con RDS (diseño 2026-10-29-demo-aws-rds §8). Apunta cada
resultado en `docs/superpowers/specs/2026-10-29-demo-aws-rds/medicion-primer-despliegue.txt`.
Las tres primeras van en una sesión en la instancia (como en *Medir*, con `sudo -i`); las demás,
en el Mac desde la raíz.

1. La restauración con datos, que nunca ha corrido en RDS. Las dos horas que la enmarcan dan
   lo que tardó, y la línea de las funciones tiene que decir `40 de 40` (en RDS los REVOKE de
   `pg_catalog` no se aplican, y las veta `guarda.comprobar`):

   ```bash
   grep -E '^== |funciones de pg_catalog' /var/log/boe-demo.log
   ```

2. El chat no puede subir su `temp_file_limit`: la primera de las dos órdenes de `psql` tiene
   que contestar `permission denied to set parameter "temp_file_limit"`. La segunda cuenta las
   funciones de `pg_catalog` y tiene que decir `3286`, las de PostgreSQL 16 tal cual
   (`hechos-medidos.md`). Otra cifra quiere decir que RDS añade funciones que las pruebas no
   ven: hay que mirarlas antes de enseñar el chat.

   ```bash
   . /opt/boe-demo/claves.env
   CHAT="postgresql://boe_demo_chat:$BOE_DEMO_CLAVE_CHAT@$BOE_DEMO_BASE/boe?sslmode=verify-full&sslrootcert=/opt/boe-demo/rds-ca.pem"
   psql "$CHAT" -c "SELECT set_config('temp_file_limit', '1GB', true)"
   psql "$CHAT" -Atc "SELECT count(*) FROM pg_proc WHERE pronamespace = 'pg_catalog'::regnamespace"
   ```

3. Lo que tarda la base. Primero la lectura de cobertura de concesiones del chat, la misma
   que en el Mac tardó 7,0 s (`hechos-medidos.md`), con su plazo de 30 s:

   ```bash
   psql "$CHAT" -c '\timing on' -c "SET statement_timeout = '30s'" \
     -c "SELECT libro, figura, numerador, denominador, poblacion FROM v_cobertura WHERE ventana IS NULL AND libro = 'concesiones'"
   ```

   Después las páginas, desde el Mac con `demo.sh tunel` abierto, frente a las de la copia del
   Mac en `hechos-medidos.md`. El rol de las páginas corta a los 30 s: una página que pase de ahí
   no carga, y quedarse con `db.t4g.micro` o volver a la base en Docker es decisión tuya (diseño
   §12).

   ```bash
   for p in / /metricas /cobertura /retrasos '/ficha?q=Q2866001G'; do
     curl -s -o /dev/null -w "$p %{http_code} %{time_total}\n" "http://localhost:8080$p"
   done
   ```

   Y las 22 preguntas de `desarrollo`, como arriba, frente a
   `docs/superpowers/specs/2026-10-13-demo-aws/medicion-desarrollo-2026-10-25.txt`.

4. Un ciclo entero: `apagar` deja las dos paradas (la base pasa por `stopping`; `estado` hasta
   que diga `stopped`), y `encender` las trae de vuelta: apunta lo que tarda hasta `lista`.

   ```bash
   time despliegue/aws/demo.sh apagar
   despliegue/aws/demo.sh estado
   time despliegue/aws/demo.sh encender
   ```

5. La vigía. La regla tiene que casar con un aviso `RDS-EVENT-0154` de esta base (contesta
   `"Result": true`), y la máquina, arrancada a mano como se ve en *La base*, abajo, para la base
   con la instancia parada y la deja con la instancia en marcha.

   ```bash
   cd despliegue/aws
   BASE=$(pulumi stack output --stack demo idBase)
   ARN=$(aws rds describe-db-instances --db-instance-identifier "$BASE" \
     --query 'DBInstances[0].DBInstanceArn' --output text)
   REGLA=$(aws events list-rules --name-prefix siete-dias --query 'Rules[0].Name' --output text)
   aws events test-event-pattern \
     --event-pattern "$(aws events describe-rule --name "$REGLA" --query EventPattern --output text)" \
     --event "{\"id\": \"1\", \"detail-type\": \"RDS DB Instance Event\", \"source\": \"aws.rds\",
               \"account\": \"123456789012\", \"time\": \"2026-11-01T00:00:00Z\",
               \"region\": \"eu-west-1\", \"resources\": [\"$ARN\"],
               \"detail\": {\"EventID\": \"RDS-EVENT-0154\"}}"
   cd -
   ```

6. Un despliegue sólo de código, y otro con una copia nueva. Tras cualquier confirmación,
   `preparar.sh` y `pulumi up` (*Cambiar el código*): en la instancia nueva, la orden de la
   comprobación 1 no enseña `restaurando la copia en la base`. Después, con un volcado nuevo y
   `pulumi up --replace` (*Sólo una copia nueva*), sí la enseña, y el arranque llega a `listo`:
   así se ve también que el administrador sigue entrando en `postgres` después de que
   `roles_demo.sh` se la cerrara a PUBLIC.

## Cambiar de modelo, a mano

La instancia aguanta modelos de hasta unos 4.000 millones de parámetros cuantizados a 4 bits:
el contenedor de Ollama tiene 4 GiB (`compose.aws.yml`). Caben, por
ejemplo, `qwen2.5-coder:1.5b`, `qwen2.5-coder:3b`, `llama3.2:3b` y `phi4-mini`; uno de 7b
necesitaría una instancia mayor, de pago. Cada modelo ocupa 2 o 3 GB del disco de 30.

En una sesión en la instancia, con `sudo -i` y `C` como en *Medir*. `comandos.modelfile`
hornea el prompt de hoy en el modelo base y deja en su salida de errores la orden
`ollama create` con el nombre horneado (`boe-demo-<base>:<huella>`):

```bash
cd /opt/boe-demo/repo
BASE=llama3.2:3b
$C exec -T ollama ollama pull "$BASE"
$C run --rm --no-deps -T web uv run --no-sync python -m boe_agent.comandos.modelfile "$BASE" \
  > /opt/boe-demo/Modelfile 2> /opt/boe-demo/modelfile.err
NOMBRE=$(awk '/^ollama create / {print $3}' /opt/boe-demo/modelfile.err); echo "$NOMBRE"
$C cp /opt/boe-demo/Modelfile ollama:/tmp/Modelfile
$C exec -T ollama ollama create "$NOMBRE" -f /tmp/Modelfile
sed -i "s|^BOE_DEMO_MODELO=.*|BOE_DEMO_MODELO=$NOMBRE|" /opt/boe-demo/claves.env
$C up -d --no-deps web   # recrea la web con el modelo nuevo; `restart` no relee claves.env
$C logs -f web     # sale «modelo … listo»; Ctrl-C deja de mirar
```

Después mide como en *Medir*: la orden toma el modelo de `claves.env`. `desarrollo` se puede
repetir cuanto quieras; `reservado`, una sola vez por modelo y prompt, cuando quieras una nota
para comparar. Para volver a qwen, el mismo `sed` con el nombre de qwen y otra vez
`up -d --no-deps web` (sin `--no-deps`, Compose arrancaría también `db`, la base en Docker que
en AWS no se usa);
`$C exec ollama ollama list` enseña los que hay y `ollama rm` libera disco. Un reemplazo de la
instancia (*Cambiar el código*) vuelve a empezar con qwen. Un ajuste fino del modelo nunca se
entrena con las 30 preguntas de la demo: su nota no diría nada.

## El día de la demo

```bash
despliegue/aws/demo.sh encender
despliegue/aws/demo.sh tunel          # abre http://localhost:8080 y compártelo
despliegue/aws/demo.sh apagar         # al terminar: sólo se pagan los discos
```

`tunel 9000` usa otro puerto local.

## La base

La copia vive en RDS (`db.t4g.micro`), no en la instancia, y duerme con la demo: `encender`
la arranca y `apagar` la para. AWS arranca una base que lleva 7 días parada; la vigía la vuelve
a parar si la instancia no está en marcha.

- Un commit sólo reemplaza la instancia: `pulumi up` funciona con la base parada, y el arranque
  de la instancia nueva la arranca. Un cambio en la base misma necesita `demo.sh encender` antes
  de `pulumi up`.
- Una copia nueva (otro `boe_demo.dump`) se restaura sola en el primer arranque de la instancia
  siguiente. La misma copia no se vuelve a restaurar.
- `pulumi destroy` se lleva la base sin instantánea final, y el bucket con ella: la copia sigue en
  el Mac, en `despliegue/datos/boe_demo.dump`. Destrúyelo todo antes de que acabe el plan gratuito.

Para probar la vigía sin esperar 7 días, con la instancia parada y la base disponible (`aws rds
start-db-instance --db-instance-identifier <idBase>` y `demo.sh estado` hasta que diga
`available`):

```bash
aws stepfunctions start-execution --profile boe-demo --region eu-west-1 \
  --state-machine-arn "$(cd despliegue/aws && pulumi stack output --stack demo maquinaVigia)"
```

A los pocos minutos la base pasa a `stopping` (`demo.sh estado`). Con la instancia en marcha,
la ejecución termina en `Dejarla` y la base sigue disponible.

## El registro de la web en CloudWatch

La salida de la web va también al grupo `/boe-demo/web` de CloudWatch Logs, que la guarda 90
días (diseño `docs/superpowers/specs/2026-10-29-registro-cloudwatch-design.md`). Es lo mismo
que enseña `registro`: una línea JSON por evento, con la pregunta y el SQL tapados. Los de
Ollama y del primer arranque se quedan en la instancia. Cabe en el cupo gratuito: al tope
diario del chat la web escribe 16,2 MB al mes, y el cupo es de 5 GB (diseño §1.5).

Para leerlo desde el Mac, también con la instancia parada:

```bash
despliegue/aws/demo.sh eventos        # la última hora y lo que vaya llegando; Ctrl-C deja de mirar
despliegue/aws/demo.sh eventos 2d     # desde hace dos días
```

En la consola, *CloudWatch → Logs Insights → Consultas guardadas*, la carpeta `boe-demo` tiene
cinco: `preguntas` (cuántas por resultado y día, con la mediana y el p95 de los segundos),
`peticiones`, `errores`, `rechazos` y `arranques` (qué modelo y qué huella sirvieron desde
cada arranque, y cuánto tardó: `arranque_s` en total, `listas_s` en las listas cerradas).

**El interruptor.** Una instancia nueva nace enviando. Para dejar de enviar, y para volver:

```bash
despliegue/aws/demo.sh cloudwatch no
despliegue/aws/demo.sh cloudwatch si
despliegue/aws/demo.sh estado         # el interruptor y con qué registra la web ahora
```

Cambiarlo recrea la web: un minuto sin contestar, o unos 4 si Ollama había sacado el modelo de
memoria. No lo cambies en mitad de una demo. Aguanta `apagar` y `encender`. Con el interruptor
en `no`, el registro se queda en la instancia (5 ficheros de 10 MB) y `registro` lo enseña
igual. `cloudwatch` necesita la instancia en marcha (`demo.sh encender` primero).

Antes de usar estas órdenes por primera vez hacen falta `preparar.sh` y `pulumi up` (*Cambiar
el código*), que reemplaza la instancia. Una instancia arrancada con un código anterior no
tiene `compose.sh`: `cloudwatch` se niega diciéndolo, `estado` dice `desconocido (la instancia
no tiene compose.sh)` y `registro` no enseña la parte de la web. Con un stack anterior,
`eventos` no encuentra la salida `grupoRegistro`.

Si `eventos` no enseña nada nuevo con el interruptor en `si`, aunque la web esté recibiendo
peticiones, Docker no puede escribir en el grupo: la web sigue contestando y esas líneas se
pierden. En una sesión en la instancia (como en *Medir*), `journalctl -u docker | grep awslogs`
dice por qué, y `demo.sh cloudwatch no` corta los reintentos.

## Si el primer arranque se para

`despliegue/aws/demo.sh registro` enseña las últimas 50 líneas de `/var/log/boe-demo.log`
(cada paso, y cada `falló (n/5)` de lo que se reintenta), sin el progreso de `ollama pull`, y
de la web.

El arranque se puede correr otra vez y termina lo que falte: cada paso mira antes si ya está
hecho. cloud-init guarda el script tal cual en `/var/lib/cloud/instance/user-data.txt`. En una
sesión en la instancia (como en *Medir*), con `sudo -i`:

```bash
cloud-init status                    # tiene que decir done o error, no running
systemd-run /bin/bash /var/lib/cloud/instance/user-data.txt
tail -f /var/log/boe-demo.log        # escribe ahí, no en pantalla; Ctrl-C deja de mirar
```

**Si lo que falló fue `awslogs`** (el `docker.io` de Ubuntu sin el driver, o una opción que
el driver rechaza): el arranque se para en el paso `run --rm … comandos.modelfile` o en el
`up -d --no-deps web`, y `registro` enseña un error de Docker que nombra `awslogs`. Pon el
interruptor en `no` (`despliegue/aws/demo.sh cloudwatch no`) y corre el arranque otra vez como
arriba: crea la web con el registro local.

**Si lo que falló fue la restauración de la copia** (el registro acaba en un error de
`pg_restore` o de `psql`), vuelve a correr el arranque: la huella de la copia sólo se escribe en
la base cuando todo salió bien, así que restaura otra vez desde cero. Si falla otra vez con el
mismo error, repetirlo no lo arregla: la copia no entra en RDS tal como está. Apaga la demo y
lleva ese error a una sesión. Si acaba en `la base no quedó disponible en 30 min`, mira la base
con `demo.sh estado` antes de repetirlo.

No uses `$C down -v`: borraría `boe-demo_ollama_modelos`, con qwen descargado y horneado, y el
arranque lo bajaría otra vez.

## Cambiar el código

Confirma, `preparar.sh` y `pulumi up` (desde `despliegue/aws`). Como el script de arranque
lleva la revisión, la instancia se **reemplaza**: arranque nuevo y modelo descargado otra vez.
La base guarda la huella de su copia, así que la misma copia no se restaura de nuevo. Ojo: `pulumi up` se niega si `salida/REVISION` no es el `HEAD`, así que,
tras **cualquier** confirmación nueva (también una fusión o un cambio de documentos), incluso
un cambio sólo de configuración, como `limiteMensualUsd`, pasa por `preparar.sh` y reemplaza
la instancia.

**Sólo una copia nueva** (el volcado rehecho y el mismo código): `pulumi up` sube el objeto
nuevo, pero el script de la instancia no cambia, así que no la reemplaza y la base sigue con la
copia vieja. Fuerza el reemplazo; el arranque nuevo ve otra huella y restaura:

```bash
cd despliegue/aws
pulumi up --replace 'urn:pulumi:demo::boe-demo-aws::aws:ec2/instance:Instance::demo'
cd -
```

## Quitarlo todo

Desde `despliegue/aws`, la región primero: así cada orden de abajo mira la región del stack.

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
aws rds describe-db-instances --query "DBInstances[?starts_with(DBInstanceIdentifier, 'base')].DBInstanceIdentifier"
aws stepfunctions list-state-machines --query "stateMachines[?starts_with(name, 'vigia')].name"
aws events list-rules --name-prefix siete-dias --query 'Rules[].Name'
aws ec2 describe-security-groups \
  --query "SecurityGroups[?starts_with(GroupName, 'sin-entrada') || starts_with(GroupName, 'solo-instancia')].GroupId"
aws iam list-roles --query "Roles[?starts_with(RoleName, 'instancia') || starts_with(RoleName, 'vigia') || starts_with(RoleName, 'avisos')].RoleName"
aws iam list-instance-profiles \
  --query "InstanceProfiles[?starts_with(InstanceProfileName, 'instancia')].InstanceProfileName"
aws budgets describe-budgets \
  --account-id "$(aws sts get-caller-identity --query Account --output text)" \
  --query "Budgets[?starts_with(BudgetName, 'mensual')].BudgetName"
aws logs describe-log-groups --log-group-name-prefix /boe-demo \
  --query 'logGroups[].logGroupName'
aws logs describe-query-definitions --query-definition-name-prefix boe-demo/ \
  --query 'queryDefinitions[].name'
```

El bucket del estado queda, con el stack `demo` vacío y su historial, y otro `pulumi up` vuelve a
empezar en *Cada despliegue*. Para quitarlo también, y sólo con la demo ya destruida (con él se va
lo que Pulumi sabe de ella): quítale la protección, vacíalo en la consola (*S3* → el bucket →
*Empty*, que borra también las versiones viejas) y destrúyelo.

```bash
cd despliegue/aws/estado
pulumi state unprotect --all --yes
# ahora, vaciarlo en la consola
pulumi destroy
pulumi stack rm estado
cd -
```
