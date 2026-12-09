"""Shared helpers for the opensandbox-server scripts. Standard library only.

Not run directly: check_server.py, start_server.py, stop_server.py and check_mcp.py import it.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

# Same variable and default the opensandbox SDK and opensandbox-mcp use.
ENV_DOMAIN = "OPEN_SANDBOX_DOMAIN"
ENV_API_KEY = "OPEN_SANDBOX_API_KEY"
DEFAULT_DOMAIN = "localhost:8080"
# Same variable opensandbox-server reads for its config file.
ENV_CONFIG = "SANDBOX_CONFIG_PATH"
DEFAULT_CONFIG_NAME = ".sandbox.toml"
# Where these scripts keep the pid and log of a server they started.
ENV_STATE_DIR = "OPENSANDBOX_SKILL_STATE_DIR"
DEFAULT_STATE_DIR_NAME = ".opensandbox-skill"
PID_FILE = "server.pid"
LOG_FILE = "server.log"

HEALTH_TIMEOUT_SECONDS = 3.0
RESET_RETRIES = 3
RESET_RETRY_DELAY_SECONDS = 0.1
POLL_INTERVAL_SECONDS = 0.5
KILL_POLL_SECONDS = 0.1
API_VERSION_SUFFIX = "/v1"
MIN_VALID_PID = 2  # 0 and 1 mean "own process group" and "every process" to kill APIs

Which = Callable[[str], "str | None"]


@dataclass(frozen=True)
class Health:
    healthy: bool
    detail: str


@dataclass(frozen=True)
class PidRecord:
    pid: int
    config: str
    url: str
    started: str | None = None  # process start time, to tell our process from a reused pid


@dataclass(frozen=True)
class CommandResult:
    returncode: int | None  # None: could not start, or killed after the timeout
    output: str


def use_line_buffering() -> None:
    """Print each line at once, even when the agent reads stdout through a pipe."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(line_buffering=True)


# --- addresses and health -------------------------------------------------------------------

