"""Serialización canónica y hash de contenido, sin dependencias fuera de la
librería estándar.

La usan tanto L0 (`db/paginas_redactadas.py`, que la re-exporta) como
`parseo/concesiones.py`, un parser puro que no puede arrastrar `psycopg`
importándola del almacén.
"""

import hashlib
import json


def serializar_canonico(registros: list[dict]) -> str:
    """Serialización canónica de los registros de una página.

    Determinista: las mismas claves y los mismos valores producen los mismos
    bytes, llegaran en el orden que llegaran y se ejecute donde se ejecute. Es
    lo que hace utilizable el hash de contenido; si no lo fuera, cada
    re-ejecución parecería una corrección, L0 crecería sin límite y el almacén
    fabricaría eventos de cambio que nunca ocurrieron -- justo lo que existe
    para descartar.

    - `sort_keys=True`: el orden de las claves de la fuente no es dato.
    - El orden de los **registros** sí se conserva: la posición dentro de la
      página es parte de lo observado, y ordenarlos dejaría que dos páginas
      distintas hashearan igual.
    - `ensure_ascii=False` + UTF-8: lo almacenado se parece a lo que devolvió la
      fuente, y los bytes hasheados son los guardados.
    - `separators` sin espacios: el espacio incidental no es dato.

    No reutiliza `taxonomias.hash_contenido`, que hace lo mismo con un dict,
    porque allí el texto canónico es intermedio y se tira, mientras que aquí se
    almacena (L0) o se compara (L1): hacen falta texto y hash por separado, y
    calcularlos por dos caminos sería justamente la divergencia a evitar.
    """
    return json.dumps(
        registros, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )


def hash_canonico(canonico: str) -> str:
    """sha256 (hex) de la serialización canónica, sobre sus bytes UTF-8."""
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()
