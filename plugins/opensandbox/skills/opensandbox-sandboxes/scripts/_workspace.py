"""Getting a local folder, usually a git worktree, into a sandbox at /workspace.

Two ways: a host mount (live and writable, only when the server runs on this machine and allows
the folder) or an upload (a snapshot, works with any server). The upload holds what git sees:
tracked files with uncommitted edits plus untracked files that are not ignored.
"""
from __future__ import annotations

import io
import os
import re
import secrets
import subprocess
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from opensandbox.exceptions import SandboxApiException, SandboxException

WORKSPACE_ROOT = "/workspace"
ARCHIVE = "/tmp/opensandbox-workspace.tar.gz"
MANIFEST = "/tmp/opensandbox-workspace.files"

# The server's error codes for a host path it will not mount.
HOST_PATH_NOT_ALLOWED = "VOLUME::HOST_PATH_NOT_ALLOWED"
MOUNT_REFUSALS = {
    HOST_PATH_NOT_ALLOWED,
    "VOLUME::INVALID_HOST_PATH",
    "VOLUME::HOST_PATH_CREATE_FAILED",
}
# "/..." or "C:\..." with no other colon: the server joins the paths of a mount with colons.
MOUNTABLE_PATH = re.compile(r"(/|[A-Za-z]:[\\/])[^:]*")

# Names that usually mean credentials. Templates such as .env.example are kept.
SENSITIVE_NAME = re.compile(
    r"\.env(\..+)?|\.envrc|.+\.env|.+\.tfvars|\.netrc|_netrc|\.pgpass|\.git-credentials|\.pypirc"
    r"|credentials(\.json)?|secrets?\.(ya?ml|json|toml)|service-account.*\.json|kubeconfig"
    r"|id_(rsa|dsa|ecdsa|ed25519)|.+\.(pem|key|p12|pfx|jks|keystore)")
# Tool settings that hold a registry token or nothing secret. Builds need the ones git tracks.
SENSITIVE_UNTRACKED_NAME = re.compile(
    r"\.npmrc|\.yarnrc\.yml|gradle\.properties|settings\.xml|pip\.conf|nuget\.config|auth\.(json|toml)")
TEMPLATE_NAME = re.compile(r".+\.(example|sample|template|dist)")

GIT_EXECUTABLE = "100755"
GIT_SYMLINK = "120000"


class WorkspaceError(Exception):
    """The folder cannot be used, mounted or packed."""


@dataclass(frozen=True)
class Pack:
    archive: bytes
    files: tuple[str, ...]
    sensitive: tuple[str, ...]  # left out: may hold credentials
    folders: tuple[str, ...]  # left out: submodules and nested repositories

    @property
    def manifest(self) -> bytes:
        return b"".join(os.fsencode(name) + b"\0" for name in self.files)


def resolve_workspace(value: str, *, home: Path) -> Path:
    path = Path(value).expanduser().resolve()
    if not path.is_dir():
        raise WorkspaceError(f"not a folder: {value}")
    home = home.resolve()
    if path == home or path in home.parents or path == Path(path.anchor):
        raise WorkspaceError(f"{path} is too broad; pass the project's folder")
    return path


# --- mount ----------------------------------------------------------------------------------

def mount_blocker(workspace: Path | str, base_url: str) -> str | None:
    """Why a mount cannot work, known without asking the server; None when it is worth trying.

    A remote server is never asked: it would look for the path on its own disk, and create it.
    """
    host = urlsplit(base_url).hostname or ""
    if not (host in {"localhost", "::1"} or host.startswith("127.")):
        return f"the server ({host}) is not on this machine"
    if not MOUNTABLE_PATH.fullmatch(str(workspace)):
        return "the folder's path cannot be mounted (a network path, or a colon in a name)"
    return None


