from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import _opensandbox as osb
import check_server
import start_server
import stop_server
from support import free_port

FAKE_SERVER = Path(__file__).resolve().parent / "fake_server.py"
SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


def write_config(path: Path, port: int, *, host: str = "127.0.0.1", api_key: str | None = None) -> Path:
    key_line = f'api_key = "{api_key}"\n' if api_key else ""
    path.write_text(f'[server]\nhost = "{host}"\nport = {port}\n{key_line}', encoding="utf-8")
    return path


def server_log() -> str:
    """The started server's log, for assertion messages."""
    log = osb.state_dir() / osb.LOG_FILE
    return log.read_text(encoding="utf-8", errors="replace") if log.exists() else "(no server log)"


def finished_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


class TestReadServerSettings:
    def test_reads_all_fields(self):
        text = ('[server]\nhost = "0.0.0.0"\nport = 9000\napi_key = "k"\n'
                '[runtime]\nexecd_image = "opensandbox/execd:v1"\n[docker]\npublish_host = "127.0.0.1"\n')
        assert start_server.read_server_settings(text) == start_server.ServerSettings(
            "0.0.0.0", 9000, "k", "opensandbox/execd:v1", "127.0.0.1")

    def test_defaults(self):
        assert start_server.read_server_settings("") == start_server.ServerSettings("127.0.0.1", 8080, None)

    @pytest.mark.parametrize("text, message", [
        ("[server", "invalid TOML"),
        ("server = 1", "[server] must be a table"),
        ('[server]\nport = "x"', "port must be a number"),
        ("[server]\nport = 0", "port must be a number"),
        ("[server]\nport = true", "port must be a number"),
        ("[server]\nhost = 5", "host must be a string"),
        ("runtime = []", "[runtime] must be a table"),
    ])
    def test_rejects_bad_values_with_a_message(self, text, message):
        with pytest.raises(start_server.ConfigError, match=message.replace("[", r"\[").replace("]", r"\]")):
            start_server.read_server_settings(text)

    def test_load_settings_accepts_a_bom(self, tmp_path):
        path = tmp_path / "bom.toml"
        path.write_bytes(b"\xef\xbb\xbf[server]\nport = 9001\n")
        assert start_server.load_settings(path).port == 9001

    def test_load_settings_reports_unreadable_path(self, tmp_path):
        with pytest.raises(start_server.ConfigError, match="cannot read"):
            start_server.load_settings(tmp_path)  # a directory

    def test_health_domain(self):
        assert start_server.ServerSettings("0.0.0.0", 9000, None).health_domain == "127.0.0.1:9000"
        assert start_server.ServerSettings("localhost", 9000, None).health_domain == "localhost:9000"
        assert start_server.ServerSettings("::1", 9000, None).health_domain == "[::1]:9000"


class TestHardening:
    def test_uncomments_publish_host(self):
        text = '[docker]\n# publish_host = "127.0.0.1"\nnetwork_mode = "bridge"\n'
        hardened, changed = start_server.harden_new_config(text)
        assert changed is True
        assert 'publish_host = "127.0.0.1"\nnetwork_mode' in hardened
        assert "# publish_host" not in hardened

    def test_reports_when_line_is_absent(self):
        assert start_server.harden_new_config("[docker]\n") == ("[docker]\n", False)

    def test_exposed_ports_note(self, tmp_path):
        open_settings = start_server.ServerSettings("127.0.0.1", 1, None, publish_host=None)
        closed_settings = start_server.ServerSettings("127.0.0.1", 1, None, publish_host="127.0.0.1")
        assert "publish_host" in start_server.exposed_ports_note(open_settings, tmp_path / "c.toml")
        assert start_server.exposed_ports_note(closed_settings, tmp_path / "c.toml") is None


def stub_docker(monkeypatch, codes: dict[str, int | None]) -> list[list[str]]:
    """Make run_docker answer by first argument ("info", "image", "pull"); record the calls."""
    calls: list[list[str]] = []

    def fake(args, timeout):
        calls.append(args)
        return osb.CommandResult(codes.get(args[0], 0), "docker output")

    monkeypatch.setattr(start_server, "run_docker", fake)
    return calls


class TestDocker:
    def test_check_docker_ok(self, monkeypatch):
        stub_docker(monkeypatch, {"info": 0})
        assert start_server.check_docker() is None

    def test_check_docker_not_running(self, monkeypatch):
        stub_docker(monkeypatch, {"info": 1})
        assert "not running" in start_server.check_docker()

    def test_check_docker_missing_or_hung(self, monkeypatch):
        stub_docker(monkeypatch, {"info": None})
        assert "not installed or did not answer" in start_server.check_docker()

    def test_ensure_image_skips_pull_when_present(self, monkeypatch):
        calls = stub_docker(monkeypatch, {"image": 0})
        assert start_server.ensure_image("img:1") is None
        assert calls == [["image", "inspect", "img:1"]]

    def test_ensure_image_pulls_when_missing(self, monkeypatch):
        calls = stub_docker(monkeypatch, {"image": 1, "pull": 0})
        assert start_server.ensure_image("img:1") is None
        assert calls[-1] == ["pull", "img:1"]

    def test_ensure_image_reports_failed_or_timed_out_pull(self, monkeypatch):
        stub_docker(monkeypatch, {"image": 1, "pull": None})
        assert "docker pull img:1" in start_server.ensure_image("img:1")


