#!/bin/bash
# Después de restaurar (el entrypoint corre los scripts por orden de nombre).
set -euo pipefail
bash /despliegue/roles_demo.sh
