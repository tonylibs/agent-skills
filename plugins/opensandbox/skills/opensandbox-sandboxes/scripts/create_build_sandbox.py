#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["opensandbox>=1.3,<2"]
# ///
"""Create a build sandbox whose package caches persist in a named volume across sandboxes.

Usage: uv run scripts/create_build_sandbox.py --image IMAGE [--volume NAME] [--purpose NAME]
       [--workspace DIR [--workspace-mode auto|mount|upload] [--include-sensitive]]
       [--env NAME=VALUE ...] [--cache-mount PATH=SUBDIR ...] [--config FILE] [--timeout SECONDS]
       [--dry-run]

sandbox_create cannot mount volumes, so this script creates the sandbox with the OpenSandbox
Python SDK, which waits until the sandbox is ready, and prints its id for sandbox_connect. The
volume is mounted at /cache and every supported build tool's cache variable points into it;
tools the project does not use ignore theirs. The SDK reads the server from $OPEN_SANDBOX_DOMAIN
(default localhost:8080) and the key from $OPEN_SANDBOX_API_KEY; --domain overrides the server.

A sandbox config file, when found (see _sandbox_config.py), adds read-only mounts such as a
volume holding private registry settings, symlinks its files to where each tool reads them, and
sets variables. The script never reads the mounted files.

--workspace puts a local folder at /workspace (see _workspace.py). It is mounted when the server
runs on this machine, allows the folder and really shows it; otherwise its files are uploaded.

Exit codes: 0 ready, 1 not created or result unknown, 2 bad arguments or config file.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from opensandbox import SandboxSync
from opensandbox.config import ConnectionConfigSync
from opensandbox.exceptions import SandboxApiException, SandboxException
from opensandbox.models.sandboxes import Volume

from _sandbox_config import (
    CACHE_ROOT,
    ENV_NAME,
    VOLUME_NAME,
    ConfigError,
    SandboxConfig,
    api_volumes,
    check_against_cache,
    find_config,
    link_script,
    load_config,
)
from _workspace import (
    WORKSPACE_ROOT,
    WorkspaceError,
    describe_upload,
    execution_error,
    mount_blocker,
    mount_marker,
    mount_refusal,
    mount_volume,
    pack,
    resolve_workspace,
    sees_marker,
    upload,
)

EXIT_READY = 0
EXIT_FAILED = 1
EXIT_BAD_CONFIG = 2  # same code as argparse's bad arguments

CACHE_VOLUME_NAME = "build-cache"
ENTRYPOINT = ["tail", "-f", "/dev/null"]
KEBAB_CASE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")

# Each value is formatted with root=CACHE_ROOT. Checked against each tool's documentation; npm,
# pnpm (10 and 12), Yarn (1 and 4), Corepack and Gradle were also checked in live sandboxes.
CACHE_ENV_TEMPLATES = {
    "GRADLE_USER_HOME": "{root}/gradle",  # dependencies and wrapper distributions
    "MAVEN_ARGS": "-Dmaven.repo.local={root}/maven/repository",  # Maven 3.9+; MAVEN_OPTS stays free
    "MAVEN_USER_HOME": "{root}/maven",  # Maven Wrapper (mvnw) distributions
    "npm_config_cache": "{root}/npm",
    "pnpm_config_store_dir": "{root}/pnpm-store",  # pnpm 11+ reads only pnpm_config_*
    "pnpm_config_cache_dir": "{root}/pnpm-cache",  # registry metadata for `pnpm install --offline`
    "YARN_CACHE_FOLDER": "{root}/yarn",  # Yarn 1
    "YARN_GLOBAL_FOLDER": "{root}/yarn-berry",  # Yarn 2+ caches in <globalFolder>/cache
    "COREPACK_HOME": "{root}/corepack",  # pnpm and Yarn binaries
    "PIP_CACHE_DIR": "{root}/pip",
    "UV_CACHE_DIR": "{root}/uv",
    "UV_LINK_MODE": "copy",  # the volume is another filesystem, so uv cannot hardlink from it
    "POETRY_CACHE_DIR": "{root}/poetry",
    "GOMODCACHE": "{root}/go/mod",
    "GOCACHE": "{root}/go/build",
    "NUGET_PACKAGES": "{root}/nuget",
    "COMPOSER_CACHE_DIR": "{root}/composer",
    "COURSIER_CACHE": "{root}/coursier",  # sbt, Mill
}


# --- arguments ------------------------------------------------------------------------------

def positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return number


def env_override(value: str) -> tuple[str, str]:
    name, sep, env_value = value.partition("=")
    if not sep or not ENV_NAME.fullmatch(name):
        raise argparse.ArgumentTypeError("expected NAME=VALUE with a valid variable name")
    return name, env_value


def cache_mount(value: str) -> tuple[str, str]:
    path, sep, sub_path = value.partition("=")
    if not sep or not path.startswith("/") or not sub_path:
        raise argparse.ArgumentTypeError("expected /ABSOLUTE/PATH=SUBDIR")
    parts = sub_path.split("/")
    if sub_path.startswith("/") or ".." in parts or "" in parts:
        raise argparse.ArgumentTypeError("SUBDIR must be a relative path inside the volume")
    return path, sub_path


def matching(pattern: re.Pattern[str], what: str):
    def check(value: str) -> str:
        if not pattern.fullmatch(value):
            raise argparse.ArgumentTypeError(f"must be {what}")
        return value
    return check


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create an OpenSandbox build sandbox with a persistent package-cache volume.")
    parser.add_argument("--image", required=True, help="image with the project's build tools, e.g. node:22")
    parser.add_argument("--volume", default="build-cache",
                        type=matching(VOLUME_NAME, "lowercase letters, digits and inner hyphens"),
                        help="volume to create or reuse (default: %(default)s)")
    parser.add_argument("--purpose", default="build", type=matching(KEBAB_CASE, "kebab-case"),
                        help="metadata purpose, for sandbox_list (default: %(default)s)")
    parser.add_argument("--env", type=env_override, action="append", default=[], metavar="NAME=VALUE",
                        help="add or override a variable; NAME= with no value removes a cache variable")
    parser.add_argument("--cache-mount", type=cache_mount, action="append", default=[], metavar="PATH=SUBDIR",
                        help="also mount SUBDIR of the volume at PATH, for tools without a cache variable")
    parser.add_argument("--workspace", metavar="DIR",
                        help=f"local folder, usually the git worktree, to put at {WORKSPACE_ROOT}")
    parser.add_argument("--workspace-mode", choices=("auto", "mount", "upload"), default="auto",
                        help="auto mounts the folder if the server allows it, else uploads (default: %(default)s)")
    parser.add_argument("--include-sensitive", action="store_true",
                        help="also upload files whose names suggest credentials, e.g. .env")
    parser.add_argument("--config", metavar="FILE",
                        help="sandbox config file (default: $OPENSANDBOX_CONFIG, then "
                             ".opensandbox/sandbox.json up to the git root, then "
                             "~/.config/opensandbox/sandbox.json)")
    parser.add_argument("--cpu", default="2", help="CPU limit (default: %(default)s)")
    parser.add_argument("--memory", default="4Gi", help="memory limit (default: %(default)s)")
    parser.add_argument("--timeout", type=positive_int, default=1800, help="sandbox lifetime in seconds")
    parser.add_argument("--ready-timeout", type=positive_int, default=120,
                        help="seconds for each API request and for the sandbox to become ready")
    parser.add_argument("--domain", help="host:port or URL (default: $OPEN_SANDBOX_DOMAIN or localhost:8080)")
    parser.add_argument("--dry-run", action="store_true", help="print the request and exit")
    args = parser.parse_args(argv)
    if any(path == CACHE_ROOT for path, _ in args.cache_mount):
        parser.error(f"--cache-mount path must differ from {CACHE_ROOT}")
    if args.workspace and any(path.rstrip("/") in ("", WORKSPACE_ROOT) for path, _ in args.cache_mount):
        parser.error(f"--cache-mount path must differ from {WORKSPACE_ROOT}")
    return args


# --- request --------------------------------------------------------------------------------

def cache_env(overrides: list[tuple[str, str]]) -> dict[str, str]:
    """The cache variables with overrides applied; an empty value drops a variable."""
    env = {name: template.format(root=CACHE_ROOT) for name, template in CACHE_ENV_TEMPLATES.items()}
    for name, value in overrides:
        if value:
            env[name] = value
        else:
            env.pop(name, None)
    return env


def _pvc(volume: str) -> dict:
    return {"claimName": volume, "createIfNotExists": True, "deleteOnSandboxTermination": False}


def build_volumes(args: argparse.Namespace) -> list[dict]:
    """The volume mounts in the lifecycle API's JSON form, which Volume.model_validate reads."""
    volumes = [{"name": CACHE_VOLUME_NAME, "mountPath": CACHE_ROOT, "pvc": _pvc(args.volume)}]
    for index, (path, sub_path) in enumerate(args.cache_mount, start=1):
        volumes.append({"name": f"{CACHE_VOLUME_NAME}-{index}", "mountPath": path,
                        "subPath": sub_path, "pvc": _pvc(args.volume)})
    return volumes


