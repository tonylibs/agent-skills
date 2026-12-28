"""Tests for create_build_sandbox.py --workspace: mount first, else upload."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from opensandbox.exceptions import SandboxApiException, SandboxConnectionException, SandboxError

import create_build_sandbox as cbs


def execution(stdout: str = "", stderr: str = "", exit_code: int = 0) -> SimpleNamespace:
    logs = SimpleNamespace(stdout=[SimpleNamespace(text=stdout)] if stdout else [],
                           stderr=[SimpleNamespace(text=stderr)] if stderr else [])
    return SimpleNamespace(exit_code=exit_code, error=None, logs=logs)


class FakeSandbox:
    def __init__(self, sandbox_id: str, result: SimpleNamespace | Exception) -> None:
        self.id = sandbox_id
        self.result = result
        self.scripts: list[str] = []
        self.written: dict[str, bytes] = {}
        self.closed = self.killed = False
        self.commands = SimpleNamespace(run=self._run)
        self.files = SimpleNamespace(write_file=lambda path, data, **_: self.written.update({path: data}))

    def _run(self, script: str, **_kwargs):
        self.scripts.append(script)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def close(self) -> None:
        self.closed = True

    def kill(self) -> None:
        self.killed = True


class FakeServer:
    """Creates sandboxes the way a server does: refuses host mounts, or shows some folder."""

    def __init__(self) -> None:
        self.refusal: str | None = None
        self.mounted_result: SimpleNamespace | Exception = execution(stdout="mounted")
        self.upload_result = execution()
        self.sandboxes: list[FakeSandbox] = []
        self.host_paths: list[str | None] = []
        self.markers: list[str] = []

    def create(self, **kwargs) -> FakeSandbox:
        host = next((v.host.path for v in kwargs["volumes"] if v.host), None)
        self.host_paths.append(host)
        if host and self.refusal:
            raise SandboxApiException("API error: HTTP 400", status_code=400,
                                      error=SandboxError(self.refusal, "not under any allowed prefix"))
        if host:
            self.markers = [p.name for p in Path(host).glob(".opensandbox-*")]
        sandbox = FakeSandbox(f"sbx-{len(self.sandboxes) + 1}",
                              self.mounted_result if host else self.upload_result)
        self.sandboxes.append(sandbox)
        return sandbox


@pytest.fixture
def server(monkeypatch, tmp_path) -> FakeServer:
    for name in ("OPEN_SANDBOX_API_KEY", "OPEN_SANDBOX_DOMAIN", "OPENSANDBOX_CONFIG", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    fake = FakeServer()
    monkeypatch.setattr(cbs, "SandboxSync", fake)
    return fake


@pytest.fixture
def worktree(tmp_path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "main.py").write_text("print(1)", encoding="utf-8")
    return root.resolve()


def run(worktree: Path, *argv: str) -> int:
    return cbs.main(["--image", "x", "--workspace", str(worktree), *argv])


# --- mount ----------------------------------------------------------------------------------

def test_mounts_the_workspace_when_the_server_allows_it(server, capsys, worktree):
    code = run(worktree)

    out = capsys.readouterr().out
    assert code == cbs.EXIT_READY
    assert server.host_paths == [str(worktree)]
    [sandbox], [marker] = server.sandboxes, server.markers
    assert marker in sandbox.scripts[0]
    assert sandbox.written == {}
    assert "workspace: mounted" in out and "sandbox_id: sbx-1" in out
    assert sorted(p.name for p in worktree.iterdir()) == [".git", "main.py"]  # marker removed


def test_the_mount_is_writable(server, worktree):
    kwargs = cbs.create_kwargs(cbs.parse_args(["--image", "x"]), cbs.load_config(None), mount=worktree)

    assert kwargs["volumes"][-1].model_dump(by_alias=True, exclude_none=True) == {
        "name": "workspace", "mountPath": "/workspace", "readOnly": False, "host": {"path": str(worktree)}}


def test_unreachable_sandbox_during_the_mount_check_is_killed(server, capsys, worktree):
    server.mounted_result = SandboxConnectionException("connection refused")

    code = run(worktree)

    [sandbox] = server.sandboxes
    assert code == cbs.EXIT_FAILED
    assert "connection refused" in capsys.readouterr().out
    assert sandbox.killed and sandbox.closed


def test_links_are_kept_out_of_the_workspace(server, worktree, tmp_path):
    config = tmp_path / "c.json"
    config.write_text(json.dumps({
        "mounts": [{"volume": "v", "path": "/mnt/v"}],
        "links": [{"source": "/mnt/v/.npmrc", "target": "/workspace/.npmrc"}]}), encoding="utf-8")

    run(worktree, "--config", str(config))

    assert "protected='/workspace'" in server.sandboxes[0].scripts[-1]


# --- fallback -------------------------------------------------------------------------------

def test_uploads_when_the_server_refuses_the_mount(server, capsys, worktree):
    server.refusal = "VOLUME::HOST_PATH_NOT_ALLOWED"

    code = run(worktree)

    out = capsys.readouterr().out
    assert code == cbs.EXIT_READY
    assert server.host_paths == [str(worktree), None]
    [sandbox] = server.sandboxes
    assert len(sandbox.written) == 2  # archive and file list
    assert "mount not used: " in out and "not under any allowed prefix" in out
    assert "workspace: uploaded 1 file" in out


def test_uploads_to_a_new_sandbox_when_the_mount_shows_another_folder(server, capsys, worktree):
    server.mounted_result = execution(stdout="missing")

    code = run(worktree)

    first, second = server.sandboxes
    assert code == cbs.EXIT_READY
    assert first.killed and first.closed
    assert second.written and not second.killed
    assert "sandbox_id: sbx-2" in capsys.readouterr().out


def test_a_remote_server_gets_an_upload_without_a_mount_attempt(server, worktree):
    assert run(worktree, "--domain", "https://sandbox.example.com") == cbs.EXIT_READY
    assert server.host_paths == [None]


def test_other_create_errors_do_not_fall_back(server, worktree):
    server.refusal = "VOLUME::PVC_NOT_FOUND"

    assert run(worktree) == cbs.EXIT_FAILED
    assert len(server.host_paths) == 1


# --- modes ----------------------------------------------------------------------------------

def test_upload_mode_never_mounts(server, worktree):
    assert run(worktree, "--workspace-mode", "upload") == cbs.EXIT_READY
    assert server.host_paths == [None]
    assert server.sandboxes[0].written


def test_mount_mode_does_not_fall_back(server, capsys, worktree):
    server.refusal = "VOLUME::HOST_PATH_NOT_ALLOWED"

    assert run(worktree, "--workspace-mode", "mount") == cbs.EXIT_FAILED
    assert server.sandboxes == []
    assert "not under any allowed prefix" in capsys.readouterr().out


def test_dry_run_shows_the_workspace_mount(server, capsys, worktree):
    run(worktree, "--dry-run")

    request = json.loads(capsys.readouterr().out)
    assert request["workspace"] == {"path": str(worktree), "mode": "auto", "mount_skipped": None}
    assert request["volumes"][-1]["name"] == "workspace"
    assert server.host_paths == []


# --- failures -------------------------------------------------------------------------------

def test_failed_upload_kills_the_sandbox(server, capsys, worktree):
    server.upload_result = execution(stderr="tar: not found", exit_code=127)

    code = run(worktree, "--workspace-mode", "upload")

    [sandbox] = server.sandboxes
    assert code == cbs.EXIT_FAILED
    assert "tar: not found" in capsys.readouterr().out
    assert sandbox.killed and sandbox.closed


def test_a_folder_without_git_fails_before_an_upload_sandbox_exists(server, capsys, tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()

    assert run(folder, "--workspace-mode", "upload") == cbs.EXIT_FAILED
    assert "workspace error" in capsys.readouterr().out
    assert server.host_paths == []


def test_a_missing_workspace_exits_2(server, tmp_path):
    assert run(tmp_path / "nope") == cbs.EXIT_BAD_CONFIG
    assert server.host_paths == []


def test_nothing_else_may_be_mounted_at_the_workspace(server, worktree, tmp_path):
    config = tmp_path / "c.json"
    config.write_text(json.dumps({"mounts": [{"volume": "v", "path": "/workspace"}]}), encoding="utf-8")

    assert run(worktree, "--config", str(config)) == cbs.EXIT_BAD_CONFIG
    with pytest.raises(SystemExit):
        run(worktree, "--cache-mount", "/workspace=a")
    assert server.host_paths == []
    assert run(worktree, "--cache-mount", "/workspace/node_modules=a") == cbs.EXIT_READY
