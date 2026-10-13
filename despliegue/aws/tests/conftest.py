"""Las pruebas de la demo en AWS importan `infra` desde la carpeta del proyecto."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