class TestApiKeyProblem:
    def test_no_problem_with_key(self):
        assert start_server.api_key_problem(start_server.ServerSettings("0.0.0.0", 1, "k"), allow_no_api_key=False) is None

    def test_needs_consent_on_loopback(self):
        message = start_server.api_key_problem(start_server.ServerSettings("127.0.0.1", 1, None), allow_no_api_key=False)
        assert "--allow-no-api-key" in message

    def test_consent_given_on_loopback(self):
        assert start_server.api_key_problem(start_server.ServerSettings("localhost", 1, None), allow_no_api_key=True) is None

    @pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "127.evil.example"])
    def test_refuses_keyless_server_off_loopback_even_with_consent(self, host):
        message = start_server.api_key_problem(start_server.ServerSettings(host, 1, None), allow_no_api_key=True)
        assert "api_key" in message and "--allow-no-api-key" not in message


class TestWaitUntilHealthy:
    def test_healthy_port_with_dead_process_is_not_success(self, health_server):
        url = f"http://127.0.0.1:{health_server.server_port}/health"
        assert start_server.wait_until_healthy(finished_pid(), url, wait_seconds=5) == "exited"

    def test_timeout_while_alive(self):
        proc = subprocess.Popen(SLEEPER)
        try:
            assert start_server.wait_until_healthy(proc.pid, f"http://127.0.0.1:{free_port()}/health", 1) == "timeout"
        finally:
            proc.kill()
            proc.wait()


@pytest.fixture
def fake_runtime(monkeypatch):
    """Replace Docker and opensandbox-server with the fake server script."""
    monkeypatch.setattr(start_server, "check_docker", lambda: None)
    stub_docker(monkeypatch, {})
    monkeypatch.setattr(osb, "server_command", lambda which=None: [sys.executable, str(FAKE_SERVER)])


