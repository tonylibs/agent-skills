#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Create a build sandbox whose package caches persist in a Docker volume across sandboxes.

Usage: uv run scripts/create_build_sandbox.py --image IMAGE [--volume NAME] [--purpose NAME]
       [--env NAME=VALUE ...] [--cache-mount PATH=SUBDIR ...] [--timeout SECONDS] [--dry-run]

sandbox_create cannot mount volumes, so this script calls the lifecycle API (POST /v1/sandboxes)
itself, waits until the sandbox is Running and prints its id for sandbox_connect. The volume is
mounted at /cache and every supported build tool's cache variable points into it; tools the
project does not use ignore theirs. The domain defaults to $OPEN_SANDBOX_DOMAIN, then
localhost:8080; $OPEN_SANDBOX_API_KEY is sent when set.

Exit codes: 0 running, 1 not created or result unknown, 2 bad arguments, 3 created but not running.
"""
from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

EXIT_RUNNING = 0
EXIT_NOT_CREATED = 1
EXIT_NOT_RUNNING = 3

ENV_DOMAIN = "OPEN_SANDBOX_DOMAIN"
ENV_API_KEY = "OPEN_SANDBOX_API_KEY"
API_KEY_HEADER = "OPEN-SANDBOX-API-KEY"
DEFAULT_DOMAIN = "localhost:8080"
API_VERSION_SUFFIX = "/v1"
POLL_INTERVAL_SECONDS = 1.0
FAILED_STATES = frozenset({"Failed", "Terminated", "Stopping"})

CACHE_ROOT = "/cache"
CACHE_VOLUME_NAME = "build-cache"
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


class ApiError(Exception):
    """The server answered with an HTTP error: the request was refused, nothing was created."""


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
                        help="seconds for the create request and for the sandbox to reach Running")
    parser.add_argument("--domain", help=f"host:port or URL (default: ${ENV_DOMAIN} or {DEFAULT_DOMAIN})")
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


def build_payload(args: argparse.Namespace) -> dict:
    volumes = [{"name": CACHE_VOLUME_NAME, "mountPath": CACHE_ROOT, "pvc": _pvc(args.volume)}]
    for index, (path, sub_path) in enumerate(args.cache_mount, start=1):
        volumes.append({"name": f"{CACHE_VOLUME_NAME}-{index}", "mountPath": path,
                        "subPath": sub_path, "pvc": _pvc(args.volume)})
    return {
        "image": {"uri": args.image},
        "entrypoint": ["tail", "-f", "/dev/null"],
        "timeout": args.timeout,
        "resourceLimits": {"cpu": args.cpu, "memory": args.memory},
        "metadata": {"created-by": "agent", "purpose": args.purpose},
        "env": cache_env(args.env),
        "volumes": volumes,
    }


# --- HTTP -----------------------------------------------------------------------------------

def api_base(domain: str) -> str:
    base = domain.strip().rstrip("/")
    if base.endswith(API_VERSION_SUFFIX):
        base = base[: -len(API_VERSION_SUFFIX)]
    if not base.startswith(("http://", "https://")):
        base = f"http://{base}"
    return base + API_VERSION_SUFFIX


def _is_loopback(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").strip("[]")
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def call_api(method: str, url: str, timeout: float, body: dict | None = None) -> dict:
    """Send one request (never retried: a repeated POST could create a second sandbox).
    Raises ApiError for HTTP errors and OSError or HTTPException when the result is unknown."""
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    api_key = os.environ.get(ENV_API_KEY)
    if api_key:
        headers[API_KEY_HEADER] = api_key
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    # A proxy from HTTP_PROXY must not answer for a server on this machine.
    handlers = [urllib.request.ProxyHandler({})] if _is_loopback(url) else []
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", "replace")[:500]
        raise ApiError(f"HTTP {err.code} from {method} {url}: {detail}") from err


def wait_until_running(base: str, sandbox_id: str, timeout: float) -> str:
    """Poll the sandbox until it is Running, has failed, or the time is up. Returns the last state."""
    deadline = time.monotonic() + timeout
    state = "unknown"
    while True:
        try:
            info = call_api("GET", f"{base}/sandboxes/{urllib.parse.quote(sandbox_id)}", timeout=10)
            state = str((info.get("status") or {}).get("state", "unknown"))
        except (ApiError, OSError, http.client.HTTPException, ValueError):
            pass  # keep polling until the deadline; the sandbox exists either way
        if state == "Running" or state in FAILED_STATES or time.monotonic() >= deadline:
            return state
        time.sleep(POLL_INTERVAL_SECONDS)


# --- main -----------------------------------------------------------------------------------

def report_unknown_result(err: BaseException, purpose: str) -> int:
    print(f"result unknown: {type(err).__name__}: {err}")
    print("The server may still be creating the sandbox. Before retrying, call sandbox_list with "
          f'filter {{"metadata": {{"created-by": "agent", "purpose": "{purpose}"}}}}.')
    return EXIT_NOT_CREATED


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    payload = build_payload(args)
    if args.dry_run:
        print(json.dumps(payload, indent=2))
        return EXIT_RUNNING
    base = api_base(args.domain or os.environ.get(ENV_DOMAIN) or DEFAULT_DOMAIN)
    try:
        created = call_api("POST", f"{base}/sandboxes", timeout=args.ready_timeout, body=payload)
    except ApiError as err:
        print(f"not created: {err}")
        return EXIT_NOT_CREATED
    except (OSError, http.client.HTTPException, ValueError) as err:
        return report_unknown_result(err, args.purpose)
    sandbox_id = created.get("id")
    if not isinstance(sandbox_id, str) or not sandbox_id:
        return report_unknown_result(ValueError(f"no id in response: {created}"), args.purpose)

    state = wait_until_running(base, sandbox_id, args.ready_timeout)
    print(f"sandbox_id: {sandbox_id}")
    print(f"state: {state}")
    if state != "Running":
        print("The sandbox did not reach Running. Check it with sandbox_get_info; delete it with "
              "sandbox_kill if it is not needed.")
        return EXIT_NOT_RUNNING
    print(f"cache: volume {args.volume} at {CACHE_ROOT}")
    print("next: call sandbox_connect with this sandbox_id, then run commands in it.")
    return EXIT_RUNNING


if __name__ == "__main__":
    sys.exit(main())
