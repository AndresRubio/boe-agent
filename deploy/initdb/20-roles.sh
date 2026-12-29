#!/bin/bash
# Runs after the restore: the entrypoint goes through the scripts in order of name.
set -euo pipefail
bash /deploy/demo_roles.sh