class TestStartServerMain:
    def test_already_running(self, health_server, tmp_path, state_dir, fake_runtime, capsys):
        config = write_config(tmp_path / "s.toml", health_server.server_port)
        assert start_server.main(["--config", str(config)]) == start_server.EXIT_OK
        out = capsys.readouterr().out
        assert "already running" in out
        assert "publish_host" in out  # the test config does not set it
        assert osb.read_pid_record() is None

    def test_already_running_without_a_config_does_not_create_one(
            self, health_server, tmp_path, state_dir, fake_runtime, monkeypatch, capsys):
        monkeypatch.setattr(start_server, "DEFAULT_PORT", health_server.server_port)
        config = tmp_path / "missing.toml"
        assert start_server.main(["--config", str(config)]) == start_server.EXIT_OK
        assert "already running" in capsys.readouterr().out
        assert not config.exists()

    def test_broken_config_is_a_clear_failure(self, tmp_path, state_dir, fake_runtime, capsys):
        config = tmp_path / "s.toml"
        config.write_text("[server\n", encoding="utf-8")
        assert start_server.main(["--config", str(config)]) == start_server.EXIT_FAILED
        assert f"config {config}: invalid TOML" in capsys.readouterr().out

    def test_missing_docker(self, tmp_path, state_dir, monkeypatch, capsys):
        monkeypatch.setattr(start_server, "check_docker", lambda: "Docker is not running")
        config = write_config(tmp_path / "s.toml", free_port())
        assert start_server.main(["--config", str(config)]) == start_server.EXIT_MISSING_PREREQ
        assert "Docker is not running" in capsys.readouterr().out

    def test_missing_uv(self, tmp_path, state_dir, monkeypatch, capsys):
        monkeypatch.setattr(start_server, "check_docker", lambda: None)
        monkeypatch.setattr(osb, "server_command", lambda which=None: None)
        config = write_config(tmp_path / "s.toml", free_port())
        assert start_server.main(["--config", str(config)]) == start_server.EXIT_MISSING_PREREQ
        assert "uv" in capsys.readouterr().out

    def test_asks_for_consent_without_api_key(self, tmp_path, state_dir, fake_runtime, capsys):
        config = write_config(tmp_path / "s.toml", free_port())
        assert start_server.main(["--config", str(config)]) == start_server.EXIT_NEEDS_CONSENT
        assert "--allow-no-api-key" in capsys.readouterr().out

    def test_starts_then_stops(self, tmp_path, state_dir, fake_runtime, capsys):
        port = free_port()
        config = write_config(tmp_path / "s.toml", port, api_key="secret")

        assert start_server.main(["--config", str(config), "--wait", "30"]) == start_server.EXIT_OK, server_log()
        record = osb.read_pid_record()
        assert record is not None and osb.is_same_process(record)
        assert check_server.main(["--domain", f"127.0.0.1:{port}"]) == check_server.EXIT_HEALTHY

        assert stop_server.main([]) == stop_server.EXIT_OK
        assert not osb.is_process_alive(record.pid)
        assert osb.read_pid_record() is None
        assert check_server.main(["--domain", f"127.0.0.1:{port}", "--timeout", "1"]) == check_server.EXIT_NOT_HEALTHY

    def test_creates_and_hardens_missing_config(self, tmp_path, state_dir, fake_runtime, monkeypatch, capsys):
        port = free_port()
        monkeypatch.setattr(start_server, "DEFAULT_PORT", free_port())  # nothing answers there
        config = tmp_path / "sub" / "new.toml"
        monkeypatch.setenv("FAKE_SERVER_PORT", str(port))

        assert start_server.main(["--config", str(config), "--allow-no-api-key", "--wait", "30"]) == start_server.EXIT_OK, \
            server_log()
        try:
            text = config.read_text(encoding="utf-8")
            assert 'publish_host = "127.0.0.1"' in text and "# publish_host" not in text
        finally:
            stop_server.main([])

    def test_still_starting_then_resumed_by_the_next_run(self, tmp_path, state_dir, fake_runtime, monkeypatch, capsys):
        monkeypatch.setattr(osb, "server_command", lambda which=None: SLEEPER)  # never answers /health
        config = write_config(tmp_path / "s.toml", free_port(), api_key="k")
        try:
            assert start_server.main(["--config", str(config), "--wait", "1"]) == start_server.EXIT_STILL_STARTING
            first = osb.read_pid_record()
            assert first is not None and osb.is_process_alive(first.pid)

            assert start_server.main(["--config", str(config), "--wait", "1"]) == start_server.EXIT_STILL_STARTING
            assert "started earlier is running" in capsys.readouterr().out
            assert osb.read_pid_record() == first  # no second server was launched
        finally:
            assert stop_server.main([]) == stop_server.EXIT_OK

    def test_reports_log_when_server_exits_early(self, tmp_path, state_dir, monkeypatch, capsys):
        monkeypatch.setattr(start_server, "check_docker", lambda: None)
        crash = [sys.executable, "-c", "import sys; print('boom: bad config'); sys.exit(1)"]
        monkeypatch.setattr(osb, "server_command", lambda which=None: crash)
        config = write_config(tmp_path / "s.toml", free_port(), api_key="k")

        assert start_server.main(["--config", str(config), "--wait", "20"]) == start_server.EXIT_FAILED
        assert "boom: bad config" in capsys.readouterr().out
        assert osb.read_pid_record() is None


class TestStopServerMain:
    def test_nothing_to_stop(self, state_dir, capsys):
        assert stop_server.main([]) == stop_server.EXIT_OK
        assert "nothing to stop" in capsys.readouterr().out

    def test_stale_pid_file_is_removed(self, state_dir, capsys):
        osb.write_pid_record(osb.PidRecord(pid=finished_pid(), config="c", url="u"))
        assert stop_server.main([]) == stop_server.EXIT_OK
        assert osb.read_pid_record() is None
        assert "already stopped" in capsys.readouterr().out

    def test_reused_pid_is_left_alone(self, state_dir, capsys):
        other = subprocess.Popen(SLEEPER)
        try:
            osb.write_pid_record(osb.PidRecord(pid=other.pid, config="c", url="u", started="not-this-process"))
            assert stop_server.main([]) == stop_server.EXIT_OK
            assert "another program" in capsys.readouterr().out
            assert other.poll() is None  # still running
            assert osb.read_pid_record() is None
        finally:
            other.kill()
            other.wait()


class TestCheckServerMain:
    def test_healthy(self, health_server, capsys):
        assert check_server.main(["--domain", f"127.0.0.1:{health_server.server_port}"]) == check_server.EXIT_HEALTHY
        assert capsys.readouterr().out.startswith("healthy")

    def test_not_running_suggests_start(self, capsys):
        assert check_server.main(["--domain", f"127.0.0.1:{free_port()}", "--timeout", "1"]) == check_server.EXIT_NOT_HEALTHY
        assert "start_server.py" in capsys.readouterr().out

    def test_remote_server_gets_no_local_start_hint(self, capsys):
        assert check_server.main(["--domain", "sandbox.invalid:8080", "--timeout", "1"]) == check_server.EXIT_NOT_HEALTHY
        assert "start_server.py" not in capsys.readouterr().out

    def test_invalid_domain_is_reported_not_raised(self, capsys):
        assert check_server.main(["--domain", "localhost:abc", "--timeout", "1"]) == check_server.EXIT_NOT_HEALTHY
        assert "not healthy" in capsys.readouterr().out