def create_kwargs(args: argparse.Namespace, config: SandboxConfig, *, mount: Path | None = None) -> dict:
    """Keyword arguments for SandboxSync.create, apart from the connection."""
    volumes = build_volumes(args) + api_volumes(config) + ([mount_volume(mount)] if mount else [])
    return {
        "image": args.image,
        "entrypoint": ENTRYPOINT,
        "timeout": timedelta(seconds=args.timeout),
        "ready_timeout": timedelta(seconds=args.ready_timeout),
        "resource": {"cpu": args.cpu, "memory": args.memory},
        "metadata": {"created-by": "agent", "purpose": args.purpose},
        # Later entries win: cache defaults, then the config file, then --env.
        "env": cache_env([*config.env, *args.env]),
        "volumes": [Volume.model_validate(volume) for volume in volumes],
    }


def describe(kwargs: dict, config: SandboxConfig) -> dict:
    """The create request as JSON-ready data, for --dry-run."""
    return {
        "config": None if config.path is None else str(config.path),
        "links": [{"source": link.source, "target": link.target} for link in config.links],
        **kwargs,
        "timeout": int(kwargs["timeout"].total_seconds()),
        "ready_timeout": int(kwargs["ready_timeout"].total_seconds()),
        "volumes": [v.model_dump(by_alias=True, exclude_none=True) for v in kwargs["volumes"]],
    }


