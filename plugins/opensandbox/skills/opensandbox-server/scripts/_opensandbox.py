"""Shared helpers for the opensandbox-server scripts. Standard library only.

Not run directly: check_server.py and check_mcp.py import it.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

# Same variables, default and header the opensandbox SDK and opensandbox-mcp use.
ENV_DOMAIN = "OPEN_SANDBOX_DOMAIN"
ENV_API_KEY = "OPEN_SANDBOX_API_KEY"
DEFAULT_DOMAIN = "localhost:8080"
API_KEY_HEADER = "OPEN-SANDBOX-API-KEY"
API_VERSION_SUFFIX = "/v1"
# The cheapest call that needs the API key: one page of one sandbox.
API_PROBE_PATH = f"{API_VERSION_SUFFIX}/sandboxes?page=1&pageSize=1"
AUTH_FAILED_STATUSES = (401, 403)

REQUEST_TIMEOUT_SECONDS = 10.0  # long enough for a remote server
RESET_RETRIES = 6
RESET_RETRY_DELAY_SECONDS = 0.1  # doubles after each reset
KILL_POLL_SECONDS = 0.1
BODY_PREVIEW_CHARS = 200
MIN_VALID_PID = 2  # 0 and 1 mean "own process group" and "every process" to kill APIs

Which = Callable[[str], "str | None"]


@dataclass(frozen=True)
class Check:
    ok: bool
    detail: str
    unauthorized: bool = False  # the server answered but refused the API key


@dataclass(frozen=True)
class CommandResult:
    returncode: int | None  # None: could not start, or killed after the timeout
    output: str


def use_line_buffering() -> None:
    """Print each line at once, even when the agent reads stdout through a pipe."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(line_buffering=True)


# --- addresses ------------------------------------------------------------------------------

