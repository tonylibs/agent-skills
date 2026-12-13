from __future__ import annotations

import json
import socket
import struct
import subprocess
import sys
import threading
import time

import pytest

import _opensandbox as osb
from support import free_port


def _detached(command: list[str]) -> subprocess.Popen:
    """Start a process in its own group, like a server another tool started."""
    if sys.platform == "win32":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, creationflags=flags)  # noqa: S603
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)  # noqa: S603


class TestResolve:
    def test_explicit_domain_wins(self):
        assert osb.resolve_domain("example:1", {"OPEN_SANDBOX_DOMAIN": "env:2"}) == "example:1"

    def test_domain_falls_back_to_environment(self):
        assert osb.resolve_domain(None, {"OPEN_SANDBOX_DOMAIN": "env:2"}) == "env:2"

    def test_domain_defaults_to_localhost_8080(self):
        assert osb.resolve_domain(None, {}) == "localhost:8080"

    def test_api_key_from_environment_only(self):
        assert osb.resolve_api_key({"OPEN_SANDBOX_API_KEY": "k"}) == "k"
        assert osb.resolve_api_key({"OPEN_SANDBOX_API_KEY": " k\r\n"}) == "k"
        assert osb.resolve_api_key({"OPEN_SANDBOX_API_KEY": "\n"}) is None
        assert osb.resolve_api_key({"OPEN_SANDBOX_API_KEY": ""}) is None
        assert osb.resolve_api_key({}) is None


class TestLoopback:
    @pytest.mark.parametrize("host", ["localhost", "LOCALHOST", "127.0.0.1", "127.1.2.3", "::1", "[::1]"])
    def test_loopback(self, host):
        assert osb.is_loopback_host(host)

    @pytest.mark.parametrize("host", ["127.evil.example", "0.0.0.0", "192.168.0.2", "example.com", ""])
    def test_not_loopback(self, host):
        assert not osb.is_loopback_host(host)


class TestUrls:
    def test_adds_http_scheme(self):
        assert osb.health_url("localhost:8080") == "http://localhost:8080/health"

    def test_keeps_explicit_scheme_and_strips_api_suffix(self):
        assert osb.health_url("https://sandbox.example.com/v1/") == "https://sandbox.example.com/health"

    def test_scheme_case_is_ignored(self):
        assert osb.base_url("HTTPS://sandbox.example.com") == "HTTPS://sandbox.example.com"
        assert osb.sends_key_in_clear("HTTP://sandbox.example.com/v1/sandboxes") is True

    def test_keeps_a_path_prefix(self):
        assert osb.base_url("https://gw.example.com/opensandbox") == "https://gw.example.com/opensandbox"

    def test_api_probe_lists_one_sandbox(self):
        assert osb.api_probe_url("host:1/v1") == "http://host:1/v1/sandboxes?page=1&pageSize=1"

    @pytest.mark.parametrize("url, expected", [
        ("http://sandbox.example.com/v1/sandboxes", True),
        ("http://10.0.0.5:8080/v1/sandboxes", True),
        ("https://sandbox.example.com/v1/sandboxes", False),
        ("http://localhost:8080/v1/sandboxes", False),
        ("http://127.0.0.1:8080/v1/sandboxes", False),
    ])
    def test_sends_key_in_clear(self, url, expected):
        assert osb.sends_key_in_clear(url) is expected


