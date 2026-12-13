from __future__ import annotations

import pytest

import check_server
from support import free_port


def domain_of(server) -> str:
    return f"127.0.0.1:{server.server_port}"


class TestReady:
    def test_open_server(self, sandbox_server, clean_env, capsys):
        assert check_server.main(["--domain", domain_of(sandbox_server)]) == check_server.EXIT_READY
        out = capsys.readouterr().out
        assert out.startswith("ready:")
        assert "no OPEN_SANDBOX_API_KEY" in out

    def test_server_with_key(self, sandbox_server, clean_env, capsys):
        sandbox_server.api_key = "secret-key"
        clean_env.setenv("OPEN_SANDBOX_API_KEY", "secret-key")
        assert check_server.main(["--domain", domain_of(sandbox_server)]) == check_server.EXIT_READY
        out = capsys.readouterr().out
        assert "OPEN_SANDBOX_API_KEY set" in out
        assert "secret-key" not in out

    def test_reads_the_domain_from_the_environment(self, sandbox_server, clean_env, capsys):
        clean_env.setenv("OPEN_SANDBOX_DOMAIN", f"http://{domain_of(sandbox_server)}/v1")
        assert check_server.main([]) == check_server.EXIT_READY


class TestKeyRefused:
    def test_missing_key(self, sandbox_server, clean_env, capsys):
        sandbox_server.api_key = "secret-key"
        assert check_server.main(["--domain", domain_of(sandbox_server)]) == check_server.EXIT_KEY_REFUSED
        out = capsys.readouterr().out
        assert "OPEN_SANDBOX_API_KEY is not set" in out
        assert "Never ask for the key in chat" in out

    def test_unusable_key_is_not_printed(self, sandbox_server, clean_env, capsys):
        clean_env.setenv("OPEN_SANDBOX_API_KEY", "sk-SECRET\nrest")
        assert check_server.main(["--domain", domain_of(sandbox_server)]) == check_server.EXIT_UNREACHABLE
        assert "SECRET" not in capsys.readouterr().out

    def test_trailing_newline_in_key_is_ignored(self, sandbox_server, clean_env, capsys):
        sandbox_server.api_key = "secret-key"
        clean_env.setenv("OPEN_SANDBOX_API_KEY", "secret-key\r\n")
        assert check_server.main(["--domain", domain_of(sandbox_server)]) == check_server.EXIT_READY

    def test_wrong_key_is_not_printed(self, sandbox_server, clean_env, capsys):
        sandbox_server.api_key = "secret-key"
        clean_env.setenv("OPEN_SANDBOX_API_KEY", "wrong-key")
        assert check_server.main(["--domain", domain_of(sandbox_server)]) == check_server.EXIT_KEY_REFUSED
        out = capsys.readouterr().out
        assert "is set but the server refused it" in out
        assert "wrong-key" not in out


class TestUnreachable:
    def test_nothing_listening(self, clean_env, capsys):
        domain = f"127.0.0.1:{free_port()}"
        assert check_server.main(["--domain", domain, "--timeout", "1"]) == check_server.EXIT_UNREACHABLE
        out = capsys.readouterr().out
        assert out.startswith("not reachable:")
        assert f"Address used: {domain} (from --domain)" in out
        assert "do not try to start it" in out

    def test_default_address_is_named(self, clean_env, monkeypatch, capsys):
        monkeypatch.setattr(check_server.osb, "DEFAULT_DOMAIN", f"127.0.0.1:{free_port()}")
        assert check_server.main(["--timeout", "1"]) == check_server.EXIT_UNREACHABLE
        assert "(from the default)" in capsys.readouterr().out

    def test_environment_address_is_named(self, clean_env, capsys):
        clean_env.setenv("OPEN_SANDBOX_DOMAIN", f"127.0.0.1:{free_port()}")
        assert check_server.main(["--timeout", "1"]) == check_server.EXIT_UNREACHABLE
        assert "(from $OPEN_SANDBOX_DOMAIN)" in capsys.readouterr().out

    @pytest.mark.parametrize("status", [401, 403])
    def test_health_refused_is_an_access_problem_not_a_down_server(self, sandbox_server, clean_env, capsys, status):
        sandbox_server.status_code = status
        assert check_server.main(["--domain", domain_of(sandbox_server)]) == check_server.EXIT_UNREACHABLE
        out = capsys.readouterr().out
        assert out.startswith("access refused:")
        assert "start it" not in out

    def test_unhealthy(self, sandbox_server, clean_env, capsys):
        sandbox_server.body = '{"status": "degraded"}'
        assert check_server.main(["--domain", domain_of(sandbox_server)]) == check_server.EXIT_UNREACHABLE
        assert "degraded" in capsys.readouterr().out

    def test_api_failure_after_healthy(self, sandbox_server, clean_env, capsys):
        sandbox_server.api_status = 500
        assert check_server.main(["--domain", domain_of(sandbox_server)]) == check_server.EXIT_UNREACHABLE
        assert "/health is fine but the API failed" in capsys.readouterr().out

    def test_invalid_domain_is_reported_not_raised(self, clean_env, capsys):
        assert check_server.main(["--domain", "localhost:abc", "--timeout", "1"]) == check_server.EXIT_UNREACHABLE
        assert "not reachable" in capsys.readouterr().out


class TestClearTextWarning:
    def test_warns_for_a_key_over_plain_http_to_another_machine(self, clean_env, monkeypatch, capsys):
        ok = check_server.osb.Check(True, "fine")
        monkeypatch.setattr(check_server.osb, "check_health", lambda url, timeout: ok)
        monkeypatch.setattr(check_server.osb, "check_api", lambda url, key, timeout: ok)
        clean_env.setenv("OPEN_SANDBOX_API_KEY", "secret-key")
        assert check_server.main(["--domain", "sandbox.example.com:8080"]) == check_server.EXIT_READY
        assert "warning:" in capsys.readouterr().out

    def test_no_warning_for_loopback(self, sandbox_server, clean_env, capsys):
        sandbox_server.api_key = "secret-key"
        clean_env.setenv("OPEN_SANDBOX_API_KEY", "secret-key")
        check_server.main(["--domain", domain_of(sandbox_server)])
        assert "warning:" not in capsys.readouterr().out
