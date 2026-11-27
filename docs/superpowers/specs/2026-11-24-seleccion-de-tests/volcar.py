"""Plugin de pytest: al acabar la recogida, escribe los ficheros de boe_agent y tests cargados."""

import os
import sys
from pathlib import Path


def pytest_collection_finish(session):
    raiz = Path(os.environ["RAIZ_VOLCADO"]).resolve()
    salida = []
    for modulo in list(sys.modules.values()):
        fichero = getattr(modulo, "__file__", None)
        if not fichero:
            continue
        ruta = Path(fichero).resolve()
        if ruta.is_relative_to(raiz):
            relativa = ruta.relative_to(raiz).as_posix()
            if relativa.startswith(("src/", "tests/")):
                salida.append(relativa)
    Path(os.environ["FICHERO_VOLCADO"]).write_text("\n".join(sorted(salida)))
