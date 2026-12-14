"""Tests for scripts/create_build_sandbox.py, with SandboxSync.create replaced by a stand-in."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from opensandbox.exceptions import (
    SandboxApiException,
    SandboxConnectionException,
    SandboxReadyTimeoutException,
)

import create_build_sandbox as cbs


class FakeExecution:
    def __init__(self, exit_code: int | None = 0, stderr: str = "", error: str | None = None) -> None:
        self.exit_code = exit_code
        self.error = None if error is None else type("Err", (), {"name": "Error", "value": error})()
        message = type("Msg", (), {"text": stderr})()
        self.logs = type("Logs", (), {"stdout": [], "stderr": [message] if stderr else []})()


class FakeCommands:
    def __init__(self) -> None:
        self.scripts: list[str] = []
        self.result: FakeExecution | BaseException = FakeExecution()

    def run(self, command: str, **_kwargs):
        self.scripts.append(command)
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


class FakeSandbox:
    def __init__(self, sandbox_id: str) -> None:
        self.id = sandbox_id
        self.closed = False
        self.killed = False
        self.commands = FakeCommands()

    def close(self) -> None:
        self.closed = True

    def kill(self) -> None:
        self.killed = True


class FakeSandboxSync:
    """Records each create call; returns a FakeSandbox or raises `error`."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.error: Exception | None = None
        self.sandbox = FakeSandbox("sbx-1")

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.sandbox


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    monkeypatch.delenv("OPEN_SANDBOX_API_KEY", raising=False)
    monkeypatch.delenv("OPEN_SANDBOX_DOMAIN", raising=False)
    # No config file of the developer's may leak in: empty home, cwd outside any git repo.
    monkeypatch.delenv("OPENSANDBOX_CONFIG", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def registry_config(tmp_path) -> Path:
    path = tmp_path / ".opensandbox" / "sandbox.json"
    path.parent.mkdir()
    path.write_text(json.dumps({
        "mounts": [{"volume": "registry-config", "path": "/mnt/registry"}],
        "links": [{"source": "/mnt/registry/settings.xml", "target": "~/.m2/settings.xml"}],
        "env": {"GOPRIVATE": "git.corp.example.com/*", "CI": "from-config"},
    }), encoding="utf-8")
    return path


@pytest.fixture
def fake_sdk(monkeypatch) -> FakeSandboxSync:
    fake = FakeSandboxSync()
    monkeypatch.setattr(cbs, "SandboxSync", fake)
    return fake


def kwargs_for(*argv: str, config=None) -> dict:
    return cbs.create_kwargs(cbs.parse_args(["--image", "node:22", *argv]), config or cbs.load_config(None))


def volumes_json(kwargs: dict) -> list[dict]:
    return [v.model_dump(by_alias=True, exclude_none=True) for v in kwargs["volumes"]]


# --- request --------------------------------------------------------------------------------

def test_default_request_mounts_one_persistent_volume_at_cache_root():
    kwargs = kwargs_for()

    [volume] = volumes_json(kwargs)
    assert volume["mountPath"] == "/cache"
    assert volume["name"] == "build-cache"
    assert volume["pvc"] == {"claimName": "build-cache", "createIfNotExists": True,
                             "deleteOnSandboxTermination": False}
    assert "subPath" not in volume
    assert kwargs["image"] == "node:22"
    assert kwargs["entrypoint"] == ["tail", "-f", "/dev/null"]
    assert kwargs["metadata"] == {"created-by": "agent", "purpose": "build"}
    assert kwargs["resource"] == {"cpu": "2", "memory": "4Gi"}
    assert kwargs["timeout"] == timedelta(seconds=1800)
    assert kwargs["ready_timeout"] == timedelta(seconds=120)


def test_every_cache_path_is_inside_the_volume():
    env = kwargs_for()["env"]

    assert env["GRADLE_USER_HOME"] == "/cache/gradle"
    assert env["MAVEN_ARGS"] == "-Dmaven.repo.local=/cache/maven/repository"
    assert env["pnpm_config_store_dir"] == "/cache/pnpm-store"
    assert env["pnpm_config_cache_dir"] == "/cache/pnpm-cache"
    assert env["UV_LINK_MODE"] == "copy"
    for name, value in env.items():
        if name not in {"MAVEN_ARGS", "UV_LINK_MODE"}:
            assert value.startswith("/cache/"), f"{name}={value}"


def test_env_override_replaces_adds_and_removes_variables():
    env = kwargs_for("--env", "GOCACHE=/tmp/go", "--env", "CI=1", "--env", "YARN_CACHE_FOLDER=")["env"]

    assert env["GOCACHE"] == "/tmp/go"
    assert env["CI"] == "1"
    assert "YARN_CACHE_FOLDER" not in env


def test_cache_mount_adds_subpath_of_same_volume():
    kwargs = kwargs_for("--volume", "shared", "--cache-mount", "/usr/local/cargo/registry=cargo/registry")

    assert volumes_json(kwargs)[1] == {
        "name": "build-cache-1",
        "mountPath": "/usr/local/cargo/registry",
        "subPath": "cargo/registry",
        "readOnly": False,
        "pvc": {"claimName": "shared", "createIfNotExists": True, "deleteOnSandboxTermination": False},
    }


def test_options_set_purpose_resources_and_lifetime():
    kwargs = kwargs_for("--purpose", "web-build", "--cpu", "4", "--memory", "8Gi",
                        "--timeout", "600", "--ready-timeout", "30")

    assert kwargs["metadata"]["purpose"] == "web-build"
    assert kwargs["resource"] == {"cpu": "4", "memory": "8Gi"}
    assert kwargs["timeout"] == timedelta(seconds=600)
    assert kwargs["ready_timeout"] == timedelta(seconds=30)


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


# --- config file ----------------------------------------------------------------------------

def test_config_adds_read_only_mounts_that_are_never_created(registry_config):
    kwargs = kwargs_for(config=cbs.load_config(registry_config))

    cache, registry = volumes_json(kwargs)
    assert cache["mountPath"] == "/cache"
    assert registry == {
        "name": "config-1", "mountPath": "/mnt/registry", "readOnly": True,
        "pvc": {"claimName": "registry-config", "createIfNotExists": False,
                "deleteOnSandboxTermination": False},
    }


def test_env_precedence_is_cache_then_config_then_command_line(registry_config):
    config = cbs.load_config(registry_config)

    env = kwargs_for("--env", "CI=from-cli", config=config)["env"]

    assert env["GOPRIVATE"] == "git.corp.example.com/*"
    assert env["CI"] == "from-cli"
    assert env["GRADLE_USER_HOME"] == "/cache/gradle"


def test_dry_run_shows_config_file_and_links(fake_sdk, capsys, registry_config):
    code = cbs.main(["--image", "maven:3.9", "--dry-run"])

    request = json.loads(capsys.readouterr().out)
    assert code == cbs.EXIT_READY
    assert Path(request["config"]) == registry_config
    assert request["links"] == [{"source": "/mnt/registry/settings.xml", "target": "~/.m2/settings.xml"}]
    assert request["volumes"][1]["pvc"]["claimName"] == "registry-config"


def test_dry_run_without_config_says_so(fake_sdk, capsys):
    cbs.main(["--image", "maven:3.9", "--dry-run"])

    request = json.loads(capsys.readouterr().out)
    assert request["config"] is None
    assert request["links"] == []


def test_explicit_config_option(fake_sdk, capsys, tmp_path):
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"env": {"A": "1"}}), encoding="utf-8")

    cbs.main(["--image", "x", "--config", str(other), "--dry-run"])

    assert json.loads(capsys.readouterr().out)["env"]["A"] == "1"


