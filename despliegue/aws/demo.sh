#!/bin/bash
# La demo en AWS desde el Mac (diseños 2026-10-13-demo-aws §5 y 2026-10-29-demo-aws-rds §5).
# Lee la instancia, la región, la base y (`eventos`) el grupo del registro de `pulumi stack
# output` del stack `demo`; corre desde cualquier sitio.
#   encender          arranca la base y la instancia y espera a que la web conteste (20 min)
#   apagar            para la instancia y después la base: sólo se pagan los discos
#   estado            si están en marcha, si su primer arranque terminó y el interruptor
#   tunel [puerto]    http://localhost:<puerto> (8080 por defecto) -> su 127.0.0.1:8000
#   registro          las últimas líneas del arranque y de la web
#   cloudwatch si|no  envía o deja de enviar el registro de la web a CloudWatch; recrea
#                     la web (diseño 2026-10-29-registro-cloudwatch §5)
#   eventos [desde]   el registro de la web en CloudWatch, en vivo (desde 1h por defecto)
set -euo pipefail
# Sin paginador: la CLI de AWS pasa su salida por `less` y `registro` se quedaba en él.
export AWS_PAGER=""
USO="uso: demo.sh encender | apagar | estado | tunel [puerto-local] | registro"
USO+=" | cloudwatch si|no | eventos [desde]"
if [ $# -lt 1 ]; then echo "$USO" >&2; exit 2; fi
case "$1" in
  encender | apagar | estado | tunel | registro | cloudwatch | eventos) ;;
  *) echo "$USO" >&2; exit 2 ;;
esac
# Por qué aquí y no en `tunel`: como el uso, un puerto mal escrito se dice antes de
# preguntar nada a Pulumi o a AWS. Sin ceros delante: AWS no tiene por qué leerlos igual.
PUERTO=${2:-8080}
if [ "$1" = tunel ]; then
  case "$PUERTO" in
    "" | 0* | *[!0-9]*) PUERTO_MAL=1 ;;
    *) if [ ${#PUERTO} -gt 5 ] || [ "$PUERTO" -gt 65535 ]; then PUERTO_MAL=1; fi ;;
  esac
  if [ -n "${PUERTO_MAL:-}" ]; then
    echo "demo.sh tunel: el puerto local va de 1 a 65535, no '$PUERTO'" >&2
    echo "$USO" >&2
    exit 2
  fi
fi
# Como el puerto, un valor del interruptor mal escrito se dice antes de preguntar nada.
if [ "$1" = cloudwatch ]; then
  case "${2:-}" in
    si | no) ;;
    *)
      echo "demo.sh cloudwatch: si o no, no '${2:-}'" >&2
      echo "$USO" >&2
      exit 2
      ;;
  esac
fi
cd "$(dirname "$0")"
# Por qué `--stack demo`: el stack seleccionado se apunta por carpeta, y en otro clon o
# worktree no habría ninguno.
ID=$(pulumi stack output --stack demo idInstancia)
REGION=$(pulumi stack output --stack demo region)
BASE=$(pulumi stack output --stack demo idBase)
# La orden de compose de la instancia, la única (diseño 2026-10-29-registro-cloudwatch §5):
# lee el interruptor de CloudWatch, y un `up` con otros ficheros recrearía la web con otro
# registro.
COMPOSE=/opt/boe-demo/repo/despliegue/aws/compose.sh
LISTO='test -f /opt/boe-demo/LISTO && echo "primer arranque: terminado"'
LISTO+=' || echo "primer arranque: en curso"'

aws_() { aws --region "$REGION" "$@"; }

estado_base() {
  aws_ rds describe-db-instances --db-instance-identifier "$BASE" \
    --query 'DBInstances[0].DBInstanceStatus' --output text
}

# Deja la base disponible (diseño 2026-10-29-demo-aws-rds §5): una parada se arranca, y una
# que se está parando se deja parar antes. 60 vueltas de 30 s: 30 min. Un error pasajero de
# AWS es una vuelta más, como en el arranque de la instancia.
base_en_marcha() {
  local estado
  for _ in $(seq 1 60); do
    estado=$(estado_base) || estado="sin respuesta"
    case "$estado" in
      available) return 0 ;;
      stopped) aws_ rds start-db-instance --db-instance-identifier "$BASE" >/dev/null || true ;;
    esac
    sleep 30
  done
  echo "la base no quedó disponible en 30 min: demo.sh estado" >&2
  return 1
}

