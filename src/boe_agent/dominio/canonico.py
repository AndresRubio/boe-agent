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
    bytes, en el orden en que lleguen y donde se ejecute. Sin eso el hash de
    contenido no sirve: cada re-ejecución parecería una corrección, L0
    crecería sin límite y el almacén fabricaría eventos de cambio que nunca
    ocurrieron.

    - `sort_keys=True`: el orden de las claves de la fuente no es dato.
    - El orden de los registros sí se conserva: la posición dentro de la
      página es parte de lo observado, y ordenarlos dejaría que dos páginas
      distintas hashearan igual.
    - `ensure_ascii=False` + UTF-8: lo almacenado se parece a lo que devolvió la
      fuente, y los bytes hasheados son los guardados.
    - `separators` sin espacios: el espacio incidental no es dato.
    - Medio par UTF-16 suelto (`json.loads` lo admite, UTF-8 y Postgres no) va
      como su escape de JSON, `\\ud800`: la página se puede hashear y guardar, y
      `json.loads` devuelve el mismo registro.

    No reutiliza `taxonomias.hash_contenido`: allí el texto canónico es
    intermedio y se tira, y aquí se almacena (L0) o se compara (L1). Hacen
    falta texto y hash por separado, y calcularlos por dos caminos sería la
    divergencia a evitar.
    """
    canonico = json.dumps(
        registros, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    # UTF-8 sólo rechaza los medios pares, y `backslashreplace` los escribe
    # justo como los escribe JSON.
    return canonico.encode("utf-8", "backslashreplace").decode("utf-8")


def hash_canonico(canonico: str) -> str:
    """sha256 (hex) de la serialización canónica, sobre sus bytes UTF-8."""
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()
