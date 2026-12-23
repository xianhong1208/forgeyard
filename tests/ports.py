"""Ports for tests, held from the moment they are chosen (#495).

A port picked by binding port 0 and closing the socket again is free for anyone: another process on the host can
take it before the test binds it (seen as `[Errno 98] address already in use` with two suites on one host). So a
test never gets a number nobody holds. `held_port()` binds 127.0.0.1:0 and keeps that socket bound, never listening, until
the test ends:

- the port refuses connections (a "dead engine", a server that is down);
- no other socket can bind it, and the kernel never hands it out for port 0;
- `listener(port)` opens a second socket on the same number that listens; a server is given that socket (uvicorn's
  `run(sockets=[...])`) and closes it when it stops. The port is still held, so the same test can start a server
  on it again (an agent reconnecting to a restarted server).

Both sockets set SO_REUSEPORT (Linux: sockets of one user may share a port only when every one of them sets it);
the held one sets no SO_REUSEADDR, so a plain or SO_REUSEADDR bind elsewhere still gets EADDRINUSE. Every held
port is closed after its test by the `held_ports_released` fixture in conftest.py.
"""

from __future__ import annotations

import socket

HOST = "127.0.0.1"
_held: dict[int, socket.socket] = {}


def _socket() -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    return s


def held_port() -> int:
    """A port on 127.0.0.1 that only this test can use until it ends."""
    s = _socket()
    s.bind((HOST, 0))
    port = s.getsockname()[1]
    _held[port] = s
    return port


def listener(port: int, backlog: int = 128) -> socket.socket:
    """A socket listening on a held port, for one server run; the server closes it when it stops. A port that is
    not held is refused (KeyError): nothing serves on a number chosen without holding it."""
    assert port in _held, f"port {port} is not held"
    s = _socket()
    s.bind((HOST, port))
    s.listen(backlog)
    return s


def release(port: int) -> None:
    _held.pop(port).close()


def release_all() -> None:
    for port in list(_held):
        release(port)