# Para la base. Sólo una disponible se puede parar, así que una que arranca, se modifica o
# hace una copia se espera; una parada o parándose se deja. 60 vueltas de 30 s: 30 min.
base_parada() {
  local estado avisado=""
  for _ in $(seq 1 60); do
    estado=$(estado_base) || estado="sin respuesta"
    case "$estado" in
      available)
        if aws_ rds stop-db-instance --db-instance-identifier "$BASE" >/dev/null; then
          echo "base parándose: sólo se pagan los discos"
          return 0
        fi ;;
      stopped | stopping)
        echo "base parada"
        return 0 ;;
      # El error de AWS ya salió por la salida de errores; la vuelta siguiente vuelve a mirar.
      "sin respuesta") ;;
      *)
        if [ -z "$avisado" ]; then
          echo "la base está en '$estado': espero a poder pararla (hasta 30 min)"
          avisado=1
        fi ;;
    esac
    sleep 30
  done
  echo "la base sigue en '$estado' tras 30 min: demo.sh apagar otra vez" >&2
  return 1
}

# Corre una orden de shell en la instancia por SSM. Con `--output text`, la consulta
# `[Status, StandardOutputContent]` sale en una línea, `Status<TAB>salida` (Status es
# Success, Failed…); si la salida de la orden tiene varias líneas, las demás siguen
# debajo tal cual. Sale con 1 si SSM no acepta la orden (p. ej. su agente aún no se ha
# registrado), con el error de AWS en su salida de errores.
remoto() {
  local parametros orden
  parametros=$(python3 -c 'import json, sys; print(json.dumps({"commands": [sys.argv[1]]}))' "$1")
  orden=$(aws_ ssm send-command --instance-ids "$ID" --document-name AWS-RunShellScript \
    --parameters "$parametros" --query Command.CommandId --output text) || return 1
  aws_ ssm wait command-executed --command-id "$orden" --instance-id "$ID" 2>/dev/null || true
  aws_ ssm get-command-invocation --command-id "$orden" --instance-id "$ID" \
    --query '[Status, StandardOutputContent]' --output text
}

# Espera a que la web conteste, hasta 40 intentos de 30 s (20 min), y termina el script:
# «lista» y 0, o el último error de AWS y 1. La usan `encender` y `cloudwatch`.
esperar_web() {
  # Por qué capturar la salida y no `remoto … | grep -q`: grep sale al primer acierto y,
  # con pipefail, el SIGPIPE de quien escribe vuelve falso el `if`. Los errores de AWS
  # van a un fichero para decir el último si se rinde.
  ERRORES=$(mktemp "${TMPDIR:-/tmp}/demo-esperar.XXXXXX")
  trap 'rm -f "$ERRORES"' EXIT
  ULTIMO_ERROR=""
  CONTESTA='test -f /opt/boe-demo/LISTO && curl -fsS -o /dev/null http://127.0.0.1:8000/'
  for _ in $(seq 1 40); do
    SALIDA=$(remoto "$CONTESTA" 2>"$ERRORES") || SALIDA=""
    # Por qué siempre: un intento sin error lo borra, y al rendirse sólo sale el del último.
    ULTIMO_ERROR=$(cat "$ERRORES")
    case "$SALIDA" in
      Success*)
        echo "lista: demo.sh tunel"
        exit 0
        ;;
    esac
    sleep 30
  done
  echo "no contestó en 20 min: demo.sh registro" >&2
  if [ -n "$ULTIMO_ERROR" ]; then
    echo "el último error de AWS:" >&2
    echo "$ULTIMO_ERROR" >&2
  fi
  exit 1
}

