---
name: opensandbox-server
description: "Check, start and stop a local OpenSandbox server (opensandbox-server run through uv on Docker), and check that the opensandbox-mcp tools are set up. Use before creating OpenSandbox sandboxes, when sandbox_* or command_* tools fail to reach localhost:8080, or when the user asks to start, stop or set up OpenSandbox."
compatibility: "Needs uv (https://docs.astral.sh/uv/) and a running Docker daemon. Scripts are Python 3.11+ standard library, run with uv run."
license: MIT
metadata:
  version: 0.1.1
---

# OpenSandbox server

Makes sure a local OpenSandbox server is running before any sandbox work. The other OpenSandbox
skills (`opensandbox-sandboxes`, `opensandbox-exec`) depend on this one.

## Scripts

All scripts are in this skill's `scripts/` folder. Run them with uv and the full path to this
skill's folder, from any working directory: `uv run <this-skill-folder>/scripts/check_server.py`.
Do not run them with `python` directly: on Windows `python` often opens the Microsoft Store.

| Script | Does | Exit codes |
|---|---|---|
| `check_server.py [--domain HOST:PORT]` | GET /health on `$OPEN_SANDBOX_DOMAIN` or `localhost:8080` | 0 healthy, 1 not |
| `start_server.py [--config PATH] [--allow-no-api-key]` | starts the server in the background and waits until healthy | see below |
| `stop_server.py` | stops the server that `start_server.py` started | 0 stopped or nothing to stop, 1 failed |
| `check_mcp.py` | checks `opensandbox-mcp` runs and prints how to register it | 0 ok, 1 not |

## Ensure the server is running

1. Run `check_server.py`. Exit 0: done, go on with the sandbox work.
2. Otherwise run `start_server.py`. The first run can take several minutes: uv downloads the
   server, and Docker pulls the `execd` image every sandbox needs. Allow the command up to 10
   minutes if your tool has a timeout setting. Then act on its exit code:
   - **0**: running. Continue.
   - **4**: still starting. Run `start_server.py` again: it waits for the same server instead of
     starting a second one.
   - **2**: a prerequisite is missing (Docker not running, uv not installed). Tell the user what
     the script printed. Do not try to install Docker or start Docker Desktop yourself.
   - **3**: the config (`~/.sandbox.toml`) has no `api_key`. Ask the user, quoting the script's
     explanation. Only if they agree, rerun with `--allow-no-api-key`. Never add that flag on your own.
   - **1**: the server did not become healthy. Show the user the log lines the script printed.
     [references/troubleshooting.md](references/troubleshooting.md) covers the usual causes.
3. If the config file did not exist, `start_server.py` created it with the Docker example and
   tells you so. Mention that to the user.

## Ensure the MCP tools are available

The sandbox work uses the `opensandbox-mcp` tools (`sandbox_create`, `command_run`, ...). If you
do not have those tools, run `check_mcp.py`. It prints the server command and how to register it
with several agents. Give the user the form for the agent you are running in; for formats it does
not print, read [references/mcp-setup.md](references/mcp-setup.md). The agent must be restarted
after registering, so stop there and tell the user.

## Stop the server

Only when the user asks, or when you started it in this session and the user is done with
sandboxes. Kill the sandboxes you created first (see `opensandbox-sandboxes`), then run
`stop_server.py`. It never stops a server it did not start.

## References

- [references/config.md](references/config.md): read when the user wants an API key, a different
  port, or to change the server config.
- [references/troubleshooting.md](references/troubleshooting.md): read when `start_server.py`
  exits 1 or sandbox creation fails.
- [references/mcp-setup.md](references/mcp-setup.md): read when registering `opensandbox-mcp`
  with an agent whose config format `check_mcp.py` does not print.