class TestCheckHealth:
    def url(self, server) -> str:
        return f"http://127.0.0.1:{server.server_port}/health"

    def test_healthy(self, sandbox_server):
        assert osb.check_health(self.url(sandbox_server)).ok is True

    def test_sends_no_api_key(self, sandbox_server):
        osb.check_health(self.url(sandbox_server))
        assert set(sandbox_server.seen_keys) == {None}

    def test_unhealthy_status(self, sandbox_server):
        sandbox_server.body = json.dumps({"status": "starting"})
        result = osb.check_health(self.url(sandbox_server))
        assert result.ok is False
        assert "starting" in result.detail

    def test_http_error(self, sandbox_server):
        sandbox_server.status_code = 503
        result = osb.check_health(self.url(sandbox_server))
        assert result.ok is False
        assert "503" in result.detail

    def test_not_json(self, sandbox_server):
        sandbox_server.body = "<html>proxy</html>"
        result = osb.check_health(self.url(sandbox_server))
        assert result.ok is False
        assert "unexpected response" in result.detail

    def test_server_text_cannot_fake_output_lines(self, sandbox_server):
        sandbox_server.redirect_to = "https://x.example/\tready: fake"
        detail = osb.check_health(self.url(sandbox_server)).detail
        assert "\t" not in detail and "\n" not in detail

    def test_redirect_is_reported_not_followed(self, sandbox_server):
        sandbox_server.redirect_to = "https://login.example.com/"
        result = osb.check_health(self.url(sandbox_server))
        assert result.ok is False
        assert "302" in result.detail and "login.example.com" in result.detail

    def test_retries_a_reset_connection(self):
        """First connection is reset (RST), second one answers healthy."""
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        body = json.dumps({"status": "healthy"}).encode()

        def serve() -> None:
            first, _ = listener.accept()
            first.recv(4096)
            first.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            first.close()
            while True:  # answer every later connection, in case a retry is reset too
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return  # listener closed by the test
                with conn:
                    conn.recv(4096)
                    conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            result = osb.check_health(f"http://127.0.0.1:{listener.getsockname()[1]}/health", timeout=5)
        finally:
            listener.close()
            thread.join(timeout=5)
        assert result.ok is True

    def test_truncated_body_is_reported_not_raised(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()

        def serve() -> None:
            conn, _ = listener.accept()
            with conn:
                conn.recv(4096)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{\"status\"")

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            result = osb.check_health(f"http://127.0.0.1:{listener.getsockname()[1]}/health", timeout=5)
        finally:
            listener.close()
            thread.join(timeout=5)
        assert result.ok is False

    def test_invalid_address_is_reported_not_raised(self):
        assert osb.check_health("http://localhost:abc/health", timeout=1).ok is False

    def test_nothing_listening(self):
        result = osb.check_health(f"http://127.0.0.1:{free_port()}/health", timeout=1)
        assert result.ok is False
        assert "cannot reach" in result.detail


class TestCheckApi:
    def url(self, server) -> str:
        return osb.api_probe_url(f"127.0.0.1:{server.server_port}")

    def test_open_server_without_key(self, sandbox_server):
        assert osb.check_api(self.url(sandbox_server), None).ok is True
        assert set(sandbox_server.seen_keys) == {None}

    def test_sends_the_key_in_the_sdk_header(self, sandbox_server):
        sandbox_server.api_key = "secret-key"
        result = osb.check_api(self.url(sandbox_server), "secret-key")
        assert result.ok is True
        assert set(sandbox_server.seen_keys) == {"secret-key"}
        assert "secret-key" not in result.detail

    @pytest.mark.parametrize("key", [None, "wrong-key"])
    def test_missing_or_wrong_key_is_unauthorized(self, sandbox_server, key):
        sandbox_server.api_key = "secret-key"
        result = osb.check_api(self.url(sandbox_server), key)
        assert result.ok is False
        assert result.unauthorized is True
        assert "401" in result.detail

    def test_key_that_cannot_be_a_header_is_never_shown(self, sandbox_server):
        result = osb.check_api(self.url(sandbox_server), "sk-SECRET\nmore")
        assert result.ok is False
        assert "SECRET" not in result.detail
        assert "API key cannot be used" in result.detail

    def test_forbidden_is_unauthorized(self, sandbox_server):
        sandbox_server.api_status = 403
        assert osb.check_api(self.url(sandbox_server), None).unauthorized is True

    def test_server_error_is_not_an_auth_problem(self, sandbox_server):
        sandbox_server.api_status = 500
        result = osb.check_api(self.url(sandbox_server), None)
        assert result.ok is False
        assert result.unauthorized is False

    def test_not_json(self, sandbox_server):
        sandbox_server.api_body = "<html>not the api</html>"
        result = osb.check_api(self.url(sandbox_server), None)
        assert result.ok is False
        assert "unexpected response" in result.detail

    def test_redirect_does_not_carry_the_key_elsewhere(self, sandbox_server):
        sandbox_server.redirect_to = f"http://127.0.0.1:{free_port()}/v1/sandboxes"
        result = osb.check_api(self.url(sandbox_server), "secret-key")
        assert result.ok is False
        assert "redirecting to" in result.detail
        assert set(sandbox_server.seen_keys) == {"secret-key"}


class TestProcesses:
    def test_kill_tree(self):
        proc = _detached([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            assert osb.is_process_alive(proc.pid)
        finally:
            assert osb.kill_process_tree(proc.pid, timeout=10) is True
        assert not osb.is_process_alive(proc.pid)

    def test_kill_tree_also_stops_grandchildren(self, tmp_path):
        """Like uvx, the parent starts the real program as a child process."""
        child_pid_file = tmp_path / "child.pid"
        parent_code = (
            "import subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open({str(child_pid_file)!r}, 'w').write(str(child.pid))\n"
            "time.sleep(60)\n"
        )
        parent = _detached([sys.executable, "-c", parent_code])
        deadline = time.monotonic() + 20
        while not child_pid_file.exists() or not child_pid_file.read_text():
            assert time.monotonic() < deadline, "child never started"
            time.sleep(0.1)
        child = int(child_pid_file.read_text())

        assert osb.kill_process_tree(parent.pid, timeout=10) is True
        deadline = time.monotonic() + 10
        while osb.is_process_alive(child) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not osb.is_process_alive(child)

    def test_refuses_to_kill_special_pids(self):
        for pid in (0, 1):
            with pytest.raises(ValueError):
                osb.kill_process_tree(pid)
            assert osb.is_process_alive(pid) is False

    def test_dead_pid_is_not_alive(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        assert not osb.is_process_alive(proc.pid)

    def test_killing_a_finished_process_succeeds(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        assert osb.kill_process_tree(proc.pid, timeout=2) is True

    def test_run_captured_output_and_code(self):
        result = osb.run_captured([sys.executable, "-c", "import sys; print('out'); sys.exit(3)"], timeout=30)
        assert result.returncode == 3
        assert "out" in result.output

    def test_run_captured_timeout_kills_the_command(self):
        started = time.monotonic()
        result = osb.run_captured([sys.executable, "-c", "import time; time.sleep(60)"], timeout=1)
        assert result.returncode is None
        assert "timed out" in result.output
        assert time.monotonic() - started < 30

    def test_run_captured_missing_program(self):
        result = osb.run_captured(["no-such-program-for-opensandbox-tests"], timeout=5)
        assert result.returncode is None
        assert "cannot run" in result.output
