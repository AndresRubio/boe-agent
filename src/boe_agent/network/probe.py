"""Whether something accepts a TCP connection on a host and a port.

It lives in `network/`, the only layer that opens a socket (`tests/support/test_network_scanner.py`). It opens and
closes at once; an error that does not come from the other side propagates."""

import errno
import socket

#: Seconds `listens` waits for the other side to accept.
WAIT = 5.0

#: `errno`s of a host or network that cannot be reached.
_UNREACHABLE = frozenset({errno.EHOSTUNREACH, errno.ENETUNREACH})


def listens(host: str, port: int, *, wait: float = WAIT) -> bool:
    """True if `host:port` accepts a connection within `wait` seconds; false only if refused, timed out or unreachable.

    A name that does not resolve propagates: a mistyped host is not a copy the owner stopped on purpose."""
    try:
        with socket.create_connection((host, port), timeout=wait):
            pass
    except socket.gaierror:
        raise
    except (ConnectionRefusedError, TimeoutError):
        return False
    except OSError as failure:
        if failure.errno in _UNREACHABLE:
            return False
        raise
    return True
