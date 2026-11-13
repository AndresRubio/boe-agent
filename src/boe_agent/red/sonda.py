"""Si algo acepta una conexión TCP en un host y un puerto.

Capa `red/`. No sabe de ninguna fuente ni de ninguna base: recibe un host y un
puerto y abre, y cierra en el acto, un socket. La usa la corrida de la tubería
para saber si la copia local de la demo (5434) está parada (diseño T2 §9,
respuesta 5): `db/volcados.direccion_tcp` saca el host y el puerto del DSN.

Por qué aquí: `red/` es la única capa que abre un socket (`arquitectura.md`,
`tests/apoyo/test_escaner_red.py`). Sólo biblioteca estándar.
"""

import socket

#: Los segundos que `escucha` espera a que el otro lado acepte la conexión.
ESPERA = 5.0


def escucha(host: str, puerto: int, *, espera: float = ESPERA) -> bool:
    """Cierto si algo acepta una conexión TCP en `host`:`puerto` antes de
    `espera` segundos; falso si se rechaza, no llega a tiempo o el host no se
    resuelve. No manda nada por la conexión."""
    try:
        with socket.create_connection((host, puerto), timeout=espera):
            pass
    except OSError:
        return False
    return True
