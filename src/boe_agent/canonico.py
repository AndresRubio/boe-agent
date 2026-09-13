"""Serialización canónica y hash de contenido: sin dependencias fuera de la
biblioteca estándar.

Vivían en `boe_agent.db.l0`, que arrastra `psycopg` -- un módulo de
almacén, no de parseo. `boe_agent.parseo.concesiones` es un parser puro
(recibe diccionarios, devuelve objetos, no abre nada) y las necesita para
calcular `content_hash`/`fila_hash` con la misma forma canónica que usa
L0, así que importarlas desde `l0` le arrastraba `psycopg` como
dependencia de import (unidad 4, limpieza de integración). Moverlas aquí
-- un módulo sin ninguna dependencia fuera de la librería estándar --
deshace esa inversión de capas: un parser puro no debe depender del
almacén.

`boe_agent.db.l0` sigue re-exportando `serializar_canonico`/
`hash_canonico` (`from boe_agent.canonico import ...`) porque otros
ficheros del proyecto siguen refiriéndose a `l0.serializar_canonico` /
`l0.hash_canonico`, incluidos monkeypatches de test fuera del alcance de
esta tarea (`tests/test_barrido.py`, `tests/test_bdd_unidad_2.py`)."""

import hashlib
import json


def serializar_canonico(registros: list[dict]) -> str:
    """Serialización canónica de los registros de una página.

    Determinista: mismas claves y mismos valores producen los mismos bytes
    sin importar en qué orden llegaron las claves ni en qué proceso se
    ejecute. Es lo que hace utilizable el hash de contenido -- si no lo
    fuera, cada re-ejecución parecería una corrección, L0 crecería sin
    límite y el almacén fabricaría eventos de cambio que nunca ocurrieron,
    justo lo que existe para descartar.

    - `sort_keys=True`: el orden de las claves de la fuente no es parte del
      dato.
    - El orden de los **registros** sí se conserva: la posición dentro de
      la página es parte de lo que se observó, y ordenarlos haría que dos
      páginas distintas pudieran hashear igual.
    - `ensure_ascii=False` + UTF-8: lo almacenado se parece a lo que
      devolvió la fuente, y los bytes hasheados son los guardados.
    - `separators` sin espacios: el espacio incidental no es dato.

    No reutiliza `taxonomias.hash_contenido`, que hace lo mismo con un
    dict, porque allí el texto canónico es intermedio y se tira, mientras
    que aquí es lo que se almacena (en L0) o lo que se compara (en L1):
    hacen falta el texto y el hash por separado, y calcularlos dos veces
    por caminos distintos sería justamente la divergencia que hay que
    evitar."""
    return json.dumps(
        registros, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )


def hash_canonico(canonico: str) -> str:
    """sha256 (hex) de la serialización canónica, sobre sus bytes UTF-8."""
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()
