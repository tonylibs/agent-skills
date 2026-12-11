"""Tests for scripts/create_build_sandbox.py against a local stand-in for the lifecycle API."""
from __future__ import annotations

import json
import socket

import pytest

import create_build_sandbox as cbs

LOOPBACK_ATTEMPTS = 5


@pytest.fixture(autouse=True)
def fast_polling(monkeypatch):
    monkeypatch.setattr(cbs, "POLL_INTERVAL_SECONDS", 0.01)


def domain_of(server) -> str:
    host, port = server.server_address[:2]
    return f"{host}:{port}"


def payload_for(*argv: str) -> dict:
    return cbs.build_payload(cbs.parse_args(["--image", "node:22", *argv]))


def run_main(server, argv: list[str], capsys) -> tuple[int, str]:
    """Run main; repeat when the loopback connection was reset (seen on Windows runners).
    The script itself never retries a POST, since that could create a second sandbox."""
    for _ in range(LOOPBACK_ATTEMPTS):
        server.requests.clear()
        server.gets = 0
        code = cbs.main(argv)
        out = capsys.readouterr().out
        if "ConnectionResetError" not in out:
            break
    return code, out


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# --- payload --------------------------------------------------------------------------------

def test_default_payload_mounts_one_persistent_volume_at_cache_root():
    payload = payload_for()

    assert payload["volumes"] == [{
        "name": "build-cache",
        "mountPath": "/cache",
        "pvc": {"claimName": "build-cache", "createIfNotExists": True, "deleteOnSandboxTermination": False},
    }]
    assert payload["metadata"] == {"created-by": "agent", "purpose": "build"}
    assert payload["image"] == {"uri": "node:22"}
    assert payload["resourceLimits"] == {"cpu": "2", "memory": "4Gi"}


def test_every_cache_path_is_inside_the_volume():
    env = payload_for()["env"]

    assert env["GRADLE_USER_HOME"] == "/cache/gradle"
    assert env["MAVEN_ARGS"] == "-Dmaven.repo.local=/cache/maven/repository"
    assert env["pnpm_config_store_dir"] == "/cache/pnpm-store"
    assert env["pnpm_config_cache_dir"] == "/cache/pnpm-cache"
    assert env["UV_LINK_MODE"] == "copy"
    for name, value in env.items():
        if name not in {"MAVEN_ARGS", "UV_LINK_MODE"}:
            assert value.startswith("/cache/"), f"{name}={value}"


def test_env_override_replaces_adds_and_removes_variables():
    env = payload_for("--env", "GOCACHE=/tmp/go", "--env", "CI=1", "--env", "YARN_CACHE_FOLDER=")["env"]

    assert env["GOCACHE"] == "/tmp/go"
    assert env["CI"] == "1"
    assert "YARN_CACHE_FOLDER" not in env


def test_cache_mount_adds_subpath_of_same_volume():
    payload = payload_for("--volume", "shared", "--cache-mount", "/usr/local/cargo/registry=cargo/registry")

    assert payload["volumes"][1] == {
        "name": "build-cache-1",
        "mountPath": "/usr/local/cargo/registry",
        "subPath": "cargo/registry",
        "pvc": {"claimName": "shared", "createIfNotExists": True, "deleteOnSandboxTermination": False},
    }


def test_options_set_purpose_resources_and_lifetime():
    payload = payload_for("--purpose", "web-build", "--cpu", "4", "--memory", "8Gi", "--timeout", "600")

    assert payload["metadata"]["purpose"] == "web-build"
    assert payload["resourceLimits"] == {"cpu": "4", "memory": "8Gi"}
    assert payload["timeout"] == 600


@pytest.mark.parametrize("argv", [
    [],  # --image is required
    ["--image", "x", "--env", "NOEQUALS"],
    ["--image", "x", "--env", "BAD-NAME=1"],
    ["--image", "x", "--cache-mount", "relative=sub"],
    ["--image", "x", "--cache-mount", "/abs=../up"],
    ["--image", "x", "--cache-mount", "/abs=/root"],
    ["--image", "x", "--cache-mount", "/abs=a//b"],
    ["--image", "x", "--cache-mount", "/cache=sub"],
    ["--image", "x", "--volume", "Has_Upper"],
    ["--image", "x", "--volume", "-leading"],
    ["--image", "x", "--purpose", "Not Kebab"],
    ["--image", "x", "--timeout", "0"],
])
def test_rejects_bad_arguments(argv):
    with pytest.raises(SystemExit) as exc:
        cbs.parse_args(argv)
    assert exc.value.code == 2


