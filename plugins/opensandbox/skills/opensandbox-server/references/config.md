# OpenSandbox server config

The server reads a TOML file: `--config PATH`, else `$SANDBOX_CONFIG_PATH`, else `~/.sandbox.toml`.
`start_server.py` creates it with `opensandbox-server init-config <path> --example docker` when it is
missing, then sets `publish_host = "127.0.0.1"` so sandbox ports are not reachable from the network.

## Sections that matter here

```toml
[server]
host = "127.0.0.1"        # keep on loopback unless the user wants other machines to connect
port = 8080
max_sandbox_timeout_seconds = 86400   # upper limit for sandbox_create timeout_seconds
# api_key = "..."         # see below

[runtime]
type = "docker"
execd_image = "opensandbox/execd:v1.1.0"   # start_server.py pulls this image

[docker]
publish_host = "127.0.0.1"
port_range_min = 40000    # each sandbox uses 2-3 host ports from this range
port_range_max = 60000
```

## Using an API key instead of --allow-no-api-key

1. Add `api_key = "<a long random string>"` under `[server]`.
2. Make the key available to the MCP server as `OPEN_SANDBOX_API_KEY`: set it in the environment
   the agent starts from, or pass `--api-key` when registering `opensandbox-mcp`.
3. Restart the server (`stop_server.py`, then `start_server.py`) and the agent.

Never write the key into a file inside the user's project, and never echo it back in chat.

## A different port or host

Change `[server] port`/`host`, restart the server, and point the MCP server at it:
`OPEN_SANDBOX_DOMAIN=<host>:<port>`, or `--domain <host>:<port>` when registering `opensandbox-mcp`.
`check_server.py` reads the same variable, or takes `--domain`.

## Files the scripts keep

`~/.opensandbox-skill/server.pid` (process id and config of the server they started) and
`~/.opensandbox-skill/server.log` (server output). Set `OPENSANDBOX_SKILL_STATE_DIR` to move them.
