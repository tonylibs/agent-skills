# Registering opensandbox-mcp with an agent

The sandbox skills need the `opensandbox-mcp` server registered as a stdio MCP server named
`opensandbox`. Every agent runs the same command:

```
uvx opensandbox-mcp --request-timeout-seconds 120
```

Add `--domain <host>:<port>` (or a full URL such as `https://sandbox.example.com`) when the
OpenSandbox server is not on `localhost:8080`. If the server requires an API key, the MCP server
needs `OPEN_SANDBOX_API_KEY` (see each agent below) or `--api-key <key>`. Restart the agent after
registering so it loads the tools.

`check_mcp.py` prints the command, the CLI one-liners and the JSON form with your domain filled in.

## Claude Code

The `opensandbox` plugin from this repo's marketplace registers the server. Without the plugin:

```
claude mcp add opensandbox -- uvx opensandbox-mcp --request-timeout-seconds 120
```

## Codex

```
codex mcp add opensandbox -- uvx opensandbox-mcp --request-timeout-seconds 120
```

Or in `~/.codex/config.toml`:

```toml
[mcp_servers.opensandbox]
command = "uvx"
args = ["opensandbox-mcp", "--request-timeout-seconds", "120"]
```

For an API key, add `--env OPEN_SANDBOX_API_KEY=<key>` to `codex mcp add`, or
`env = { OPEN_SANDBOX_API_KEY = "<key>" }` to the table. Either stores the key in `config.toml`.

## Gemini CLI, Cursor and other `mcpServers` JSON configs

Files: Gemini CLI `.gemini/settings.json` (project) or `~/.gemini/settings.json` (user);
Cursor `.cursor/mcp.json` (project) or `~/.cursor/mcp.json` (user).

```json
{
  "mcpServers": {
    "opensandbox": {
      "command": "uvx",
      "args": ["opensandbox-mcp", "--request-timeout-seconds", "120"]
    }
  }
}
```

Gemini CLI expands `$NAME` in `env` values: `"env": {"OPEN_SANDBOX_API_KEY": "$OPEN_SANDBOX_API_KEY"}`.

## OpenCode

In `opencode.json` (or `opencode.jsonc`) at the project root:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "opensandbox": {
        "type": "local",
        "command": ["uvx", "opensandbox-mcp", "--request-timeout-seconds", "120"]
      }
    }
  }
}
```

For an API key: `"environment": {"OPEN_SANDBOX_API_KEY": "{env:OPEN_SANDBOX_API_KEY}"}`.

## VS Code (GitHub Copilot)

In `.vscode/mcp.json`:

```json
{
  "servers": {
    "opensandbox": {
      "type": "stdio",
      "command": "uvx",
      "args": ["opensandbox-mcp", "--request-timeout-seconds", "120"]
    }
  }
}
```
