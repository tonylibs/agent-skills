"""Tests for scripts/_workspace.py: packing a git worktree, mount rules, and the unpack script."""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest
from opensandbox.exceptions import SandboxApiException, SandboxError

import _workspace as ws
from _sandbox_config import Link, link_script

SH = shutil.which("sh")


def git(repo: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
    subprocess.run(["git", *identity, *args], cwd=repo, check=True, capture_output=True)


def write(root: Path, rel: str, text: str = "x") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return path


@pytest.fixture
def repo(tmp_path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    write(root, ".gitignore", "node_modules/\n")
    write(root, "src/main.py", "old")
    write(root, "gradlew", "#!/bin/sh\n")
    write(root, "gone.txt")
    git(root, "add", ".")
    git(root, "update-index", "--chmod=+x", "gradlew")
    git(root, "commit", "-qm", "init")
    return root


def members(packed: ws.Pack) -> dict[str, tarfile.TarInfo]:
    with tarfile.open(fileobj=io.BytesIO(packed.archive)) as tar:
        return {info.name: info for info in tar.getmembers()}


# --- packing --------------------------------------------------------------------------------

def test_pack_holds_the_working_state_without_ignored_or_deleted_files(repo):
    write(repo, "src/main.py", "edited")
    write(repo, "src/new file é.py")
    write(repo, "node_modules/a/index.js")
    (repo / "gone.txt").unlink()

    packed = ws.pack(repo)

    assert set(packed.files) == {".gitignore", "gradlew", "src/main.py", "src/new file é.py"}
    assert set(members(packed)) == set(packed.files)
    with tarfile.open(fileobj=io.BytesIO(packed.archive)) as tar:
        assert tar.extractfile("src/main.py").read() == b"edited"


def test_pack_takes_the_executable_bit_from_git_and_drops_the_owner(repo):
    infos = members(ws.pack(repo))

    assert infos["gradlew"].mode == 0o755
    assert infos["src/main.py"].mode == 0o644
    assert {(i.uid, i.gid, i.uname, i.gname) for i in infos.values()} == {(0, 0, "", "")}


def test_pack_works_in_a_linked_worktree(repo, tmp_path):
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", str(linked))
    write(linked, "only-here.txt")

    assert "only-here.txt" in ws.pack(linked).files
    assert ".git" not in ws.pack(linked).files


def test_pack_of_a_subfolder_uses_paths_relative_to_it(repo):
    assert ws.pack(repo / "src").files == ("main.py",)


@pytest.mark.parametrize("name", [
    ".env", ".env.local", "certs/server.pem", "ID_RSA", ".netrc", "app.keystore", ".envrc", "prod.env",
    "prod.tfvars", "secrets.yaml", "service-account-ci.json", "kubeconfig", ".aws/credentials", ".pgpass",
    ".npmrc", "gradle.properties",
])
def test_pack_leaves_out_files_that_may_hold_secrets(repo, name):
    write(repo, name)

    packed = ws.pack(repo)

    assert name not in packed.files
    assert packed.sensitive == (name,)
    assert name in ws.pack(repo, include_sensitive=True).files


def test_pack_keeps_tool_settings_that_git_tracks(repo):
    write(repo, ".yarnrc.yml")
    write(repo, ".npmrc")
    git(repo, "add", ".")

    packed = ws.pack(repo)

    assert {".yarnrc.yml", ".npmrc"} <= set(packed.files)
    assert packed.sensitive == ()


@pytest.mark.parametrize("name", [".env.example", ".env.sample", "environment.py", "keys.py"])
def test_pack_keeps_templates_and_lookalikes(repo, name):
    write(repo, name)

    assert name in ws.pack(repo).files


def test_pack_reports_nested_repositories(repo):
    nested = repo / "vendor" / "lib"
    nested.mkdir(parents=True)
    git(nested, "init", "-q")
    write(nested, "a.txt")
    git(nested, "add", ".")
    git(nested, "commit", "-qm", "init")

    packed = ws.pack(repo)

    assert packed.folders == ("vendor/lib",)
    assert not any(name.startswith("vendor") for name in packed.files)


def test_pack_keeps_symlinks_as_links(repo):
    try:
        os.symlink("gradlew", repo / "link")
    except OSError:
        pytest.skip("this machine does not allow symlinks")

    info = members(ws.pack(repo))["link"]

    assert info.issym() and info.linkname == "gradlew"


def test_pack_does_not_follow_a_folder_replaced_by_a_symlink(repo, tmp_path):
    write(tmp_path, "outside/main.py", "not the project's")
    shutil.rmtree(repo / "src")
    try:
        os.symlink(tmp_path / "outside", repo / "src", target_is_directory=True)
    except OSError:
        pytest.skip("this machine does not allow symlinks")

    infos = members(ws.pack(repo))

    assert infos["src"].issym()
    assert "src/main.py" not in infos


def test_pack_without_any_file_fails(repo):
    write(repo, "node_modules/a/index.js")

    with pytest.raises(ws.WorkspaceError, match="no files"):
        ws.pack(repo / "node_modules")


def test_pack_outside_a_git_repository_fails(tmp_path):
    with pytest.raises(ws.WorkspaceError, match="git"):
        ws.pack(tmp_path)


# --- choosing the folder --------------------------------------------------------------------

def test_resolve_workspace_returns_an_absolute_folder(tmp_path, monkeypatch):
    folder = tmp_path / "repo"
    folder.mkdir()
    monkeypatch.chdir(folder)

    assert ws.resolve_workspace(".", home=tmp_path / "home") == folder.resolve()


def test_resolve_workspace_refuses_missing_home_and_root(tmp_path):
    home = tmp_path / "users" / "me"
    home.mkdir(parents=True)
    for bad in (tmp_path / "missing", home, home.parent, Path(home.anchor)):
        with pytest.raises(ws.WorkspaceError):
            ws.resolve_workspace(str(bad), home=home)


# --- mount rules ----------------------------------------------------------------------------

@pytest.mark.parametrize("url", ["http://localhost:8080/v1", "http://127.0.0.1:9/v1", "http://[::1]:8080/v1"])
def test_mount_is_tried_on_a_server_on_this_machine(url):
    assert ws.mount_blocker("/home/me/repo", url) is None
    assert ws.mount_blocker("C:\\repo", url) is None


@pytest.mark.parametrize("path, url", [
    ("/home/me/repo", "https://sandbox.example.com/v1"),
    ("/home/me/repo", "http://localhost.example.com/v1"),
    ("\\\\server\\share\\repo", "http://localhost:8080/v1"),
    ("/home/me/a:b", "http://localhost:8080/v1"),
])
def test_mount_is_not_tried_when_it_cannot_work(path, url):
    assert ws.mount_blocker(path, url)


@pytest.mark.parametrize("code, refused", [
    ("VOLUME::HOST_PATH_NOT_ALLOWED", True),
    ("VOLUME::INVALID_HOST_PATH", True),
    ("VOLUME::HOST_PATH_CREATE_FAILED", True),
    ("VOLUME::PVC_NOT_FOUND", False),
])
def test_mount_refusal_reads_the_server_error_code(code, refused):
    err = SandboxApiException("API error", status_code=400, error=SandboxError(code, "why"))

    reason = ws.mount_refusal(err)

    assert (reason is not None) == refused
    assert not refused or "why" in reason
    # Only this refusal is one the user can lift with that setting.
    assert ("allowed_host_paths" in (reason or "")) == (code == "VOLUME::HOST_PATH_NOT_ALLOWED")


def test_mount_marker_exists_only_inside_the_block(tmp_path):
    with pytest.raises(RuntimeError):
        with ws.mount_marker(tmp_path) as name:
            assert (tmp_path / name).is_file()
            raise RuntimeError
    assert list(tmp_path.iterdir()) == []


# --- unpack script, run with a real shell -----------------------------------------------------

@pytest.mark.skipif(SH is None, reason="needs sh")
class TestUnpackScript:
    @pytest.fixture
    def box(self, tmp_path) -> Path:
        box = tmp_path / "box"
        box.mkdir()
        return box

    def unpack(self, box: Path, packed: ws.Pack, first: bool = False) -> subprocess.CompletedProcess:
        archive, manifest = box / "a.tar.gz", box / "files"
        archive.write_bytes(packed.archive)
        (box / "files.new").write_bytes(packed.manifest)
        script = ws.unpack_script(first=first, root=(box / "workspace").as_posix(),
                                  archive=archive.as_posix(), manifest=manifest.as_posix())
        return subprocess.run([SH, "-c", script], capture_output=True, text=True)

    def test_second_upload_updates_and_removes_only_uploaded_files(self, box, repo):
        assert self.unpack(box, ws.pack(repo), first=True).returncode == 0
        write(box, "workspace/build/out.bin", "made in the sandbox")
        write(repo, "src/main.py", "edited")
        write(repo, "src/with space.py")
        (repo / "gone.txt").unlink()

        result = self.unpack(box, ws.pack(repo))

        assert result.returncode == 0, result.stderr
        root = box / "workspace"
        assert (root / "src/main.py").read_text() == "edited"
        assert (root / "src/with space.py").is_file()
        assert not (root / "gone.txt").exists()
        assert (root / "build/out.bin").is_file()
        assert not (box / "a.tar.gz").exists()

    def test_a_folder_can_become_a_file(self, box, repo):
        write(repo, "pkg/sub/deep/a.py")
        write(repo, "pkg/b.py")
        assert self.unpack(box, ws.pack(repo), first=True).returncode == 0
        shutil.rmtree(repo / "pkg")
        write(repo, "pkg", "now a file")

        result = self.unpack(box, ws.pack(repo))

        assert result.returncode == 0, result.stderr
        assert (box / "workspace/pkg").read_text() == "now a file"

    def test_refuses_a_folder_it_did_not_upload(self, box, repo):
        theirs = write(box, "workspace/src/main.py", "theirs")

        result = self.unpack(box, ws.pack(repo))

        assert result.returncode != 0
        assert "did not upload" in result.stderr
        assert theirs.read_text() == "theirs"

    def test_first_upload_accepts_a_folder_with_nested_mounts(self, box, repo):
        (box / "workspace/node_modules").mkdir(parents=True)

        assert self.unpack(box, ws.pack(repo), first=True).returncode == 0
        assert (box / "workspace/gradlew").is_file()


# --- config links must not touch the workspace ------------------------------------------------

@pytest.mark.skipif(SH is None or os.name == "nt", reason="needs a POSIX system")
@pytest.mark.parametrize("target", ["{root}/gradle.properties", "$OUT/gradle.properties", "$SNEAKY/gradle.properties"])
def test_a_link_never_replaces_a_file_in_the_workspace(tmp_path, target):
    root = tmp_path.resolve() / "workspace"
    theirs = write(root, "gradle.properties", "theirs")
    source = write(tmp_path.resolve(), "mnt/gradle.properties")
    link = Link(source=str(source), target=target.format(root=root))
    env = {**os.environ, "OUT": str(root), "SNEAKY": f"{root}/../workspace"}

    result = subprocess.run([SH, "-c", link_script([link], protected=str(root))],
                            env=env, capture_output=True, text=True)

    assert result.returncode != 0
    assert "workspace" in result.stderr
    assert not theirs.is_symlink() and theirs.read_text() == "theirs"
