#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["opensandbox>=1.3,<2"]
# ///
"""Create a build sandbox whose package caches persist in a named volume across sandboxes.

Usage: uv run scripts/create_build_sandbox.py --image IMAGE [--volume NAME] [--purpose NAME]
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

Exit codes: 0 ready, 1 not created or result unknown, 2 bad arguments or config file.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import timedelta
from pathlib import Path

from opensandbox import SandboxSync
from opensandbox.config import ConnectionConfigSync
from opensandbox.exceptions import SandboxException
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


def create_kwargs(args: argparse.Namespace, config: SandboxConfig) -> dict:
    """Keyword arguments for SandboxSync.create, apart from the connection."""
    volumes = build_volumes(args) + api_volumes(config)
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
    return config


def _execution_error(execution) -> str | None:
    """The error of a finished command, or None when it succeeded."""
    stderr = "".join(message.text for message in execution.logs.stderr).strip()
    if execution.error is not None:
        return stderr or f"{execution.error.name}: {execution.error.value}"
    if execution.exit_code not in (0, None):
        return stderr or f"exit code {execution.exit_code}"
    return None


def link_files(sandbox, config: SandboxConfig) -> str | None:
    """Symlink the config's files in the sandbox; the error, or None when all are linked."""
    if not config.links:
        return None
    try:
        return _execution_error(sandbox.commands.run(link_script(config.links)))
    except SandboxException as err:
        return f"{type(err).__name__}: {err}"


def discard(sandbox, purpose: str) -> None:
    try:
        sandbox.kill()
        print("The sandbox was deleted.")
    except SandboxException as err:
        print(f"Could not delete the sandbox ({err}). Call sandbox_list with filter "
              f'{{"metadata": {{"created-by": "agent", "purpose": "{purpose}"}}}} and kill it.')


# --- main -----------------------------------------------------------------------------------

def report_failure(err: SandboxException, purpose: str) -> int:
    status = getattr(err, "status_code", None)
    print(f"not ready: {type(err).__name__}{f' (HTTP {status})' if status else ''}: {err}")
    print("The SDK deletes a sandbox that fails to become ready, but a lost response can leave one "
          f'behind. Before retrying, call sandbox_list with filter {{"metadata": {{"created-by": '
          f'"agent", "purpose": "{purpose}"}}}}.')
    return EXIT_FAILED


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        config = read_config(args)
    except ConfigError as err:
        print(f"config error: {err}")
        return EXIT_BAD_CONFIG
    kwargs = create_kwargs(args, config)
    if args.dry_run:
        print(json.dumps(describe(kwargs, config), indent=2))
        return EXIT_READY
    try:
        sandbox = SandboxSync.create(connection_config=connection_config(args), **kwargs)
    except SandboxException as err:
        return report_failure(err, args.purpose)
    try:
        try:
            error = link_files(sandbox, config)
        except BaseException:  # Ctrl+C or an unexpected error: do not leave the sandbox running
            discard(sandbox, args.purpose)
            raise
        if error is not None:
            print(f"not ready: linking the config file's files failed: {error}")
            discard(sandbox, args.purpose)
            return EXIT_FAILED
        print(f"sandbox_id: {sandbox.id}")
        print(f"cache: volume {args.volume} at {CACHE_ROOT}")
        print(f"config: {config.path or 'none'}")
        for mount in config.mounts:
            print(f"mounted: {mount.volume or mount.host} at {mount.path}"
                  f"{' (read-only)' if mount.read_only else ''}")
        for link in config.links:
            print(f"linked {link.target} -> {link.source}")
        print("next: call sandbox_connect with this sandbox_id, then run commands in it.")
    finally:
        sandbox.close()  # local resources only; the sandbox keeps running
    return EXIT_READY


if __name__ == "__main__":
    sys.exit(main())