# La orden del interruptor en la instancia ($1: si o no). Sin compose.sh, la instancia es
# anterior a este código y no escribe nada. Si el arranque ya creó la web, la recrea con el
# interruptor nuevo (`up -d web` sólo la recrea si su registro cambia; --no-deps, como en el
# arranque, porque el fichero base la hace depender de db, que en AWS no existe). Si no, no
# toca ningún contenedor: el arranque lee el interruptor al crearla. Acaba diciendo si el
# arranque terminó.
# Por qué el `ps` y el `up` se comprueban: un `ps` que falla (p. ej. a `compose.sh` le falta
# la región) no es «la web no existe», y dejarlo pasar daría el cambio por hecho. SSM sólo
# devuelve la salida estándar, así que los errores se dicen en ella; el del `ps` va a un
# fichero para que un aviso no se lea como el identificador del contenedor. El valor va entre
# comillas porque «interruptor no escrito» se leería como «el interruptor no se escribió».
orden_interruptor() {
  cat <<EOF
[ -x $COMPOSE ] || { echo "la instancia no tiene $COMPOSE: pulumi up la reemplaza"; exit 1; }
printf '%s\n' $1 >/opt/boe-demo/cloudwatch || { echo "el interruptor no se escribió: no se pudo escribir /opt/boe-demo/cloudwatch"; exit 1; }
E=\$(mktemp) || { echo "interruptor '$1' escrito; mktemp falló y la web no se tocó"; exit 1; }
trap 'rm -f "\$E"' EXIT
if ! W=\$($COMPOSE ps -a -q web 2>"\$E"); then
  echo "interruptor '$1' escrito; compose.sh ps falló y la web no se tocó:"
  cat "\$E"
  exit 1
fi
if [ -n "\$W" ]; then
  if ! U=\$($COMPOSE up -d --no-deps web 2>&1); then
    echo "interruptor '$1' escrito; la web no se recreó (compose.sh up falló):"
    printf '%s\n' "\$U"
    exit 1
  fi
fi
$LISTO
EOF
}

# Lo que `estado` pregunta a la instancia, en una sola orden de SSM: si el arranque terminó,
# el interruptor como lo lee compose.sh (sin fichero, si) y el driver con que se creó la web.
# El driver es lo que de verdad envía; el interruptor sólo dice qué usará el próximo `up`.
# Por qué «desconocido» y no «sin crear»: sin compose.sh o con un `ps` que falla no se sabe si
# la web existe, y decir que no existe esconde el desajuste. Entonces tampoco hay «no coinciden».
# Lo mismo si `docker inspect` falla: un driver vacío no es un dato, y aconsejaría reiniciar la
# web sin pruebas.
pregunta_estado() {
  cat <<EOF
$LISTO
I=\$(cat /opt/boe-demo/cloudwatch 2>/dev/null || echo si)
D="sin crear"
if [ ! -x $COMPOSE ]; then
  D="desconocido (la instancia no tiene compose.sh)"
elif ! W=\$($COMPOSE ps -a -q web 2>/dev/null); then
  D="desconocido (compose.sh falló)"
elif [ -n "\$W" ]; then
  D=\$(docker inspect -f '{{.HostConfig.LogConfig.Type}}' "\$W" 2>/dev/null) || D="desconocido (docker inspect falló)"
fi
echo "cloudwatch: interruptor \$I; registro de la web: \$D"
case "\$I \$D" in
  "si awslogs" | "no json-file" | *" sin crear" | *" desconocido "*) ;;
  *) echo "cloudwatch: no coinciden; demo.sh cloudwatch \$I los iguala (reinicia la web)" ;;
esac
EOF
}

