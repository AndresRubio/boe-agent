#!/bin/zsh
# Tres pasadas de boe-demo-gemma4:27f0f04ff1fd sobre los cinco tramos, una a una, desde la copia congelada.
F=/private/tmp/claude-501/-Users-autobot-Desktop-projects-boe-agent--claude-worktrees-inedito3-1c2366/4f6b4784-8aec-4a42-bda3-9b4a6f1f8d16/scratchpad/frozen
OUT=/Users/autobot/Desktop/projects/boe-agent/.claude/worktrees/inedito3-1c2366/docs/superpowers/specs/2026-10-19-medida-ciega
cd $F || exit 1
echo "copia $(git rev-parse --short HEAD) limpia=$(git status --porcelain | wc -l | tr -d ' ') inicio $(date '+%F %T')"
for k in 1 2 3; do
  for t in desarrollo reservado inedito inedito2 inedito3; do
    echo "r$k $t $(date '+%T')"
    BOE_DEMO_DSN_CHAT=postgresql://boe_demo_chat:boe_demo_chat@127.0.0.1:55442/boe \
      uv run python -m boe_agent.comandos.evaluar_preguntas boe-demo-gemma4:27f0f04ff1fd $t \
      > $OUT/eval-27f0f04ff1fd-$t-r$k.txt 2>&1
    echo "  salida $? · $(grep '^primer intento' $OUT/eval-27f0f04ff1fd-$t-r$k.txt)"
  done
done
echo "copia $(git rev-parse --short HEAD) limpia=$(git status --porcelain | wc -l | tr -d ' ') fin $(date '+%F %T')"
