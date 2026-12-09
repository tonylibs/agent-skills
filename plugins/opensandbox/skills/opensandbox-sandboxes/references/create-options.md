# sandbox_create options

From `opensandbox-mcp` 1.2. Only `image` is required.

| Parameter | Type | Default | Use |
|---|---|---|---|
| `image` | string | | container image, e.g. `python:3.11` |
| `timeout_seconds` | number | 600 | lifetime; the sandbox is deleted when it expires |
| `ready_timeout_seconds` | number | 30 | how long to wait for the sandbox to be ready |
| `env` | object | | environment variables, e.g. `{"PYTHONUNBUFFERED": "1"}` |
| `metadata` | object | | labels for finding the sandbox later; always set `created-by` and `purpose` |
| `resource` | object | | limits, e.g. `{"cpu": "1", "memory": "500Mi"}` |
| `network_policy` | object | | `{"default_action": "deny", "egress": [...]}` to limit outbound traffic |
| `entrypoint` | list | `["tail", "-f", "/dev/null"]` | keep the default unless the image needs its own process |
| `auth_username`, `auth_password` | string | | private registry login; ask the user, never guess or store |
| `extensions` | object | | server-specific options |
| `skip_health_check` | bool | false | leave false |

## Secrets

Do not put secrets in `env` or `metadata` unless the user asks you to. Metadata is visible to
anyone who can list sandboxes.

## Ports

To reach a server running inside the sandbox, call `sandbox_get_endpoint` with the port. With the
default config, endpoints are published on 127.0.0.1 only.

## Other tools

| Tool | Use |
|---|---|
| `sandbox_get_info` | state, expiry and settings of one sandbox |
| `sandbox_healthcheck` | `{"healthy": true/false}` |
| `sandbox_get_metrics` | CPU and memory use |
| `sandbox_connect` | register an existing sandbox with this MCP session |
