#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Check whether an OpenSandbox server answers GET /health with {"status": "healthy"}.

Usage: uv run scripts/check_server.py [--domain HOST:PORT] [--timeout SECONDS]

The domain defaults to $OPEN_SANDBOX_DOMAIN, then localhost:8080 (what opensandbox-mcp uses).
Exit codes: 0 healthy, 1 not running or not healthy.
"""
from __future__ import annotations

import argparse
import sys

import _opensandbox as osb

EXIT_HEALTHY = 0
EXIT_NOT_HEALTHY = 1


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Check an OpenSandbox server's /health endpoint.")
    parser.add_argument("--domain", help=f"host:port or URL (default: ${osb.ENV_DOMAIN} or {osb.DEFAULT_DOMAIN})")
    parser.add_argument("--timeout", type=float, default=osb.HEALTH_TIMEOUT_SECONDS, help="seconds to wait")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    osb.use_line_buffering()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    url = osb.health_url(osb.resolve_domain(args.domain))
    result = osb.check_health(url, timeout=args.timeout)
    if result.healthy:
        print(f"healthy: {result.detail}")
        return EXIT_HEALTHY
    print(f"not healthy: {result.detail}")
    if osb.is_loopback_host(osb.url_host(url)):
        print("To start a local server: uv run <this-skill-folder>/scripts/start_server.py")
    return EXIT_NOT_HEALTHY


if __name__ == "__main__":
    sys.exit(main())
