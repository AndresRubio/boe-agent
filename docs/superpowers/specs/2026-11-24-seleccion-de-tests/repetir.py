"""Repite la selección sobre los commits de primer padre de main: qué habría corrido cada uno.

Desde la raíz: `uv run pytest --collect-only -q > RECOGIDOS`, y luego
PYTHONPATH=. uv run python docs/superpowers/specs/2026-11-24-seleccion-de-tests/repetir.py . RECOGIDOS 60
Corrido el 2026-11-24 (PROGRESS §120).
"""

import collections
import io
import statistics
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from tests.apoyo.dependencias import grafo
from tests.apoyo.seleccion import decidir

REPO = Path(sys.argv[1]).resolve()
RECOGIDOS = Path(sys.argv[2])
N = int(sys.argv[3])

por_fichero = collections.Counter(
    l.split("::")[0] for l in RECOGIDOS.read_text().splitlines() if "::" in l)
total_tests = sum(por_fichero.values())


def git(*a: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True, check=True).stdout


commits = git("log", "--first-parent", "--format=%H %s", f"-{N}", "main").splitlines()
filas = []
for linea in commits:
    sha, asunto = linea.split(" ", 1)
    cambiados = sorted(set(git("diff", "--name-only", "--no-renames", f"{sha}^1", sha).split()))
    with tempfile.TemporaryDirectory() as d:
        datos = subprocess.run(["git", "-C", str(REPO), "archive", sha],
                               capture_output=True, check=True).stdout
        tarfile.open(fileobj=io.BytesIO(datos)).extractall(d, filter="data")
        s = decidir(cambiados, grafo(Path(d)))
    if s.ficheros is None:
        tests = total_tests
        texto = s.motivo
    else:
        tests = sum(por_fichero.get(f, 0) for f in s.ficheros)
        texto = s.motivo
    filas.append((sha[:7], tests, texto, asunto[:60]))
    print(f"{sha[:7]} {tests:5d}/{total_tests} {texto[:70]:70s} {asunto[:50]}", flush=True)

partes = [t / total_tests for _, t, _, _ in filas]
todas = sum(1 for _, _, m, _ in filas if m.startswith("toda la suite"))
print(f"\n{len(filas)} commits; {todas} a la suite entera; mediana {statistics.median(partes):.0%} "
      f"de los tests, media {statistics.mean(partes):.0%}")