@pytest.mark.parametrize(("domain", "expected"), [
    ("localhost:8080", "http://localhost:8080/v1"),
    ("http://127.0.0.1:8081/", "http://127.0.0.1:8081/v1"),
    ("https://sandbox.example.com/v1", "https://sandbox.example.com/v1"),
])
def test_api_base(domain, expected):
    assert cbs.api_base(domain) == expected


# --- main -----------------------------------------------------------------------------------

def test_dry_run_prints_payload_without_contacting_server(capsys):
    code = cbs.main(["--image", "python:3.12", "--dry-run", "--domain", f"127.0.0.1:{closed_port()}"])

    assert code == cbs.EXIT_RUNNING
    assert json.loads(capsys.readouterr().out)["image"]["uri"] == "python:3.12"


def test_creates_sandbox_and_waits_until_running(lifecycle_server, capsys, monkeypatch):
    monkeypatch.setenv("OPEN_SANDBOX_API_KEY", "test-key")

    code, out = run_main(lifecycle_server, ["--image", "node:22", "--volume", "web-cache",
                                            "--domain", domain_of(lifecycle_server)], capsys)

    assert code == cbs.EXIT_RUNNING
    assert "sandbox_id: sbx-1" in out
    assert "state: Running" in out
    assert "sandbox_connect" in out
    [request] = lifecycle_server.requests
    assert request["api_key"] == "test-key"
    assert request["body"]["volumes"][0]["pvc"]["claimName"] == "web-cache"
    assert lifecycle_server.gets >= 2


def test_domain_comes_from_environment(lifecycle_server, monkeypatch, capsys):
    monkeypatch.setenv("OPEN_SANDBOX_DOMAIN", domain_of(lifecycle_server))

    code, _ = run_main(lifecycle_server, ["--image", "node:22"], capsys)

    assert code == cbs.EXIT_RUNNING
    assert len(lifecycle_server.requests) == 1


def test_http_error_reports_not_created(lifecycle_server, capsys):
    lifecycle_server.create_code = 422
    lifecycle_server.create_body = {"detail": "bad volume"}

    code, out = run_main(lifecycle_server, ["--image", "node:22", "--domain", domain_of(lifecycle_server)], capsys)

    assert code == cbs.EXIT_NOT_CREATED
    assert "not created" in out and "bad volume" in out
    assert lifecycle_server.gets == 0


def test_unreachable_server_reports_unknown_result_with_list_filter(capsys):
    code = cbs.main(["--image", "node:22", "--purpose", "web-build", "--domain", f"127.0.0.1:{closed_port()}"])

    out = capsys.readouterr().out
    assert code == cbs.EXIT_NOT_CREATED
    assert "result unknown" in out
    assert '"purpose": "web-build"' in out


def test_response_without_id_reports_unknown_result(lifecycle_server, capsys):
    lifecycle_server.create_body = {"status": {"state": "Pending"}}

    code, out = run_main(lifecycle_server, ["--image", "node:22", "--domain", domain_of(lifecycle_server)], capsys)

    assert code == cbs.EXIT_NOT_CREATED
    assert "result unknown" in out and "no id" in out


def test_failed_sandbox_stops_waiting_at_once(lifecycle_server, capsys):
    lifecycle_server.states = ["Pending", "Failed"]

    # The default ready timeout is 120 s: returning at all shows it stopped on Failed.
    code, out = run_main(lifecycle_server, ["--image", "node:22", "--domain", domain_of(lifecycle_server)], capsys)

    assert code == cbs.EXIT_NOT_RUNNING
    assert "state: Failed" in out and "sandbox_kill" in out


def test_sandbox_still_pending_at_deadline_is_not_running(lifecycle_server, capsys):
    lifecycle_server.states = ["Pending"]

    code, out = run_main(lifecycle_server, ["--image", "node:22", "--ready-timeout", "1",
                                            "--domain", domain_of(lifecycle_server)], capsys)

    assert code == cbs.EXIT_NOT_RUNNING
    assert "state: Pending" in out