def test_bad_config_exits_2_without_creating(fake_sdk, capsys, registry_config):
    registry_config.write_text(json.dumps({"mounts": [{"volume": "v", "path": "/cache"}]}), encoding="utf-8")

    code = cbs.main(["--image", "x"])

    out = capsys.readouterr().out
    assert code == cbs.EXIT_BAD_CONFIG == 2
    assert "config error" in out and str(registry_config) in out
    assert fake_sdk.calls == []


def test_config_volume_may_not_be_the_cache_volume(fake_sdk, capsys, registry_config):
    code = cbs.main(["--image", "x", "--volume", "registry-config"])

    assert code == cbs.EXIT_BAD_CONFIG
    assert "registry-config" in capsys.readouterr().out
    assert fake_sdk.calls == []


def test_links_files_after_create_and_reports_config(fake_sdk, capsys, registry_config):
    code = cbs.main(["--image", "maven:3.9"])

    out = capsys.readouterr().out
    assert code == cbs.EXIT_READY
    [script] = fake_sdk.sandbox.commands.scripts
    assert "'/mnt/registry/settings.xml'" in script
    assert f"config: {registry_config}" in out
    assert "linked ~/.m2/settings.xml -> /mnt/registry/settings.xml" in out
    assert "sandbox_id: sbx-1" in out
    assert not fake_sdk.sandbox.killed


