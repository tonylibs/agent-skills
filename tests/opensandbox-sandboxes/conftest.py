"""Shared fixtures for the opensandbox-sandboxes script tests."""
from __future__ import annotations

import json
import socket
import socketserver
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
# Tests live in tests/<skill>/, outside the skill folder, so installs do not ship them.
# The skill sits in plugins/<plugin>/skills/<skill>/; skill names are unique across plugins.
_matches = sorted((TESTS_DIR.parents[1] / "plugins").glob(f"*/skills/{TESTS_DIR.name}/scripts"))
if len(_matches) != 1:
    raise RuntimeError(f"expected one plugins/*/skills/{TESTS_DIR.name}/scripts folder, found {len(_matches)}")
SCRIPTS_DIR = _matches[0]
sys.path.insert(0, str(SCRIPTS_DIR))

CLOSE_DRAIN_SECONDS = 2.0


class FastBindHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer without the reverse-DNS lookup in HTTPServer.server_bind, which can
    stall for tens of seconds on macOS. (Defined here: tests/<skill>/ folders share sys.path,
    so a second support.py would shadow the opensandbox-server one.)"""

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


class _LifecycleHandler(BaseHTTPRequestHandler):
    """Answers POST /v1/sandboxes and GET /v1/sandboxes/<id> like the lifecycle API."""

    def _send(self, code: int, body: dict) -> None:
        payload = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        # Without Content-Length the client reads until close, which Windows can turn into a reset.
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)
        self.wfile.flush()

    def do_POST(self) -> None:  # noqa: N802 (http.server naming)
        server = self.server
        length = int(self.headers.get("Content-Length", "0"))
        server.requests.append({
            "path": self.path,
            "body": json.loads(self.rfile.read(length) or b"{}"),
            "api_key": self.headers.get("OPEN-SANDBOX-API-KEY"),
        })
        if self.path != "/v1/sandboxes":
            self._send(404, {"detail": "not found"})
        else:
            self._send(server.create_code, server.create_body)

    def do_GET(self) -> None:  # noqa: N802
        server = self.server
        server.gets += 1
        if not self.path.startswith("/v1/sandboxes/"):
            self._send(404, {"detail": "not found"})
            return
        states = server.states
        state = states[min(server.gets - 1, len(states) - 1)]
        self._send(200, {"id": self.path.rsplit("/", 1)[1], "status": {"state": state}})

    def finish(self) -> None:
        # Close gracefully: send FIN, then wait for the client to close first. A plain close on
        # Windows loopback often resets the connection before the client has read the response.
        super().finish()
        try:
            self.request.shutdown(socket.SHUT_WR)
            self.request.settimeout(CLOSE_DRAIN_SECONDS)
            while self.request.recv(1024):
                pass
        except OSError:
            pass

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def lifecycle_server(monkeypatch):
    """A local lifecycle API. Set create_code/create_body for POST and states for successive GETs."""
    server = FastBindHTTPServer(("127.0.0.1", 0), _LifecycleHandler)
    server.requests = []
    server.gets = 0
    server.create_code = 202
    server.create_body = {"id": "sbx-1", "status": {"state": "Pending"}}
    server.states = ["Pending", "Running"]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.delenv("OPEN_SANDBOX_API_KEY", raising=False)
    monkeypatch.delenv("OPEN_SANDBOX_DOMAIN", raising=False)
    yield server
    server.shutdown()
    server.server_close()
