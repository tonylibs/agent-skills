#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["opensandbox>=1.3,<2"]
# ///
"""Upload a local git worktree to /workspace in an existing sandbox, or refresh an earlier upload.

Usage: uv run scripts/upload_workspace.py --sandbox-id ID [--workspace DIR] [--include-sensitive]
       [--domain HOST] [--timeout SECONDS]

Sends tracked files with their uncommitted edits and untracked files that are not ignored. A
second run replaces the files the last one brought and removes those that are gone; other files
in the sandbox, such as build output, stay. It refuses a /workspace that has files but no earlier
upload, since that can be a mount of the user's own folder.

Exit codes: 0 uploaded, 1 failed, 2 bad arguments.
"""
from __future__ import annotations

import argparse
import sys
from datetime import timedelta
from pathlib import Path

from opensandbox import SandboxSync
from opensandbox.config import ConnectionConfigSync
from opensandbox.exceptions import SandboxException

from _workspace import WorkspaceError, describe_upload, pack, resolve_workspace, upload

EXIT_UPLOADED = 0
EXIT_FAILED = 1
EXIT_BAD_ARGUMENTS = 2  # same code as argparse's


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Upload a git worktree to /workspace in a sandbox.")
    parser.add_argument("--sandbox-id", required=True)
    parser.add_argument("--workspace", default=".", metavar="DIR", help="folder to upload (default: current)")
    parser.add_argument("--include-sensitive", action="store_true",
                        help="also upload files whose names suggest credentials, e.g. .env")
    parser.add_argument("--domain", help="host:port or URL (default: $OPEN_SANDBOX_DOMAIN or localhost:8080)")
    parser.add_argument("--timeout", type=int, default=120, help="seconds for each request")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        workspace = resolve_workspace(args.workspace, home=Path.home())
    except WorkspaceError as err:
        print(f"workspace error: {err}")
        return EXIT_BAD_ARGUMENTS
    connection = ConnectionConfigSync(domain=args.domain, request_timeout=timedelta(seconds=args.timeout))
    try:
        packed = pack(workspace, include_sensitive=args.include_sensitive)
        sandbox = SandboxSync.connect(args.sandbox_id, connection_config=connection)
    except (WorkspaceError, SandboxException) as err:
        print(f"not uploaded: {err}")
        return EXIT_FAILED
    try:
        error = upload(sandbox, packed, first=False)
    finally:
        sandbox.close()  # local resources only; the sandbox keeps running
    if error is not None:
        print(f"not uploaded: {error}")
        return EXIT_FAILED
    print("\n".join(describe_upload(workspace, packed)))
    return EXIT_UPLOADED


if __name__ == "__main__":
    sys.exit(main())
