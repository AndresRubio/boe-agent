"""`network/probe.py`: whether something accepts a TCP connection. The other side is a socket the test opens."""

import errno
import socket

import pytest

from boe_agent.network import probe

#: A name in the reserved `.invalid` domain (RFC 2606): it never resolves.
NONEXISTENT_NAME = "local-copy.invalid"


def test_a_port_with_nobody_is_not_listening():
    """A reserved port without `listen`: the connection is refused."""
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        assert probe.listens("127.0.0.1", port) is False


def test_a_listening_port_is_listening():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        assert probe.listens("127.0.0.1", server.getsockname()[1]) is True


def test_a_name_that_does_not_resolve_propagates():
    """A misspelled host is not a stopped copy."""
    with pytest.raises(socket.gaierror):
        probe.listens(NONEXISTENT_NAME, 5432)


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError("timed out"),
        OSError(errno.EHOSTUNREACH, "No route to host"),
        OSError(errno.ENETUNREACH, "Network is unreachable"),
    ],
    ids=["timeout", "host_unreachable", "network_unreachable"],
)
def test_what_is_unreachable_is_not_listening(monkeypatch, failure):
    """The system raises these on a network that does not arrive; here they are simulated."""

    def connect(*args, **kwargs):
        raise failure

    monkeypatch.setattr(socket, "create_connection", connect)
    assert probe.listens("10.255.255.1", 5432) is False


def test_another_system_failure_propagates(monkeypatch):
    def connect(*args, **kwargs):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(socket, "create_connection", connect)
    with pytest.raises(PermissionError):
        probe.listens("10.255.255.1", 5432)