def connection_config(args: argparse.Namespace) -> ConnectionConfigSync:
    # domain=None lets the SDK fall back to $OPEN_SANDBOX_DOMAIN, then localhost:8080. The SDK's
    # default retry policy never resends a POST that may have reached the server.
    return ConnectionConfigSync(domain=args.domain, request_timeout=timedelta(seconds=args.ready_timeout))


# --- config file ----------------------------------------------------------------------------

def read_config(args: argparse.Namespace) -> SandboxConfig:
    path = find_config(args.config, cwd=Path.cwd(), environ=os.environ, home=Path.home())
    config = load_config(path)
    cache_paths = [CACHE_ROOT, *(path for path, _ in args.cache_mount)]
    check_against_cache(config, cache_volume=args.volume, cache_paths=cache_paths)
    if args.workspace and any(mount.path == WORKSPACE_ROOT for mount in config.mounts):
        raise ConfigError(f"{config.path}: a mount's path is {WORKSPACE_ROOT}, which --workspace uses")
    return config


def link_files(sandbox, config: SandboxConfig, *, protected: str = "") -> str | None:
    """Symlink the config's files in the sandbox; the error, or None when all are linked."""
    if not config.links:
        return None
    try:
        return execution_error(sandbox.commands.run(link_script(config.links, protected=protected)))
    except SandboxException as err:
        return f"{type(err).__name__}: {err}"


def discard(sandbox, purpose: str) -> None:
    try:
        sandbox.kill()
        print("The sandbox was deleted.")
    except SandboxException as err:
        print(f"Could not delete the sandbox ({err}). Call sandbox_list with filter "
              f'{{"metadata": {{"created-by": "agent", "purpose": "{purpose}"}}}} and kill it.')


# --- create ---------------------------------------------------------------------------------

class NotReady(Exception):
    """A created sandbox could not be prepared; it has been discarded."""


@contextmanager
def discard_on_error(sandbox, purpose: str) -> Iterator[None]:
    """Do not leave the sandbox running when preparing it fails or is interrupted."""
    try:
        yield
    except BaseException as err:
        if isinstance(err, NotReady):
            print(f"not ready: {err}")
        discard(sandbox, purpose)
        sandbox.close()
        raise


def create(args: argparse.Namespace, config: SandboxConfig, *, mount: Path | None = None):
    return SandboxSync.create(connection_config=connection_config(args), **create_kwargs(args, config, mount=mount))


def try_mount(args: argparse.Namespace, config: SandboxConfig, workspace: Path) -> tuple[object | None, str]:
    """A sandbox with the folder mounted, or None and the reason a mount is not possible."""
    reason = mount_blocker(workspace, connection_config(args).get_base_url())
    if reason is not None:
        return None, reason
    with mount_marker(workspace) as marker:
        try:
            sandbox = create(args, config, mount=workspace)
        except SandboxApiException as err:
            reason = mount_refusal(err)
            if reason is None:
                raise
            return None, reason
        with discard_on_error(sandbox, args.purpose):
            try:
                is_mounted = sees_marker(sandbox, marker)
            except SandboxException as err:
                raise NotReady(f"checking the workspace mount failed: {type(err).__name__}: {err}") from err
    if is_mounted:
        return sandbox, ""
    print(f"The sandbox has another folder at {WORKSPACE_ROOT}; replacing it.")
    discard(sandbox, args.purpose)
    sandbox.close()
    return None, "the server resolves the path to another folder, so it does not share this machine's disk"


