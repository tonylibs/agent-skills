"""The sandbox config file: extra mounts, links and variables for every build sandbox.

The user writes it once, outside the conversation, so the agent needs no paths or secrets:

    {
      "mounts": [{"volume": "registry-config", "path": "/mnt/registry"}],
      "links":  [{"source": "/mnt/registry/settings.xml", "target": "~/.m2/settings.xml"}],
      "env":    {"GOPRIVATE": "git.corp.example.com/*"}
    }

Lookup, first match wins: an explicit path, $OPENSANDBOX_CONFIG, .opensandbox/sandbox.json in
the current folder or a parent up to the git root, then $XDG_CONFIG_HOME (default ~/.config)
/opensandbox/sandbox.json.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

CONFIG_ENV = "OPENSANDBOX_CONFIG"
PROJECT_CONFIG = Path(".opensandbox") / "sandbox.json"
USER_CONFIG = Path("opensandbox") / "sandbox.json"
CACHE_ROOT = "/cache"

# Docker volume and Kubernetes PVC names: lowercase letters, digits and inner hyphens.
VOLUME_NAME = re.compile(r"[a-z0-9]([-a-z0-9]{0,251}[a-z0-9])?")
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Paths that go into a shell command: plain segments only, so quoting them is enough.
_SEGMENT = r"[A-Za-z0-9._@+-]+"
SANDBOX_PATH = re.compile(rf"(/{_SEGMENT})+")
LINK_TARGET = re.compile(
    rf"(?:(?P<home>~)|\$(?P<var>{ENV_NAME.pattern})|\$\{{(?P<braced>{ENV_NAME.pattern})\}})?"
    rf"(?P<rest>(/{_SEGMENT})+)")
HOST_PATH = re.compile(r"(/|[A-Za-z]:[\\/])")

_TOP_KEYS = {"mounts", "links", "env"}
_MOUNT_KEYS = {"volume", "host", "path", "subPath", "readOnly"}
_LINK_KEYS = {"source", "target"}


class ConfigError(ValueError):
    """The config file is missing, unreadable or invalid."""


@dataclass(frozen=True)
class Mount:
    path: str
    volume: str | None
    host: str | None
    sub_path: str | None
    read_only: bool


@dataclass(frozen=True)
class Link:
    source: str
    target: str


@dataclass(frozen=True)
class SandboxConfig:
    path: Path | None
    mounts: tuple[Mount, ...]
    links: tuple[Link, ...]
    env: tuple[tuple[str, str], ...]


EMPTY = SandboxConfig(path=None, mounts=(), links=(), env=())


# --- finding --------------------------------------------------------------------------------

def _named(value: str, source: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_file():
        raise ConfigError(f"config file from {source} not found: {value}")
    return path


def _project_folders(cwd: Path) -> list[Path]:
    """cwd and its parents up to the git root; only cwd when not inside a git repo."""
    folders = [cwd, *cwd.parents]
    for index, folder in enumerate(folders):
        if (folder / ".git").exists():
            return folders[: index + 1]
    return [cwd]


def find_config(explicit: str | None, *, cwd: Path, environ: Mapping[str, str], home: Path) -> Path | None:
    if explicit is not None:
        return _named(explicit, "--config")
    if environ.get(CONFIG_ENV):
        return _named(environ[CONFIG_ENV], f"${CONFIG_ENV}")
    for folder in _project_folders(cwd):
        if (folder / PROJECT_CONFIG).is_file():
            return folder / PROJECT_CONFIG
    config_home = Path(environ["XDG_CONFIG_HOME"]) if environ.get("XDG_CONFIG_HOME") else home / ".config"
    user = config_home / USER_CONFIG
    return user if user.is_file() else None


# --- reading --------------------------------------------------------------------------------

def load_config(path: Path | None) -> SandboxConfig:
    if path is None:
        return EMPTY
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))  # utf-8-sig: Notepad adds a BOM
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as err:
        raise ConfigError(f"{path}: cannot read: {err}") from err
    return parse_config(data, path)


def _unknown_keys(entry: dict, allowed: set[str], where: str) -> None:
    unknown = sorted(set(entry) - allowed)
    if unknown:
        raise ConfigError(f"{where}: unknown key {unknown[0]!r}; allowed: {', '.join(sorted(allowed))}")


def _has_dot_segment(path: str) -> bool:
    return any(part in {".", ".."} for part in re.split(r"[\\/]", path))


def _parse_mount(entry: object, where: str) -> Mount:
    if not isinstance(entry, dict):
        raise ConfigError(f"{where} must be an object")
    _unknown_keys(entry, _MOUNT_KEYS, where)
    if ("volume" in entry) == ("host" in entry):
        raise ConfigError(f"{where} needs exactly one of 'volume' and 'host'")
    volume, host = entry.get("volume"), entry.get("host")
    if volume is not None and not (isinstance(volume, str) and VOLUME_NAME.fullmatch(volume)):
        raise ConfigError(f"{where}.volume must be lowercase letters, digits and inner hyphens")
    if host is not None and not (isinstance(host, str) and HOST_PATH.match(host) and not _has_dot_segment(host)):
        raise ConfigError(f"{where}.host must be an absolute path on the server's machine")
    path = entry.get("path")
    if not (isinstance(path, str) and SANDBOX_PATH.fullmatch(path) and not _has_dot_segment(path)):
        raise ConfigError(f"{where}.path must be an absolute path in the sandbox, e.g. /mnt/registry")
    if path == CACHE_ROOT or path.startswith(CACHE_ROOT + "/"):
        raise ConfigError(f"{where}.path must be outside {CACHE_ROOT}, which holds the package cache")
    sub_path = entry.get("subPath")
    if sub_path is not None and not (isinstance(sub_path, str) and sub_path and not sub_path.startswith("/")
                                     and "" not in sub_path.split("/") and not _has_dot_segment(sub_path)):
        raise ConfigError(f"{where}.subPath must be a relative path inside the volume or host folder")
    read_only = entry.get("readOnly", True)
    if not isinstance(read_only, bool):
        raise ConfigError(f"{where}.readOnly must be true or false")
    return Mount(path=path, volume=volume, host=host, sub_path=sub_path, read_only=read_only)


def _parse_link(entry: object, where: str, mount_paths: list[str]) -> Link:
    if not isinstance(entry, dict):
        raise ConfigError(f"{where} must be an object")
    _unknown_keys(entry, _LINK_KEYS, where)
    source, target = entry.get("source"), entry.get("target")
    if not (isinstance(source, str) and SANDBOX_PATH.fullmatch(source) and not _has_dot_segment(source)
            and any(source.startswith(mount + "/") for mount in mount_paths)):
        raise ConfigError(f"{where}.source must be a file under one of the mounts' paths")
    if not (isinstance(target, str) and LINK_TARGET.fullmatch(target) and not _has_dot_segment(target)):
        raise ConfigError(f"{where}.target must be an absolute path, ~/path or $VARIABLE/path, "
                          "with letters, digits and . _ @ + - only")
    return Link(source=source, target=target)


def _parse_env(env: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(env, dict):
        raise ConfigError("env must be an object of NAME: value")
    for name, value in env.items():
        if not ENV_NAME.fullmatch(name):
            raise ConfigError(f"env: {name!r} is not a valid variable name")
        if not isinstance(value, str):
            raise ConfigError(f"env.{name} must be a string")
    return tuple(env.items())


def _list(data: dict, key: str) -> list:
    value = data.get(key, [])
    if not isinstance(value, list):
        raise ConfigError(f"{key} must be a list")
    return value


def parse_config(data: object, path: Path) -> SandboxConfig:
    try:
        if not isinstance(data, dict):
            raise ConfigError("the file must hold an object")
        _unknown_keys(data, _TOP_KEYS, "top level")
        mounts = tuple(_parse_mount(entry, f"mounts[{i}]") for i, entry in enumerate(_list(data, "mounts")))
        for index, mount in enumerate(mounts):
            if mount.path in {m.path for m in mounts[:index]}:
                raise ConfigError(f"mounts[{index}].path {mount.path} is used twice")
        mount_paths = [mount.path for mount in mounts]
        links = tuple(_parse_link(entry, f"links[{i}]", mount_paths)
                      for i, entry in enumerate(_list(data, "links")))
        env = _parse_env(data.get("env", {}))
    except ConfigError as err:
        raise ConfigError(f"{path}: {err}") from None
    return SandboxConfig(path=path, mounts=mounts, links=links, env=env)


def check_against_cache(config: SandboxConfig, *, cache_volume: str, cache_paths: Iterable[str]) -> None:
    """Config mounts must not reuse the cache volume or a path the cache is mounted at."""
    cache_paths = list(cache_paths)
    for index, mount in enumerate(config.mounts):
        where = f"{config.path}: mounts[{index}]"
        if mount.volume == cache_volume:
            raise ConfigError(f"{where}.volume {mount.volume} is the cache volume; use another volume")
        if any(mount.path == p or mount.path.startswith(p + "/") or p.startswith(mount.path + "/")
               for p in cache_paths):
            raise ConfigError(f"{where}.path {mount.path} overlaps a cache mount")


# --- using ----------------------------------------------------------------------------------

def api_volumes(config: SandboxConfig) -> list[dict]:
    """Config mounts in the lifecycle API's JSON form. Volumes are never created or deleted."""
    volumes = []
    for index, mount in enumerate(config.mounts, start=1):
        volume = {"name": f"config-{index}", "mountPath": mount.path, "readOnly": mount.read_only}
        if mount.sub_path:
            volume["subPath"] = mount.sub_path
        if mount.volume:
            volume["pvc"] = {"claimName": mount.volume, "createIfNotExists": False,
                             "deleteOnSandboxTermination": False}
        else:
            volume["host"] = {"path": mount.host}
        volumes.append(volume)
    return volumes