def is_loopback_host(host: str) -> bool:
    host = host.strip().strip("[]")
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def format_host(host: str) -> str:
    """Bracket a bare IPv6 address so it can go into host:port and URLs."""
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def resolve_domain(explicit: str | None = None, env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    return explicit or env.get(ENV_DOMAIN) or DEFAULT_DOMAIN


def health_url(domain: str) -> str:
    base = domain.strip().rstrip("/")
    if base.endswith(API_VERSION_SUFFIX):
        base = base[: -len(API_VERSION_SUFFIX)]
    if not base.startswith(("http://", "https://")):
        base = f"http://{base}"
    return f"{base}/health"


def url_host(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return ""


def _opener_for(url: str) -> urllib.request.OpenerDirector:
    # A proxy from HTTP_PROXY must not answer for a server on this machine.
    if is_loopback_host(url_host(url)):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def _is_connection_reset(err: BaseException) -> bool:
    reason = getattr(err, "reason", err)
    return isinstance(reason, ConnectionResetError) or isinstance(err, ConnectionResetError)


def _fetch(url: str, timeout: float) -> str:
    """GET url and return the body, retrying a reset connection (seen on Windows loopback and
    while a server starts up). Refused connections and HTTP errors are raised at once."""
    opener = _opener_for(url)
    for attempt in range(1, RESET_RETRIES + 1):
        try:
            with opener.open(url, timeout=timeout) as response:
                return response.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as err:
            if isinstance(err, urllib.error.HTTPError) or not _is_connection_reset(err) or attempt == RESET_RETRIES:
                raise
            time.sleep(RESET_RETRY_DELAY_SECONDS)
    raise AssertionError("unreachable")


def check_health(url: str, timeout: float = HEALTH_TIMEOUT_SECONDS) -> Health:
    try:
        body = _fetch(url, timeout)
    except urllib.error.HTTPError as err:
        return Health(False, f"HTTP {err.code} from {url}")
    except (urllib.error.URLError, OSError) as err:
        reason = getattr(err, "reason", err)
        return Health(False, f"cannot reach {url} ({reason})")
    except (http.client.HTTPException, ValueError) as err:
        return Health(False, f"bad address or response for {url} ({type(err).__name__}: {err})")
    try:
        status = json.loads(body).get("status")
    except (json.JSONDecodeError, AttributeError):
        return Health(False, f"unexpected response from {url}: {body[:200]}")
    return Health(status == "healthy", f"{url} reports status {status!r}")


# --- files ----------------------------------------------------------------------------------

def resolve_config_path(explicit: str | None = None, env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    value = explicit or env.get(ENV_CONFIG)
    return Path(value).expanduser() if value else Path.home() / DEFAULT_CONFIG_NAME


def state_dir(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    value = env.get(ENV_STATE_DIR)
    return Path(value).expanduser() if value else Path.home() / DEFAULT_STATE_DIR_NAME


def write_pid_record(record: PidRecord) -> None:
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / PID_FILE).write_text(json.dumps(asdict(record)), encoding="utf-8")


def read_pid_record() -> PidRecord | None:
    """The record of the server start_server.py started, or None if missing or unusable."""
    try:
        data = json.loads((state_dir() / PID_FILE).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    pid, started = data.get("pid"), data.get("started")
    if type(pid) is not int or pid < MIN_VALID_PID or not isinstance(started, (str, type(None))):
        return None
    return PidRecord(pid=pid, config=str(data.get("config", "")), url=str(data.get("url", "")), started=started)


def remove_pid_record() -> None:
    try:
        (state_dir() / PID_FILE).unlink(missing_ok=True)
    except OSError:
        pass


def tail(path: Path, lines: int = 20) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def server_command(which: Which = shutil.which) -> list[str] | None:
    """Command that runs opensandbox-server: an installed one first, else through uvx."""
    installed = which("opensandbox-server")
    if installed:
        return [installed]
    uvx = which("uvx")
    return [uvx, "opensandbox-server"] if uvx else None


# --- processes ------------------------------------------------------------------------------

def _new_group_options() -> dict:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS}
    return {"start_new_session": True}


def start_detached(command: list[str], log_path: Path, env: Mapping[str, str] | None = None) -> int:
    """Start a process that keeps running after this script exits. Its output replaces log_path."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "wb") as log:
        process = subprocess.Popen(  # noqa: S603
            command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            env=dict(env) if env is not None else None, **_new_group_options(),
        )
    return process.pid


def run_captured(command: list[str], timeout: float) -> CommandResult:
    """Run a command with no stdin and output in a temp file (pipes can hang on Windows when a
    grandchild keeps them open). On timeout the whole process tree is killed."""
    with tempfile.TemporaryFile() as output:
        try:
            options = {} if sys.platform == "win32" else {"start_new_session": True}
            process = subprocess.Popen(  # noqa: S603
                command, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, **options,
            )
        except OSError as err:
            return CommandResult(None, f"cannot run {command[0]}: {err}")
        try:
            returncode: int | None = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_process_tree(process.pid, timeout=10)
            process.wait()
            returncode = None
        output.seek(0)
        text = output.read().decode("utf-8", "replace")
    return CommandResult(returncode, text if returncode is not None else f"timed out after {timeout:.0f}s\n{text}")


def _windows_process_handle_info(pid: int) -> tuple[bool, str | None]:
    """(alive, creation time) of a Windows process."""
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return False, None
    try:
        exit_code = wintypes.DWORD()
        alive = bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))) and exit_code.value == still_active
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return alive, None
        created = times[0]
        return alive, str((created.dwHighDateTime << 32) | created.dwLowDateTime)
    finally:
        kernel32.CloseHandle(handle)


def _linux_stat_fields(pid: int) -> list[str] | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    return stat[stat.rfind(")") + 2:].split()  # fields from "state" on; the name may hold spaces


def _ps_field(pid: int, field: str) -> str | None:
    result = run_captured(["ps", "-o", f"{field}=", "-p", str(pid)], timeout=5)
    value = result.output.strip()
    return value if result.returncode == 0 and value else None


def process_start_marker(pid: int) -> str | None:
    """A value that changes when the pid is reused by another process, or None if unknown."""
    if sys.platform == "win32":
        return _windows_process_handle_info(pid)[1]
    fields = _linux_stat_fields(pid)
    if fields is not None:
        return fields[19] if len(fields) > 19 else None  # field 22 (starttime) of /proc/<pid>/stat
    return _ps_field(pid, "lstart")


def _posix_process_alive(pid: int) -> bool:
    try:
        finished_pid, _ = os.waitpid(pid, os.WNOHANG)  # reaps our own exited children
        if finished_pid == pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie still answers kill(pid, 0) but is dead.
    fields = _linux_stat_fields(pid)
    state = fields[0] if fields else (_ps_field(pid, "stat") if sys.platform == "darwin" else None)
    return not (state or "").startswith("Z")


def is_process_alive(pid: int) -> bool:
    if pid < MIN_VALID_PID:
        return False
    # Never use os.kill(pid, 0) on Windows: signal 0 is CTRL_C_EVENT there.
    return _windows_process_handle_info(pid)[0] if sys.platform == "win32" else _posix_process_alive(pid)


def is_same_process(record: PidRecord) -> bool:
    """True if record.pid is alive and is still the process the record was written for."""
    if not is_process_alive(record.pid):
        return False
    if record.started is None:
        return True
    current = process_start_marker(record.pid)
    return current is None or current == record.started


def _wait_until_dead(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not is_process_alive(pid):
            return True
        time.sleep(KILL_POLL_SECONDS)
    return not is_process_alive(pid)


def _posix_signal_tree(pid: int, sig: int) -> bool | None:
    """Signal pid's process group if pid leads it, else pid alone.
    True: process gone; False: not allowed; None: signal sent."""
    try:
        if os.getpgid(pid) == pid:
            os.killpg(pid, sig)
        else:
            os.kill(pid, sig)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return None


def kill_process_tree(pid: int, timeout: float = 15.0) -> bool:
    """Stop a process and everything it started. True when it is gone."""
    if pid < MIN_VALID_PID:
        raise ValueError(f"refusing to kill pid {pid}")
    if not is_process_alive(pid):
        return True
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdin=subprocess.DEVNULL,  # noqa: S603,S607
                           capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.SubprocessError):
            return False
        return _wait_until_dead(pid, timeout)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        sent = _posix_signal_tree(pid, sig)
        if sent is not None:
            return sent
        if _wait_until_dead(pid, timeout):
            return True
    return False
