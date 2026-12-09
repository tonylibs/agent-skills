#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Start a local OpenSandbox server in the background, run through uv, and wait until it is healthy.

Usage: uv run scripts/start_server.py [--config PATH] [--allow-no-api-key] [--wait SECONDS]

Steps: return at once if a server already answers; wait for a server this script started earlier;
check Docker and uv; create the config with `opensandbox-server init-config --example docker` if
it is missing; start the server detached, logging to ~/.opensandbox-skill/server.log; wait for
/health; pull the execd image every sandbox needs.

Exit codes:
  0  running (started now or already)
  1  failed (the reason and the end of the server log are printed)
  2  a prerequisite is missing (Docker not running, uv not installed)
  3  needs the user's consent: the config has no api_key (see --allow-no-api-key)
  4  still starting after --wait seconds; run the script again to keep waiting
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

import _opensandbox as osb

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_MISSING_PREREQ = 2
EXIT_NEEDS_CONSENT = 3
EXIT_STILL_STARTING = 4

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
MAX_PORT = 65535
DEFAULT_WAIT_SECONDS = 90  # stays under common agent tool timeouts; exit 4 means "run me again"
DOCKER_TIMEOUT_SECONDS = 20
IMAGE_PULL_TIMEOUT_SECONDS = 600
INIT_CONFIG_TIMEOUT_SECONDS = 300
LOG_TAIL_LINES = 30
# opensandbox-server asks for confirmation when no api_key is set; this variable answers it.
ENV_INSECURE_ACK = "OPENSANDBOX_INSECURE_SERVER"
WILDCARD_HOSTS = frozenset({"0.0.0.0", "::", ""})  # noqa: S104 (we only compare against these)
PUBLISH_HOST_COMMENTED = re.compile(r'^#\s*(publish_host\s*=\s*"127\.0\.0\.1")\s*$', re.MULTILINE)


class ConfigError(Exception):
    """The server config cannot be read or has a wrong value."""


@dataclass(frozen=True)
class ServerSettings:
    host: str
    port: int
    api_key: str | None
    execd_image: str | None = None
    publish_host: str | None = None

    @property
    def health_domain(self) -> str:
        host = DEFAULT_HOST if self.host in WILDCARD_HOSTS else self.host
        return f"{osb.format_host(host)}:{self.port}"


def _table(data: dict, name: str) -> dict:
    value = data.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{name}] must be a table")
    return value


def _optional_str(table: dict, key: str, section: str) -> str | None:
    value = table.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ConfigError(f"[{section}] {key} must be a string")
    return value


def read_server_settings(config_text: str) -> ServerSettings:
    try:
        data = tomllib.loads(config_text)
    except tomllib.TOMLDecodeError as err:
        raise ConfigError(f"invalid TOML: {err}") from err
    server, runtime, docker = _table(data, "server"), _table(data, "runtime"), _table(data, "docker")
    port = server.get("port", DEFAULT_PORT)
    if type(port) is not int or not 1 <= port <= MAX_PORT:
        raise ConfigError(f"[server] port must be a number from 1 to {MAX_PORT}, not {port!r}")
    return ServerSettings(
        host=_optional_str(server, "host", "server") or DEFAULT_HOST,
        port=port,
        api_key=_optional_str(server, "api_key", "server"),
        execd_image=_optional_str(runtime, "execd_image", "runtime"),
        publish_host=_optional_str(docker, "publish_host", "docker"),
    )


def load_settings(config_path: Path) -> ServerSettings:
    try:
        text = config_path.read_text(encoding="utf-8-sig")  # tolerates the BOM Windows editors add
    except (OSError, UnicodeError) as err:
        raise ConfigError(f"cannot read it: {err}") from err
    return read_server_settings(text)


def harden_new_config(text: str) -> tuple[str, bool]:
    """Publish sandbox ports on 127.0.0.1 only, instead of every network interface."""
    hardened, count = PUBLISH_HOST_COMMENTED.subn(r"\1", text)
    return hardened, count > 0


def exposed_ports_note(settings: ServerSettings, config_path: Path) -> str | None:
    if settings.publish_host and osb.is_loopback_host(settings.publish_host):
        return None
    return (f"Note: [docker] publish_host in {config_path} is not 127.0.0.1, so sandbox ports are "
            "reachable from other machines. Tell the user; setting publish_host = \"127.0.0.1\" fixes it.")