case "$1" in
  encender)
    # La base primero: arrancar las dos a la vez acorta la espera, y una web que llegue
    # antes que la base sale con 2 y Docker la vuelve a lanzar.
    if [ "$(estado_base)" = stopped ]; then
      aws_ rds start-db-instance --db-instance-identifier "$BASE" >/dev/null
    fi
    aws_ ec2 start-instances --instance-ids "$ID" >/dev/null
    aws_ ec2 wait instance-running --instance-ids "$ID"
    echo "en marcha; esperando a la base"
    base_en_marcha
    echo "en marcha; esperando a la web (hasta 20 min; la primera vez, más: descarga y hornea)"
    esperar_web
    ;;
  apagar)
    aws_ ec2 stop-instances --instance-ids "$ID" >/dev/null
    aws_ ec2 wait instance-stopped --instance-ids "$ID"
    echo "instancia parada"
    base_parada
    ;;
  estado)
    ESTADO=$(aws_ ec2 describe-instances --instance-ids "$ID" \
      --query 'Reservations[0].Instances[0].State.Name' --output text)
    echo "instancia $ID: $ESTADO"
    echo "base $BASE: $(estado_base)"
    if [ "$ESTADO" = running ]; then
      # Por qué sólo InvalidInstanceId: es el error de send-command mientras el agente de
      # SSM no se ha registrado; cualquier otro (permisos, región, credenciales) se dice.
      # Ojo: también lo da un agente que no se registrará nunca (sin perfil de instancia o
      # sin salida a SSM); si dura más de 10 min tras arrancar, no es un arranque lento.
      ERRORES=$(mktemp "${TMPDIR:-/tmp}/demo-estado.XXXXXX")
      trap 'rm -f "$ERRORES"' EXIT
      if ! remoto "$(pregunta_estado)" 2>"$ERRORES"; then
        if grep -qF '(InvalidInstanceId) when calling the SendCommand operation' "$ERRORES"; then
          echo "primer arranque: en curso (SSM aún no la ve)"
        else
          cat "$ERRORES" >&2
          exit 1
        fi
      fi
    fi
    ;;
  tunel)
    echo "abre http://localhost:$PUERTO (Ctrl-C cierra el túnel)"
    aws_ ssm start-session --target "$ID" --document-name AWS-StartPortForwardingSession \
      --parameters "{\"portNumber\":[\"8000\"],\"localPortNumber\":[\"$PUERTO\"]}"
    ;;
  registro)
    # Por qué filtrar antes de `tail` y en la instancia: el progreso de `ollama pull` llena el
    # registro, y así las 50 líneas son pasos. Que grep -v salga con 1 si no deja ninguna no
    # importa: allí no hay pipefail y la tubería sale con lo que diga tail.
    SIN_PROGRESO="grep -v -E 'pulling|verifying sha256|writing manifest' /var/log/boe-demo.log"
    remoto "$SIN_PROGRESO | tail -n 50; $COMPOSE logs --tail 50 web"
    ;;
  cloudwatch)
    ESTADO=$(aws_ ec2 describe-instances --instance-ids "$ID" \
      --query 'Reservations[0].Instances[0].State.Name' --output text)
    if [ "$ESTADO" != running ]; then
      echo "instancia $ID: $ESTADO; el interruptor vive en ella: demo.sh encender primero" >&2
      exit 1
    fi
    SALIDA=$(remoto "$(orden_interruptor "$2")") || exit 1
    case "$SALIDA" in
      Success*) ;;
      Pending* | InProgress* | Delayed*)
        # Por qué no «falló»: `remoto` espera a SSM 100 s (5 s × 20) y se rinde, y la orden
        # puede seguir con el `up` de la web. Con InProgress el interruptor ya está escrito
        # (es su primer paso); con Pending o Delayed la orden aún no ha corrido y lo escribirá.
        # En los tres, nada está confirmado.
        echo "la orden del interruptor sigue en marcha en la instancia (SSM dejó de esperarla):" >&2
        echo "demo.sh estado dirá en unos minutos el interruptor y con qué registra la web" >&2
        exit 1
        ;;
      *)
        echo "la orden del interruptor falló en la instancia:" >&2
        echo "$SALIDA" >&2
        exit 1
        ;;
    esac
    echo "interruptor de CloudWatch: $2"
    case "$SALIDA" in
      *"primer arranque: terminado"*)
        # El plazo del mensaje: un minuto, o unos 4 si Ollama sacó el modelo de memoria
        # (224,9 s en frío, hechos-medidos.md, 2026-10-25).
        echo "esperando a que la web conteste (un minuto, o unos 4 si Ollama sacó el modelo de memoria)"
        esperar_web
        ;;
      *) echo "el primer arranque no ha terminado: la web usará este interruptor (si el arranque se paró: LEEME, «Si el primer arranque se para»)" ;;
    esac
    ;;
  eventos)
    # Por qué aquí y no arriba con la instancia: un stack anterior al registro en CloudWatch
    # no tiene esa salida, y leerla arriba rompería todas las órdenes hasta el `pulumi up`.
    GRUPO=$(pulumi stack output --stack demo grupoRegistro)
    aws_ logs tail "$GRUPO" --follow --since "${2:-1h}" --format short
    ;;
esac
