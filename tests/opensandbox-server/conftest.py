"""Shared fixtures for the opensandbox-server script tests."""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
# Tests live in tests/<skill>/, outside the skill folder, so installs do not ship them.
# The skill sits in plugins/<plugin>/skills/<skill>/; skill names are unique across plugins.
_matches = sorted((TESTS_DIR.parents[1] / "plugins").glob(f"*/skills/{TESTS_DIR.name}/scripts"))
if len(_matches) != 1:
    raise RuntimeError(f"expected one plugins/*/skills/{TESTS_DIR.name}/scripts folder, found {len(_matches)}")
SCRIPTS_DIR = _matches[0]
sys.path[:0] = [str(SCRIPTS_DIR), str(TESTS_DIR)]

from support import FastBindHTTPServer  # noqa: E402 (needs TESTS_DIR on sys.path)

API_KEY_HEADER = "OPEN-SANDBOX-API-KEY"


class _FakeOpenSandboxHandler(BaseHTTPRequestHandler):
    """/health and GET /v1/sandboxes of an OpenSandbox server, shaped by attributes on the server."""

    def _send(self, status: int, payload: bytes, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        # Without Content-Length the client reads until close, which Windows can turn into a reset.
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        server = self.server
        server.seen_keys.append(self.headers.get(API_KEY_HEADER))
        if server.redirect_to:
            self._send(302, b"", {"Location": server.redirect_to})
        elif self.path == "/health":
            self._send(server.status_code, server.body.encode())
        elif self.path.startswith("/v1/sandboxes"):
            if server.api_key and self.headers.get(API_KEY_HEADER) != server.api_key:
                self._send(401, json.dumps({"code": "UNAUTHORIZED", "message": "bad key"}).encode())
            else:
                self._send(server.api_status, server.api_body.encode())
        else:
            self._send(404, b"{}")

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def sandbox_server():
    """A local stand-in for an OpenSandbox server whose answers each test can set."""
    server = FastBindHTTPServer(("127.0.0.1", 0), _FakeOpenSandboxHandler)
    server.status_code = 200
    server.body = json.dumps({"status": "healthy"})
    server.api_key = None  # set to require this key on /v1
    server.api_status = 200
    server.api_body = json.dumps({"items": [], "pagination": {"page": 1, "pageSize": 1}})
    server.redirect_to = None
    server.seen_keys = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def clean_env(monkeypatch):
    """No server address or API key from the developer's own environment."""
    monkeypatch.delenv("OPEN_SANDBOX_DOMAIN", raising=False)
    monkeypatch.delenv("OPEN_SANDBOX_API_KEY", raising=False)
    return monkeypatch
