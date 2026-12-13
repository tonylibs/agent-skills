# Pointing the tools at the user's server

The user sets the address; the agent cannot. `opensandbox-mcp` is started by the agent, so it sees
only the environment the agent itself started with. A variable set later in a shell, or by you,
does not reach it.

## The value

`OPEN_SANDBOX_DOMAIN` is `host:port` or a URL. Without a scheme the SDK uses plain `http`.

| Server | `OPEN_SANDBOX_DOMAIN` | API requests go to |
|---|---|---|
| this machine, port 8080 | unset (the default `localhost:8080`) | `http://localhost:8080/v1/...` |
| this machine, port 8090 | `localhost:8090` | `http://localhost:8090/v1/...` |
| remote, behind a path, TLS | `https://myorg.io/opensandbox` | `https://myorg.io/opensandbox/v1/...` |

- Use `https://` for a remote server, or the API key crosses the network unencrypted
  (`check_server.py` warns).
- A path prefix is kept. `check_server.py` checks `<prefix>/health`, so the gateway must forward
  `/health` under the prefix too, not only `/v1`.
- A trailing `/v1` is ignored.

## Where the user sets it

1. **The environment the agent starts from** (recommended: one setting covers the MCP tools and
   the scripts). Same for `OPEN_SANDBOX_API_KEY` when the server has a key.
   - macOS, Linux: `export OPEN_SANDBOX_DOMAIN=https://myorg.io/opensandbox` in `~/.zshrc` or
     `~/.bashrc`
   - Windows: `setx OPEN_SANDBOX_DOMAIN https://myorg.io/opensandbox`, then a new terminal
   - Then restart the agent.
2. **`--domain` in the MCP registration** (agents registered by hand): `check_mcp.py --domain <url>`
   prints the registration for each agent. It overrides the variable for the MCP tools only; the
   scripts still read the variable, so set both to the same address.
3. **One run:** `check_server.py --domain <url>`, `create_build_sandbox.py --domain <url>`.

## The second address: each sandbox's own endpoint

`command_*` and `file_*` tools still go through `opensandbox-mcp`, but it does not send them
through the server's API. It asks the server for the sandbox's endpoint (the `execd` agent inside
the sandbox) and then connects to that address directly. `opensandbox-mcp` runs on this machine,
so that address must be reachable from here too.

- Server on this machine with Docker: endpoints are local ports; nothing to do.
- Remote server: the server's deployment decides the address (a host port, or an ingress gateway).
  If `sandbox_create` works but the first `command_run` cannot connect, the endpoint is not
  reachable from this machine. That is the server admin's setting (route sandbox traffic through
  the ingress gateway); `opensandbox-mcp --use-server-proxy` also works but is deprecated
  upstream. Tell the user; do not change the registration yourself.