def api_key_problem(settings: ServerSettings, *, allow_no_api_key: bool) -> str | None:
    if settings.api_key:
        return None
    if not osb.is_loopback_host(settings.host):
        return (
            f"The server would listen on {settings.host}, reachable from other machines, with no api_key. "
            "Set api_key under [server] in the config, or set host to 127.0.0.1. Not starting."
        )
    if allow_no_api_key:
        return None
    return (
        "The config has no api_key under [server]. opensandbox-server will only start without one "
        f"after an explicit OK. It listens on {settings.host} only, so other machines cannot reach it.\n"
        "Ask the user. If they agree, rerun with --allow-no-api-key. Otherwise add api_key to the "
        f"config and set {osb.ENV_API_KEY} for opensandbox-mcp."
    )


def run_docker(args: list[str], timeout: float) -> osb.CommandResult:
    return osb.run_captured(["docker", *args], timeout)


def check_docker() -> str | None:
    """None when the Docker daemon answers, else a message for the user."""
    result = run_docker(["info", "--format", "{{.ServerVersion}}"], DOCKER_TIMEOUT_SECONDS)
    if result.returncode == 0:
        return None
    if result.returncode is None:
        return f"Docker is not installed or did not answer within {DOCKER_TIMEOUT_SECONDS}s: {result.output.strip()}"
    return f"Docker is not running: {result.output.strip()}"


def ensure_image(image: str) -> str | None:
    """Pull image if Docker does not have it yet. None on success, else a warning.

    Every sandbox needs the execd image. Pulling it during the first sandbox_create takes longer
    than opensandbox-mcp waits, and the sandbox is then created without the agent getting its id.
    """
    if run_docker(["image", "inspect", image], DOCKER_TIMEOUT_SECONDS).returncode == 0:
        return None
    print(f"Pulling {image} (needed by every sandbox; one time only, can take minutes)...")
    if run_docker(["pull", image], IMAGE_PULL_TIMEOUT_SECONDS).returncode == 0:
        return None
    return f"Warning: could not pull {image}. Run `docker pull {image}` before creating sandboxes."


def after_running(settings: ServerSettings | None) -> None:
    """Notes and preparation once a server answers."""
    if settings is None:
        return
    if settings.health_domain not in (osb.DEFAULT_DOMAIN, f"{DEFAULT_HOST}:{DEFAULT_PORT}"):
        print(f"Note: opensandbox-mcp must use --domain {settings.health_domain} (or set {osb.ENV_DOMAIN}).")
    warning = ensure_image(settings.execd_image) if settings.execd_image else None
    if warning:
        print(warning)


def create_config(command: list[str], config_path: Path) -> str | None:
    """Create a Docker config at config_path. None on success, else an error message."""
    try:
        config_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        return f"cannot create {config_path.parent}: {err}"
    result = osb.run_captured([*command, "init-config", str(config_path), "--example", "docker"],
                              INIT_CONFIG_TIMEOUT_SECONDS)
    if result.returncode != 0 or not config_path.exists():
        return f"init-config failed:\n{result.output}"
    try:
        hardened, changed = harden_new_config(config_path.read_text(encoding="utf-8-sig"))
        if changed:
            config_path.write_text(hardened, encoding="utf-8")
    except (OSError, UnicodeError) as err:
        return f"cannot update {config_path}: {err}"
    detail = "sandbox ports published on 127.0.0.1 only" if changed else "could not set publish_host; check it"
    print(f"Created {config_path} (Docker runtime; {detail}).")
    return None


def wait_until_healthy(pid: int, url: str, wait_seconds: float) -> str:
    """'healthy', 'exited' (our process is gone) or 'timeout'. A healthy answer only counts
    while our process is alive: otherwise something else answers on that port."""
    deadline = time.monotonic() + wait_seconds
    while True:
        alive = osb.is_process_alive(pid)
        if not alive:
            return "exited"
        if osb.check_health(url).healthy and osb.is_process_alive(pid):
            return "healthy"
        if time.monotonic() >= deadline:
            return "timeout"
        time.sleep(osb.POLL_INTERVAL_SECONDS)


