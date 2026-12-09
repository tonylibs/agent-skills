#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Check that opensandbox-mcp can run, and print how to register it with an agent.

Usage: uv run scripts/check_mcp.py [--domain HOST:PORT]

Exit codes: 0 opensandbox-mcp runs, 1 it cannot run (uv missing or install failed).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys

import _opensandbox as osb

EXIT_OK = 0
EXIT_NOT_AVAILABLE = 1
SERVER_NAME = "opensandbox"
RUN_TIMEOUT_SECONDS = 300  # the first uvx run downloads the package
# opensandbox-mcp waits 30 s per request by default; starting a sandbox container can take longer.
REQUEST_TIMEOUT_SECONDS = 120


def mcp_command(which: osb.Which = shutil.which) -> list[str] | None:
    installed = which("opensandbox-mcp")
    if installed:
        return [installed]
    uvx = which("uvx")
    return [uvx, "opensandbox-mcp"] if uvx else None


def setup_instructions(domain: str, *, via_uvx: bool = True) -> str:
    """Registration steps for the launcher that was checked: `uvx opensandbox-mcp`, or the installed one."""
    args = ["--request-timeout-seconds", str(REQUEST_TIMEOUT_SECONDS)]
    if domain != osb.DEFAULT_DOMAIN:
        args = [*args, "--domain", domain]
    command, command_args = ("uvx", ["opensandbox-mcp", *args]) if via_uvx else ("opensandbox-mcp", args)
    snippet = {"mcpServers": {SERVER_NAME: {"command": command, "args": command_args}}}
    return (
        "Claude Code: installing the `opensandbox` plugin from this marketplace registers it for you. Otherwise:\n"
        f"  claude mcp add {SERVER_NAME} -- {' '.join([command, *command_args])}\n"
        "Then restart the agent so it loads the sandbox_* and command_* tools.\n"
        f"If the server config has an api_key, also set {osb.ENV_API_KEY} for the agent, or add --api-key.\n"
        "Other agents: add this to their MCP config file:\n"
        f"{json.dumps(snippet, indent=2)}"
    )


def main(argv: list[str] | None = None) -> int:
    osb.use_line_buffering()
    parser = argparse.ArgumentParser(description="Check opensandbox-mcp and print setup steps.")
    parser.add_argument("--domain", help=f"server host:port (default: ${osb.ENV_DOMAIN} or {osb.DEFAULT_DOMAIN})")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    command = mcp_command()
    if command is None:
        print("uv is not installed (no `uvx` command). Install it: https://docs.astral.sh/uv/getting-started/installation/")
        return EXIT_NOT_AVAILABLE
    result = osb.run_captured([*command, "--help"], RUN_TIMEOUT_SECONDS)
    if result.returncode != 0:
        print(f"opensandbox-mcp cannot run:\n{result.output}")
        return EXIT_NOT_AVAILABLE

    print(f"opensandbox-mcp runs ({' '.join(command)}). This does not check that the server is up.")
    print(setup_instructions(osb.resolve_domain(args.domain), via_uvx=len(command) > 1))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
