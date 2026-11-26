"""Para cada fichero de pruebas: lo que la recogida carga de verdad, menos lo que el grafo alcanza.

Desde la raíz, con `volcar.py` en esta misma carpeta:
PYTHONPATH=. uv run python docs/superpowers/specs/2026-11-24-seleccion-de-tests/cruzar.py . DIRECTORIO_TEMPORAL
Corrido el 2026-11-24 (PROGRESS §120).
"""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tests.apoyo.dependencias import alcance, grafo
from tests.apoyo.seleccion import _es_prueba

RAIZ = Path(sys.argv[1]).resolve()
TMP = Path(sys.argv[2])
TMP.mkdir(exist_ok=True)
g = grafo(RAIZ)
pruebas = sorted(r for r in g if _es_prueba(r))


def recoger(prueba: str) -> tuple[str, int, set[str]]:
    volcado = TMP / (prueba.replace("/", "__") + ".txt")
    entorno = dict(os.environ, RAIZ_VOLCADO=str(RAIZ), FICHERO_VOLCADO=str(volcado),
                   PYTHONPATH=str(Path(__file__).parent))
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "volcar",
                        "-p", "no:cacheprovider", prueba], cwd=RAIZ, env=entorno,
                       capture_output=True, text=True)
    cargados = set(volcado.read_text().split()) if volcado.exists() else set()
    return prueba, r.returncode, cargados


with ThreadPoolExecutor(8) as hilos:
    resultados = list(hilos.map(recoger, pruebas))

faltan_total = 0
for prueba, codigo, cargados in resultados:
    if codigo not in (0, 5):
        print(f"RECOGIDA FALLIDA {codigo}: {prueba}")
    if not cargados:
        print(f"SIN VOLCADO: {prueba}")
        continue
    faltan = cargados - alcance(g, prueba).ficheros
    if faltan:
        faltan_total += 1
        print(f"{prueba}: {sorted(faltan)}")
print(f"{len(pruebas)} ficheros; {faltan_total} cargan algo que el grafo no alcanza")
