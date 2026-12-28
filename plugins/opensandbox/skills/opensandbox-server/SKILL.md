---
name: opensandbox-server
description: "Check that the user's OpenSandbox server is reachable and accepts the API key, wherever it runs (native binary, container or remote deployment), and check that the opensandbox-mcp tools are set up. Use before creating OpenSandbox sandboxes, when sandbox_* or command_* tools cannot reach the server or get 401 errors, or when the user asks whether OpenSandbox is running or how to point the tools at their server."
compatibility: "Needs uv (https://docs.astral.sh/uv/) and an OpenSandbox server the user already runs. Scripts are Python 3.11+ standard library, run with uv run."
license: MIT
metadata:
  version: 0.2.1
---

# OpenSandbox server

Makes sure the OpenSandbox server can be reached before any sandbox work. The other OpenSandbox
skills (`opensandbox-sandboxes`, `opensandbox-exec`) depend on this one.

**The user runs the server**, as a native binary, a container, or a remote deployment the agent
cannot control. Never start, stop, install or reconfigure it, and never edit its config. When it
cannot be reached, tell the user what the check found and let them fix it. If they have no server
yet, or ask how to set one up, give them the steps in
[references/server-setup.md](references/server-setup.md); do not run them yourself.

## Scripts

All scripts are in this skill's `scripts/` folder. Run them with uv and the full path to this
skill's folder, from any working directory: `uv run <this-skill-folder>/scripts/check_server.py`.
Do not run them with `python` directly: on Windows `python` often opens the Microsoft Store.

| Script | Does | Exit codes |
|---|---|---|
| `check_server.py [--domain HOST:PORT\|URL] [--timeout S]` | GET /health, then lists one sandbox with the API key | 0 ready, 1 not reachable, 2 key refused |
| `check_mcp.py [--domain HOST:PORT\|URL]` | checks `opensandbox-mcp` runs and prints how to register it | 0 ok, 1 not |

`check_server.py` finds the server as the SDK and `opensandbox-mcp` do: `--domain`, then
`$OPEN_SANDBOX_DOMAIN`, then `localhost:8080`. It reads the key only from `$OPEN_SANDBOX_API_KEY`
and never prints it.

## Server address

The user points the tools at their server with `OPEN_SANDBOX_DOMAIN`: `host:port` such as
`localhost:8090`, or a URL such as `https://myorg.io/opensandbox`. It must be in the environment
the agent starts from, so `opensandbox-mcp` sees it: you cannot set it for them. When the user asks
how to use another or a remote server, or a check fails on the address, read
[references/server-address.md](references/server-address.md).

## Check the server

1. **If you have the `sandbox_*` tools**, call `sandbox_list` with `filter: {"page_size": 1}`. If
   it returns, the server is ready for the MCP tools: go on. This tests the address and key the
   MCP server was registered with, which can differ from this shell's environment.
2. **Otherwise, or if that call failed**, run `check_server.py` and act on its exit code:
   - **0**: ready. If `sandbox_list` failed in step 1 while this passes, the MCP server uses
     another address or key: see [references/troubleshooting.md](references/troubleshooting.md).
   - **1**: not reachable, access refused, or not an OpenSandbox server. Show the user the lines
     it printed; they say what to ask for (start the server, its address, network access). Do not
     retry in a loop.
   - **2**: reachable, but the API refused the key. Ask the user to set `OPEN_SANDBOX_API_KEY` in
     the environment the agent and `opensandbox-mcp` start from. Never ask for the key in chat.
3. Before running `create_build_sandbox.py` (in `opensandbox-sandboxes`), run `check_server.py`
   even if the MCP tools work: that script reads the environment, not the MCP registration.

If it printed a warning about plain http, pass it on to the user: the API key crosses the
network unencrypted.

## Ensure the MCP tools are available

The sandbox work uses the `opensandbox-mcp` tools (`sandbox_create`, `command_run`, ...). If you
do not have those tools, run `check_mcp.py`. It prints the server command and how to register it
with several agents. Give the user the form for the agent you are running in; for formats it does
not print, read [references/mcp-setup.md](references/mcp-setup.md). The agent must be restarted
after registering, so stop there and tell the user.

## References

- [references/server-setup.md](references/server-setup.md): read when the user has no server yet,
  asks how to configure it, or wants sandboxes to mount their project folder.
- [references/server-address.md](references/server-address.md): read when the user asks how to
  point the tools at their server, or when commands fail on a remote server whose API works.
- [references/troubleshooting.md](references/troubleshooting.md): read when `check_server.py`
  exits 1 or 2, when it passes but the MCP tools fail, or when sandbox creation times out.
- [references/mcp-setup.md](references/mcp-setup.md): read when registering `opensandbox-mcp`
  with an agent whose config format `check_mcp.py` does not print.
