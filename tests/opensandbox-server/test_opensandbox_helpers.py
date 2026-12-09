from __future__ import annotations

import json
import socket
import struct
import subprocess
import sys
import threading
import time

import pytest
from pathlib import Path

import _opensandbox as osb
from support import free_port


class TestResolveDomain:
    def test_explicit_value_wins(self):
        assert osb.resolve_domain("example:1", {"OPEN_SANDBOX_DOMAIN": "env:2"}) == "example:1"

    def test_falls_back_to_environment(self):
        assert osb.resolve_domain(None, {"OPEN_SANDBOX_DOMAIN": "env:2"}) == "env:2"

    def test_defaults_to_localhost_8080(self):
        assert osb.resolve_domain(None, {}) == "localhost:8080"


class TestLoopback:
    @pytest.mark.parametrize("host", ["localhost", "LOCALHOST", "127.0.0.1", "127.1.2.3", "::1", "[::1]"])
    def test_loopback(self, host):
        assert osb.is_loopback_host(host)

    @pytest.mark.parametrize("host", ["127.evil.example", "0.0.0.0", "192.168.0.2", "example.com", ""])
    def test_not_loopback(self, host):
        assert not osb.is_loopback_host(host)


class TestHealthUrl:
    def test_adds_http_scheme(self):
        assert osb.health_url("localhost:8080") == "http://localhost:8080/health"

    def test_keeps_explicit_scheme_and_strips_api_suffix(self):
        assert osb.health_url("https://sandbox.example.com/v1/") == "https://sandbox.example.com/health"


class TestCheckHealth:
    def test_healthy(self, health_server):
        result = osb.check_health(f"http://127.0.0.1:{health_server.server_port}/health")
        assert result.healthy is True

    def test_unhealthy_status(self, health_server):
        health_server.body = json.dumps({"status": "starting"})
        result = osb.check_health(f"http://127.0.0.1:{health_server.server_port}/health")
        assert result.healthy is False
        assert "starting" in result.detail

    def test_http_error(self, health_server):
        health_server.status_code = 503
        result = osb.check_health(f"http://127.0.0.1:{health_server.server_port}/health")
        assert result.healthy is False
        assert "503" in result.detail

    def test_not_json(self, health_server):
        health_server.body = "<html>proxy</html>"
        result = osb.check_health(f"http://127.0.0.1:{health_server.server_port}/health")
        assert result.healthy is False
        assert "unexpected response" in result.detail

    def test_retries_a_reset_connection(self):
        """First connection is reset (RST), second one answers healthy."""
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        body = json.dumps({"status": "healthy"}).encode()

        def serve() -> None:
            first, _ = listener.accept()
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
        assert result.healthy is True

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
        assert result.healthy is False

    def test_invalid_address_is_reported_not_raised(self):
        result = osb.check_health("http://localhost:abc/health", timeout=1)
        assert result.healthy is False

    def test_nothing_listening(self):
        result = osb.check_health(f"http://127.0.0.1:{free_port()}/health", timeout=1)
        assert result.healthy is False
        assert "cannot reach" in result.detail


class TestPaths:
    def test_config_path_precedence(self, tmp_path):
        explicit = tmp_path / "a.toml"
        assert osb.resolve_config_path(str(explicit), {"SANDBOX_CONFIG_PATH": "b.toml"}) == explicit
        assert osb.resolve_config_path(None, {"SANDBOX_CONFIG_PATH": str(tmp_path / "b.toml")}) == tmp_path / "b.toml"
        assert osb.resolve_config_path(None, {}) == Path.home() / ".sandbox.toml"

    def test_state_dir_from_environment(self, state_dir):
        assert osb.state_dir() == state_dir


class TestServerCommand:
    def test_prefers_installed_binary(self):
        found = {"opensandbox-server": "/bin/opensandbox-server", "uvx": "/bin/uvx"}
        assert osb.server_command(found.get) == ["/bin/opensandbox-server"]

    def test_falls_back_to_uvx(self):
        assert osb.server_command({"uvx": "/bin/uvx"}.get) == ["/bin/uvx", "opensandbox-server"]

    def test_none_without_uv(self):
        assert osb.server_command({}.get) is None


class TestPidFile:
    def test_round_trip(self, state_dir):
        record = osb.PidRecord(pid=123, config="c.toml", url="http://x/health")
        osb.write_pid_record(record)
        assert osb.read_pid_record() == record
        osb.remove_pid_record()
        assert osb.read_pid_record() is None

    def test_corrupt_file_reads_as_missing(self, state_dir):
        state_dir.mkdir(parents=True)
        (state_dir / osb.PID_FILE).write_text("not json", encoding="utf-8")
        assert osb.read_pid_record() is None

    @pytest.mark.parametrize("pid", [0, 1, -5, True, 2.5, "123", None])
    def test_unusable_pids_read_as_missing(self, state_dir, pid):
        state_dir.mkdir(parents=True)
        (state_dir / osb.PID_FILE).write_text(json.dumps({"pid": pid, "config": "c", "url": "u"}), encoding="utf-8")
        assert osb.read_pid_record() is None


class TestProcesses:
    def test_start_detached_then_kill_tree(self, tmp_path):
        log = tmp_path / "out.log"
        pid = osb.start_detached([sys.executable, "-c", "import time; print('up', flush=True); time.sleep(60)"], log)
        try:
            assert osb.is_process_alive(pid)
        finally:
            assert osb.kill_process_tree(pid, timeout=10) is True
        assert not osb.is_process_alive(pid)

    def test_kill_tree_also_stops_grandchildren(self, tmp_path):
        """Like uvx, the parent starts the real server as a child process."""
        child_pid_file = tmp_path / "child.pid"
        parent_code = (
            "import subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open({str(child_pid_file)!r}, 'w').write(str(child.pid))\n"
            "time.sleep(60)\n"
        )
        parent = osb.start_detached([sys.executable, "-c", parent_code], tmp_path / "log.txt")
        deadline = time.monotonic() + 20
        while not child_pid_file.exists() or not child_pid_file.read_text():
            assert time.monotonic() < deadline, "child never started"
            time.sleep(0.1)
        child = int(child_pid_file.read_text())

        assert osb.kill_process_tree(parent, timeout=10) is True
        deadline = time.monotonic() + 10
        while osb.is_process_alive(child) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not osb.is_process_alive(child)

    def test_refuses_to_kill_special_pids(self):
        for pid in (0, 1):
            with pytest.raises(ValueError):
                osb.kill_process_tree(pid)
            assert osb.is_process_alive(pid) is False

    def test_same_process_check(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            marker = osb.process_start_marker(proc.pid)
            assert marker is not None
            assert osb.is_same_process(osb.PidRecord(proc.pid, "c", "u", started=marker))
            assert not osb.is_same_process(osb.PidRecord(proc.pid, "c", "u", started="other"))
        finally:
            proc.kill()
            proc.wait()
        assert not osb.is_same_process(osb.PidRecord(proc.pid, "c", "u", started=marker))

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

    def test_tail(self, tmp_path):
        log = tmp_path / "log.txt"
        log.write_text("\n".join(str(i) for i in range(50)), encoding="utf-8")
        assert osb.tail(log, 3) == "47\n48\n49"
        assert osb.tail(tmp_path / "missing.txt") == ""