def create_with_workspace(args: argparse.Namespace, config: SandboxConfig, workspace: Path) -> tuple[object, list[str]]:
    """The sandbox with the folder at /workspace, and lines that say how it got there."""
    notes = []
    if args.workspace_mode != "upload":
        sandbox, reason = try_mount(args, config, workspace)
        if sandbox is not None:
            return sandbox, [f"workspace: mounted {workspace} at {WORKSPACE_ROOT} (live and writable)"]
        if args.workspace_mode == "mount":
            raise WorkspaceError(f"cannot mount {workspace}: {reason}")
        notes = [f"mount not used: {reason}"]
    packed = pack(workspace, include_sensitive=args.include_sensitive)
    sandbox = create(args, config)
    with discard_on_error(sandbox, args.purpose):
        error = upload(sandbox, packed, first=True)
        if error is not None:
            raise NotReady(f"uploading the workspace failed: {error}")
    return sandbox, [*notes, *describe_upload(workspace, packed)]


def create_ready(args: argparse.Namespace, config: SandboxConfig, workspace: Path | None) -> tuple[object, list[str]]:
    """The sandbox with its workspace and links in place, and lines about the workspace."""
    if workspace is None:
        sandbox, lines = create(args, config), []
    else:
        sandbox, lines = create_with_workspace(args, config, workspace)
    with discard_on_error(sandbox, args.purpose):
        error = link_files(sandbox, config, protected=WORKSPACE_ROOT if workspace else "")
        if error is not None:
            raise NotReady(f"linking the config file's files failed: {error}")
    return sandbox, lines


# --- main -----------------------------------------------------------------------------------

def dry_run(args: argparse.Namespace, config: SandboxConfig, workspace: Path | None) -> dict:
    """The first create request the script would send."""
    if workspace is None:
        return {"workspace": None, **describe(create_kwargs(args, config), config)}
    blocker = mount_blocker(workspace, connection_config(args).get_base_url())
    mount = None if blocker or args.workspace_mode == "upload" else workspace
    return {"workspace": {"path": str(workspace), "mode": args.workspace_mode, "mount_skipped": blocker},
            **describe(create_kwargs(args, config, mount=mount), config)}


def report_failure(err: SandboxException, purpose: str) -> int:
    status = getattr(err, "status_code", None)
    print(f"not ready: {type(err).__name__}{f' (HTTP {status})' if status else ''}: {err}")
    print("The SDK deletes a sandbox that fails to become ready, but a lost response can leave one "
          f'behind. Before retrying, call sandbox_list with filter {{"metadata": {{"created-by": '
          f'"agent", "purpose": "{purpose}"}}}}.')
    return EXIT_FAILED


def report_ready(sandbox, args: argparse.Namespace, config: SandboxConfig, workspace_lines: list[str]) -> None:
    print(f"sandbox_id: {sandbox.id}")
    print(f"cache: volume {args.volume} at {CACHE_ROOT}")
    for line in workspace_lines:
        print(line)
    print(f"config: {config.path or 'none'}")
    for mount in config.mounts:
        print(f"mounted: {mount.volume or mount.host} at {mount.path}"
              f"{' (read-only)' if mount.read_only else ''}")
    for link in config.links:
        print(f"linked {link.target} -> {link.source}")
    print("next: call sandbox_connect with this sandbox_id, then run commands in it.")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        config = read_config(args)
        workspace = resolve_workspace(args.workspace, home=Path.home()) if args.workspace else None
    except ConfigError as err:
        print(f"config error: {err}")
        return EXIT_BAD_CONFIG
    except WorkspaceError as err:
        print(f"workspace error: {err}")
        return EXIT_BAD_CONFIG
    if args.dry_run:
        print(json.dumps(dry_run(args, config, workspace), indent=2))
        return EXIT_READY
    try:
        sandbox, workspace_lines = create_ready(args, config, workspace)
    except NotReady:  # already reported
        return EXIT_FAILED
    except WorkspaceError as err:
        print(f"workspace error: {err}")
        return EXIT_FAILED
    except SandboxException as err:
        return report_failure(err, args.purpose)
    try:
        report_ready(sandbox, args, config, workspace_lines)
    finally:
        sandbox.close()  # local resources only; the sandbox keeps running
    return EXIT_READY


if __name__ == "__main__":
    sys.exit(main())
