"""Helpers imported by the tests (conftest.py cannot be imported under --import-mode=importlib)."""
from __future__ import annotations

import socket
import socketserver
from http.server import ThreadingHTTPServer


def free_port() -> int:
    """Return a TCP port on 127.0.0.1 that nothing is listening on right now."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FastBindHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer without the socket.getfqdn() call in HTTPServer.server_bind.

    That reverse-DNS lookup runs before listen() and can stall for tens of seconds on macOS,
    so a server started by a test was not answering within the test's wait.
    """

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port
