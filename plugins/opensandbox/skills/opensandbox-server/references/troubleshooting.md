# Troubleshooting

The user runs the server. These are things to tell the user, not to fix on the server yourself.

## check_server.py exits 1: not reachable

| Message | Likely cause | Tell the user |
|---|---|---|
| `cannot reach ... (Connection refused)` or `[WinError 10061]` | nothing listens at that address | start the server, or set `OPEN_SANDBOX_DOMAIN` to where it listens |
| `cannot reach ... (timed out)` | firewall, VPN, or wrong host | check the server is reachable from this machine; retry with `--timeout 30` for a slow link |
| `cannot reach ... (Name or service not known)`, `getaddrinfo failed` | wrong host name | check `OPEN_SANDBOX_DOMAIN` |
| `cannot reach ... (certificate verify failed ...)` | self-signed or private CA | install the CA for Python, or use the server's trusted address |
| `HTTP 3xx ..., redirecting to ...` | a gateway or login page in front of the server | set `OPEN_SANDBOX_DOMAIN` to the final address; the script does not follow redirects |
| `access refused: HTTP 401` or `403` | a gateway, VPN or allow list in front of the server | ask how this machine may reach it; `/health` needs no API key, so setting one does not help |
| `HTTP 404` or `unexpected response` | the address is another service, or a path prefix is missing | point `OPEN_SANDBOX_DOMAIN` at the OpenSandbox API root (the part before `/v1`) |
| `reports status '...'` (not `healthy`) | the server is up but not ready | wait, then check again; if it stays, the server's own logs say why |
| `/health is fine but the API failed: HTTP 5xx` | the server cannot reach its runtime (Docker, Kubernetes) | check the server's logs and runtime |

The address is `host:port` (http) or a full URL such as `https://sandbox.example.com`. A trailing
`/v1` is ignored, as in the SDK.

## check_server.py exits 2: key refused

The server has an API key and `OPEN_SANDBOX_API_KEY` is missing or wrong. The user sets it in the
environment the agent starts from, then restarts the agent so `opensandbox-mcp` gets it too (or
registers the MCP server with the key; see mcp-setup.md). Never ask for the key in chat and never
write it into the user's project.

## check_server.py passes but the sandbox_* tools fail

The MCP server was registered with its own address or key. Its `--domain` and `--api-key` override
`OPEN_SANDBOX_DOMAIN` and `OPEN_SANDBOX_API_KEY`, and it sees the environment the agent started
with, which can differ from this shell. Run `check_mcp.py --domain <address>` and give the user the registration with the address
that passed, then ask them to restart the agent.

## sandbox_create works but command_* or file_* tools cannot connect

Commands and files go straight to the sandbox's own endpoint, not through the server's API. With a
remote server that endpoint may not be reachable from this machine. The server's admin routes it
through the server's ingress gateway; `opensandbox-mcp --use-server-proxy` also works but is
deprecated upstream. Tell the user; do not change the registration yourself.

## sandbox_* tools return "connection refused"

The server is down, or the MCP server points elsewhere (`localhost:8080`, `$OPEN_SANDBOX_DOMAIN`, or
its `--domain`). Run `check_server.py` and follow its exit code.

## sandbox_create times out

`opensandbox-mcp` waits 30 seconds per request unless it was registered with
`--request-timeout-seconds 120`. The first use of an image needs a pull on the server, which takes
longer.

The server keeps creating the sandbox after the timeout. Do not call `sandbox_create` again.
Call `sandbox_list` with the metadata you passed (see `opensandbox-sandboxes`) to find it.
