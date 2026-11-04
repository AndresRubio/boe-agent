"""Qué trozo de la suite corre cada trabajo del CI.

Un repositorio privado tiene ejecutores de 2 vCPU, así que `-n auto` da 2 workers y la suite
tarda allí minutos. Partirla en varios trabajos a la vez es lo que da más CPU (`pruebas.md`).
`tests/conftest.py` aplica esto; la lista de trabajos está en `comprobaciones.yml`.

Sólo librería estándar: `conftest.py` lo importa antes de nada.
"""

import re
import zlib

#: `N/M`: correr el trozo N de M. Sin ella, la suite entera.
VARIABLE = "BOE_AGENT_TEST_TROZO"

_FORMA = re.compile(r"([1-9][0-9]*)/([1-9][0-9]*)")


def leer_trozo(valor: str | None) -> tuple[int, int] | None:
    """`"2/4"` da `(2, 4)` y `None` da `None`. Lo demás lanza `ValueError`: un trabajo que no
    corriera su trozo acabaría en verde sin haberlo probado."""
    if valor is None:
        return None
    forma = _FORMA.fullmatch(valor)
    if forma is None or int(forma[1]) > int(forma[2]):
        raise ValueError(f"{VARIABLE} debe ser N/M con 1 <= N <= M, y es {valor!r}")
    return int(forma[1]), int(forma[2])


def pertenece(nodeid: str, numero: int, total: int) -> bool:
    """Si el test `nodeid` cae en el trozo `numero` de `total`.

    Sólo depende del nombre del test, así que cada test cae en un trozo y sólo uno, sea cual
    sea el orden o lo que `-m` deje fuera. Por qué `crc32` y no `hash`: `hash` cambia de un
    proceso a otro, y cada worker de xdist y cada trabajo tienen que repartir igual."""
    return zlib.crc32(nodeid.encode("utf-8")) % total == numero - 1