def report_outcome(pid: int, url: str, wait_seconds: float, settings: ServerSettings | None,
                   *, label: str = "started") -> int:
    log_path = osb.state_dir() / osb.LOG_FILE
    outcome = wait_until_healthy(pid, url, wait_seconds)
    if outcome == "healthy":
        print(f"{label}: {url} is healthy (pid {pid}, log {log_path})")
        after_running(settings)
        return EXIT_OK
    if outcome == "timeout":
        print(f"still starting after {wait_seconds:.0f}s (pid {pid}). The first run downloads packages. "
              f"Run start_server.py again to keep waiting. Log: {log_path}")
        return EXIT_STILL_STARTING
    osb.remove_pid_record()
    if osb.check_health(url).healthy:
        print(f"failed: another program already answers on {url}, so the new server exited. "
              "Use that server, or stop it and run start_server.py again.")
    else:
        print(f"failed: the server process exited. End of {log_path}:")
    print(osb.tail(log_path, LOG_TAIL_LINES))
    return EXIT_FAILED


def launch(command: list[str], config_path: Path, settings: ServerSettings, wait_seconds: float) -> int:
    log_path = osb.state_dir() / osb.LOG_FILE
    env = {**os.environ, **({} if settings.api_key else {ENV_INSECURE_ACK: "YES"})}
    url = osb.health_url(settings.health_domain)
    try:
        pid = osb.start_detached([*command, "--config", str(config_path)], log_path, env)
    except OSError as err:
        print(f"failed: cannot start {command[0]}: {err}")
        return EXIT_FAILED
    try:
        osb.write_pid_record(osb.PidRecord(pid=pid, config=str(config_path), url=url,
                                           started=osb.process_start_marker(pid)))
    except OSError as err:
        osb.kill_process_tree(pid)
        print(f"failed: cannot write {osb.state_dir() / osb.PID_FILE}: {err}")
        return EXIT_FAILED
    return report_outcome(pid, url, wait_seconds, settings)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Start a local OpenSandbox server through uv.")
    parser.add_argument("--config", help=f"config file (default: ${osb.ENV_CONFIG} or ~/{osb.DEFAULT_CONFIG_NAME})")
    parser.add_argument("--allow-no-api-key", action="store_true",
                        help="start a server with no api_key; only after the user agrees, loopback hosts only")
    parser.add_argument("--wait", type=float, default=DEFAULT_WAIT_SECONDS, help="seconds to wait for /health")
    return parser.parse_args(argv)


def config_failure(config_path: Path, err: ConfigError) -> int:
    print(f"failed: config {config_path}: {err}")
    return EXIT_FAILED


def main(argv: list[str] | None = None) -> int:
    osb.use_line_buffering()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    config_path = osb.resolve_config_path(args.config)
    try:
        settings = load_settings(config_path) if config_path.exists() else None
    except ConfigError as err:
        return config_failure(config_path, err)

    record = osb.read_pid_record()
    if record is not None and osb.is_same_process(record):
        print(f"A server started earlier is running (pid {record.pid}); waiting for {record.url}.")
        return report_outcome(record.pid, record.url, args.wait, settings, label="running")
    osb.remove_pid_record()

    url = osb.health_url(settings.health_domain if settings else f"{DEFAULT_HOST}:{DEFAULT_PORT}")
    existing = osb.check_health(url)
    if existing.healthy:
        print(f"already running: {existing.detail}")
        note = exposed_ports_note(settings, config_path) if settings else None
        if note:
            print(note)
        after_running(settings)
        return EXIT_OK

    docker_problem = check_docker()
    if docker_problem:
        print(docker_problem)
        return EXIT_MISSING_PREREQ
    command = osb.server_command()
    if command is None:
        print("uv is not installed (no `uvx` command). Install it: https://docs.astral.sh/uv/getting-started/installation/")
        return EXIT_MISSING_PREREQ

    if settings is None:
        error = create_config(command, config_path)
        if error:
            print(f"failed: {error}")
            return EXIT_FAILED
        try:
            settings = load_settings(config_path)
        except ConfigError as err:
            return config_failure(config_path, err)
    else:
        note = exposed_ports_note(settings, config_path)
        if note:
            print(note)

    problem = api_key_problem(settings, allow_no_api_key=args.allow_no_api_key)
    if problem:
        print(problem)
        return EXIT_NEEDS_CONSENT
    return launch(command, config_path, settings, args.wait)


if __name__ == "__main__":
    sys.exit(main())