def mount_refusal(err: SandboxApiException) -> str | None:
    """The server's reason when it refused the host path; None for any other error."""
    if err.error.code not in MOUNT_REFUSALS:
        return None
    reason = f"the server refused it: {err.error.message or err.error.code}"
    if err.error.code == HOST_PATH_NOT_ALLOWED:
        reason += ("\nto allow it, the user adds their projects folder to [storage] allowed_host_paths "
                   "in the server's config (default ~/.sandbox.toml) and restarts the server")
    return reason


def mount_volume(workspace: Path) -> dict:
    return {"name": "workspace", "mountPath": WORKSPACE_ROOT, "readOnly": False,
            "host": {"path": str(workspace)}}


@contextmanager
def mount_marker(workspace: Path) -> Iterator[str]:
    """A temporary file in the folder: a sandbox that sees it has this very folder mounted."""
    marker = workspace / f".opensandbox-mount-{secrets.token_hex(8)}"
    try:
        marker.touch(exist_ok=False)
    except OSError as err:
        raise WorkspaceError(f"cannot write to {workspace} ({err}); use --workspace-mode upload") from err
    try:
        yield marker.name
    finally:
        marker.unlink(missing_ok=True)


def sees_marker(sandbox, marker: str) -> bool:
    """Whether the sandbox has the marker's folder at /workspace. Raises SandboxException."""
    script = f"if [ -f '{WORKSPACE_ROOT}/{marker}' ]; then echo mounted; else echo missing; fi"
    result = sandbox.commands.run(script)
    return "".join(message.text for message in result.logs.stdout).strip() == "mounted"


# --- pack -----------------------------------------------------------------------------------

def _git_entries(workspace: Path, *args: str) -> list[str]:
    try:
        result = subprocess.run(["git", "ls-files", "-z", *args], cwd=workspace, capture_output=True)
    except FileNotFoundError as err:
        raise WorkspaceError("an upload needs git, which is not installed") from err
    if result.returncode != 0:
        raise WorkspaceError(f"git cannot list the files in {workspace}: "
                             f"{result.stderr.decode(errors='replace').strip()}")
    return [os.fsdecode(entry) for entry in result.stdout.split(b"\0") if entry]


def _list_files(workspace: Path) -> dict[str, str]:
    """Each path git sees, relative to the folder, with its git mode ("" when untracked)."""
    files = {name.rstrip("/"): "" for name in _git_entries(workspace, "--others", "--exclude-standard")}
    for entry in _git_entries(workspace, "--stage"):
        info, name = entry.split("\t", 1)
        files[name] = info.split(" ", 1)[0]
    return files


def is_sensitive(name: str, *, is_tracked: bool) -> bool:
    base = name.rsplit("/", 1)[-1].lower()
    if TEMPLATE_NAME.fullmatch(base):
        return False
    return bool(SENSITIVE_NAME.fullmatch(base)
                or (not is_tracked and SENSITIVE_UNTRACKED_NAME.fullmatch(base)))


def _is_present(path: Path) -> bool:
    """Whether the entry exists, and not through a parent folder that is now a link elsewhere."""
    parent = os.path.normcase(path.parent)
    return os.path.lexists(path) and os.path.normcase(os.path.realpath(parent)) == parent


def _add_file(tar: tarfile.TarFile, path: Path, name: str, git_mode: str) -> bool:
    info = tar.gettarinfo(path, arcname=name)
    if info is None:  # a socket or similar
        return False
    # Windows has no executable bit, so git's record of it counts too.
    is_executable = git_mode == GIT_EXECUTABLE or (os.name != "nt" and bool(info.mode & 0o100))
    info.mode = 0o755 if is_executable else 0o644
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    if git_mode == GIT_SYMLINK and info.isreg():  # Windows checks a symlink out as a text file
        info.type, info.linkname, info.size = tarfile.SYMTYPE, path.read_text(encoding="utf-8"), 0
    if info.issym() and os.name == "nt":
        info.linkname = info.linkname.replace("\\", "/")
    if info.isreg():
        with path.open("rb") as content:
            tar.addfile(info, content)
    else:
        tar.addfile(info)
    return True


