"""The test helper tests/ports.py (#495; FY-HELD-*): a port a test is given is held from the moment it is chosen, so
nothing else on the host can take it before the test's server binds it."""

import errno
import socket

import pytest

from tests.ports import held_port, listener, release


def _connect(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=5).close()
        return True
    except ConnectionRefusedError:
        return False


def test_fy_held_001_a_held_port_is_nobody_elses_until_the_test_ends():
    """FY-HELD-001: a held port refuses connections; a plain or SO_REUSEADDR bind of it elsewhere (what uvicorn, an
    engine or another test suite does) gets EADDRINUSE; listener(port) serves on it, and once that listener is closed
    the port refuses again and can serve again (a restarted server); once released, the number is free, and listener()
    refuses it (nothing serves on a number nobody holds)."""
    port = held_port()
    assert not _connect(port)
    for reuse in (False, True):
        with socket.socket() as other:
            if reuse:
                other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with pytest.raises(OSError) as e:
                other.bind(("127.0.0.1", port))
            assert e.value.errno == errno.EADDRINUSE
    for _ in range(2):
        with listener(port) as server:
            client = socket.create_connection(("127.0.0.1", port), timeout=5)
            accepted, _ = server.accept()
            accepted.sendall(b"hi")
            assert client.recv(2) == b"hi"
            client.close()   # the client closes first, so no TIME_WAIT is left on the held port's side
            accepted.close()
        assert not _connect(port)
    release(port)
    with socket.socket() as other:
        other.bind(("127.0.0.1", port))
    with pytest.raises(AssertionError):   # a number nobody holds is never served on
        listener(port)
