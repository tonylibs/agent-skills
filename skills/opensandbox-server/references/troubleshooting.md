# Troubleshooting

Server output is in `~/.opensandbox-skill/server.log`. `start_server.py` prints its last lines when
startup fails.

## start_server.py exits 1

| Log or message | Cause | Fix |
|---|---|---|
| `address already in use`, or `[Errno 10048]` on Windows | another program uses port 8080 | free the port, or change `[server] port` (see config.md) |
| log mentions `api_key is not configured` and the process exits | no api_key and no consent flag | rerun with `--allow-no-api-key` after the user agrees, or set an api_key |
| Docker errors such as `Error while fetching server API version` | Docker stopped after the check | ask the user to start Docker, then retry |
| nothing useful, timed out | first run still downloading | rerun with `--wait 600` |

## sandbox_create times out

`opensandbox-mcp` waits 30 seconds per request unless it was registered with
`--request-timeout-seconds 120`. A first use of an image needs a pull, which takes longer.

The server keeps creating the sandbox after the timeout. Do not call `sandbox_create` again.
Call `sandbox_list` with the metadata you passed (see `opensandbox-sandboxes`) to find it.
Next time, `docker pull <image>` before creating.

## sandbox_* tools return "connection refused"

The server is not running, or listens elsewhere than the MCP server expects (`localhost:8080`, or
`$OPEN_SANDBOX_DOMAIN`). Run `check_server.py`, then `start_server.py`.

## A server is running that start_server.py did not start

`check_server.py` reports it healthy and `start_server.py` reports "already running". That is fine
to use. `stop_server.py` will not stop it: ask the user to stop it the way they started it.
