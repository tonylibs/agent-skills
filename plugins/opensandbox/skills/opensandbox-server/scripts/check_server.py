#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Check that an OpenSandbox server is reachable and accepts this agent's API key.

Usage: uv run scripts/check_server.py [--domain HOST:PORT|URL] [--timeout SECONDS]

The server is set up and run by the user (native binary, container, or remote deployment); this
script never starts or changes it. It reads the address the way the SDK and opensandbox-mcp do:
--domain, then $OPEN_SANDBOX_DOMAIN, then localhost:8080. The API key comes only from
$OPEN_SANDBOX_API_KEY and is never printed.

Steps: GET /health (needs no key), then GET /v1/sandboxes with one result (needs the key when the
server has one). Redirects are reported, not followed.

Exit codes:
  0  ready: healthy and the API accepted a request
  1  not reachable, not healthy, refused /health, or not an OpenSandbox server
  2  reachable, but the API refused the key (missing or wrong $OPEN_SANDBOX_API_KEY)
"""
from __future__ import annotations

import argparse
import os
import sys

import _opensandbox as osb

EXIT_READY = 0
EXIT_UNREACHABLE = 1
EXIT_KEY_REFUSED = 2


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Check that an OpenSandbox server is reachable.")
    parser.add_argument("--domain", help=f"host:port or URL (default: ${osb.ENV_DOMAIN} or {osb.DEFAULT_DOMAIN})")
    parser.add_argument("--timeout", type=float, default=osb.REQUEST_TIMEOUT_SECONDS,
                        help="seconds to wait for each request (default: %(default)s)")
    return parser.parse_args(argv)


def address_source(explicit: str | None) -> str:
    if explicit:
        return "--domain"
    return f"${osb.ENV_DOMAIN}" if os.environ.get(osb.ENV_DOMAIN) else "the default"


def report_unreachable(detail: str, domain: str, source: str) -> int:
    print(f"not reachable: {detail}")
    print(f"Address used: {domain} (from {source}). The user runs this server; do not try to start it.")
    print(f"Ask the user to check that it is running and reachable from this machine, or to set "
          f"{osb.ENV_DOMAIN} to its address.")
    return EXIT_UNREACHABLE


def report_health_refused(detail: str) -> int:
    print(f"access refused: {detail}")
    print("The server, or a gateway in front of it, refused /health, which needs no API key. "
          "Ask the user how this machine is allowed to reach the server (VPN, gateway login, allow list).")
    return EXIT_UNREACHABLE


def report_key_refused(detail: str, has_key: bool) -> int:
    print(f"API key refused: {detail}")
    state = "is set but the server refused it" if has_key else "is not set"
    print(f"{osb.ENV_API_KEY} {state}. Ask the user to set it in the environment the agent and "
          "opensandbox-mcp start from. Never ask for the key in chat.")
    return EXIT_KEY_REFUSED


def main(argv: list[str] | None = None) -> int:
    osb.use_line_buffering()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    domain = osb.resolve_domain(args.domain)
    source = address_source(args.domain)
    api_key = osb.resolve_api_key()

    health = osb.check_health(osb.health_url(domain), timeout=args.timeout)
    if health.unauthorized:
        return report_health_refused(health.detail)
    if not health.ok:
        return report_unreachable(health.detail, domain, source)

    probe_url = osb.api_probe_url(domain)
    if api_key and osb.sends_key_in_clear(probe_url):
        print(f"warning: {probe_url} is plain http to another machine, so the API key crosses the "
              "network unencrypted. Tell the user; an https:// address avoids it.")
    api = osb.check_api(probe_url, api_key, timeout=args.timeout)
    if api.unauthorized:
        return report_key_refused(api.detail, api_key is not None)
    if not api.ok:
        return report_unreachable(f"/health is fine but the API failed: {api.detail}", domain, source)

    key_note = f"{osb.ENV_API_KEY} set" if api_key else f"no {osb.ENV_API_KEY}"
    print(f"ready: {health.detail}; {api.detail} ({key_note}).")
    return EXIT_READY


if __name__ == "__main__":
    sys.exit(main())
