"""Para cada módulo de src/boe_agent: cuántos tests elegiría un cambio sólo en él.

Desde la raíz, con RECOGIDOS como en `repetir.py`:
PYTHONPATH=. uv run python docs/superpowers/specs/2026-11-24-seleccion-de-tests/por_modulo.py RECOGIDOS
Corrido el 2026-11-24 (PROGRESS §120).
"""

import collections
import statistics
import sys
from pathlib import Path

from tests.apoyo.dependencias import grafo
from tests.apoyo.seleccion import decidir

por_fichero = collections.Counter(
    l.split("::")[0] for l in Path(sys.argv[1]).read_text().splitlines() if "::" in l)
total = sum(por_fichero.values())
g = grafo(Path("."))
filas = []
for modulo in sorted(r for r in g if r.startswith("src/boe_agent/")):
    s = decidir([modulo], g)
    n = total if s.ficheros is None else sum(por_fichero.get(f, 0) for f in s.ficheros)
    filas.append((n, modulo))
filas.sort()
partes = [n / total for n, _ in filas]
for q in (0.25, 0.5, 0.75, 0.9):
    i = min(len(filas) - 1, int(q * len(filas)))
    print(f"p{int(q*100)}: {filas[i][0]} tests ({filas[i][0]/total:.0%}) {filas[i][1]}")
print(f"{len(filas)} módulos; mediana {statistics.median(partes):.0%}; total {total}")
print("los más anchos:", filas[-6:])
