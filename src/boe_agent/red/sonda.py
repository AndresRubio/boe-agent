"""Si algo acepta una conexión TCP en un host y un puerto.

Capa `red/`. No sabe de ninguna fuente ni de ninguna base: recibe un host y un
puerto y abre, y cierra en el acto, un socket. La usa la corrida de la tubería
para saber si la copia local de la demo (5434) está parada (diseño T2 §9,
respuesta 5): `db/volcados.direccion_tcp` saca el host y el puerto del DSN.

Por qué aquí: `red/` es la única capa que abre un socket (`arquitectura.md`,
`tests/apoyo/test_escaner_red.py`). Sólo biblioteca estándar.
"""

import errno
import socket

#: Los segundos que `escucha` espera a que el otro lado acepte la conexión.
ESPERA = 5.0

#: Los `errno` de un host o una red a los que no se llega: el otro lado no contesta.
_INALCANZABLE = frozenset({errno.EHOSTUNREACH, errno.ENETUNREACH})


def escucha(host: str, puerto: int, *, espera: float = ESPERA) -> bool:
    """Cierto si algo acepta una conexión TCP en `host`:`puerto` antes de
    `espera` segundos. Falso sólo si la conexión se rechaza, no llega a tiempo
    o el host o la red no se alcanzan. No manda nada por la conexión.

    Un nombre que no se resuelve (`socket.gaierror`) y cualquier otro
    `OSError` se propagan. Por qué: un host mal escrito no es una copia que el
    dueño paró a propósito, y contarlo como parada la callaría cada día."""
    try:
        with socket.create_connection((host, puerto), timeout=espera):
            pass
    except socket.gaierror:
        raise
    except (ConnectionRefusedError, TimeoutError):
        return False
    except OSError as fallo:
        if fallo.errno in _INALCANZABLE:
            return False
        raise
    return True