def pack(workspace: Path, *, include_sensitive: bool = False) -> Pack:
    files, sensitive, folders = [], [], []
    buffer = io.BytesIO()
    try:
        # GNU format: BusyBox tar reads its long names, but not those of the default format.
        with tarfile.open(fileobj=buffer, mode="w:gz", format=tarfile.GNU_FORMAT) as tar:
            for name, git_mode in sorted(_list_files(workspace).items()):
                path = workspace / name
                if not _is_present(path):
                    continue  # deleted, but not committed yet
                if path.is_dir() and not path.is_symlink():
                    folders.append(name)
                elif is_sensitive(name, is_tracked=bool(git_mode)) and not include_sensitive:
                    sensitive.append(name)
                elif _add_file(tar, path, name, git_mode):
                    files.append(name)
    except OSError as err:
        raise WorkspaceError(f"cannot pack {workspace}: {err}") from err
    if not files:
        raise WorkspaceError(f"git lists no files to upload in {workspace}; is the folder ignored?")
    return Pack(buffer.getvalue(), tuple(files), tuple(sensitive), tuple(folders))


# --- upload ---------------------------------------------------------------------------------

_GUARD = """\
if [ ! -f "$manifest" ] && [ -n "$(ls -A "$root" 2>/dev/null)" ]; then
  echo "$root has files this script did not upload; it may be a mount of the user's folder" >&2
  exit 1
fi
"""

_UNPACK = """\
mkdir -p "$root"
cd "$root"
if [ -f "$manifest" ]; then
  xargs -0 rm -f -- < "$manifest"
  # Remove the folders this emptied: a folder may be a file in the new upload.
  xargs -0 sh -c 'last=
    for file; do
      folder=${file%/*}
      if [ "$folder" != "$file" ] && [ "$folder" != "$last" ] && [ -d "$folder" ]; then
        rmdir -p -- "$folder" 2>/dev/null || :
      fi
      last=$folder
    done' sh < "$manifest"
fi
tar -xzof - < "$archive"
mv "$manifest.new" "$manifest"
rm -f "$archive"
"""


def unpack_script(*, first: bool, root: str = WORKSPACE_ROOT, archive: str = ARCHIVE,
                  manifest: str = MANIFEST) -> str:
    """A POSIX shell script that replaces the last upload with the new one.

    It removes only files the last upload brought, so build output stays. Unless this is the
    `first` upload to a new sandbox, it refuses a folder that no upload created.
    """
    variables = f"set -e\nroot='{root}'\narchive='{archive}'\nmanifest='{manifest}'\n"
    return variables + ("" if first else _GUARD) + _UNPACK


def execution_error(execution) -> str | None:
    """The error of a finished command, or None when it succeeded."""
    stderr = "".join(message.text for message in execution.logs.stderr).strip()
    if execution.error is not None:
        return stderr or f"{execution.error.name}: {execution.error.value}"
    if execution.exit_code not in (0, None):
        return stderr or f"exit code {execution.exit_code}"
    return None


def upload(sandbox, packed: Pack, *, first: bool) -> str | None:
    """Put the pack at /workspace in the sandbox; the error, or None when it is there."""
    try:
        sandbox.files.write_file(ARCHIVE, packed.archive, mode=644)
        sandbox.files.write_file(f"{MANIFEST}.new", packed.manifest, mode=644)
        return execution_error(sandbox.commands.run(unpack_script(first=first)))
    except SandboxException as err:
        return f"{type(err).__name__}: {err}"


def describe_upload(workspace: Path, packed: Pack) -> list[str]:
    count = len(packed.files)
    lines = [f"workspace: uploaded {count} file{'' if count == 1 else 's'} "
             f"({len(packed.archive) / 1e6:.1f} MB packed) from {workspace} to {WORKSPACE_ROOT}"]
    if packed.sensitive:
        lines.append(f"not uploaded, may hold credentials: {', '.join(packed.sensitive)}")
    if packed.folders:
        lines.append(f"not uploaded, submodules or nested repositories: {', '.join(packed.folders)}")
    return lines
