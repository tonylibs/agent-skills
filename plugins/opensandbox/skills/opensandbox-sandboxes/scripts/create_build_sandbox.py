#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["opensandbox>=1.3,<2"]
# ///
"""Create a build sandbox whose package caches persist in a Docker volume across sandboxes.

Usage: uv run scripts/create_build_sandbox.py --image IMAGE [--volume NAME] [--purpose NAME]
       [--env NAME=VALUE ...] [--cache-mount PATH=SUBDIR ...] [--timeout SECONDS] [--dry-run]

sandbox_create cannot mount volumes, so this script creates the sandbox with the OpenSandbox
Python SDK, which waits until the sandbox is ready, and prints its id for sandbox_connect. The
volume is mounted at /cache and every supported build tool's cache variable points into it;
tools the project does not use ignore theirs. The SDK reads the server from $OPEN_SANDBOX_DOMAIN
(default localhost:8080) and the key from $OPEN_SANDBOX_API_KEY; --domain overrides the server.

Exit codes: 0 ready, 1 not created or result unknown, 2 bad arguments.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import timedelta

from opensandbox import SandboxSync
from opensandbox.config import ConnectionConfigSync
from opensandbox.exceptions import SandboxException
from opensandbox.models.sandboxes import Volume

EXIT_READY = 0
EXIT_FAILED = 1

CACHE_ROOT = "/cache"
CACHE_VOLUME_NAME = "build-cache"
ENTRYPOINT = ["tail", "-f", "/dev/null"]
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Docker volume and OpenSandbox volume names: lowercase letters, digits and inner hyphens.
DNS_NAME = re.compile(r"[a-z0-9]([-a-z0-9]{0,251}[a-z0-9])?")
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
                        type=matching(DNS_NAME, "lowercase letters, digits and inner hyphens"),
                        help="Docker volume to create or reuse (default: %(default)s)")
    parser.add_argument("--purpose", default="build", type=matching(KEBAB_CASE, "kebab-case"),
                        help="metadata purpose, for sandbox_list (default: %(default)s)")
    parser.add_argument("--env", type=env_override, action="append", default=[], metavar="NAME=VALUE",
                        help="add or override a variable; NAME= with no value removes a cache variable")
    parser.add_argument("--cache-mount", type=cache_mount, action="append", default=[], metavar="PATH=SUBDIR",
                        help="also mount SUBDIR of the volume at PATH, for tools without a cache variable")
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


def create_kwargs(args: argparse.Namespace) -> dict:
    """Keyword arguments for SandboxSync.create, apart from the connection."""
    return {
        "image": args.image,
        "entrypoint": ENTRYPOINT,
        "timeout": timedelta(seconds=args.timeout),
        "ready_timeout": timedelta(seconds=args.ready_timeout),
        "resource": {"cpu": args.cpu, "memory": args.memory},
        "metadata": {"created-by": "agent", "purpose": args.purpose},
        "env": cache_env(args.env),
        "volumes": [Volume.model_validate(volume) for volume in build_volumes(args)],
    }


def describe(kwargs: dict) -> dict:
    """The create request as JSON-ready data, for --dry-run."""
    return {
        **kwargs,
        "timeout": int(kwargs["timeout"].total_seconds()),
        "ready_timeout": int(kwargs["ready_timeout"].total_seconds()),
        "volumes": [v.model_dump(by_alias=True, exclude_none=True) for v in kwargs["volumes"]],
    }


def connection_config(args: argparse.Namespace) -> ConnectionConfigSync:
    # domain=None lets the SDK fall back to $OPEN_SANDBOX_DOMAIN, then localhost:8080. The SDK's
    # default retry policy never resends a POST that may have reached the server.
    return ConnectionConfigSync(domain=args.domain, request_timeout=timedelta(seconds=args.ready_timeout))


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
    kwargs = create_kwargs(args)
    if args.dry_run:
        print(json.dumps(describe(kwargs), indent=2))
        return EXIT_READY
    try:
        sandbox = SandboxSync.create(connection_config=connection_config(args), **kwargs)
    except SandboxException as err:
        return report_failure(err, args.purpose)
    try:
        print(f"sandbox_id: {sandbox.id}")
        print(f"cache: volume {args.volume} at {CACHE_ROOT}")
        print("next: call sandbox_connect with this sandbox_id, then run commands in it.")
    finally:
        sandbox.close()  # local resources only; the sandbox keeps running
    return EXIT_READY


if __name__ == "__main__":
    sys.exit(main())
