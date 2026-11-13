"""`red/sonda.py`: si algo acepta una conexión TCP (diseño T2 §9, respuesta 5).
Sin Docker: el otro lado es un socket que abre la propia prueba."""

import socket

from boe_agent.red import sonda


def test_un_puerto_sin_nadie_no_escucha():
    """Un puerto reservado y sin `listen`: la conexión se rechaza."""
    with socket.socket() as reservado:
        reservado.bind(("127.0.0.1", 0))
        puerto = reservado.getsockname()[1]
        assert sonda.escucha("127.0.0.1", puerto) is False


def test_un_puerto_que_escucha_escucha():
    with socket.socket() as servidor:
        servidor.bind(("127.0.0.1", 0))
        servidor.listen(1)
        assert sonda.escucha("127.0.0.1", servidor.getsockname()[1]) is True
