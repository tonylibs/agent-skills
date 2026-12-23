"""Tests for scripts/upload_workspace.py, with SandboxSync.connect replaced by a stand-in."""
from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from opensandbox.exceptions import SandboxApiException

import upload_workspace as uw


class FakeSandbox:
    def __init__(self, exit_code: int = 0, stderr: str = "") -> None:
        self.written: dict[str, bytes] = {}
        self.scripts: list[str] = []
        self.closed = False
        logs = SimpleNamespace(stdout=[], stderr=[SimpleNamespace(text=stderr)] if stderr else [])
        execution = SimpleNamespace(exit_code=exit_code, error=None, logs=logs)
        self.files = SimpleNamespace(write_file=lambda path, data, **_: self.written.update({path: data}))
        self.commands = SimpleNamespace(run=lambda script, **_: self.scripts.append(script) or execution)

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def worktree(tmp_path, monkeypatch) -> Path:
    monkeypatch.delenv("OPEN_SANDBOX_DOMAIN", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "main.py").write_text("print(1)", encoding="utf-8")
    (root / ".env").write_text("TOKEN=1", encoding="utf-8")
    monkeypatch.chdir(root)
    return root


def connect_to(monkeypatch, sandbox: FakeSandbox | Exception) -> list[str]:
    ids: list[str] = []

    def connect(sandbox_id, **_kwargs):
        ids.append(sandbox_id)
        if isinstance(sandbox, Exception):
            raise sandbox
        return sandbox
    monkeypatch.setattr(uw, "SandboxSync", SimpleNamespace(connect=connect))
    return ids


def test_uploads_the_current_folder(monkeypatch, capsys, worktree):
    sandbox = FakeSandbox()
    ids = connect_to(monkeypatch, sandbox)

    code = uw.main(["--sandbox-id", "sbx-9"])

    out = capsys.readouterr().out
    assert code == 0
    assert ids == ["sbx-9"]
    assert len(sandbox.written) == 2
    assert "did not upload" in sandbox.scripts[0]  # the guard against writing into a mount
    assert "uploaded 1 file" in out and ".env" in out
    assert sandbox.closed


def test_reports_a_refused_upload(monkeypatch, capsys, worktree):
    sandbox = FakeSandbox(exit_code=1, stderr="/workspace has files this script did not upload")
    connect_to(monkeypatch, sandbox)

    assert uw.main(["--sandbox-id", "sbx-9"]) == 1
    assert "did not upload" in capsys.readouterr().out
    assert sandbox.closed


def test_reports_an_unknown_sandbox(monkeypatch, capsys, worktree):
    connect_to(monkeypatch, SandboxApiException("sandbox not found", status_code=404))

    assert uw.main(["--sandbox-id", "nope"]) == 1
    assert "sandbox not found" in capsys.readouterr().out


def test_bad_folder_exits_2_without_connecting(monkeypatch, worktree):
    ids = connect_to(monkeypatch, FakeSandbox())

    assert uw.main(["--sandbox-id", "x", "--workspace", "missing"]) == 2
    assert ids == []
