#!/bin/bash
# La demo en AWS desde el Mac (diseño 2026-10-13-demo-aws §5). Lee la instancia y
# la región de `pulumi stack output`; corre desde cualquier sitio.
#   encender          arranca la instancia y espera a que la web conteste (20 min)
#   apagar            la para: sólo se paga el disco
#   estado            si está en marcha y si su primer arranque terminó
#   tunel [puerto]    http://localhost:<puerto> (8080 por defecto) -> su 127.0.0.1:8000
#   registro          las últimas líneas del arranque y de la web
set -euo pipefail
USO="uso: demo.sh encender | apagar | estado | tunel [puerto-local] | registro"
if [ $# -lt 1 ]; then echo "$USO" >&2; exit 2; fi
case "$1" in
  encender | apagar | estado | tunel | registro) ;;
  *) echo "$USO" >&2; exit 2 ;;
esac
cd "$(dirname "$0")"
ID=$(pulumi stack output idInstancia)
REGION=$(pulumi stack output region)
COMPOSE="docker compose --env-file /opt/boe-demo/claves.env"
COMPOSE+=" -f despliegue/docker-compose.demo.yml -f despliegue/compose.aws.yml"

aws_() { aws --region "$REGION" "$@"; }

# Corre una orden de shell en la instancia por SSM; imprime "Success" o "Failed"
# en la primera línea y después la salida de la orden. Sale con 1 si SSM no acepta
# la orden (p. ej. su agente aún no se ha registrado).
remoto() {
  local parametros orden
  parametros=$(python3 -c 'import json, sys; print(json.dumps({"commands": [sys.argv[1]]}))' "$1")
  orden=$(aws_ ssm send-command --instance-ids "$ID" --document-name AWS-RunShellScript \
    --parameters "$parametros" --query Command.CommandId --output text) || return 1
  aws_ ssm wait command-executed --command-id "$orden" --instance-id "$ID" 2>/dev/null || true
  aws_ ssm get-command-invocation --command-id "$orden" --instance-id "$ID" \
    --query '[Status, StandardOutputContent]' --output text
}

case "$1" in
  encender)
    aws_ ec2 start-instances --instance-ids "$ID" >/dev/null
    aws_ ec2 wait instance-running --instance-ids "$ID"
    echo "en marcha; esperando a la web (hasta 20 min; la primera vez, más: descarga y hornea)"
    for _ in $(seq 1 40); do
      if remoto 'test -f /opt/boe-demo/LISTO && curl -fsS -o /dev/null http://127.0.0.1:8000/' \
          2>/dev/null | grep -q '^Success'; then
        echo "lista: demo.sh tunel"
        exit 0
      fi
      sleep 30
    done
    echo "no contestó en 20 min: demo.sh registro" >&2
    exit 1
    ;;
  apagar)
    aws_ ec2 stop-instances --instance-ids "$ID" >/dev/null
    aws_ ec2 wait instance-stopped --instance-ids "$ID"
    echo "parada"
    ;;
  estado)
    ESTADO=$(aws_ ec2 describe-instances --instance-ids "$ID" \
      --query 'Reservations[0].Instances[0].State.Name' --output text)
    echo "instancia $ID: $ESTADO"
    if [ "$ESTADO" = running ]; then
      LISTO='test -f /opt/boe-demo/LISTO && echo "primer arranque: terminado"'
      LISTO+=' || echo "primer arranque: en curso"'
      # Por qué: hasta que el agente de SSM se registra, send-command da un error de AWS.
      remoto "$LISTO" 2>/dev/null || echo "primer arranque: en curso (SSM aún no la ve)"
    fi
    ;;
  tunel)
    PUERTO=${2:-8080}
    echo "abre http://localhost:$PUERTO (Ctrl-C cierra el túnel)"
    aws_ ssm start-session --target "$ID" --document-name AWS-StartPortForwardingSession \
      --parameters "{\"portNumber\":[\"8000\"],\"localPortNumber\":[\"$PUERTO\"]}"
    ;;
  registro)
    remoto "tail -n 50 /var/log/boe-demo.log; cd /opt/boe-demo/repo && $COMPOSE logs --tail 50 web"
    ;;
esac
