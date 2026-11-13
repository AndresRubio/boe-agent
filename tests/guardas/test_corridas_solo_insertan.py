"""`db/corridas.py` sólo inserta y lee (unidad T2a, diseño de T2 §2.1).

Las tres tablas de `0042` son de sólo inserciones: ninguna fila de una corrida
se corrige ni se borra, y la fila más nueva es la que la corrida siguiente lee.
La guarda busca las dos palabras en todo el fichero, comentarios y docstrings
incluidos, para que un cambio que las necesite tenga que pasar por aquí.
"""

from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
MODULO = RAIZ / "src" / "boe_agent" / "db" / "corridas.py"
PALABRAS = re.compile(r"\b(UPDATE|DELETE)\b", re.IGNORECASE)


def test_corridas_no_actualiza_ni_borra():
    texto = MODULO.read_text(encoding="utf-8")
    assert PALABRAS.findall(texto) == []
