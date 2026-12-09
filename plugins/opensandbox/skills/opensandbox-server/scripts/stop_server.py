#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Stop the OpenSandbox server that start_server.py started. Servers started any other way are left alone.

Usage: uv run scripts/stop_server.py

Exit codes: 0 stopped or nothing to stop, 1 the process did not stop.
"""
from __future__ import annotations

import argparse
import sys

import _opensandbox as osb

EXIT_OK = 0
EXIT_FAILED = 1
STOP_TIMEOUT_SECONDS = 15


def main(argv: list[str] | None = None) -> int:
    osb.use_line_buffering()
    argparse.ArgumentParser(description="Stop the server start_server.py started.").parse_args(
        sys.argv[1:] if argv is None else argv)
    record = osb.read_pid_record()
    if record is None:
        print("nothing to stop: no server was started by start_server.py")
        return EXIT_OK
    if not osb.is_process_alive(record.pid):
        osb.remove_pid_record()
        print(f"already stopped (pid {record.pid})")
        return EXIT_OK
    if not osb.is_same_process(record):
        osb.remove_pid_record()
        print(f"already stopped: pid {record.pid} now belongs to another program, which was left alone")
        return EXIT_OK
    if not osb.kill_process_tree(record.pid, timeout=STOP_TIMEOUT_SECONDS):
        print(f"failed: pid {record.pid} is still running")
        return EXIT_FAILED
    osb.remove_pid_record()
    print(f"stopped: server pid {record.pid} ({record.url})")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