def test_no_links_runs_no_command(fake_sdk, capsys):
    cbs.main(["--image", "node:22"])

    assert fake_sdk.sandbox.commands.scripts == []
    assert "config: none" in capsys.readouterr().out


@pytest.mark.parametrize("result", [
    FakeExecution(exit_code=1, stderr="missing source: /mnt/registry/settings.xml"),
    FakeExecution(exit_code=None, error="missing source: /mnt/registry/settings.xml"),
    SandboxConnectionException("missing source: /mnt/registry/settings.xml"),
])
def test_link_failure_kills_the_sandbox(fake_sdk, capsys, registry_config, result):
    fake_sdk.sandbox.commands.result = result

    code = cbs.main(["--image", "maven:3.9"])

    out = capsys.readouterr().out
    assert code == cbs.EXIT_FAILED
    assert "missing source: /mnt/registry/settings.xml" in out
    assert fake_sdk.sandbox.killed
    assert fake_sdk.sandbox.closed
    assert "sandbox_id" not in out


def test_interrupt_while_linking_kills_the_sandbox(fake_sdk, registry_config):
    fake_sdk.sandbox.commands.result = KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        cbs.main(["--image", "maven:3.9"])

    assert fake_sdk.sandbox.killed
    assert fake_sdk.sandbox.closed


# --- connection -----------------------------------------------------------------------------

def test_domain_option_sets_the_server():
    config = cbs.connection_config(cbs.parse_args(["--image", "x", "--domain", "127.0.0.1:8081"]))

    assert config.get_base_url() == "http://127.0.0.1:8081/v1"
    assert config.request_timeout == timedelta(seconds=120)


def test_server_and_key_come_from_environment(monkeypatch):
    monkeypatch.setenv("OPEN_SANDBOX_DOMAIN", "sandbox.internal:9000")
    monkeypatch.setenv("OPEN_SANDBOX_API_KEY", "test-key")

    config = cbs.connection_config(cbs.parse_args(["--image", "x"]))

    assert config.get_base_url() == "http://sandbox.internal:9000/v1"
    assert config.get_api_key() == "test-key"


# --- main -----------------------------------------------------------------------------------

def test_dry_run_prints_request_without_creating(fake_sdk, capsys):
    code = cbs.main(["--image", "python:3.12", "--dry-run"])

    request = json.loads(capsys.readouterr().out)
    assert code == cbs.EXIT_READY
    assert fake_sdk.calls == []
    assert request["image"] == "python:3.12"
    assert request["timeout"] == 1800
    assert request["volumes"][0]["pvc"]["claimName"] == "build-cache"


def test_creates_sandbox_and_prints_id(fake_sdk, capsys):
    code = cbs.main(["--image", "node:22", "--volume", "web-cache", "--domain", "127.0.0.1:8081"])

    out = capsys.readouterr().out
    assert code == cbs.EXIT_READY
    assert "sandbox_id: sbx-1" in out
    assert "volume web-cache at /cache" in out
    assert "sandbox_connect" in out
    [call] = fake_sdk.calls
    assert call["volumes"][0].pvc.claim_name == "web-cache"
    assert call["connection_config"].get_base_url() == "http://127.0.0.1:8081/v1"
    assert fake_sdk.sandbox.closed


@pytest.mark.parametrize("error", [
    SandboxApiException("bad volume", status_code=422),
    SandboxReadyTimeoutException("not ready in 120s"),
    SandboxConnectionException("connection refused"),
])
def test_failure_reports_error_and_list_filter(fake_sdk, capsys, error):
    fake_sdk.error = error

    code = cbs.main(["--image", "node:22", "--purpose", "web-build"])

    out = capsys.readouterr().out
    assert code == cbs.EXIT_FAILED
    assert f"not ready: {type(error).__name__}" in out
    assert str(error) in out
    assert '"purpose": "web-build"' in out
    assert len(fake_sdk.calls) == 1  # the script never retries a create


def test_api_error_shows_http_status(fake_sdk, capsys):
    fake_sdk.error = SandboxApiException("bad volume", status_code=422)

    cbs.main(["--image", "node:22"])

    assert "(HTTP 422)" in capsys.readouterr().out