def is_loopback_host(host: str) -> bool:
    host = host.strip().strip("[]")
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def resolve_domain(explicit: str | None = None, env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    return explicit or env.get(ENV_DOMAIN) or DEFAULT_DOMAIN


def resolve_api_key(env: Mapping[str, str] | None = None) -> str | None:
    env = os.environ if env is None else env
    # A trailing newline (setx, .env files with CRLF) would make the header invalid.
    return (env.get(ENV_API_KEY) or "").strip() or None


def base_url(domain: str) -> str:
    """The server's root URL, as the SDK builds it: http:// unless a scheme is given, no /v1."""
    base = domain.strip().rstrip("/")
    if base.endswith(API_VERSION_SUFFIX):
        base = base[: -len(API_VERSION_SUFFIX)]
    if not base.lower().startswith(("http://", "https://")):
        base = f"http://{base}"
    return base


def health_url(domain: str) -> str:
    return f"{base_url(domain)}/health"


def api_probe_url(domain: str) -> str:
    return f"{base_url(domain)}{API_PROBE_PATH}"


def url_host(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return ""


def sends_key_in_clear(url: str) -> bool:
    """True for plain http to another machine: an API key would cross the network unencrypted."""
    return url.lower().startswith("http://") and not is_loopback_host(url_host(url))


# --- requests -------------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Report a redirect instead of following it, so the API key never goes to another URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001 (urllib API)
        return None


def _opener_for(url: str) -> urllib.request.OpenerDirector:
    handlers: list[urllib.request.BaseHandler] = [_NoRedirect()]
    # A proxy from HTTP_PROXY must not answer for a server on this machine.
    if is_loopback_host(url_host(url)):
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


_RESET_ERRORS = (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)


def _is_connection_reset(err: BaseException) -> bool:
    """A connection dropped by the peer, which a retry can fix (unlike a refused one)."""
    reason = getattr(err, "reason", err)
    return isinstance(reason, _RESET_ERRORS) or isinstance(err, _RESET_ERRORS)


def _fetch(url: str, timeout: float, headers: Mapping[str, str] | None = None) -> str:
    """GET url and return the body, retrying a reset connection (seen on Windows loopback).
    Refused connections, timeouts and HTTP errors (redirects included) are raised at once."""
    opener = _opener_for(url)
    request = urllib.request.Request(url, headers=dict(headers or {}))
    for attempt in range(1, RESET_RETRIES + 1):
        try:
            with opener.open(request, timeout=timeout) as response:
                return response.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as err:
            if isinstance(err, urllib.error.HTTPError) or not _is_connection_reset(err) or attempt == RESET_RETRIES:
                raise
            time.sleep(RESET_RETRY_DELAY_SECONDS * 2 ** (attempt - 1))
    raise AssertionError("unreachable")


def _printable(text: str) -> str:
    """Server-sent text with control characters replaced, so it cannot fake output lines."""
    return "".join(ch if ch.isprintable() else "?" for ch in text)


def _http_error_detail(err: urllib.error.HTTPError, url: str) -> str:
    location = err.headers.get("Location") if err.headers else None
    if location:
        return f"HTTP {err.code} from {url}, redirecting to {_printable(location)}"
    return f"HTTP {err.code} from {url}"


def _get(url: str, timeout: float, headers: Mapping[str, str] | None = None) -> tuple[str | None, Check | None]:
    """(body, None) on success, or (None, a failed Check) that says why."""
    try:
        return _fetch(url, timeout, headers), None
    except urllib.error.HTTPError as err:
        return None, Check(False, _http_error_detail(err, url), unauthorized=err.code in AUTH_FAILED_STATUSES)
    except (urllib.error.URLError, OSError) as err:
        reason = getattr(err, "reason", err)
        return None, Check(False, f"cannot reach {url} ({reason})")
    except http.client.HTTPException as err:
        return None, Check(False, f"bad address or response for {url} ({type(err).__name__}: {_printable(str(err))})")
    except ValueError:
        # Never show the message: for a bad header it holds the API key.
        return None, Check(False, f"the address or the API key cannot be used in a request to {url}")


def check_health(url: str, timeout: float = REQUEST_TIMEOUT_SECONDS) -> Check:
    """GET /health, which needs no API key; ok when it reports {"status": "healthy"}."""
    body, failure = _get(url, timeout)
    if failure is not None:
        return failure
    try:
        status = json.loads(body).get("status")
    except (json.JSONDecodeError, AttributeError):
        return Check(False, f"unexpected response from {url}: {_printable(body[:BODY_PREVIEW_CHARS])}")
    return Check(status == "healthy", f"{url} reports status {_printable(repr(status))}")


def check_api(url: str, api_key: str | None, timeout: float = REQUEST_TIMEOUT_SECONDS) -> Check:
    """List one sandbox with the API key, as the SDK and opensandbox-mcp send it. The key itself
    never appears in the result."""
    headers = {API_KEY_HEADER: api_key} if api_key else None
    body, failure = _get(url, timeout, headers)
    if failure is not None:
        return failure
    try:
        is_listing = isinstance(json.loads(body), dict)
    except json.JSONDecodeError:
        is_listing = False
    if not is_listing:
        return Check(False, f"unexpected response from {url}: {_printable(body[:BODY_PREVIEW_CHARS])}")
    return Check(True, f"{url} accepted the request")


# --- processes (check_mcp.py runs opensandbox-mcp --help) ------------------------------------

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


def _windows_process_alive(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD()
        return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))) and exit_code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def _linux_stat_fields(pid: int) -> list[str] | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    return stat[stat.rfind(")") + 2:].split()  # fields from "state" on; the name may hold spaces


def _ps_state(pid: int) -> str | None:
    try:
        result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], stdin=subprocess.DEVNULL,  # noqa: S603,S607
                                capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    value = result.stdout.strip()
    return value if result.returncode == 0 and value else None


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
    state = fields[0] if fields else (_ps_state(pid) if sys.platform == "darwin" else None)
    return not (state or "").startswith("Z")


def is_process_alive(pid: int) -> bool:
    if pid < MIN_VALID_PID:
        return False
    # Never use os.kill(pid, 0) on Windows: signal 0 is CTRL_C_EVENT there.
    return _windows_process_alive(pid) if sys.platform == "win32" else _posix_process_alive(pid)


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