def _shell_target(target: str) -> str:
    """The target as a POSIX shell word; ~ and $VARIABLE expand in the sandbox, unset ones fail."""
    match = LINK_TARGET.fullmatch(target)
    variable = "HOME" if match["home"] else match["var"] or match["braced"]
    rest = f"'{match['rest']}'"
    return f'"${{{variable}:?is not set}}"{rest}' if variable else rest


_LINK_FUNCTION = """\
link() {
  [ -e "$1" ] || { echo "missing source: $1" >&2; exit 1; }
  if [ -d "$2" ] && [ ! -L "$2" ]; then echo "target is a folder: $2" >&2; exit 1; fi
  mkdir -p "$(dirname "$2")"
  if [ -n "$protected" ]; then
    folder=$(cd "$(dirname "$2")" && pwd -P)
    case "$folder/" in
      "$protected"/*) echo "target is inside the workspace: $2" >&2; exit 1 ;;
    esac
  fi
  ln -sfn "$1" "$2"
}
"""


def link_script(links: Iterable[Link], *, protected: str = "") -> str:
    """A POSIX shell script that symlinks each source to its target inside the sandbox.

    It fails for a target under `protected`, which can be a mount of the user's own folder: a link
    there would replace their file.
    """
    lines = [f"link '{link.source}' {_shell_target(link.target)}" for link in links]
    return f"set -e\nprotected='{protected}'\n" + _LINK_FUNCTION + "\n".join(lines) + "\n"
