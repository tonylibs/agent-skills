"""Stand-in for opensandbox-server in tests.

Called as `fake_server.py --config <path>`: reads [server] host and port from the TOML
file and answers GET /health with {"status": "healthy"} until it is killed.
Called as `fake_server.py init-config <path> --example docker`: writes a minimal config
whose port is $FAKE_SERVER_PORT.
"""
from __future__ import annotations

import json
import os
import sys
import tomllib
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from support import FastBindHTTPServer  # this script's folder is on sys.path when run directly

INIT_CONFIG_TEXT = """[server]
host = "127.0.0.1"
port = {port}

[docker]
# publish_host = "127.0.0.1"
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        payload = json.dumps({"status": "healthy"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args) -> None:
        pass


def main(argv: list[str]) -> int:
    if argv and argv[0] == "init-config":
        Path(argv[1]).write_text(INIT_CONFIG_TEXT.format(port=int(os.environ["FAKE_SERVER_PORT"])), encoding="utf-8")
        return 0
    config = tomllib.loads(Path(argv[argv.index("--config") + 1]).read_text(encoding="utf-8"))
    server = config["server"]
    FastBindHTTPServer((server["host"], int(server["port"])), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
