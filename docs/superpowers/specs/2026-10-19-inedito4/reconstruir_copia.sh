#!/bin/zsh
# La copia de puntuación en 127.0.0.1:55442, como la reconstruí el 2026-10-19 (README, "Setup").
# El volcado es el de las 10:06, posterior a O-7 y anterior a 0038; por eso el fichero de roles es el de
# 676d700 (el de la copia de inedito3): el de main concede SELECT sobre v_retraso_convocante, que este
# volcado no tiene, y el initdb se para en esa línea. Es la única línea que cambia, y es del rol de páginas.
D=/Users/autobot/Desktop/projects/boe-agent/despliegue/datos      # boe_demo.dump, sha256 ba2540c9dd27…
R=${R:-$TMPDIR/roles-676d700}
mkdir -p $R/initdb
for f in roles_demo.sql roles_demo.sh initdb/10-restaurar.sh initdb/20-roles.sh; do
  git show 676d700:despliegue/$f > $R/$f
done
chmod +x $R/*.sh $R/initdb/*.sh
docker run -d --name chat-puntuacion --memory 2g \
  -e POSTGRES_DB=boe -e POSTGRES_USER=boe -e POSTGRES_PASSWORD=boe_demo_admin \
  -e BOE_DEMO_CLAVE_PAGINAS=boe_demo_paginas -e BOE_DEMO_CLAVE_CHAT=boe_demo_chat \
  -p 127.0.0.1:55442:5432 \
  -v "$D:/datos:ro" \
  -v "$R/initdb:/docker-entrypoint-initdb.d:ro" \
  -v "$R/roles_demo.sql:/despliegue/roles_demo.sql:ro" \
  -v "$R/roles_demo.sh:/despliegue/roles_demo.sh:ro" \
  pgvector/pgvector:pg16
# Lista cuando el log dice dos veces "ready to accept connections"; luego, antes de llamar al modelo:
#   BOE_DEMO_DSN_CHAT=postgresql://boe_demo_chat:boe_demo_chat@127.0.0.1:55442/boe \
#     uv run python -m boe_agent.comandos.modelfile gemma4:latest > "$TMPDIR/Modelfile"   # huella 27f0f04ff1fd
#   uv run python docs/superpowers/specs/2026-10-19-inedito4/chequeo_copia.py
