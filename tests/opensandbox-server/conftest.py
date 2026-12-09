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


class _HealthHandler(BaseHTTPRequestHandler):
    status_code = 200
    body = json.dumps({"status": "healthy"})

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        payload = self.server.body.encode() if self.path == "/health" else b"{}"
        self.send_response(self.server.status_code if self.path == "/health" else 404)
        self.send_header("Content-Type", "application/json")
        # Without Content-Length the client reads until close, which Windows can turn into a reset.
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def health_server():
    """A local HTTP server whose /health response each test can set."""
    server = FastBindHTTPServer(("127.0.0.1", 0), _HealthHandler)
    server.status_code = 200
    server.body = json.dumps({"status": "healthy"})
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    """Keep pid and log files out of the real home folder."""
    directory = tmp_path / "state"
    monkeypatch.setenv("OPENSANDBOX_SKILL_STATE_DIR", str(directory))
    return directory
