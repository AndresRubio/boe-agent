"""`red/sonda.py`: si algo acepta una conexión TCP (diseño T2 §9, respuesta 5).
Sin Docker: el otro lado es un socket que abre la propia prueba."""

import errno
import socket

import pytest

from boe_agent.red import sonda

#: Un nombre del dominio reservado `.invalid` (RFC 2606): no se resuelve nunca.
NOMBRE_QUE_NO_EXISTE = "copia-local.invalid"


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


def test_un_nombre_que_no_se_resuelve_se_propaga():
    """Un host mal escrito no es una copia parada."""
    with pytest.raises(socket.gaierror):
        sonda.escucha(NOMBRE_QUE_NO_EXISTE, 5432)


@pytest.mark.parametrize(
    ("fallo", "escucha"),
    [
        (TimeoutError("timed out"), False),
        (OSError(errno.EHOSTUNREACH, "No route to host"), False),
        (OSError(errno.ENETUNREACH, "Network is unreachable"), False),
    ],
    ids=["tiempo", "host_inalcanzable", "red_inalcanzable"],
)
def test_lo_que_no_llega_no_escucha(monkeypatch, fallo, escucha):
    """El sistema da estos fallos con una red que no llega; aquí se simulan."""

    def conectar(*args, **kwargs):
        raise fallo

    monkeypatch.setattr(socket, "create_connection", conectar)
    assert sonda.escucha("10.255.255.1", 5432) is escucha


def test_otro_fallo_del_sistema_se_propaga(monkeypatch):
    def conectar(*args, **kwargs):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(socket, "create_connection", conectar)
    with pytest.raises(PermissionError):
        sonda.escucha("10.255.255.1", 5432)
